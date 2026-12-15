import razorpay
from django.core.management.base import BaseCommand
from django.utils import timezone

from heart_charity.ach_razorpay import trigger_recurring_debit
from heart_charity.models import DonationMandate
from heart_charity.views import _get_razorpay_credentials


class Command(BaseCommand):
    help = "Process due ACH / e-Mandate recurring debits for confirmed active mandates."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="List due mandates without calling Razorpay recurring payment API.",
        )

    def handle(self, *args, **options):
        now = timezone.now()
        due_qs = (
            DonationMandate.objects.select_related("donor")
            .filter(
                authorization_status="authenticated",
                status="active",
                mandate_id__startswith="token_",
                remaining_count__gt=0,
                next_debit_at__lte=now,
            )
            .exclude(razorpay_customer_id__isnull=True)
            .exclude(razorpay_customer_id="")
        )

        count = due_qs.count()
        self.stdout.write(f"Found {count} due confirmed ACH mandate(s).")
        if options.get("dry_run") or count == 0:
            for m in due_qs:
                self.stdout.write(
                    f"[DRY-RUN] Mandate id={m.id} ref={m.subscription_id} token={m.mandate_id} amount=Rs.{m.monthly_amount}"
                )
            return

        key_id, key_secret = _get_razorpay_credentials()
        if not key_id or not key_secret:
            self.stderr.write("Razorpay credentials are not configured.")
            return

        client = razorpay.Client(auth=(key_id, key_secret))
        for mandate in due_qs:
            try:
                order_res, pay_res = trigger_recurring_debit(client, mandate)
                self.stdout.write(
                    f"Initiated recurring debit for Mandate id={mandate.id}: order={order_res.get('id')} resp={pay_res}"
                )
            except Exception as exc:
                self.stderr.write(f"Failed Mandate id={mandate.id}: {exc}")
