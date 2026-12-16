import hashlib
import hmac
import json
import logging
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from heart_charity.models import (
    Donation,
    DonationMandate,
    DonorVolunteer,
    Lookup,
    LookupType,
    RazorpaySubscriptionPlan,
)


TEST_WEBHOOK_SECRET = "test_whsec_local_123456"
TEST_KEY_ID = "rzp_test_mock_key_id"
TEST_KEY_SECRET = "rzp_test_mock_secret_do_not_log"


def sign_webhook_body(body_str, secret=TEST_WEBHOOK_SECRET):
    return hmac.new(
        secret.encode("utf-8"),
        body_str.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


@override_settings(
    RAZORPAY_KEY_ID=TEST_KEY_ID,
    RAZORPAY_KEY_SECRET=TEST_KEY_SECRET,
    RAZORPAY_WEBHOOK_SECRET=TEST_WEBHOOK_SECRET,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class RazorpayEMandateIntegrationTests(TestCase):
    def setUp(self):
        cat_type, _ = LookupType.objects.get_or_create(type_name="Donation Category")
        Lookup.objects.get_or_create(lookup_name="Schemes", lookup_type=cat_type)
        pay_type, _ = LookupType.objects.get_or_create(type_name="Payment Method")
        Lookup.objects.get_or_create(lookup_name="Razorpay", lookup_type=pay_type)
        status_type, _ = LookupType.objects.get_or_create(type_name="Payment Status")
        Lookup.objects.get_or_create(lookup_name="Successful", lookup_type=status_type)
        Lookup.objects.get_or_create(lookup_name="Failed", lookup_type=status_type)

        self.donor = DonorVolunteer.objects.create(
            first_name="Asha",
            last_name="Mehta",
            email="asha.mehta@example.com",
            contact_number="9820012345",
            whatsapp_number="9820012345",
            pan_number="ABCDE1234F",
        )
        self.mandate = DonationMandate.objects.create(
            donor=self.donor,
            scheme_name="SETUP e-ACH",
            plan_id="plan_mock_1000",
            subscription_id="sub_mock_001",
            razorpay_payment_id="pay_auth_001",
            razorpay_signature="sig_auth_001",
            monthly_amount=Decimal("1000.00"),
            duration_months=12,
            donation_day=5,
            reference="Monthly Cow Seva",
            want_80g=True,
            status="authenticated",
            paid_count=0,
            remaining_count=12,
        )

    def _post_webhook(self, payload_obj_or_str, signature=None):
        if isinstance(payload_obj_or_str, str):
            raw = payload_obj_or_str
        else:
            raw = json.dumps(payload_obj_or_str)
        sig = sign_webhook_body(raw) if signature is None else signature
        return self.client.post(
            reverse("razorpay_webhook"),
            data=raw,
            content_type="application/json",
            HTTP_X_RAZORPAY_SIGNATURE=sig,
        )

    def test_get_webhook_endpoint_rejected_405(self):
        resp = self.client.get(reverse("razorpay_webhook"))
        self.assertEqual(resp.status_code, 405)

    def test_initial_mandate_authorization_creates_mandate_without_premature_donation(self):
        mock_client = MagicMock()
        mock_client.customer.create.return_value = {"id": "cust_auth_500"}
        mock_client.registration_link.create.return_value = {
            "id": "inv_new_500",
            "entity": "invoice",
            "customer_id": "cust_auth_500",
            "order_id": "order_reg_500",
            "status": "issued",
            "auth_link_status": "issued",
            "amount": 0,
            "short_url": "https://rzp.io/rzp/mock500",
        }

        with patch("heart_charity.views.razorpay.Client", return_value=mock_client):
            create_resp = self.client.post(
                reverse("donation_form"),
                {
                    "scheme_id": "20",
                    "scheme_name": "SETUP e-ACH",
                    "donor_name": "Rohan Shah",
                    "mobile_number": "9811112222",
                    "email": "rohan.shah@example.com",
                    "address": "22 Marine Lines",
                    "city": "Mumbai",
                    "pan_number": "ABCDE1234F",
                    "want_80g": "true",
                    "donation_amount": "500",
                    "duration": "12",
                    "donation_day": "10",
                    "reference": "Gauseva",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(create_resp.status_code, 200)
            payload_json = create_resp.json()
            self.assertTrue(payload_json["is_auth_link"])
            self.assertEqual(payload_json["registration_link_id"], "inv_new_500")
            self.assertEqual(payload_json["auth_link_url"], "https://rzp.io/rzp/mock500")

            # Verify payload matches Razorpay Subscription Registration Auth Link (emandate, amount 0)
            reg_call = mock_client.registration_link.create.call_args[0][0]
            self.assertEqual(reg_call["type"], "link")
            self.assertEqual(reg_call["amount"], 0)
            self.assertEqual(reg_call["subscription_registration"]["method"], "emandate")
            self.assertEqual(reg_call["subscription_registration"]["max_amount"], 50000)

        new_mandate = DonationMandate.objects.get(registration_link_id="inv_new_500")
        self.assertEqual(new_mandate.status, "authorization_pending")
        self.assertEqual(new_mandate.authorization_status, "pending")
        self.assertEqual(new_mandate.razorpay_order_id, "order_reg_500")
        self.assertEqual(new_mandate.max_amount, Decimal("500.00"))
        self.assertEqual(Donation.objects.filter(donor=new_mandate.donor).count(), 0)

        # GET /payment/ renders pending e-Mandate summary and direct Razorpay Auth Link (NOT UPI QR Checkout)
        pay_page = self.client.get(reverse("payment"))
        self.assertEqual(pay_page.status_code, 200)
        pay_html = pay_page.content.decode("utf-8")
        self.assertIn("https://rzp.io/rzp/mock500", pay_html)
        self.assertIn("Continue to Authorize Bank e-Mandate", pay_html)

        # Before confirmation, /payment/success/ shows Pending (not false Authorized)
        pend_page = self.client.get(reverse("payment_success"))
        self.assertEqual(pend_page.status_code, 200)
        self.assertIn("Request Created (Pending)", pend_page.content.decode("utf-8"))

    def test_payment_failed_webhook_does_not_create_verified_donation(self):
        resp = self._post_webhook({
            "event": "payment.failed",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_failed_001",
                        "amount": 100000,
                        "subscription_id": "sub_mock_001",
                        "status": "failed",
                    }
                }
            },
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Donation.objects.count(), 0)

    def test_mandate_lifecycle_webhooks_pending_activated_halted_cancelled(self):
        for event_name, expected_status, paid, rem in [
            ("subscription.pending", "pending", 0, 12),
            ("subscription.activated", "active", 0, 12),
            ("subscription.halted", "halted", 1, 11),
            ("subscription.cancelled", "cancelled", 1, 11),
        ]:
            resp = self._post_webhook({
                "event": event_name,
                "payload": {
                    "subscription": {
                        "entity": {
                            "id": "sub_mock_001",
                            "status": expected_status,
                            "paid_count": paid,
                            "remaining_count": rem,
                        }
                    }
                },
            })
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["status"], "ok")
            self.mandate.refresh_from_db()
            self.assertEqual(self.mandate.status, expected_status)
            self.assertEqual(self.mandate.paid_count, paid)
            self.assertEqual(self.mandate.remaining_count, rem)

    def test_recurring_payment_charged_duplicate_retry_and_multiple_payments(self):
        with patch("heart_charity.views._send_donation_receipt_notifications") as mock_notify:
            payload_1 = {
                "event": "subscription.charged",
                "payload": {
                    "subscription": {
                        "entity": {
                            "id": "sub_mock_001",
                            "status": "active",
                            "paid_count": 1,
                            "remaining_count": 11,
                        }
                    },
                    "payment": {
                        "entity": {
                            "id": "pay_cycle_001",
                            "amount": 100000,
                            "subscription_id": "sub_mock_001",
                        }
                    },
                },
            }
            resp1 = self._post_webhook(payload_1)
            self.assertEqual(resp1.status_code, 200)
            self.assertEqual(resp1.json()["status"], "ok")
            self.assertEqual(Donation.objects.filter(transaction_id="pay_cycle_001").count(), 1)
            self.assertEqual(mock_notify.call_count, 1)

            # Duplicate delivery / retry must be idempotent
            dup_resp = self._post_webhook(payload_1)
            self.assertEqual(dup_resp.status_code, 200)
            self.assertEqual(dup_resp.json()["status"], "already_processed")
            self.assertEqual(Donation.objects.filter(transaction_id="pay_cycle_001").count(), 1)
            self.assertEqual(mock_notify.call_count, 1)

            # Second recurring cycle for same donor creates a second distinct Donation
            payload_2 = {
                "event": "subscription.charged",
                "payload": {
                    "subscription": {
                        "entity": {
                            "id": "sub_mock_001",
                            "status": "active",
                            "paid_count": 2,
                            "remaining_count": 10,
                        }
                    },
                    "payment": {
                        "entity": {
                            "id": "pay_cycle_002",
                            "amount": 100000,
                            "subscription_id": "sub_mock_001",
                        }
                    },
                },
            }
            resp2 = self._post_webhook(payload_2)
            self.assertEqual(resp2.status_code, 200)
            self.assertEqual(resp2.json()["status"], "ok")
            self.assertEqual(mock_notify.call_count, 2)

        donations = Donation.objects.filter(donor=self.donor).order_by("id")
        self.assertEqual(donations.count(), 2)
        d1, d2 = donations[0], donations[1]
        self.assertEqual(d1.transaction_id, "pay_cycle_001")
        self.assertEqual(d2.transaction_id, "pay_cycle_002")
        self.assertNotEqual(d1.receipt_id, d2.receipt_id)
        self.assertTrue(d1.receipt_id.startswith("ACH-"))
        self.assertTrue(d2.receipt_id.startswith("ACH-"))
        self.assertEqual(d1.donation_amount_paid, Decimal("1000.00"))
        self.assertTrue(d1.verified)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.paid_count, 2)
        self.assertEqual(self.mandate.remaining_count, 10)

    def test_invalid_signature_rejected_and_secrets_never_logged(self):
        payload = {"event": "subscription.charged", "payload": {"subscription": {"entity": {"id": "sub_mock_001"}}}}
        with self.assertLogs("heart_charity.views.razorpay_webhook", level=logging.WARNING) as cm:
            resp = self._post_webhook(payload, signature="bad_hmac_signature")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "Invalid signature")
        self.assertEqual(Donation.objects.count(), 0)
        joined_logs = "\n".join(cm.output)
        self.assertNotIn(TEST_WEBHOOK_SECRET, joined_logs)
        self.assertNotIn(TEST_KEY_SECRET, joined_logs)

    def test_invalid_json_rejected_400(self):
        bad_json = "{not-valid-json"
        resp = self._post_webhook(bad_json, signature=sign_webhook_body(bad_json))
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "Invalid JSON payload")

    @override_settings(RAZORPAY_WEBHOOK_SECRET="")
    def test_missing_webhook_secret_returns_500(self):
        with patch.dict("os.environ", {"RAZORPAY_WEBHOOK_SECRET": ""}, clear=False):
            resp = self._post_webhook({"event": "subscription.activated"}, signature="any")
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.json()["error"], "Webhook secret not configured")


@override_settings(
    RAZORPAY_KEY_ID=TEST_KEY_ID,
    RAZORPAY_KEY_SECRET=TEST_KEY_SECRET,
    RAZORPAY_WEBHOOK_SECRET=TEST_WEBHOOK_SECRET,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class ACHRecurringFullSystemTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from heart_charity.models import (
            DonationMandateInstallment,
            Module,
            RazorpayWebhookEvent,
            UserModuleAccess,
            UserRole,
        )

        self.Installment = DonationMandateInstallment
        self.WebhookEvent = RazorpayWebhookEvent

        cat_type, _ = LookupType.objects.get_or_create(type_name="Donation Category")
        Lookup.objects.get_or_create(lookup_name="Schemes", lookup_type=cat_type)
        Lookup.objects.get_or_create(lookup_name="Gaushala Seva", lookup_type=cat_type)
        pay_type, _ = LookupType.objects.get_or_create(type_name="Payment Method")
        Lookup.objects.get_or_create(lookup_name="Razorpay", lookup_type=pay_type)
        status_type, _ = LookupType.objects.get_or_create(type_name="Payment Status")
        Lookup.objects.get_or_create(lookup_name="Successful", lookup_type=status_type)

        self.donor = DonorVolunteer.objects.create(
            first_name="Meera",
            last_name="Jain",
            email="meera.jain@example.com",
            contact_number="9876500001",
            whatsapp_number="9876500001",
            pan_number="ABCDE1234F",
        )
        self.mandate = DonationMandate.objects.create(
            donor=self.donor,
            scheme_name="SETUP e-ACH",
            purpose_category="Gaushala Seva",
            plan_id="plan_gaushala_100",
            razorpay_customer_id="cust_mock_001",
            subscription_id="sub_full_001",
            payment_method_type="upi",
            monthly_amount=Decimal("100.00"),
            duration_months=12,
            donation_day=15,
            want_80g=True,
            authorization_status="authenticated",
            status="active",
            paid_count=0,
            remaining_count=12,
        )
        self.admin_user = User.objects.create_superuser("ach_admin", "admin@example.com", "Pass12345!")
        self.limited_user = User.objects.create_user("limited_staff", "staff@example.com", "Pass12345!")
        ach_mod = Module.objects.create(module_name="ACH Recurring Donations")
        limited_access = UserModuleAccess.objects.create(name="Limited Role", module=ach_mod, can_access=False)
        UserRole.objects.create(user=self.limited_user, role=limited_access)

    def _post_webhook(self, payload_obj, signature=None, event_id=None):
        raw = json.dumps(payload_obj)
        sig = sign_webhook_body(raw) if signature is None else signature
        headers = {"HTTP_X_RAZORPAY_SIGNATURE": sig}
        if event_id:
            headers["HTTP_X_RAZORPAY_EVENT_ID"] = event_id
        return self.client.post(
            reverse("razorpay_webhook"),
            data=raw,
            content_type="application/json",
            **headers,
        )

    def test_minimum_one_rupee_multiples_of_one_and_validation_rules(self):
        mock_client = MagicMock()
        mock_client.customer.create.return_value = {"id": "cust_new_1"}
        mock_client.registration_link.create.return_value = {
            "id": "inv_min_1",
            "order_id": "order_min_1",
            "customer_id": "cust_new_1",
            "short_url": "https://rzp.io/rzp/mockauth",
            "status": "issued",
            "auth_link_status": "issued",
            "amount": 0,
        }
        next_day = (timezone.localdate() + timezone.timedelta(days=2)).strftime("%Y-%m-%d")

        # Valid Rs 1 recurring donation + GET /payment/ renders pending e-Mandate Auth Link cleanly
        with patch("heart_charity.views.razorpay.Client", return_value=mock_client):
            resp = self.client.post(
                reverse("donation_form"),
                {
                    "scheme_id": "20",
                    "scheme_name": "SETUP e-ACH",
                    "donor_name": "Kiran Patel",
                    "mobile_number": "9812345678",
                    "email": "kiran@example.com",
                    "address": "101 MG Road",
                    "city": "Pune",
                    "pan_number": "ABCDE1234F",
                    "aadhaar_number": "123456789012",
                    "name_on_receipt": "Kiran Family Trust",
                    "donation_amount": "1",
                    "duration": "12",
                    "donation_day": "10",
                    "start_date": next_day,
                    "purpose_category": "Gaushala Seva",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()["success"])
            self.assertTrue(resp.json()["is_auth_link"])

        payment_page = self.client.get(reverse("payment"))
        self.assertEqual(payment_page.status_code, 200)
        self.assertIn("Continue to Authorize Bank e-Mandate", payment_page.content.decode("utf-8"))

        created_mandate = DonationMandate.objects.get(registration_link_id="inv_min_1")
        self.assertEqual(created_mandate.monthly_amount, Decimal("1.00"))
        self.assertEqual(created_mandate.max_amount, Decimal("1.00"))
        self.assertEqual(created_mandate.name_on_receipt, "Kiran Family Trust")
        self.assertEqual(created_mandate.aadhaar_number, "XXXX-XXXX-9012")
        self.assertEqual(created_mandate.purpose_category, "Gaushala Seva")
        self.assertEqual(created_mandate.razorpay_customer_id, "cust_new_1")
        self.assertEqual(created_mandate.razorpay_order_id, "order_min_1")
        self.assertEqual(created_mandate.short_url, "https://rzp.io/rzp/mockauth")
        self.assertEqual(created_mandate.authorization_status, "pending")

        # Invalid fractional or zero amounts rejected
        for bad_amt in ("0", "-10", "10.50"):
            bad_resp = self.client.post(
                reverse("donation_form"),
                {
                    "scheme_id": "20",
                    "scheme_name": "SETUP e-ACH",
                    "first_name": "Kiran",
                    "last_name": "Patel",
                    "mobile_number": "9812345678",
                    "donation_amount": bad_amt,
                    "duration": "12",
                    "donation_day": "10",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(bad_resp.status_code, 400)
            self.assertIn("donation_amount", bad_resp.json()["errors"])

        # PAN mandatory when amount >= 5000 or want_80g=true
        pan_resp = self.client.post(
            reverse("donation_form"),
            {
                "scheme_id": "20",
                "scheme_name": "SETUP e-ACH",
                "first_name": "Kiran",
                "last_name": "Patel",
                "mobile_number": "9812345678",
                "donation_amount": "5000",
                "duration": "12",
                "donation_day": "10",
                "address_line_1": "12 MG Road",
                "area": "Fort",
                "city": "Mumbai",
                "state": "Maharashtra",
                "country": "India",
                "postal_code": "400001",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(pan_resp.status_code, 400)
        self.assertIn("pan_number", pan_resp.json()["errors"])

    def test_webhook_rejects_malformed_pay_id_and_invalid_amounts_and_tracks_installments(self):
        # Missing payment ID
        r1 = self._post_webhook({
            "event": "subscription.charged",
            "payload": {"subscription": {"entity": {"id": "sub_full_001"}}, "payment": {"entity": {"amount": 10000}}},
        })
        self.assertEqual(r1.status_code, 400)
        self.assertEqual(r1.json()["error"], "Missing payment ID")

        # Invalid negative amount
        r2 = self._post_webhook({
            "event": "payment.captured",
            "payload": {"payment": {"entity": {"id": "pay_bad_amt", "amount": -500, "subscription_id": "sub_full_001"}}},
        })
        self.assertEqual(r2.status_code, 400)
        self.assertEqual(r2.json()["error"], "Invalid payment amount")

        # Non-dict JSON list rejected
        r3 = self._post_webhook(["not", "an", "object"])
        self.assertEqual(r3.status_code, 400)

        # payment.captured followed by duplicate X-Razorpay-Event-Id and subscription.charged for same pay_id
        with patch("heart_charity.views._send_donation_receipt_notifications") as mock_notify:
            ok_resp = self._post_webhook(
                {
                    "event": "payment.captured",
                    "payload": {
                        "payment": {
                            "entity": {
                                "id": "pay_full_001",
                                "amount": 10000,
                                "subscription_id": "sub_full_001",
                                "token_id": "token_xyz_1",
                                "method": "upi",
                                "status": "captured",
                            }
                        }
                    },
                },
                event_id="evt_unique_1",
            )
            self.assertEqual(ok_resp.status_code, 200)
            self.assertEqual(ok_resp.json()["status"], "ok")

            # Duplicate event header
            dup_hdr = self._post_webhook(
                {"event": "payment.captured", "payload": {"payment": {"entity": {"id": "pay_full_001", "amount": 10000, "subscription_id": "sub_full_001"}}}},
                event_id="evt_unique_1",
            )
            self.assertEqual(dup_hdr.status_code, 200)
            self.assertEqual(dup_hdr.json()["status"], "already_processed")

            # subscription.charged carrying the same pay_id must remain idempotent
            dup_pay = self._post_webhook(
                {
                    "event": "subscription.charged",
                    "payload": {
                        "subscription": {"entity": {"id": "sub_full_001", "status": "active", "paid_count": 1, "remaining_count": 11}},
                        "payment": {"entity": {"id": "pay_full_001", "amount": 10000, "subscription_id": "sub_full_001"}},
                    },
                },
                event_id="evt_unique_2",
            )
            self.assertEqual(dup_pay.status_code, 200)
            self.assertEqual(dup_pay.json()["status"], "already_processed")
            self.assertEqual(mock_notify.call_count, 1)

        self.assertEqual(Donation.objects.filter(donation_mandate=self.mandate).count(), 1)
        inst = self.Installment.objects.get(razorpay_payment_id="pay_full_001")
        self.assertEqual(inst.status, "captured")
        self.assertIsNotNone(inst.donation)
        self.assertEqual(inst.donation.donation_category.lookup_name, "Gaushala Seva")
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.mandate_id, "token_xyz_1")

        # Failed payment tracking
        fail_resp = self._post_webhook({
            "event": "payment.failed",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_fail_full_002",
                        "amount": 10000,
                        "subscription_id": "sub_full_001",
                        "error_code": "BAD_REQUEST_ERROR",
                        "error_description": "Insufficient balance",
                    }
                }
            },
        })
        self.assertEqual(fail_resp.status_code, 200)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.failed_count, 1)
        self.assertEqual(self.mandate.last_error_description, "Insufficient balance")
        self.assertEqual(self.Installment.objects.get(razorpay_payment_id="pay_fail_full_002").status, "failed")
        self.assertTrue(self.WebhookEvent.objects.filter(subscription_id="sub_full_001", status="processed").exists())

        # Completed lifecycle
        comp_resp = self._post_webhook({
            "event": "subscription.completed",
            "payload": {"subscription": {"entity": {"id": "sub_full_001", "status": "completed", "paid_count": 12, "remaining_count": 0}}},
        })
        self.assertEqual(comp_resp.status_code, 200)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, "completed")
        self.assertEqual(self.mandate.remaining_count, 0)

    def test_crm_ach_dashboard_permissions_filters_csv_create_and_actions(self):
        # Unauthenticated redirected
        self.assertEqual(self.client.get(reverse("ach_mandate_list")).status_code, 302)

        # Unauthorized role blocked with 403
        self.client.force_login(self.limited_user)
        self.assertEqual(self.client.get(reverse("ach_mandate_list")).status_code, 403)

        # Superadmin allowed
        self.client.force_login(self.admin_user)
        list_resp = self.client.get(reverse("ach_mandate_list"), {"q": "sub_full_001"})
        self.assertEqual(list_resp.status_code, 200)
        self.assertIn("sub_full_001", list_resp.content.decode("utf-8"))

        csv_resp = self.client.get(reverse("ach_mandate_list"), {"export": "csv"})
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp["Content-Type"])
        self.assertIn("sub_full_001", csv_resp.content.decode("utf-8"))

        detail_resp = self.client.get(reverse("ach_mandate_detail", args=[self.mandate.id]))
        self.assertEqual(detail_resp.status_code, 200)

        # Pause, Resume, and Cancel on UPI subscription
        mock_client = MagicMock()
        mock_client.customer.create.return_value = {"id": "cust_crm_250"}
        mock_client.registration_link.create.return_value = {
            "id": "inv_crm_250",
            "order_id": "order_crm_250",
            "customer_id": "cust_crm_250",
            "status": "issued",
            "short_url": "https://rzp.io/rzp/crm250",
        }
        with patch("heart_charity.ach_views.razorpay.Client", return_value=mock_client):
            pause_resp = self.client.post(reverse("ach_mandate_action", args=[self.mandate.id]), {"action": "pause"})
            self.assertEqual(pause_resp.status_code, 302)
            self.mandate.refresh_from_db()
            self.assertEqual(self.mandate.status, "paused")

            resume_resp = self.client.post(reverse("ach_mandate_action", args=[self.mandate.id]), {"action": "resume"})
            self.assertEqual(resume_resp.status_code, 302)
            self.mandate.refresh_from_db()
            self.assertEqual(self.mandate.status, "active")

            cancel_resp = self.client.post(reverse("ach_mandate_action", args=[self.mandate.id]), {"action": "cancel"})
            self.assertEqual(cancel_resp.status_code, 302)
            self.mandate.refresh_from_db()
            self.assertEqual(self.mandate.status, "cancelled")

            # CRM internal creation via Auth Link
            create_resp = self.client.post(
                reverse("ach_mandate_create"),
                {
                    "existing_donor_id": str(self.donor.id),
                    "first_name": self.donor.first_name,
                    "last_name": self.donor.last_name,
                    "mobile_number": self.donor.contact_number,
                    "email": self.donor.email,
                    "address": "45 Ahinsa Nagar",
                    "city": "Ahmedabad",
                    "pan_number": self.donor.pan_number,
                    "donation_amount": "250",
                    "duration": "24",
                    "donation_day": "10",
                    "purpose_category": "Gaushala Seva",
                    "want_80g": "true",
                    "launch_checkout": "0",
                },
            )
            self.assertEqual(create_resp.status_code, 302)
            self.assertTrue(DonationMandate.objects.filter(registration_link_id="inv_crm_250", created_by=self.admin_user).exists())

        # Bank e-mandate cannot be paused via CRM
        bank_mandate = DonationMandate.objects.create(
            donor=self.donor,
            subscription_id="sub_bank_nopause",
            payment_method_type="emandate",
            monthly_amount=Decimal("500.00"),
            status="active",
        )
        blocked_pause = self.client.post(reverse("ach_mandate_action", args=[bank_mandate.id]), {"action": "pause"})
        self.assertEqual(blocked_pause.status_code, 302)
        bank_mandate.refresh_from_db()
        self.assertEqual(bank_mandate.status, "active")

    def test_section17_form_validation_configurable_rules_and_receipt_name(self):
        base = {
            "scheme_id": "20",
            "scheme_name": "SETUP e-ACH",
            "first_name": "Devendra",
            "last_name": "Kumar",
            "email": "devendra@example.com",
            "pan_number": "ABCDE1234F",
            "mobile_number": "9876543210",
            "donation_amount": "500",
            "duration": "12",
            "donation_day": "10",
        }
        # Mandatory fields checks: missing first_name/last_name, invalid email, invalid mobile, missing PAN (always mandatory for e-ACH), missing address when >= 5000, invalid aadhaar, invalid day
        invalid_cases = [
            ({**base, "first_name": ""}, "first_name"),
            ({**base, "last_name": ""}, "last_name"),
            ({**base, "email": "not-an-email"}, "email"),
            ({**base, "mobile_number": "123"}, "mobile_number"),
            ({**base, "pan_number": ""}, "pan_number"),
            ({**base, "donation_amount": "5000"}, "address_line_1"),
            ({**base, "aadhaar_number": "12345"}, "aadhaar_number"),
            ({**base, "donation_day": "5"}, "donation_day"),
            ({**base, "donation_day": "15"}, "donation_day"),
            ({**base, "donation_day": "20"}, "donation_day"),
            ({**base, "donation_amount": "abc"}, "donation_amount"),
        ]
        for bad_payload, err_key in invalid_cases:
            resp = self.client.post(reverse("donation_form"), bad_payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
            self.assertEqual(resp.status_code, 400, f"Expected 400 for {err_key}")
            self.assertIn(err_key, resp.json()["errors"])

        # Production-mode config (ACH_MIN_AMOUNT=500, ACH_AMOUNT_STEP=500) rejects Rs 1 or Rs 750 cleanly without code change
        with override_settings(ACH_MIN_AMOUNT=500, ACH_AMOUNT_STEP=500):
            prod_reject = self.client.post(
                reverse("donation_form"),
                {**base, "donation_amount": "750"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(prod_reject.status_code, 400)
            self.assertIn("donation_amount", prod_reject.json()["errors"])

        # Name on Receipt priority vs fallback to Donor Name
        self.mandate.name_on_receipt = "Meera Charitable Trust"
        self.mandate.save()
        with patch("heart_charity.views._send_donation_receipt_notifications"):
            ok_resp = self._post_webhook({
                "event": "subscription.charged",
                "payload": {
                    "subscription": {"entity": {"id": "sub_full_001", "status": "active", "paid_count": 1, "remaining_count": 11}},
                    "payment": {"entity": {"id": "pay_receipt_name_01", "amount": 10000, "subscription_id": "sub_full_001"}},
                },
            })
        self.assertEqual(ok_resp.status_code, 200)
        d = Donation.objects.get(transaction_id="pay_receipt_name_01")
        self.assertEqual(d.display_name, "Meera Charitable Trust")
        inst = self.Installment.objects.get(razorpay_payment_id="pay_receipt_name_01")
        self.assertEqual(inst.subscription_id, "sub_full_001")
        self.assertEqual(inst.receipt_number, d.receipt_id)

        # Payment status filter in CRM dashboard
        self.client.force_login(self.admin_user)
        filt_resp = self.client.get(reverse("ach_mandate_list"), {"payment_status": "captured"})
        self.assertEqual(filt_resp.status_code, 200)
        self.assertIn("sub_full_001", filt_resp.content.decode("utf-8"))

    def test_section17_razorpay_error_cases_and_amount_mismatch_webhook(self):
        import razorpay
        import requests

        payload = {
            "scheme_id": "20",
            "scheme_name": "SETUP e-ACH",
            "donor_name": "Ritu Sharma",
            "email": "ritu@example.com",
            "address": "8 Link Road",
            "city": "Jaipur",
            "pan_number": "ABCDE1234F",
            "mobile_number": "9811122233",
            "donation_amount": "1",
            "duration": "12",
            "donation_day": "10",
        }

        # 1. Razorpay BadRequestError (e.g., if Rs 1 rejected by merchant config)
        bad_client = MagicMock()
        bad_client.customer.create.return_value = {"id": "cust_bad_1"}
        bad_client.registration_link.create.side_effect = razorpay.errors.BadRequestError("Amount below minimum limit")
        with patch("heart_charity.views.razorpay.Client", return_value=bad_client):
            r_bad = self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r_bad.status_code, 400)
        self.assertIn("Amount below minimum limit", r_bad.json()["error"])

        # 2. Razorpay GatewayError / Auth failure
        gw_client = MagicMock()
        gw_client.customer.create.return_value = {"id": "cust_ok_1"}
        gw_client.registration_link.create.side_effect = razorpay.errors.GatewayError("Authentication failed")
        with patch("heart_charity.views.razorpay.Client", return_value=gw_client):
            r_gw = self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r_gw.status_code, 502)
        self.assertNotIn(TEST_KEY_SECRET, r_gw.content.decode("utf-8"))

        # 3. Invalid API response (missing registration link ID / short_url)
        malformed_client = MagicMock()
        malformed_client.customer.create.return_value = {"id": "cust_ok_1"}
        malformed_client.registration_link.create.return_value = {"status": "issued"}
        with patch("heart_charity.views.razorpay.Client", return_value=malformed_client):
            r_mal = self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r_mal.status_code, 500)

        # 4. API timeout
        to_client = MagicMock()
        to_client.customer.create.return_value = {"id": "cust_ok_1"}
        to_client.registration_link.create.side_effect = requests.exceptions.Timeout("Read timed out")
        with patch("heart_charity.views.razorpay.Client", return_value=to_client):
            r_to = self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r_to.status_code, 500)

        # 5. Auth Link Callback stays pending when bank token is not confirmed yet, and rejects bad signature
        ok_client = MagicMock()
        ok_client.customer.create.return_value = {"id": "cust_cb_1"}
        ok_client.registration_link.create.return_value = {
            "id": "inv_pending_auth",
            "order_id": "order_pending_auth",
            "customer_id": "cust_cb_1",
            "short_url": "https://rzp.io/rzp/pending",
            "status": "issued",
        }
        ok_client.invoice.fetch.return_value = {
            "id": "inv_pending_auth",
            "customer_id": "cust_cb_1",
            "order_id": "order_pending_auth",
            "payment_id": "pay_p_1",
            "status": "paid",
            "auth_link_status": "issued",
        }
        ok_client.payment.fetch.return_value = {"id": "pay_p_1", "method": "emandate", "token_id": "token_p_1", "status": "captured"}
        ok_client.token.fetch.return_value = {"id": "token_p_1", "method": "emandate", "recurring": False, "recurring_details": {"status": "initiated"}}
        with patch("heart_charity.views.razorpay.Client", return_value=ok_client):
            self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
            cb_pend = self.client.get(
                reverse("payment_auth_callback"),
                {"razorpay_invoice_id": "inv_pending_auth", "razorpay_payment_id": "pay_p_1"},
            )
            self.assertEqual(cb_pend.status_code, 302)
        pending_m = DonationMandate.objects.get(registration_link_id="inv_pending_auth")
        self.assertEqual(pending_m.status, "authorization_pending")
        self.assertEqual(pending_m.authorization_status, "pending")
        self.assertEqual(pending_m.mandate_id, "token_p_1")

        # Invalid callback signature does not authorize mandate
        bad_cb = self.client.get(
            reverse("payment_auth_callback"),
            {
                "razorpay_invoice_id": "inv_pending_auth",
                "razorpay_payment_id": "pay_p_1",
                "razorpay_invoice_receipt": "D/1/123",
                "razorpay_invoice_status": "paid",
                "razorpay_signature": "bad_callback_sig",
            },
        )
        self.assertEqual(bad_cb.status_code, 302)
        self.assertIn("failed", bad_cb.url)
        pending_m.refresh_from_db()
        self.assertEqual(pending_m.authorization_status, "pending")

        # 6. Webhook amount mismatch rejected with 400 (sub_full_001 expects 10000 paise, gets 50000)
        mismatch_resp = self._post_webhook({
            "event": "subscription.charged",
            "payload": {
                "subscription": {"entity": {"id": "sub_full_001"}},
                "payment": {"entity": {"id": "pay_mismatch_01", "amount": 50000, "subscription_id": "sub_full_001"}},
            },
        })
        self.assertEqual(mismatch_resp.status_code, 400)
        self.assertEqual(mismatch_resp.json()["error"], "Amount mismatch")
        self.assertFalse(Donation.objects.filter(transaction_id="pay_mismatch_01").exists())

        # 7. Incorrect / unknown subscription ID webhook safely returns unknown_subscription
        unk_resp = self._post_webhook({
            "event": "subscription.activated",
            "payload": {"subscription": {"entity": {"id": "sub_does_not_exist"}}},
        })
        self.assertEqual(unk_resp.status_code, 200)
        self.assertEqual(unk_resp.json()["status"], "unknown_subscription")

    def test_webhook_invoice_fallback_and_email_with_or_without_address_and_whatsapp(self):
        from django.core import mail

        mail.outbox.clear()
        mock_client = MagicMock()
        mock_client.invoice.fetch.return_value = {"id": "inv_sub_001", "subscription_id": "sub_full_001"}

        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
            DEFAULT_FROM_EMAIL="noreply@ahinsadham.org",
        ):
            with patch("heart_charity.views.razorpay.Client", return_value=mock_client), \
                 patch("heart_charity.receipt_service.generate_receipt_pdf_bytes", return_value=b"%PDF-1.4\n%mock"), \
                 patch("heart_charity.receipt_service.deliver_donation_receipt_whatsapp") as mock_wa:
                # 1. Invoice fallback resolves subscription_id when omitted from payment.entity; email + WhatsApp sent
                resp_with_email = self._post_webhook(
                    {
                        "event": "payment.captured",
                        "payload": {
                            "payment": {
                                "entity": {
                                    "id": "pay_inv_email_01",
                                    "amount": 10000,
                                    "invoice_id": "inv_sub_001",
                                    "method": "nach",
                                    "status": "captured",
                                }
                            }
                        },
                    },
                    event_id="evt_inv_email_01",
                )
                self.assertEqual(resp_with_email.status_code, 200)
                self.assertEqual(resp_with_email.json()["status"], "ok")
                mock_client.invoice.fetch.assert_called_once_with("inv_sub_001")
                self.assertEqual(len(mail.outbox), 1)
                self.assertEqual(mail.outbox[0].to, [self.donor.email])
                self.assertTrue(any(att[0].endswith(".pdf") for att in mail.outbox[0].attachments))
                self.assertEqual(mock_wa.call_count, 1)
                self.assertTrue(Donation.objects.filter(transaction_id="pay_inv_email_01").exists())
                self.assertTrue(self.Installment.objects.filter(razorpay_payment_id="pay_inv_email_01", status="captured").exists())

                # 2. When donor has no email and payload has no email, mail is skipped but WhatsApp & DB save succeed
                mail.outbox.clear()
                self.donor.email = ""
                self.donor.save(update_fields=["email"])
                resp_no_email = self._post_webhook(
                    {
                        "event": "payment.captured",
                        "payload": {
                            "payment": {
                                "entity": {
                                    "id": "pay_no_email_01",
                                    "amount": 10000,
                                    "subscription_id": "sub_full_001",
                                    "method": "nach",
                                    "status": "captured",
                                }
                            }
                        },
                    },
                    event_id="evt_no_email_01",
                )
                self.assertEqual(resp_no_email.status_code, 200)
                self.assertEqual(resp_no_email.json()["status"], "ok")
                self.assertEqual(len(mail.outbox), 0)
                self.assertEqual(mock_wa.call_count, 2)
                self.assertTrue(Donation.objects.filter(transaction_id="pay_no_email_01").exists())
                self.assertTrue(self.Installment.objects.filter(razorpay_payment_id="pay_no_email_01", status="captured").exists())

    def test_webhook_token_lifecycle_payment_authorized_and_verification_charges(self):
        # Mandate awaiting bank/token confirmation (monthly Rs 500)
        m = DonationMandate.objects.create(
            donor=self.donor,
            subscription_id="sub_tok_001",
            razorpay_customer_id="cust_tok_001",
            monthly_amount=Decimal("500.00"),
            duration_months=12,
            remaining_count=12,
            status="authorization_pending",
            authorization_status="pending",
        )

        # 1. payment.authorized with 0 paise eMandate auth creates 'authorized' installment without Donation record
        r_auth = self._post_webhook(
            {
                "event": "payment.authorized",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_em_auth_0",
                            "amount": 0,
                            "method": "emandate",
                            "token_id": "token_em_001",
                            "subscription_id": "sub_tok_001",
                            "status": "authorized",
                        }
                    }
                },
            },
            event_id="evt_em_auth_0",
        )
        self.assertEqual(r_auth.status_code, 200)
        self.assertEqual(r_auth.json()["status"], "ok")
        self.assertFalse(Donation.objects.filter(donation_mandate=m).exists())
        self.assertTrue(self.Installment.objects.filter(razorpay_payment_id="pay_em_auth_0", status="authorized").exists())

        # 2. token.confirmed resolved via token.entity.entity_id promotes mandate to authenticated
        r_tok_ok = self._post_webhook(
            {
                "event": "token.confirmed",
                "payload": {
                    "token": {
                        "entity": {
                            "id": "token_em_001",
                            "entity_id": "tok_001",
                            "customer_id": "cust_tok_001",
                            "method": "emandate",
                            "recurring_details": {"status": "confirmed", "failure_reason": None},
                        }
                    }
                },
            },
            event_id="evt_tok_conf_01",
        )
        self.assertEqual(r_tok_ok.status_code, 200)
        m.refresh_from_db()
        self.assertEqual(m.authorization_status, "authenticated")
        self.assertEqual(m.status, "authenticated")
        self.assertEqual(m.mandate_id, "token_em_001")

        # 3. Initial Rs 5 Card verification payment (500 paise, no invoice_id) on Rs 500/mo future mandate
        m_card = DonationMandate.objects.create(
            donor=self.donor,
            subscription_id="sub_card_ver_001",
            monthly_amount=Decimal("500.00"),
            duration_months=12,
            remaining_count=12,
            status="created",
            authorization_status="pending",
        )
        r_ver = self._post_webhook(
            {
                "event": "payment.captured",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_card_ver_500",
                            "amount": 500,
                            "method": "card",
                            "token_id": "token_card_500",
                            "subscription_id": "sub_card_ver_001",
                            "invoice_id": None,
                            "status": "captured",
                        }
                    }
                },
            },
            event_id="evt_card_ver_500",
        )
        self.assertEqual(r_ver.status_code, 200)
        self.assertEqual(r_ver.json()["status"], "authorization_verified")
        m_card.refresh_from_db()
        self.assertEqual(m_card.authorization_status, "authenticated")
        self.assertEqual(m_card.status, "authenticated")
        self.assertEqual(m_card.mandate_id, "token_card_500")
        self.assertFalse(Donation.objects.filter(donation_mandate=m_card).exists())

        # 4. token.rejected and token.cancelled sync failure & cancellation cleanly
        r_rej = self._post_webhook(
            {
                "event": "token.rejected",
                "payload": {
                    "token": {
                        "entity": {
                            "id": "token_em_001",
                            "recurring_details": {"status": "rejected", "failure_reason": "Customer rejected mandate"},
                        }
                    }
                },
            },
            event_id="evt_tok_rej_01",
        )
        self.assertEqual(r_rej.status_code, 200)
        m.refresh_from_db()
        self.assertEqual(m.status, "failed")
        self.assertEqual(m.authorization_status, "failed")
        self.assertIn("rejected", m.last_error_description)

        r_can = self._post_webhook(
            {
                "event": "token.cancelled",
                "payload": {"token": {"entity": {"id": "token_card_500"}}},
            },
            event_id="evt_tok_can_01",
        )
        self.assertEqual(r_can.status_code, 200)
        m_card.refresh_from_db()
        self.assertEqual(m_card.status, "cancelled")
        self.assertIsNotNone(m_card.cancelled_at)

    def test_cross_mode_stale_customer_refreshed_and_mock_sub_rejected(self):
        import razorpay

        # 1. Cached customer_id invalid for active mode triggers fresh customer.create via Auth Link flow
        stale_client = MagicMock()
        stale_client.customer.fetch.side_effect = razorpay.errors.BadRequestError("The id provided does not exist")
        stale_client.customer.create.return_value = {"id": "cust_fresh_test_1"}
        stale_client.registration_link.create.return_value = {
            "id": "inv_fresh_test_1",
            "order_id": "order_fresh_test_1",
            "customer_id": "cust_fresh_test_1",
            "short_url": "https://rzp.io/rzp/fresh1",
            "status": "issued",
        }
        with patch("heart_charity.views.razorpay.Client", return_value=stale_client):
            resp = self.client.post(
                reverse("donation_form"),
                {
                    "scheme_id": "20",
                    "scheme_name": "SETUP e-ACH",
                    "first_name": self.donor.first_name,
                    "last_name": self.donor.last_name,
                    "mobile_number": self.donor.contact_number,
                    "email": self.donor.email,
                    "pan_number": self.donor.pan_number,
                    "donation_amount": "500",
                    "duration": "12",
                    "donation_day": "10",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])
        stale_client.customer.fetch.assert_called_once_with("cust_mock_001")
        stale_client.customer.create.assert_called_once()
        m_fresh = DonationMandate.objects.get(registration_link_id="inv_fresh_test_1")
        self.assertEqual(m_fresh.razorpay_customer_id, "cust_fresh_test_1")

        # 2. Missing Razorpay keys never create fake mock_sub_ mandates; payment_verify rejects is_mock
        with override_settings(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET=""):
            with patch.dict("os.environ", {"RAZORPAY_KEY_ID": "", "RAZORPAY_KEY_SECRET": ""}):
                missing_resp = self.client.post(
                    reverse("donation_form"),
                    {
                        "scheme_id": "20",
                        "scheme_name": "SETUP e-ACH",
                        "first_name": "Ritu",
                        "last_name": "Shah",
                        "mobile_number": "9812340000",
                        "email": "ritu@example.com",
                        "pan_number": "ABCDE1234F",
                        "donation_amount": "500",
                        "duration": "12",
                        "donation_day": "10",
                    },
                    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
                )
        self.assertEqual(missing_resp.status_code, 503)
        self.assertFalse(missing_resp.json()["success"])
        self.assertFalse(DonationMandate.objects.filter(subscription_id__startswith="mock_").exists())

        mock_ver_resp = self.client.post(
            reverse("payment_verify"),
            {
                "is_mock": "true",
                "razorpay_subscription_id": "inv_fresh_test_1",
                "razorpay_payment_id": "pay_fake_1",
                "razorpay_signature": "fake",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(mock_ver_resp.status_code, 400)
        self.assertFalse(mock_ver_resp.json()["success"])

    def test_auth_link_invoice_paid_token_confirmed_and_recurring_debit_lifecycle(self):
        from heart_charity.ach_razorpay import trigger_recurring_debit

        # Mandate created with Monthly=250 Rs, Max Cap=500 Rs (proving debit amount is independent of max cap)
        m = DonationMandate.objects.create(
            donor=self.donor,
            subscription_id="inv_rec_001",
            registration_link_id="inv_rec_001",
            razorpay_order_id="order_reg_001",
            razorpay_customer_id="cust_rec_001",
            payment_method_type="emandate",
            monthly_amount=Decimal("250.00"),
            max_amount=Decimal("500.00"),
            duration_months=12,
            remaining_count=12,
            next_debit_at=timezone.now(),
            status="authorization_pending",
            authorization_status="pending",
        )

        # Cannot trigger debit before authorization is confirmed
        mock_debit_client = MagicMock()
        with self.assertRaises(ValueError):
            trigger_recurring_debit(mock_debit_client, m)

        # 1. invoice.paid with initiated token keeps pending & creates NO Donation row for Rs 0 registration
        mock_wh_client = MagicMock()
        mock_wh_client.payment.fetch.return_value = {"id": "pay_reg_001", "method": "emandate", "token_id": "token_em_rec_1"}
        mock_wh_client.token.fetch.return_value = {"id": "token_em_rec_1", "method": "emandate", "recurring": False, "recurring_details": {"status": "initiated"}}
        with patch("heart_charity.views.razorpay.Client", return_value=mock_wh_client):
            inv_resp = self._post_webhook(
                {
                    "event": "invoice.paid",
                    "payload": {
                        "invoice": {
                            "entity": {
                                "id": "inv_rec_001",
                                "order_id": "order_reg_001",
                                "customer_id": "cust_rec_001",
                                "payment_id": "pay_reg_001",
                                "amount_paid": 0,
                                "type": "link",
                                "status": "paid",
                            }
                        }
                    },
                },
                event_id="evt_inv_paid_init",
            )
        self.assertEqual(inv_resp.status_code, 200)
        m.refresh_from_db()
        self.assertEqual(m.authorization_status, "pending")
        self.assertEqual(m.mandate_id, "token_em_rec_1")
        self.assertEqual(Donation.objects.filter(donation_mandate=m).count(), 0)

        # 2. token.confirmed activates mandate and confirms token
        tok_ok = self._post_webhook(
            {
                "event": "token.confirmed",
                "payload": {
                    "token": {
                        "entity": {
                            "id": "token_em_rec_1",
                            "customer_id": "cust_rec_001",
                            "method": "emandate",
                            "max_amount": 50000,
                            "recurring": True,
                            "recurring_details": {"status": "confirmed", "failure_reason": None},
                        }
                    }
                },
            },
            event_id="evt_tok_rec_conf",
        )
        self.assertEqual(tok_ok.status_code, 200)
        m.refresh_from_db()
        self.assertEqual(m.authorization_status, "authenticated")
        self.assertEqual(m.status, "active")

        # 3. Trigger recurring debit uses Rs 250 (25000 paise), NOT max_amount 50000
        mock_debit_client.order.create.return_value = {"id": "order_deb_001", "amount": 25000, "status": "created"}
        mock_debit_client.payment.createRecurring.return_value = {"razorpay_payment_id": "pay_deb_001"}
        ord_res, _ = trigger_recurring_debit(mock_debit_client, m)
        self.assertEqual(ord_res["id"], "order_deb_001")
        deb_call = mock_debit_client.payment.createRecurring.call_args[0][0]
        self.assertEqual(deb_call["amount"], 25000)
        self.assertEqual(deb_call["token"], "token_em_rec_1")
        self.assertEqual(deb_call["customer_id"], "cust_rec_001")
        self.assertEqual(deb_call["recurring"], "1")
        # Not yet captured -> zero Donation records
        self.assertEqual(Donation.objects.filter(donation_mandate=m).count(), 0)

        # 4. payment.captured webhook creates Donation + Receipt + Installment
        with patch("heart_charity.views._send_donation_receipt_notifications") as mock_notify:
            cap_resp = self._post_webhook(
                {
                    "event": "payment.captured",
                    "payload": {
                        "payment": {
                            "entity": {
                                "id": "pay_deb_001",
                                "order_id": "order_deb_001",
                                "customer_id": "cust_rec_001",
                                "token_id": "token_em_rec_1",
                                "method": "emandate",
                                "amount": 25000,
                                "status": "captured",
                            }
                        }
                    },
                },
                event_id="evt_deb_cap_001",
            )
            self.assertEqual(cap_resp.status_code, 200)
            self.assertEqual(mock_notify.call_count, 1)
        m.refresh_from_db()
        self.assertEqual(m.paid_count, 1)
        self.assertEqual(m.remaining_count, 11)
        self.assertEqual(Donation.objects.filter(donation_mandate=m, transaction_id="pay_deb_001").count(), 1)
        self.assertTrue(self.Installment.objects.filter(razorpay_payment_id="pay_deb_001", status="captured").exists())

    def test_registration_link_always_includes_normalized_customer_contact_and_rejects_missing(self):
        from heart_charity.ach_razorpay import ContactValidationError, create_emandate_registration_link

        # 1. Even when donor already has a cached razorpay_customer_id (self.mandate.razorpay_customer_id == 'cust_mock_001'),
        #    outgoing registration_link.create payload MUST include customer.contact normalized and MUST NOT omit customer!
        mock_client = MagicMock()
        mock_client.customer.fetch.return_value = {"id": "cust_mock_001"}
        mock_client.registration_link.create.return_value = {
            "id": "inv_contact_ok_1",
            "order_id": "order_contact_ok_1",
            "customer_id": "cust_mock_001",
            "short_url": "https://rzp.io/rzp/contactok1",
            "status": "issued",
        }
        end_dt = timezone.now() + timezone.timedelta(days=365)

        with self.assertLogs("heart_charity.ach_razorpay", level="INFO") as cm:
            auth_link, cust_id, _ = create_emandate_registration_link(
                client=mock_client,
                donor=self.donor,
                amount_decimal=Decimal("500"),
                end_dt=end_dt,
                donation_data={
                    "donor_name": "Meera Jain",
                    "mobile_number": "09876-500001",
                    "email": "meera.jain@example.com",
                    "duration": "12",
                    "donation_day": "10",
                },
            )

        self.assertEqual(auth_link["id"], "inv_contact_ok_1")
        self.assertEqual(cust_id, "cust_mock_001")
        sent_payload = mock_client.registration_link.create.call_args[0][0]
        self.assertIn("customer", sent_payload)
        self.assertEqual(sent_payload["customer"]["name"], "Meera Jain")
        self.assertEqual(sent_payload["customer"]["email"], "meera.jain@example.com")
        self.assertEqual(sent_payload["customer"]["contact"], "9876500001")
        self.assertNotIn("customer_id", sent_payload)
        # Sanitized log must confirm contact presence without exposing full mobile/email
        log_output = "\n".join(cm.output)
        self.assertIn("'has_contact': True", log_output)
        self.assertNotIn("9876500001", log_output)
        self.assertNotIn("meera.jain@", log_output)

        # 2. Missing/blank/invalid contact rejects BEFORE calling Razorpay API
        no_phone_donor = DonorVolunteer.objects.create(first_name="NoPhone", last_name="Donor")
        for bad_contact in (None, "", "   ", "12345", "abc987654321"):
            bad_client = MagicMock()
            with self.assertRaises(ContactValidationError):
                create_emandate_registration_link(
                    client=bad_client,
                    donor=no_phone_donor,
                    amount_decimal=Decimal("500"),
                    end_dt=end_dt,
                    donation_data={"mobile_number": bad_contact, "email": "nophone@example.com"},
                )
            bad_client.registration_link.create.assert_not_called()
