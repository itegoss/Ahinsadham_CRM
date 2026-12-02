import logging

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q

from heart_charity.models import DonationBox
from heart_charity.qr_service import generate_and_upload_donation_box_qr

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Generate and upload QR codes for existing DonationBox records where qr_code is NULL or blank."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview missing QR records without uploading files or updating the database.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]

        missing_qs = DonationBox.objects.filter(
            Q(qr_code__isnull=True) | Q(qr_code="")
        ).order_by("id")

        total = missing_qs.count()
        already_populated = DonationBox.objects.exclude(
            Q(qr_code__isnull=True) | Q(qr_code="")
        ).count()

        successful = 0
        failed = 0
        skipped = 0

        self.stdout.write(
            f"Found {total} DonationBox record(s) missing qr_code "
            f"({already_populated} existing record(s) already have qr_code and will not be touched)."
        )

        if dry_run:
            for box in missing_qs.iterator(chunk_size=200):
                existing_name = getattr(box.qr_code, "name", None) if box.qr_code else None
                if existing_name and existing_name.strip():
                    skipped += 1
                    continue
                if not (box.id or box.donation_id):
                    failed += 1
                    self.stderr.write(
                        self.style.ERROR("[DRY-RUN] Invalid DonationBox missing both id and donation_id.")
                    )
                    continue
                successful += 1
                self.stdout.write(
                    f"[DRY-RUN] Would generate QR for DonationBox id={box.id} "
                    f"(donation_id={box.donation_id}, url={box.get_donation_url()})"
                )

            self.stdout.write(
                self.style.WARNING(
                    f"Dry run complete (no files uploaded, no database changes made). "
                    f"Total: {total} | Successful: {successful} | Failed: {failed} | Skipped: {skipped}"
                )
            )
            return

        for idx, box in enumerate(missing_qs.iterator(chunk_size=200), start=1):
            try:
                existing_name = getattr(box.qr_code, "name", None) if box.qr_code else None
                if existing_name and existing_name.strip():
                    skipped += 1
                    continue

                saved_path, uploaded_new_file = generate_and_upload_donation_box_qr(box, force=False)
                try:
                    with transaction.atomic():
                        box.save(update_fields=["qr_code"])
                except Exception:
                    if uploaded_new_file and saved_path:
                        try:
                            default_storage.delete(saved_path)
                        except Exception:
                            logger.exception(
                                "Failed to clean up uploaded QR '%s' for DonationBox id=%s.",
                                saved_path, box.id,
                            )
                    raise

                successful += 1
                if idx % 100 == 0 or idx == total:
                    self.stdout.write(
                        f"Progress: {idx}/{total} processed (successful={successful}, failed={failed}, skipped={skipped})"
                    )
            except Exception as exc:
                failed += 1
                logger.exception(
                    "Failed to generate/save missing QR for DonationBox id=%s (%s): %s",
                    box.id, box.donation_id, exc,
                )
                self.stderr.write(
                    self.style.ERROR(
                        f"Failed DonationBox id={box.id} (donation_id={box.donation_id}): {exc}"
                    )
                )

        summary = f"Total: {total} | Successful: {successful} | Failed: {failed} | Skipped: {skipped}"
        if failed:
            self.stdout.write(self.style.WARNING(f"Completed with errors. {summary}"))
        else:
            self.stdout.write(self.style.SUCCESS(f"Completed successfully. {summary}"))
