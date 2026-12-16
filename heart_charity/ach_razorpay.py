import hashlib
import hmac
import logging
import re
from decimal import Decimal

from django.utils import timezone

logger = logging.getLogger("heart_charity.ach_razorpay")


class ContactValidationError(ValueError):
    """Raised when customer mobile contact is missing or invalid before calling Razorpay."""


def normalize_razorpay_contact(raw_contact):
    """
    Normalize and validate customer mobile number for Razorpay recurring Auth Links.
    Never returns None, empty string, or whitespace.
    """
    raw = ("" if raw_contact is None else str(raw_contact)).strip()
    if not raw:
        raise ContactValidationError("A valid customer mobile number is required for Razorpay e-Mandate registration.")
    cleaned = re.sub(r"[\s\-()]", "", raw)
    has_plus = cleaned.startswith("+")
    digits = cleaned[1:] if has_plus else cleaned
    if not digits.isdigit():
        raise ContactValidationError("Enter a valid customer mobile number (digits only, 10 to 15 digits).")
    if not has_plus and len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if not (10 <= len(digits) <= 15):
        raise ContactValidationError("Customer mobile number must be between 10 and 15 digits.")
    return (f"+{digits}" if has_plus else digits)[:15]


def _safe_int_or_none(val):
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def get_or_create_verified_razorpay_customer(client, donor):
    """Return a valid Razorpay customer_id for active credentials, creating one if stale or missing."""
    from .views import _get_or_create_razorpay_customer

    return _get_or_create_razorpay_customer(client, donor)


def create_emandate_registration_link(
    client,
    donor,
    amount_decimal,
    end_dt,
    donation_data,
    callback_url=None,
    source="Public ACH",
):
    """
    Create a Razorpay Subscription Registration Auth Link (POST /v1/subscription_registration/auth_links)
    matching the live Ahinsadham website e-Mandate registration flow.

    Returns (auth_link_dict, customer_id, max_amount_decimal).
    """
    if not client or not donor:
        raise ValueError("Razorpay client and donor are required to create an e-Mandate registration link.")

    amt_dec = Decimal(str(amount_decimal))
    if amt_dec <= 0:
        raise ValueError("Monthly donation amount must be positive.")

    amount_paise = int(amt_dec * 100)
    # Mandate max_amount is stored separately from monthly_amount so debit logic never conflates them.
    max_amount_paise = amount_paise
    max_amount_decimal = amt_dec

    customer_id = get_or_create_verified_razorpay_customer(client, donor)

    full_name = (
        donation_data.get("donor_name")
        or " ".join(filter(None, [donor.first_name, donor.middle_name, donor.last_name]))
        or "Donor"
    ).strip()
    contact = normalize_razorpay_contact(
        donation_data.get("mobile_number") or getattr(donor, "contact_number", None) or getattr(donor, "whatsapp_number", None)
    )
    email = (donation_data.get("email") or getattr(donor, "email", None) or "").strip()

    ts_now = int(timezone.now().timestamp())
    receipt_str = f"D/{donor.id}/{ts_now}"[:40]
    amt_label = int(amt_dec) if amt_dec == int(amt_dec) else amt_dec
    description = f"Donation of Rs. {amt_label}"[:100]

    expire_ts = int(end_dt.timestamp()) if end_dt else (ts_now + 365 * 24 * 60 * 60)
    sub_reg = {
        "method": "emandate",
        "max_amount": max_amount_paise,
        "expire_at": expire_ts,
    }

    duration_months = int(donation_data.get("duration") or 12)
    donation_day = int(donation_data.get("donation_day") or 10)
    purpose_category = str(donation_data.get("purpose_category") or "Schemes")[:255]
    scheme_name = str(donation_data.get("scheme_name") or "SETUP e-ACH")[:255]

    customer_obj = {
        "name": full_name[:50],
        "contact": contact,
    }
    if email:
        customer_obj["email"] = email[:255]

    payload = {
        "customer": customer_obj,
        "type": "link",
        "amount": 0,
        "currency": "INR",
        "receipt": receipt_str,
        "description": description,
        "subscription_registration": sub_reg,
        "sms_notify": 1,
        "email_notify": 1 if email else 0,
        "notes": {
            "donor_name": full_name[:255],
            "mobile_number": contact[:255],
            "email": email[:255],
            "monthly_amount": str(amt_dec),
            "duration_months": str(duration_months),
            "donation_day": str(donation_day),
            "purpose_category": purpose_category,
            "scheme_name": scheme_name,
            "reference": str(donation_data.get("reference") or "")[:255],
            "source": str(source)[:255],
        },
    }

    if callback_url:
        payload["callback_url"] = callback_url
        payload["callback_method"] = "get"

    masked_contact = ("***" + contact[-4:]) if len(contact) >= 4 else "***"
    email_domain = email.split("@", 1)[1] if "@" in email else ""
    sanitized_log = {
        "type": payload["type"],
        "amount": payload["amount"],
        "currency": payload["currency"],
        "receipt": payload["receipt"],
        "customer": {
            "has_name": bool(customer_obj.get("name")),
            "has_contact": bool(customer_obj.get("contact")),
            "contact": masked_contact,
            "email": f"***@{email_domain}" if email_domain else "",
        },
        "subscription_registration": payload["subscription_registration"],
        "sms_notify": payload["sms_notify"],
        "email_notify": payload["email_notify"],
    }
    logger.info("Sending Razorpay registration_link.create payload: %s", sanitized_log)

    auth_link = client.registration_link.create(payload)
    if (
        not isinstance(auth_link, dict)
        or not isinstance(auth_link.get("id"), str)
        or not auth_link.get("id")
        or (not auth_link.get("short_url") and not auth_link.get("order_id"))
    ):
        raise ValueError("Invalid response received from Razorpay Registration Auth Link API.")

    resolved_cust = auth_link.get("customer_id") if isinstance(auth_link.get("customer_id"), str) else customer_id
    return auth_link, resolved_cust, max_amount_decimal


def verify_auth_link_callback_signature(client, params_dict, key_secret):
    """
    Verify Razorpay Registration/Invoice Link callback signature when returned via callback_url.
    Supports payment_link_* parameters as well as invoice_* callback parameters.
    """
    sig = str(params_dict.get("razorpay_signature") or "").strip()
    if not sig or not key_secret:
        return False

    if "payment_link_id" in params_dict and "payment_link_reference_id" in params_dict:
        try:
            client.utility.verify_payment_link_signature(params_dict)
            return True
        except Exception:
            return False

    inv_id = str(params_dict.get("razorpay_invoice_id") or "").strip()
    pay_id = str(params_dict.get("razorpay_payment_id") or "").strip()
    inv_receipt = str(params_dict.get("razorpay_invoice_receipt") or "").strip()
    inv_status = str(params_dict.get("razorpay_invoice_status") or "").strip()
    if not inv_id or not pay_id:
        return False

    msg = f"{inv_id}|{inv_receipt}|{inv_status}|{pay_id}"
    expected = hmac.new(key_secret.encode("utf-8"), msg.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


def _apply_token_snapshot_to_mandate(mandate, token_obj):
    if not isinstance(token_obj, dict):
        return False
    changed = False
    tok_id = token_obj.get("id")
    if isinstance(tok_id, str) and tok_id and mandate.mandate_id != tok_id:
        mandate.mandate_id = tok_id
        changed = True
    tok_method = token_obj.get("method")
    if isinstance(tok_method, str) and tok_method and mandate.payment_method_type != tok_method:
        mandate.payment_method_type = tok_method
        changed = True
    max_paise = _safe_int_or_none(token_obj.get("max_amount"))
    if max_paise is not None and max_paise > 0:
        max_rs = Decimal(str(max_paise)) / Decimal("100")
        if mandate.max_amount != max_rs:
            mandate.max_amount = max_rs
            changed = True

    rec_details = token_obj.get("recurring_details") if isinstance(token_obj.get("recurring_details"), dict) else {}
    rec_status = (rec_details.get("status") or "").strip().lower()
    if rec_status == "confirmed" or token_obj.get("recurring") is True:
        if mandate.authorization_status != "authenticated":
            mandate.authorization_status = "authenticated"
            changed = True
        if mandate.registration_link_id:
            if mandate.status in ("created", "authorization_pending", "pending", "authenticated"):
                mandate.status = "active"
                changed = True
        else:
            if mandate.status in ("created", "authorization_pending", "pending"):
                mandate.status = "authenticated"
                changed = True
        mandate.last_error_code = None
        mandate.last_error_description = None
        changed = True
    elif rec_status == "rejected":
        fail_reason = str(
            rec_details.get("failure_reason")
            or token_obj.get("error_description")
            or "Bank mandate registration was rejected."
        )
        mandate.authorization_status = "failed"
        mandate.status = "failed"
        mandate.last_error_description = fail_reason
        changed = True

    return changed


def sync_mandate_from_razorpay(client, mandate):
    """
    Synchronize a DonationMandate (either Auth Link inv_... or legacy Subscription sub_...)
    from Razorpay's authoritative server APIs. Never assumes success before confirmation.
    """
    if not client or not mandate:
        return mandate

    reg_id = mandate.registration_link_id or (
        mandate.subscription_id if isinstance(mandate.subscription_id, str) and mandate.subscription_id.startswith("inv_") else None
    )
    if reg_id:
        inv_res = client.invoice.fetch(reg_id)
        if isinstance(inv_res, dict):
            if inv_res.get("customer_id") and isinstance(inv_res.get("customer_id"), str):
                mandate.razorpay_customer_id = inv_res["customer_id"]
            if inv_res.get("order_id") and isinstance(inv_res.get("order_id"), str):
                mandate.razorpay_order_id = inv_res["order_id"]
            if inv_res.get("short_url") and isinstance(inv_res.get("short_url"), str):
                mandate.short_url = inv_res["short_url"]
            if inv_res.get("payment_id") and isinstance(inv_res.get("payment_id"), str):
                mandate.razorpay_payment_id = inv_res["payment_id"]

            inv_status = (inv_res.get("status") or "").strip().lower()
            auth_status = (inv_res.get("auth_link_status") or "").strip().lower()
            if inv_status == "expired":
                if mandate.authorization_status != "authenticated":
                    mandate.status = "expired"
                    mandate.authorization_status = "failed"
            elif inv_status == "cancelled":
                if mandate.status not in ("cancelled", "completed"):
                    mandate.status = "cancelled"

            if mandate.razorpay_payment_id:
                try:
                    pay_res = client.payment.fetch(mandate.razorpay_payment_id)
                    if isinstance(pay_res, dict):
                        if pay_res.get("token_id") and isinstance(pay_res.get("token_id"), str):
                            mandate.mandate_id = pay_res["token_id"]
                        if pay_res.get("method") and isinstance(pay_res.get("method"), str):
                            mandate.payment_method_type = pay_res["method"]
                        if pay_res.get("status") == "failed":
                            mandate.authorization_status = "failed"
                            mandate.status = "failed"
                            mandate.last_error_code = str(pay_res.get("error_code") or "")[:100] or None
                            mandate.last_error_description = str(
                                pay_res.get("error_description") or pay_res.get("error_reason") or "Bank authorization failed"
                            )
                except Exception as pay_exc:
                    logger.debug("Could not fetch payment %s during mandate sync: %s", mandate.razorpay_payment_id, pay_exc)

            if mandate.mandate_id and mandate.razorpay_customer_id:
                try:
                    tok_res = client.token.fetch(mandate.razorpay_customer_id, mandate.mandate_id)
                    _apply_token_snapshot_to_mandate(mandate, tok_res)
                except Exception as tok_exc:
                    logger.debug("Could not fetch token %s during mandate sync: %s", mandate.mandate_id, tok_exc)

            if auth_status == "failed" and mandate.authorization_status != "authenticated":
                mandate.authorization_status = "failed"
                mandate.status = "failed"
            elif mandate.authorization_status != "authenticated" and mandate.status == "created":
                mandate.status = "authorization_pending"

            mandate.save()
            return mandate

    # Legacy Subscriptions API fallback
    sub_res = client.subscription.fetch(mandate.subscription_id)
    if isinstance(sub_res, dict):
        mandate.status = sub_res.get("status") or mandate.status
        paid_val = _safe_int_or_none(sub_res.get("paid_count"))
        if paid_val is not None:
            mandate.paid_count = paid_val
        rem_val = _safe_int_or_none(sub_res.get("remaining_count"))
        if rem_val is not None:
            mandate.remaining_count = rem_val
        if isinstance(sub_res.get("short_url"), str) and sub_res.get("short_url"):
            mandate.short_url = sub_res["short_url"]
        if isinstance(sub_res.get("customer_id"), str) and sub_res.get("customer_id"):
            mandate.razorpay_customer_id = sub_res["customer_id"]
        if mandate.status in {"authenticated", "active"}:
            mandate.authorization_status = "authenticated"
        mandate.save()
    return mandate


def trigger_recurring_debit(client, mandate):
    """
    Initiate a recurring debit against a CONFIRMED e-Mandate token using:
    1) POST /v1/orders (for exact monthly_amount, strictly separated from max_amount)
    2) POST /v1/payments/create/recurring (token + customer_id + recurring="1")

    Does NOT mark any Donation as captured or generate a receipt; settlement is confirmed
    strictly via verified Razorpay webhooks (payment.captured / payment.failed).
    """
    from .models import DonationMandateInstallment

    if not client or not mandate:
        raise ValueError("Client and mandate are required.")
    if mandate.authorization_status != "authenticated" or mandate.status != "active":
        raise ValueError("Mandate is not authorized/active; recurring debit cannot be initiated.")
    if not mandate.mandate_id or not mandate.razorpay_customer_id:
        raise ValueError("Mandate is missing confirmed Razorpay token_id or customer_id.")
    if mandate.remaining_count <= 0:
        raise ValueError("Mandate has no remaining installments.")

    debit_amount = Decimal(str(mandate.monthly_amount or "0"))
    if debit_amount <= 0:
        raise ValueError("Monthly donation amount must be positive.")
    if mandate.max_amount is not None and debit_amount > Decimal(str(mandate.max_amount)):
        raise ValueError("Monthly debit amount exceeds authorized mandate max_amount.")

    debit_paise = int(debit_amount * 100)
    next_inst_no = (mandate.paid_count or 0) + 1
    receipt_ref = f"ACH/{mandate.id}/{next_inst_no}/{int(timezone.now().timestamp())}"[:40]

    order_res = client.order.create({
        "amount": debit_paise,
        "currency": "INR",
        "receipt": receipt_ref,
        "payment_capture": 1,
        "notes": {
            "mandate_db_id": str(mandate.id),
            "registration_link_id": str(mandate.registration_link_id or mandate.subscription_id),
            "installment_number": str(next_inst_no),
        },
    })
    if not isinstance(order_res, dict) or not order_res.get("id"):
        raise ValueError("Failed to create Razorpay order for recurring debit.")

    donor = mandate.donor
    email = (donor.email or "").strip() or "donations@ahinsadham.org"
    contact = (donor.contact_number or donor.whatsapp_number or "").strip()

    rec_payload = {
        "email": email[:255],
        "contact": contact[:15],
        "amount": debit_paise,
        "currency": "INR",
        "order_id": order_res["id"],
        "customer_id": mandate.razorpay_customer_id,
        "token": mandate.mandate_id,
        "recurring": "1",
        "description": f"Monthly e-ACH Installment #{next_inst_no} - {mandate.scheme_name}"[:255],
        "notes": {
            "mandate_db_id": str(mandate.id),
            "registration_link_id": str(mandate.registration_link_id or ""),
            "subscription_id": str(mandate.subscription_id),
            "installment_number": str(next_inst_no),
        },
    }

    pay_res = client.payment.createRecurring(rec_payload)
    pay_id = pay_res.get("razorpay_payment_id") or pay_res.get("id") if isinstance(pay_res, dict) else None
    if isinstance(pay_id, str) and pay_id:
        DonationMandateInstallment.objects.update_or_create(
            razorpay_payment_id=pay_id,
            defaults={
                "mandate": mandate,
                "subscription_id": mandate.subscription_id,
                "donor": donor,
                "installment_number": next_inst_no,
                "amount": debit_amount,
                "currency": "INR",
                "status": "created",
                "payment_method": mandate.payment_method_type or "emandate",
                "scheduled_debit_at": mandate.next_debit_at or timezone.now(),
            },
        )
    return order_res, pay_res
