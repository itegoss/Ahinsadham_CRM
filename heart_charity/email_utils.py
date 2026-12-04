import logging
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.conf import settings

# Setup logger for recording errors
logger = logging.getLogger(__name__)

def send_donation_success_email(donation, recipient_email=None):
    """
    Sends a professional HTML thank-you email to the donor with donation and transaction details.
    This function handles errors gracefully and logs them so it doesn't affect user experience.
    """
    donor = getattr(donation, 'donor', None)
    if not recipient_email:
        recipient_email = getattr(donor, 'email', None)

    if not recipient_email:
        logger.info(f"Skipping donation success email for Donation ID {donation.id}: No donor or email address associated.")
        return False

    recipient_email = recipient_email.strip().lower()
    subject = "Thank you for your generous donation to Ahinsadham"
    
    # Context variables for rendering the template
    explicit_display = (getattr(donation, 'display_name', None) or '').strip()
    if explicit_display:
        donor_name = explicit_display
    elif donor:
        donor_name = ' '.join(filter(None, [donor.first_name, donor.middle_name, donor.last_name])).strip() or "Valued Donor"
    else:
        donor_name = "Valued Donor"
    donation_amount = donation.donation_amount_paid
    transaction_id = donation.transaction_id or "-"
    receipt_id = donation.receipt_id or "-"
    donation_date = donation.donation_date.strftime('%d-%b-%Y') if donation.donation_date else "-"

    context = {
        'donor_name': donor_name,
        'donation_amount': str(donation_amount),
        'transaction_id': transaction_id,
        'receipt_id': receipt_id,
        'donation_date': donation_date,
    }

    try:
        # Render professional HTML template
        html_content = render_to_string("emails/donation_success_email.html", context)
        # Create text fallback by stripping HTML tags
        text_content = strip_tags(html_content)

        # Construct EmailMultiAlternatives message
        email_msg = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.EMAIL_HOST_USER,
            to=[recipient_email],
        )
        email_msg.attach_alternative(html_content, "text/html")
        
        # Optionally render and attach the PDF receipt directly if required
        try:
            from xhtml2pdf import pisa
            from io import BytesIO
            
            # Generate same receipt PDF using donation_receipt.html
            logo_url = settings.STATIC_URL + "images/alogo.png"
            signature_url = settings.STATIC_URL + "images/signature.png"
            facebook_icon = settings.STATIC_URL + "images/facebook.png"
            instagram_icon = settings.STATIC_URL + "images/instagram.png"
            youtube_icon = settings.STATIC_URL + "images/youtube.png"
            globe_icon = settings.STATIC_URL + "images/globe.png"

            pdf_html = render_to_string(
                "donation_receipt.html",
                {
                    "donation": donation,
                    "logo_url": logo_url,
                    "signature_url": signature_url,
                    "facebook_icon": facebook_icon,
                    "instagram_icon": instagram_icon,
                    "youtube_icon": youtube_icon,
                    "globe_icon": globe_icon,
                    "preview": False,
                }
            )
            
            pdf_buffer = BytesIO()
            pisa_status = pisa.CreatePDF(pdf_html, dest=pdf_buffer)
            if not pisa_status.err:
                pdf_data = pdf_buffer.getvalue()
                email_msg.attach(f"donation_receipt_{receipt_id}.pdf", pdf_data, "application/pdf")
        except Exception as pdf_err:
            logger.warning(f"Could not attach PDF receipt to donation email for ID {donation.id}: {pdf_err}")

        # Send email
        email_msg.send(fail_silently=False)
        logger.info(f"Donation success email successfully sent to {recipient_email} for Donation ID {donation.id}.")
        return True
    except Exception as e:
        logger.error(f"Failed to send donation success email to {recipient_email} for Donation ID {donation.id}: {e}", exc_info=True)
        return False


def send_mandate_status_email(mandate, event_kind, extra=None):
    """Send non-blocking ACH mandate authorization, failure, pause, resume, or cancellation emails."""
    extra = extra or {}
    donor = getattr(mandate, "donor", None)
    recipient_email = (getattr(donor, "email", None) or "").strip().lower()
    if not recipient_email:
        logger.info(
            "Skipping mandate %s email for Mandate ID %s: donor has no email.",
            event_kind,
            getattr(mandate, "id", None),
        )
        return False

    if not getattr(settings, "EMAIL_HOST", None) or not getattr(settings, "EMAIL_HOST_USER", None):
        logger.info(
            "Skipping mandate %s email for Mandate ID %s: email host not configured.",
            event_kind,
            getattr(mandate, "id", None),
        )
        return False

    donor_name = (
        " ".join(filter(None, [donor.first_name, donor.middle_name, donor.last_name])).strip()
        if donor
        else "Valued Donor"
    ) or "Valued Donor"

    titles = {
        "authorized": ("E-Mandate Authorized | Ahinsadham", "Your Monthly Recurring Donation E-Mandate Is Registered"),
        "failed": ("Recurring Donation Debit Failed | Ahinsadham", "Action Needed: Monthly Recurring Debit Could Not Complete"),
        "halted": ("Recurring Donation Mandate Halted | Ahinsadham", "Your Recurring Donation Mandate Has Been Halted"),
        "cancelled": ("Recurring Donation Mandate Cancelled | Ahinsadham", "Your Recurring Donation Mandate Has Been Cancelled"),
        "paused": ("Recurring Donation Mandate Paused | Ahinsadham", "Your Recurring Donation Mandate Is Paused"),
        "resumed": ("Recurring Donation Mandate Resumed | Ahinsadham", "Your Recurring Donation Mandate Is Active Again"),
    }
    subject, heading = titles.get(
        event_kind,
        ("Recurring Donation Update | Ahinsadham", "Update on Your Monthly Recurring Donation Mandate"),
    )
    reason = extra.get("reason") or getattr(mandate, "last_error_description", "") or ""
    payment_id = extra.get("payment_id") or "-"
    start_str = mandate.start_at.strftime("%d-%b-%Y") if mandate.start_at else "-"
    reason_row = f"<p><strong>Details:</strong> {reason}</p>" if reason else ""

    html_content = f"""
    <div style="font-family: Arial, sans-serif; color: #1e293b; max-width: 600px; margin: 0 auto; border: 1px solid #e2e8f0; border-radius: 10px; overflow: hidden;">
      <div style="background: #064E3B; color: #ffffff; padding: 18px 24px;">
        <h2 style="margin: 0; font-size: 18px;">{heading}</h2>
      </div>
      <div style="padding: 20px 24px; line-height: 1.6;">
        <p>Dear {donor_name},</p>
        <p>Thank you for supporting <strong>Ahinsadham</strong> through automated monthly giving.</p>
        <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 14px 16px; margin: 14px 0;">
          <p style="margin: 4px 0;"><strong>Subscription ID:</strong> {mandate.subscription_id}</p>
          <p style="margin: 4px 0;"><strong>Monthly Amount:</strong> Rs. {mandate.monthly_amount}</p>
          <p style="margin: 4px 0;"><strong>Debit Day:</strong> Every {mandate.donation_day}th of Month</p>
          <p style="margin: 4px 0;"><strong>Cycle Start Date:</strong> {start_str}</p>
          <p style="margin: 4px 0;"><strong>Mandate Status:</strong> {mandate.status.title()}</p>
          {f'<p style="margin: 4px 0;"><strong>Payment Reference:</strong> {payment_id}</p>' if payment_id != '-' else ''}
          {reason_row}
        </div>
        <p>If you have any questions or wish to update your mandate, please reply to <a href="mailto:info@ahinsadham.org">info@ahinsadham.org</a>.</p>
        <p style="margin-bottom: 0;">Warm regards,<br><strong>Ahinsadham Team</strong></p>
      </div>
    </div>
    """
    text_content = strip_tags(html_content)
    try:
        email_msg = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.EMAIL_HOST_USER,
            to=[recipient_email],
        )
        email_msg.attach_alternative(html_content, "text/html")
        email_msg.send(fail_silently=False)
        logger.info(
            "Sent mandate %s email to %s for subscription %s",
            event_kind,
            recipient_email,
            mandate.subscription_id,
        )
        return True
    except Exception as exc:
        logger.warning(
            "Failed to send mandate %s email for subscription %s: %s",
            event_kind,
            mandate.subscription_id,
            exc,
        )
        return False
