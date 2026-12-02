import logging
import os
from io import BytesIO

import qrcode
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image, ImageDraw, ImageFilter, ImageFont

logger = logging.getLogger(__name__)


def build_donation_box_qr_bytes(donation_box, base_url=None):
    """
    Generate PNG bytes for a DonationBox QR code preserving the existing QR content,
    URL format, Ahinsadham logo overlay, and Box ID bottom banner.
    """
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_H,
        box_size=10,
        border=4,
    )
    qr_data = donation_box.get_donation_url(base_url=base_url)
    qr.add_data(qr_data)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGBA")

    # Embed Ahinsadham logo if available
    logo_path = os.path.join(settings.BASE_DIR, "heart_charity", "static", "images", "Ahinsa-logo.png")
    if not os.path.exists(logo_path):
        logo_path = os.path.join(settings.BASE_DIR, "staticfiles", "images", "Ahinsa-logo.png")

    if os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert("RGBA")
            bbox = logo.getbbox()
            if bbox:
                logo = logo.crop(bbox)
            qr_w, qr_h = qr_img.size
            logo_max = int(qr_w * 0.26)
            logo.thumbnail((logo_max, logo_max), Image.Resampling.LANCZOS)

            # Tight white silhouette contour hugging only the logo artwork so QR modules
            # never bleed into the emblem or text while avoiding a boxy white background
            pad = 8
            canvas = Image.new("RGBA", (logo.width + pad * 2, logo.height + pad * 2), (0, 0, 0, 0))
            canvas.paste(logo, (pad, pad), mask=logo)
            halo_alpha = canvas.getchannel("A").filter(ImageFilter.MaxFilter(13))
            halo = Image.new("RGBA", canvas.size, (255, 255, 255, 255))
            halo.putalpha(halo_alpha)

            pos = ((qr_w - canvas.width) // 2, (qr_h - canvas.height) // 2)
            qr_img.paste(halo, pos, mask=halo)
            qr_img.paste(canvas, pos, mask=canvas)
        except Exception as exc:
            logger.warning(
                "Could not embed logo into QR for DonationBox id=%s (%s): %s",
                donation_box.id, donation_box.donation_id, exc,
            )

    # Embed Box ID text below QR code on clean white banner
    box_label = donation_box.donation_id or str(donation_box.id or "")
    if box_label:
        try:
            qr_w, qr_h = qr_img.size
            banner_h = int(qr_w * 0.15)
            final_img = Image.new("RGBA", (qr_w, qr_h + banner_h), (255, 255, 255, 255))
            final_img.paste(qr_img, (0, 0))

            draw = ImageDraw.Draw(final_img)
            text = f"Box ID: {box_label}"
            try:
                font = ImageFont.truetype("arialbd.ttf", size=int(qr_w * 0.055))
            except Exception:
                try:
                    font = ImageFont.truetype("arial.ttf", size=int(qr_w * 0.055))
                except Exception:
                    font = ImageFont.load_default()

            bbox = draw.textbbox((0, 0), text, font=font)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
            text_x = (qr_w - text_w) // 2
            text_y = qr_h + (banner_h - text_h) // 2 - 4

            draw.text((text_x, text_y), text, fill=(22, 101, 52, 255), font=font)
            qr_img = final_img
        except Exception as exc:
            logger.warning(
                "Could not draw Box ID banner onto QR for DonationBox id=%s (%s): %s",
                donation_box.id, donation_box.donation_id, exc,
            )

    buffer = BytesIO()
    qr_img.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def generate_and_upload_donation_box_qr(donation_box, base_url=None, force=False):
    """
    Generate and upload a QR image for `donation_box` using Django's default storage (GCS).

    Returns (storage_path, uploaded_new_file):
    - Skips generation and upload if `donation_box.qr_code` is already populated unless `force=True`.
    - When `force=False`, reuses an existing file at `donation_box_qr/<id>.png` without overwriting
      or creating duplicate files in storage.
    - Logs and re-raises any storage/upload failure so callers can roll back atomically.
    """
    existing_name = getattr(donation_box.qr_code, "name", None) if donation_box.qr_code else None
    if not force and existing_name:
        return existing_name, False

    box_identifier = donation_box.id or donation_box.donation_id
    if not box_identifier:
        raise ValueError("DonationBox must have an id or donation_id before generating a QR code.")

    qr_path = f"donation_box_qr/{box_identifier}.png"

    try:
        if not force and default_storage.exists(qr_path):
            logger.info(
                "QR image '%s' already exists in storage for DonationBox id=%s; reusing without overwriting.",
                qr_path, donation_box.id,
            )
            donation_box.qr_code.name = qr_path
            return qr_path, False

        png_bytes = build_donation_box_qr_bytes(donation_box, base_url=base_url)
        saved_path = default_storage.save(qr_path, ContentFile(png_bytes))
        donation_box.qr_code.name = saved_path
        logger.info(
            "Generated and uploaded QR image '%s' for DonationBox id=%s (%s).",
            saved_path, donation_box.id, donation_box.donation_id,
        )
        return saved_path, True
    except Exception:
        logger.exception(
            "Failed to generate or upload QR image '%s' for DonationBox id=%s (%s).",
            qr_path, donation_box.id, donation_box.donation_id,
        )
        raise
