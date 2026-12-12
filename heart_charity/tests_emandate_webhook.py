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
        mock_client.plan.create.return_value = {"id": "plan_new_500"}
        mock_client.subscription.create.return_value = {
            "id": "sub_new_500",
            "plan_id": "plan_new_500",
            "status": "created",
        }
        mock_client.subscription.fetch.return_value = {
            "id": "sub_new_500",
            "status": "authenticated",
            "paid_count": 0,
            "remaining_count": 12,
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
                    "donation_day": "5",
                    "reference": "Gauseva",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(create_resp.status_code, 200)
            self.assertTrue(create_resp.json()["is_subscription"])

            verify_resp = self.client.post(
                reverse("payment_verify"),
                {
                    "razorpay_payment_id": "pay_init_500",
                    "razorpay_subscription_id": "sub_new_500",
                    "razorpay_signature": "valid_sub_sig",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(verify_resp.status_code, 200)
            self.assertTrue(verify_resp.json()["success"])

        success_page = self.client.get(reverse("payment_success"))
        self.assertEqual(success_page.status_code, 200)
        self.assertIn("sub_new_500", success_page.content.decode("utf-8"))

        new_mandate = DonationMandate.objects.get(subscription_id="sub_new_500")
        self.assertEqual(new_mandate.status, "authenticated")
        self.assertEqual(new_mandate.razorpay_payment_id, "pay_init_500")
        self.assertEqual(Donation.objects.filter(donor=new_mandate.donor).count(), 0)
        self.assertEqual(RazorpaySubscriptionPlan.objects.filter(plan_id="plan_new_500").count(), 1)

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
        mock_client.plan.create.return_value = {"id": "plan_1_inr"}
        mock_client.customer.create.return_value = {"id": "cust_new_1"}
        mock_client.subscription.create.return_value = {
            "id": "sub_min_1",
            "plan_id": "plan_1_inr",
            "customer_id": "cust_new_1",
            "short_url": "https://rzp.io/i/mockauth",
            "status": "created",
        }
        next_day = (timezone.localdate() + timezone.timedelta(days=2)).strftime("%Y-%m-%d")

        # Valid Rs 1 recurring donation + GET /payment/ renders cleanly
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
                    "donation_day": "15",
                    "start_date": next_day,
                    "purpose_category": "Gaushala Seva",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()["success"])

        payment_page = self.client.get(reverse("payment"))
        self.assertEqual(payment_page.status_code, 200)
        self.assertIn("Continue to Authorize Monthly Donation", payment_page.content.decode("utf-8"))

        created_mandate = DonationMandate.objects.get(subscription_id="sub_min_1")
        self.assertEqual(created_mandate.monthly_amount, Decimal("1.00"))
        self.assertEqual(created_mandate.name_on_receipt, "Kiran Family Trust")
        self.assertEqual(created_mandate.aadhaar_number, "XXXX-XXXX-9012")
        self.assertEqual(created_mandate.purpose_category, "Gaushala Seva")
        self.assertEqual(created_mandate.razorpay_customer_id, "cust_new_1")
        self.assertEqual(created_mandate.short_url, "https://rzp.io/i/mockauth")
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
                    "donation_day": "5",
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
                "donation_day": "5",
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
        mock_client.plan.create.return_value = {"id": "plan_crm_250"}
        mock_client.customer.create.return_value = {"id": "cust_crm_250"}
        mock_client.subscription.create.return_value = {"id": "sub_crm_250", "plan_id": "plan_crm_250", "status": "created"}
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

            # CRM internal creation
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
                    "donation_day": "5",
                    "purpose_category": "Gaushala Seva",
                    "want_80g": "true",
                    "launch_checkout": "0",
                },
            )
            self.assertEqual(create_resp.status_code, 302)
            self.assertTrue(DonationMandate.objects.filter(subscription_id="sub_crm_250", created_by=self.admin_user).exists())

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
            "donation_day": "5",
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
            "donation_day": "5",
        }

        # 1. Razorpay BadRequestError (e.g., if Rs 1 rejected by merchant config)
        bad_client = MagicMock()
        bad_client.plan.create.side_effect = razorpay.errors.BadRequestError("Amount below minimum limit")
        with patch("heart_charity.views.razorpay.Client", return_value=bad_client):
            r_bad = self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r_bad.status_code, 400)
        self.assertIn("Amount below minimum limit", r_bad.json()["error"])

        # 2. Razorpay GatewayError / Auth failure
        gw_client = MagicMock()
        gw_client.plan.create.return_value = {"id": "plan_ok_1"}
        gw_client.customer.create.return_value = {"id": "cust_ok_1"}
        gw_client.subscription.create.side_effect = razorpay.errors.GatewayError("Authentication failed")
        with patch("heart_charity.views.razorpay.Client", return_value=gw_client):
            r_gw = self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r_gw.status_code, 502)
        self.assertNotIn(TEST_KEY_SECRET, r_gw.content.decode("utf-8"))

        # 3. Invalid API response (missing subscription ID)
        malformed_client = MagicMock()
        malformed_client.plan.create.return_value = {"id": "plan_ok_1"}
        malformed_client.customer.create.return_value = {"id": "cust_ok_1"}
        malformed_client.subscription.create.return_value = {"status": "created"}
        with patch("heart_charity.views.razorpay.Client", return_value=malformed_client):
            r_mal = self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r_mal.status_code, 500)

        # 4. API timeout
        to_client = MagicMock()
        to_client.plan.create.return_value = {"id": "plan_ok_1"}
        to_client.customer.create.return_value = {"id": "cust_ok_1"}
        to_client.subscription.create.side_effect = requests.exceptions.Timeout("Read timed out")
        with patch("heart_charity.views.razorpay.Client", return_value=to_client):
            r_to = self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r_to.status_code, 500)

        # 5. Pending authorization status ('created' -> 'authorization_pending') and Failed authorization
        ok_client = MagicMock()
        ok_client.plan.create.return_value = {"id": "plan_ok_1"}
        ok_client.customer.create.return_value = {"id": "cust_ok_1"}
        ok_client.subscription.create.return_value = {"id": "sub_pending_auth", "plan_id": "plan_ok_1", "status": "created"}
        ok_client.subscription.fetch.return_value = {"id": "sub_pending_auth", "status": "created", "paid_count": 0, "remaining_count": 12}
        with patch("heart_charity.views.razorpay.Client", return_value=ok_client):
            self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
            v_pend = self.client.post(
                reverse("payment_verify"),
                {"razorpay_payment_id": "pay_p_1", "razorpay_subscription_id": "sub_pending_auth", "razorpay_signature": "sig"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(v_pend.status_code, 200)
        pending_m = DonationMandate.objects.get(subscription_id="sub_pending_auth")
        self.assertEqual(pending_m.status, "authorization_pending")
        self.assertEqual(pending_m.authorization_status, "pending")

        # Failed signature verification marks mandate failed
        fail_client = MagicMock()
        fail_client.plan.create.return_value = {"id": "plan_ok_1"}
        fail_client.customer.create.return_value = {"id": "cust_ok_1"}
        fail_client.subscription.create.return_value = {"id": "sub_sig_fail", "plan_id": "plan_ok_1", "status": "created"}
        fail_client.utility.verify_subscription_payment_signature.side_effect = razorpay.errors.SignatureVerificationError("Bad sig")
        with patch("heart_charity.views.razorpay.Client", return_value=fail_client):
            self.client.post(reverse("donation_form"), payload, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
            v_fail = self.client.post(
                reverse("payment_verify"),
                {"razorpay_payment_id": "pay_f_1", "razorpay_subscription_id": "sub_sig_fail", "razorpay_signature": "bad"},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertFalse(v_fail.json()["success"])
        failed_m = DonationMandate.objects.get(subscription_id="sub_sig_fail")
        self.assertEqual(failed_m.status, "failed")
        self.assertEqual(failed_m.authorization_status, "failed")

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
