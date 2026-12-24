import csv
import logging
import uuid
from datetime import datetime
from decimal import Decimal

import razorpay
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .email_utils import send_mandate_status_email
from .models import (
    DonationMandate,
    DonationMandateInstallment,
    DonorVolunteer,
    Module,
    RazorpayWebhookEvent,
    UserModuleAccess,
    UserRole,
)

logger = logging.getLogger("heart_charity.ach_views")


def _ensure_ach_module_exists():
    try:
        Module.objects.get_or_create(module_name="ACH Recurring Donations")
    except Exception:
        pass


def _user_can_access_ach(user):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    user_role = UserRole.objects.filter(user=user).select_related("role").first()
    if not user_role or not user_role.role:
        return False
    return UserModuleAccess.objects.filter(
        name=user_role.role.name,
        module__module_name__in=["ACH Recurring Donations", "Donation Module"],
        can_access=True,
    ).exists()


def _get_ach_permissions(user):
    from .views import get_user_permissions

    if user.is_superuser:
        class SuperPerm:
            can_add = True
            can_edit = True
            can_delete = True
            can_view = True
            can_access = True

        return SuperPerm()
    return get_user_permissions(user)


@login_required
def ach_mandate_list(request):
    _ensure_ach_module_exists()
    if not _user_can_access_ach(request.user):
        return HttpResponseForbidden("You do not have permission to access ACH Recurring Donations.")

    from .views import _get_ach_purpose_categories

    mandates_qs = DonationMandate.objects.select_related("donor", "created_by").order_by("-created_at")

    q = (request.GET.get("q") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()
    payment_status_filter = (request.GET.get("payment_status") or "").strip()
    day_filter = (request.GET.get("day") or "").strip()
    category_filter = (request.GET.get("category") or "").strip()
    date_from = (request.GET.get("date_from") or "").strip()
    date_to = (request.GET.get("date_to") or "").strip()

    if q:
        q_filter = (
            Q(subscription_id__icontains=q)
            | Q(registration_link_id__icontains=q)
            | Q(mandate_id__icontains=q)
            | Q(razorpay_customer_id__icontains=q)
            | Q(razorpay_order_id__icontains=q)
            | Q(razorpay_payment_id__icontains=q)
            | Q(donor__first_name__icontains=q)
            | Q(donor__last_name__icontains=q)
            | Q(donor__contact_number__icontains=q)
            | Q(donor__email__icontains=q)
        )
        q_digits = q.lstrip("#")
        if q_digits.isdigit():
            q_filter = q_filter | Q(id=int(q_digits)) | Q(donor__id=int(q_digits))
        mandates_qs = mandates_qs.filter(q_filter)
    if status_filter:
        mandates_qs = mandates_qs.filter(status=status_filter)
    if payment_status_filter == "captured":
        mandates_qs = mandates_qs.filter(installments__status="captured").distinct()
    elif payment_status_filter == "failed":
        mandates_qs = mandates_qs.filter(Q(failed_count__gt=0) | Q(installments__status="failed")).distinct()
    elif payment_status_filter == "none":
        mandates_qs = mandates_qs.filter(paid_count=0, failed_count=0)
    if day_filter == "10":
        mandates_qs = mandates_qs.filter(donation_day=10)
    if category_filter:
        mandates_qs = mandates_qs.filter(purpose_category__iexact=category_filter)
    if date_from:
        try:
            d_from = datetime.strptime(date_from, "%Y-%m-%d").date()
            mandates_qs = mandates_qs.filter(created_at__date__gte=d_from)
        except ValueError:
            pass
    if date_to:
        try:
            d_to = datetime.strptime(date_to, "%Y-%m-%d").date()
            mandates_qs = mandates_qs.filter(created_at__date__lte=d_to)
        except ValueError:
            pass

    if request.GET.get("export") == "csv":
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="ach_recurring_mandates.csv"'
        response.write("\ufeff")
        writer = csv.writer(response)
        writer.writerow([
            "ID",
            "Subscription ID",
            "Razorpay Customer ID",
            "Mandate / Token ID",
            "Payment Method",
            "Donor Name",
            "Mobile Number",
            "Email",
            "PAN Number",
            "Monthly Amount",
            "Frequency",
            "Duration (Months)",
            "Debit Day",
            "Purpose / Category",
            "80G Benefit",
            "Start Date",
            "End Date",
            "Next Debit Date",
            "Auth Status",
            "Mandate Status",
            "Paid Count",
            "Remaining Count",
            "Failed Count",
            "Last Error",
            "Reference",
            "Created By",
            "Created At",
            "Updated At",
        ])
        for m in mandates_qs:
            donor_name = " ".join(
                filter(None, [m.donor.first_name, m.donor.middle_name, m.donor.last_name])
            ).strip()
            writer.writerow([
                m.id,
                m.subscription_id,
                m.razorpay_customer_id or "",
                m.mandate_id or "",
                m.payment_method_type or "",
                donor_name,
                m.donor.contact_number or "",
                m.donor.email or "",
                m.donor.pan_number or "",
                m.monthly_amount,
                m.frequency,
                m.duration_months,
                m.donation_day,
                m.purpose_category or m.scheme_name,
                "Yes" if m.want_80g else "No",
                timezone.localtime(m.start_at).strftime("%Y-%m-%d %H:%M") if m.start_at else "",
                timezone.localtime(m.end_at).strftime("%Y-%m-%d") if m.end_at else "",
                timezone.localtime(m.next_debit_at).strftime("%Y-%m-%d") if m.next_debit_at else "",
                m.authorization_status,
                m.status,
                m.paid_count,
                m.remaining_count,
                m.failed_count,
                m.last_error_description or "",
                m.reference or "",
                m.created_by.username if m.created_by else "Online Donation",
                timezone.localtime(m.created_at).strftime("%Y-%m-%d %H:%M"),
                timezone.localtime(m.updated_at).strftime("%Y-%m-%d %H:%M"),
            ])
        return response

    all_mandates = DonationMandate.objects.all()
    stats = {
        "total_mandates": all_mandates.count(),
        "active_mandates": all_mandates.filter(status="active").count(),
        "pending_mandates": all_mandates.filter(status__in=["created", "authenticated", "pending"]).count(),
        "halted_cancelled": all_mandates.filter(status__in=["halted", "cancelled", "expired"]).count(),
        "monthly_active_total": all_mandates.filter(status="active").aggregate(total=Sum("monthly_amount"))["total"] or Decimal("0.00"),
        "failed_installments": DonationMandateInstallment.objects.filter(status="failed").count(),
    }

    page_obj = Paginator(mandates_qs, 20).get_page(request.GET.get("page"))

    return render(
        request,
        "ach_mandates_list.html",
        {
            "page_obj": page_obj,
            "stats": stats,
            "q": q,
            "status_filter": status_filter,
            "payment_status_filter": payment_status_filter,
            "day_filter": day_filter,
            "category_filter": category_filter,
            "date_from": date_from,
            "date_to": date_to,
            "status_choices": DonationMandate.STATUS_CHOICES,
            "categories": _get_ach_purpose_categories(),
            "permissions": _get_ach_permissions(request.user),
        },
    )


@login_required
def ach_mandate_detail(request, mandate_id):
    if not _user_can_access_ach(request.user):
        return HttpResponseForbidden("You do not have permission to view ACH Mandate details.")

    mandate = get_object_or_404(
        DonationMandate.objects.select_related("donor", "created_by"),
        id=mandate_id,
    )
    installments = mandate.installments.select_related("donation").order_by("-created_at")
    donations = mandate.donations.select_related("payment_status", "payment_method").order_by("-donation_date")
    webhook_events = RazorpayWebhookEvent.objects.filter(
        subscription_id=mandate.subscription_id
    ).order_by("-received_at")[:30]

    can_cancel = mandate.status in {"created", "authenticated", "active", "pending", "paused", "halted"}
    can_pause = mandate.is_pause_resume_supported and mandate.status in {"active", "authenticated"}
    can_resume = mandate.is_pause_resume_supported and mandate.status == "paused"

    return render(
        request,
        "ach_mandate_detail.html",
        {
            "mandate": mandate,
            "installments": installments,
            "donations": donations,
            "webhook_events": webhook_events,
            "can_cancel": can_cancel,
            "can_pause": can_pause,
            "can_resume": can_resume,
            "permissions": _get_ach_permissions(request.user),
        },
    )


@login_required
def ach_mandate_create(request):
    if not _user_can_access_ach(request.user):
        return HttpResponseForbidden("You do not have permission to register ACH Mandates.")

    from .ach_razorpay import create_emandate_registration_link
    from .views import (
        _add_months_to_dt,
        _compute_next_mandate_start,
        _find_or_create_donor_from_data,
        _get_ach_purpose_categories,
        _get_razorpay_credentials,
        _validate_donation_post,
    )

    donors = DonorVolunteer.objects.filter(is_deleted=False).order_by("first_name", "last_name")[:200]
    categories = _get_ach_purpose_categories()
    default_start_dt = _compute_next_mandate_start(10)
    errors = {}
    form_data = {}

    if request.method == "POST":
        post_copy = request.POST.copy()
        selected_donor_id = (post_copy.get("existing_donor_id") or "").strip()
        if selected_donor_id.isdigit():
            existing_donor = DonorVolunteer.objects.filter(id=int(selected_donor_id), is_deleted=False).first()
            if existing_donor:
                post_copy.setdefault("first_name", existing_donor.first_name or "")
                post_copy.setdefault("middle_name", existing_donor.middle_name or "")
                post_copy.setdefault("last_name", existing_donor.last_name or "")
                if not (post_copy.get("first_name") or "").strip():
                    post_copy["first_name"] = existing_donor.first_name or ""
                if not (post_copy.get("last_name") or "").strip():
                    post_copy["last_name"] = existing_donor.last_name or ""
                if not (post_copy.get("mobile_number") or "").strip():
                    post_copy["mobile_number"] = existing_donor.contact_number or existing_donor.whatsapp_number or ""
                if not (post_copy.get("email") or "").strip():
                    post_copy["email"] = existing_donor.email or ""
                if not (post_copy.get("pan_number") or "").strip():
                    post_copy["pan_number"] = existing_donor.pan_number or ""
                if not (post_copy.get("address_line_1") or "").strip():
                    post_copy["address_line_1"] = existing_donor.address or ""
                if not (post_copy.get("area") or "").strip():
                    post_copy["area"] = existing_donor.area or ""
                if not (post_copy.get("city") or "").strip():
                    post_copy["city"] = existing_donor.city or ""
                if not (post_copy.get("state") or "").strip():
                    post_copy["state"] = existing_donor.state or ""
                if not (post_copy.get("country") or "").strip():
                    post_copy["country"] = existing_donor.country or ""
                if not (post_copy.get("postal_code") or "").strip():
                    post_copy["postal_code"] = existing_donor.postal_code or ""

        form_data = post_copy.dict()
        donation_data, errors = _validate_donation_post(post_copy, is_each=True)
        if not errors:
            duration_months = int(donation_data.get("duration") or 12)
            donation_day = int(donation_data.get("donation_day") or 10)
            start_dt = donation_data.pop("start_at_dt", None) or _compute_next_mandate_start(donation_day)
            end_dt = _add_months_to_dt(start_dt, duration_months)
            amount_decimal = Decimal(str(donation_data["donation_amount"]))
            amount_paise = int(amount_decimal * 100)
            purpose_category = donation_data.get("purpose_category") or "Schemes"

            donation_data["donation_amount"] = str(amount_decimal)
            donation_data["scheme_name"] = "SETUP e-ACH"
            donation_data["is_each"] = True
            donation_data["start_at_iso"] = start_dt.isoformat()
            donation_data["end_at_iso"] = end_dt.isoformat() if end_dt else ""
            donation_data["purpose_category"] = purpose_category
            donation_data["frequency"] = "monthly"

            donor_obj, _, _ = _find_or_create_donor_from_data(donation_data, logger)
            if not donor_obj:
                messages.error(request, "Unable to resolve or create donor profile.")
                return redirect("ach_mandate_create")

            key_id, key_secret = _get_razorpay_credentials()
            if not key_id or not key_secret:
                messages.error(request, "Razorpay credentials are not configured; cannot create ACH subscription.")
                return render(
                    request,
                    "ach_mandate_create.html",
                    {
                        "donors": donors,
                        "categories": categories,
                        "errors": errors,
                        "form_data": form_data,
                        "ach_min_amount": getattr(__import__("django.conf").conf.settings, "ACH_MIN_AMOUNT", 1),
                        "ach_amount_step": getattr(__import__("django.conf").conf.settings, "ACH_AMOUNT_STEP", 1),
                        "default_start_date": default_start_dt.strftime("%Y-%m-%d"),
                        "min_start_date": timezone.localdate().strftime("%Y-%m-%d"),
                    },
                )
            else:
                client = razorpay.Client(auth=(key_id, key_secret))
                try:
                    callback_url = request.build_absolute_uri(reverse("payment_auth_callback"))
                    auth_link, customer_id, max_amount_decimal = create_emandate_registration_link(
                        client=client,
                        donor=donor_obj,
                        amount_decimal=amount_decimal,
                        end_dt=end_dt,
                        donation_data=donation_data,
                        callback_url=callback_url,
                        source="CRM Internal ACH",
                    )
                    reg_id = auth_link["id"]
                    order_id = auth_link.get("order_id") if isinstance(auth_link.get("order_id"), str) else None
                except Exception as exc:
                    logger.exception("CRM ACH registration auth link creation failed: %s", exc)
                    messages.error(request, f"Razorpay e-Mandate registration link creation failed: {exc}")
                    return render(
                        request,
                        "ach_mandate_create.html",
                        {
                            "donors": donors,
                            "categories": categories,
                            "errors": errors,
                            "form_data": form_data,
                            "ach_min_amount": getattr(__import__("django.conf").conf.settings, "ACH_MIN_AMOUNT", 1),
                            "ach_amount_step": getattr(__import__("django.conf").conf.settings, "ACH_AMOUNT_STEP", 1),
                            "default_start_date": default_start_dt.strftime("%Y-%m-%d"),
                            "min_start_date": timezone.localdate().strftime("%Y-%m-%d"),
                        },
                    )

            mandate = DonationMandate.objects.create(
                donor=donor_obj,
                scheme_name="SETUP e-ACH",
                purpose_category=purpose_category,
                plan_id=None,
                razorpay_customer_id=customer_id if isinstance(customer_id, str) else None,
                registration_link_id=reg_id,
                razorpay_order_id=order_id,
                subscription_id=reg_id,
                payment_method_type="emandate",
                monthly_amount=amount_decimal,
                max_amount=max_amount_decimal,
                frequency="monthly",
                duration_months=duration_months,
                donation_day=donation_day,
                start_at=start_dt,
                end_at=end_dt,
                next_debit_at=start_dt,
                reference=donation_data.get("reference") or None,
                name_on_receipt=donation_data.get("name_on_receipt") or None,
                aadhaar_number=donation_data.get("aadhaar_number") or None,
                want_80g=bool(donation_data.get("want_80g")),
                place_of_donation="CRM Internal",
                authorization_status="pending",
                status="authorization_pending",
                remaining_count=duration_months,
                short_url=auth_link.get("short_url") if isinstance(auth_link.get("short_url"), str) else None,
                created_by=request.user,
            )

            if post_copy.get("launch_checkout") == "1":
                request.session["donation_data"] = donation_data
                request.session["razorpay_auth_link"] = auth_link
                request.session["last_mandate_info"] = {
                    "subscription_id": mandate.subscription_id,
                    "registration_link_id": mandate.registration_link_id,
                    "monthly_amount": str(mandate.monthly_amount),
                    "max_amount": str(mandate.max_amount or mandate.monthly_amount),
                    "duration_months": mandate.duration_months,
                    "donation_day": mandate.donation_day,
                    "donor_name": " ".join(filter(None, [donor_obj.first_name, donor_obj.middle_name, donor_obj.last_name])).strip(),
                    "start_date": timezone.localtime(mandate.start_at).strftime("%d %b %Y") if mandate.start_at else "",
                    "authorization_status": mandate.authorization_status,
                    "status": mandate.status,
                    "short_url": mandate.short_url or "",
                }
                request.session.pop("razorpay_order", None)
                request.session.pop("razorpay_subscription", None)
                return redirect("payment")

            messages.success(request, f"ACH Mandate {mandate.subscription_id} created successfully.")
            return redirect("ach_mandate_detail", mandate_id=mandate.id)

    return render(
        request,
        "ach_mandate_create.html",
        {
            "donors": donors,
            "categories": categories,
            "errors": errors,
            "form_data": form_data,
            "ach_min_amount": getattr(__import__("django.conf").conf.settings, "ACH_MIN_AMOUNT", 1),
            "ach_amount_step": getattr(__import__("django.conf").conf.settings, "ACH_AMOUNT_STEP", 1),
            "default_start_date": default_start_dt.strftime("%Y-%m-%d"),
            "min_start_date": timezone.localdate().strftime("%Y-%m-%d"),
        },
    )


@login_required
@require_POST
def ach_mandate_action(request, mandate_id):
    if not _user_can_access_ach(request.user):
        return HttpResponseForbidden("You do not have permission to manage ACH Mandates.")

    from .views import _get_razorpay_credentials

    mandate = get_object_or_404(DonationMandate.objects.select_related("donor"), id=mandate_id)
    action = (request.POST.get("action") or "").strip().lower()
    if action not in {"cancel", "pause", "resume", "sync"}:
        messages.error(request, "Invalid ACH mandate action requested.")
        return redirect("ach_mandate_detail", mandate_id=mandate.id)

    if action in {"pause", "resume"} and not mandate.is_pause_resume_supported:
        messages.error(
            request,
            "Pause/Resume is only supported for eligible payment methods (e.g., UPI AutoPay / Card), not bank e-Mandates.",
        )
        return redirect("ach_mandate_detail", mandate_id=mandate.id)

    key_id, key_secret = _get_razorpay_credentials()
    is_mock_sub = mandate.subscription_id.startswith("mock_")

    if action == "cancel":
        if not is_mock_sub and key_id and key_secret:
            client = razorpay.Client(auth=(key_id, key_secret))
            try:
                if mandate.registration_link_id:
                    if mandate.mandate_id and mandate.razorpay_customer_id:
                        client.token.delete(mandate.razorpay_customer_id, mandate.mandate_id)
                    else:
                        client.invoice.cancel(mandate.registration_link_id)
                else:
                    client.subscription.cancel(mandate.subscription_id)
            except Exception as exc:
                logger.warning("Razorpay cancel failed for %s: %s", mandate.subscription_id, exc)
                messages.error(request, f"Could not cancel mandate in Razorpay: {exc}")
                return redirect("ach_mandate_detail", mandate_id=mandate.id)
        mandate.status = "cancelled"
        mandate.cancelled_at = timezone.now()
        mandate.next_debit_at = None
        mandate.save(update_fields=["status", "cancelled_at", "next_debit_at", "updated_at"])
        send_mandate_status_email(mandate, "cancelled")
        messages.success(request, f"Mandate {mandate.subscription_id} has been cancelled.")

    elif action == "pause":
        if not is_mock_sub and key_id and key_secret:
            client = razorpay.Client(auth=(key_id, key_secret))
            try:
                client.subscription.pause(mandate.subscription_id, {"pause_at": "now"})
            except Exception as exc:
                logger.warning("Razorpay pause failed for %s: %s", mandate.subscription_id, exc)
                messages.error(request, f"Could not pause subscription in Razorpay: {exc}")
                return redirect("ach_mandate_detail", mandate_id=mandate.id)
        mandate.status = "paused"
        mandate.paused_at = timezone.now()
        mandate.save(update_fields=["status", "paused_at", "updated_at"])
        send_mandate_status_email(mandate, "paused")
        messages.success(request, f"Mandate {mandate.subscription_id} paused.")

    elif action == "resume":
        if not is_mock_sub and key_id and key_secret:
            client = razorpay.Client(auth=(key_id, key_secret))
            try:
                client.subscription.resume(mandate.subscription_id, {"resume_at": "now"})
            except Exception as exc:
                logger.warning("Razorpay resume failed for %s: %s", mandate.subscription_id, exc)
                messages.error(request, f"Could not resume subscription in Razorpay: {exc}")
                return redirect("ach_mandate_detail", mandate_id=mandate.id)
        mandate.status = "active"
        mandate.paused_at = None
        mandate.save(update_fields=["status", "paused_at", "updated_at"])
        send_mandate_status_email(mandate, "resumed")
        messages.success(request, f"Mandate {mandate.subscription_id} resumed.")

    elif action == "sync":
        if is_mock_sub or not key_id or not key_secret:
            messages.info(request, "Local/mock mandate cannot be synced from live Razorpay.")
            return redirect("ach_mandate_detail", mandate_id=mandate.id)
        from .ach_razorpay import sync_mandate_from_razorpay

        client = razorpay.Client(auth=(key_id, key_secret))
        try:
            sync_mandate_from_razorpay(client, mandate)
            messages.success(request, f"Synced latest Razorpay status: {mandate.status} (Auth: {mandate.authorization_status}).")
        except Exception as exc:
            logger.warning("Razorpay sync failed for %s: %s", mandate.subscription_id, exc)
            messages.error(request, f"Unable to sync status from Razorpay: {exc}")

    return redirect("ach_mandate_detail", mandate_id=mandate.id)
