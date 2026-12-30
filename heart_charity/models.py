from django.db import models, transaction
from django.contrib.auth.models import User
from django.utils import timezone
from django.conf import settings
from datetime import date
import logging
import os
from django.core.files.storage import default_storage

logger = logging.getLogger(__name__)

class Module(models.Model):
    module_name = models.CharField(max_length=100, unique=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='Module_created')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")

    def __str__(self):
        return self.module_name

class UserModuleAccess(models.Model):
    module = models.ForeignKey(Module, on_delete=models.CASCADE, related_name="roles")
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    can_access = models.BooleanField(default=False)
    can_add = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)
    can_view = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='UserModuleAccess_created')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='UserModuleAccess_updated')
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")
    class Meta:
        unique_together = ("module", "name")
        ordering = ("module", "name")

    def __str__(self):
        return f"{self.module.module_name} — {self.name}"

class UserRole(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    role = models.ForeignKey(UserModuleAccess, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_users")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='UserRole_created')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='UserRole_updated')
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")
    mobile_number = models.CharField(max_length=20, blank=True, null=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['mobile_number'],
                condition=models.Q(is_deleted=False, mobile_number__isnull=False) & ~models.Q(mobile_number=''),
                name='unique_active_userrole_mobile_number',
            )
        ]

    def __str__(self):
        return f"{self.user.username} - {self.role.name if self.role else 'No Role'}"

class DonationBox(models.Model):
    donation_id = models.CharField(max_length=10, unique=True, editable=False)
    qr_code = models.ImageField(upload_to='qr_images/', blank=True, null=True)
    key_id = models.CharField(max_length=50, null=True, blank=True)
    old_box_id = models.CharField(max_length=50, null=True, blank=True)
    BOX_SIZES = [
        ('small', 'Small'),
        ('medium', 'Medium'),
        ('large', 'Large'),
    ]
    box_size = models.CharField(max_length=20, choices=BOX_SIZES, default='medium')
    box_owner = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )
    collector = models.ForeignKey(
        'Employee',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='donation_boxes',
    )
    owner_detail = models.ForeignKey(
        'OwnerDetail',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_donation_boxes',
    )

    box_percentage = models.DecimalField(
        max_digits=5,   # total digits
        decimal_places=2,  # 2 digits after decimal
        blank=True,
        null=True
    )
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='uploaded_boxes')
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_boxes')
    status_choices = [
        ('Active', 'Active'),
        ('Maintainance', 'Maintainance'),
        ('Inactive', 'Inactive'),
        ('return', 'Return')
    ]
    status = models.CharField(max_length=20, choices=status_choices, default='Active', db_index=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='%(class)s_updated_by')
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")

    @property
    def safe_qr_code_url(self):
        if not self.qr_code:
            return ""
        try:
            url = self.qr_code.url
            if url:
                return url
        except Exception:
            pass
        try:
            name = getattr(self.qr_code, 'name', None)
            if name:
                bucket = getattr(settings, 'GS_BUCKET_NAME', 'ahinsadham-media')
                return f"https://storage.googleapis.com/{bucket}/{name}"
        except Exception:
            pass
        return ""

    def get_donation_path(self):
        box_id = self.id if self.id else (self.donation_id or "")
        return f"/danpeti/donation/{box_id}/"

    def get_donation_url(self, base_url=None):
        path = self.get_donation_path()
        if base_url:
            return f"{base_url.rstrip('/')}{path}"
        site_url = getattr(settings, 'SITE_URL', '').strip()
        if not site_url:
            site_url = os.environ.get('SITE_URL', '').strip()
        if not site_url:
            site_url = 'https://admin.ahinsadham.org'
        return f"{site_url.rstrip('/')}{path}"

    def generate_qr_code(self, base_url=None, force=False):
        from .qr_service import generate_and_upload_donation_box_qr

        saved_path, _uploaded = generate_and_upload_donation_box_qr(
            self, base_url=base_url, force=force
        )
        return saved_path

    def save(self, *args, **kwargs):
        if not self.donation_id:
            last_box = DonationBox.objects.all().order_by('id').last()
            if last_box and last_box.donation_id:
                try:
                    last_id = int(last_box.donation_id.split('_')[1])
                    new_id = f"DP_{last_id + 1:04d}"
                except (IndexError, ValueError):
                    new_id = f"DP_{last_box.id + 1:04d}"
            else:
                new_id = "DP_0001"
            self.donation_id = new_id

        # Only auto-generate QR on newly created records when qr_code is not already provided
        is_new = self._state.adding
        needs_qr = is_new and not self.qr_code

        with transaction.atomic():
            super().save(*args, **kwargs)

            if needs_qr:
                from .qr_service import generate_and_upload_donation_box_qr

                saved_path, uploaded_new_file = generate_and_upload_donation_box_qr(self)
                try:
                    super().save(update_fields=['qr_code'])
                except Exception:
                    logger.exception(
                        "Failed to save qr_code='%s' on DonationBox id=%s; cleaning up uploaded file.",
                        saved_path, self.id,
                    )
                    if uploaded_new_file and saved_path:
                        try:
                            default_storage.delete(saved_path)
                        except Exception:
                            logger.exception(
                                "Failed to clean up orphaned QR file '%s' for DonationBox id=%s.",
                                saved_path, self.id,
                            )
                    raise

    @property
    def collector_display_name(self):
        if self.collector:
            name = f"{self.collector.first_name or ''} {self.collector.last_name or ''}".strip()
            if name:
                return name
        return self.box_owner or ""

    @property
    def owner_display_name(self):
        if self.owner_detail:
            return str(self.owner_detail)
        return ""

    def __str__(self):
        owner = self.owner_display_name or self.box_owner or "Donation Box"
        return f"{owner} ({self.donation_id})"
gender_choices = [('Male','Male'), ('Female','Female'), ('Other','Other')]

class DonorVolunteer(models.Model):
    BLOOD_GROUP_CHOICES = [
        ('A+', 'A+'), ('A-', 'A-'),
        ('B+', 'B+'), ('B-', 'B-'),
        ('AB+', 'AB+'), ('AB-', 'AB-'),
        ('O+', 'O+'), ('O-', 'O-'),
    ]
    person_type = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="person_type_lookup")
    donor_box = models.ForeignKey(DonationBox, on_delete=models.SET_NULL, null=True, blank=True)
    # old_box_id = models.IntegerField(blank=True, null=True)
    old_box_id = models.CharField(max_length=50,blank=True,null=True)
    referred_by = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='referrals')
    salutation = models.CharField(max_length=20, blank=True, null=True)
    first_name = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    middle_name = models.CharField(max_length=100, blank=True, null=True)
    last_name = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    gender = models.CharField(max_length=10, blank=True, null=True)
    blood_group = models.CharField(max_length=5, choices=BLOOD_GROUP_CHOICES, blank=True, null=True)
    contact_number = models.CharField(max_length=20, blank=True, null=True, db_index=True)
    whatsapp_number = models.CharField(max_length=20, blank=True, null=True)
    email = models.EmailField(null=True, blank=True)
    date_of_birth = models.DateField(blank=True, null=True)
    age = models.IntegerField(blank=True, null=True)
    doa = models.DateField(blank=True, null=True)
    years_to_marriage = models.IntegerField(blank=True, null=True)
    address = models.CharField(max_length=255, blank=True, null=True)
    area = models.CharField(max_length=100, blank=True, null=True)
    city = models.CharField(max_length=50, blank=True, null=True)
    state = models.CharField(max_length=50, blank=True, null=True)
    country = models.CharField(max_length=50, default='India', blank=True, null=True)
    postal_code = models.CharField(max_length=20, blank=True, null=True)
    native_place = models.CharField(max_length=200, blank=True, null=True)
    # native_postal_code = models.CharField(max_length=20, blank=True, null=True)

    occupation_salutation = models.CharField(max_length=50, null=True, blank=True)
    occupation_type = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True,blank=True,related_name="occupation_type_lookup")
    occupation_name = models.CharField(max_length=200, null=True, blank=True)
    occupation_nature = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="occupation_nature_lookup")
    gst_number = models.CharField(
        max_length=15,
        blank=True,
        null=True
    )
    department = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="department_lookup")
    position = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="position_lookup")
    designation = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="designation_lookup")
    # business_type = models.ForeignKey("Lookup", null=True, blank=True,on_delete=models.SET_NULL, related_name="business_type_lookup")
    # business_nature = models.ForeignKey("Lookup", null=True, blank=True, on_delete=models.SET_NULL, related_name="business_nature_lookup")
    # org_name = models.CharField(max_length=200, null=True, blank=True)
    # org_type = models.ForeignKey("Lookup", null=True, blank=True, on_delete=models.SET_NULL, related_name="org_type_lookup")
    # nature_of_service = models.ForeignKey("Lookup",null=True,blank=True,on_delete=models.SET_NULL,related_name="nature_of_service_lookup")
    
    id_type = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="id_type_lookup")
    id_number = models.CharField(max_length=20, blank=True, null=True)
    id_proof_image = models.ImageField(upload_to='id_proofs/', blank=True, null=True)
    pan_number = models.CharField(max_length=20, blank=True, null=True, db_index=True)
    pan_card_image = models.ImageField(upload_to='pan_cards/', blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="donor_created_by")
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="donor_updated_by")
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
    def __str__(self):
        return f"{self.first_name} {self.last_name}"

class LookupType(models.Model):
    type_name = models.CharField(max_length=100, unique=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='lookup_type_created')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='lookup_type_updated')
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")

    @property
    def formatted_id(self):
        return f"{self.id:03d}"   

    def __str__(self):
        return f"{self.formatted_id} - {self.type_name}"

class Lookup(models.Model):
    lookup_name = models.CharField(max_length=100, unique=True)
    lookup_type = models.ForeignKey(LookupType,on_delete=models.CASCADE,related_name="lookups")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="lookup_created")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="lookup_updated")
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")
    @property
    def formatted_id(self):
        return f"{self.id:03d}"

    def __str__(self):
        return f"{self.lookup_name} ({self.lookup_type.type_name})"

from .models import DonorVolunteer 
class DonationOwner(models.Model):
    PAYMENT_METHOD_CHOICES = [
        ('Cash', 'Cash'),
        ('Online', 'Online'),
        ('Cheque', 'Cheque'),
        ('UPI', 'UPI'),
    ]
    id = models.AutoField(primary_key=True)
    owner_name = models.ForeignKey(DonorVolunteer,on_delete=models.CASCADE,limit_choices_to={'person_type': 'Donor-Box-Owner'},related_name='donation_owners')
    donation_box = models.ForeignKey('DonationBox',on_delete=models.CASCADE,related_name='donation_owners',to_field='donation_id',db_column='donation_id')
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="donation_owner_created_by")
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="donation_owner_updated_by")
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")
    def __str__(self):
        return f"{self.owner_name.first_name} {self.owner_name.last_name} - ₹{self.amount} ({self.donation_box.donation_id})"

class ReceiptSequence(models.Model):
    year = models.PositiveIntegerField(unique=True)
    last_number = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"{self.year} → {self.last_number}"

from django.dispatch import receiver

class Donation(models.Model):
    donor = models.ForeignKey('DonorVolunteer',on_delete=models.CASCADE,limit_choices_to={'person_type': 'Donor'},related_name='donations')
    display_name = models.CharField(max_length=100, blank=True, null=True)
    donation_date = models.DateField(default=timezone.now, db_index=True)
    donation_category = models.ForeignKey(Lookup,on_delete=models.SET_NULL,null=True,related_name='donation_categories')
    donation_sub_category = models.ForeignKey(Lookup,on_delete=models.SET_NULL,null=True,related_name='donation_sub_categories')
    payment_method = models.ForeignKey(Lookup,on_delete=models.SET_NULL,null=True,related_name='donation_payment_methods')
    payment_status = models.ForeignKey(Lookup,on_delete=models.SET_NULL,null=True,related_name='payment_statuses')
    transaction_id = models.CharField(max_length=50, blank=True, null=True)
    receipt_id = models.CharField(max_length=20,unique=True,blank=True,null=True)    
    place_of_donation = models.CharField(max_length=200, blank=True, null=True)
    check_no = models.CharField(max_length=50, blank=True, null=True)
    donation_received_by = models.CharField(max_length=150, blank=True, null=True)
    reference_name = models.CharField(max_length=150, blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    donation_amount_declared = models.DecimalField(max_digits=12, decimal_places=2, blank=True, null=True)
    donation_amount_paid = models.DecimalField(max_digits=12, decimal_places=2, blank=True, null=True)
    name_of_bank = models.CharField(max_length=100,null=True,blank=True,verbose_name="Bank Name")
    branch = models.CharField(max_length=100,null=True,blank=True,verbose_name="Branch")
    created_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,related_name='donation_created')
    updated_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,related_name='donation_updated')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True) 
    updated_at = models.DateTimeField(auto_now=True)    
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")  
    verified = models.BooleanField(default=False)
    verified_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="verified_donations")
    verified_at = models.DateTimeField(null=True, blank=True)
    donation_mandate = models.ForeignKey('DonationMandate', on_delete=models.SET_NULL, null=True, blank=True, related_name='donations')
    def __str__(self):
        return f"Donation {self.id}"

class DonationPaymentBox(models.Model):
    id = models.AutoField(primary_key=True)
    receipt_id = models.CharField(max_length=20,unique=True,blank=True, null=True)

    donor_type = models.CharField(
        max_length=20,
        default='Danpeti Owner',
        choices=[('Donor', 'Donor'), ('Danpeti Owner', 'Danpeti Owner')],
        verbose_name="Type"
    )
    first_name = models.CharField(max_length=100, blank=True, null=True, verbose_name="First Name")
    middle_name = models.CharField(max_length=100, blank=True, null=True, verbose_name="Middle Name")
    last_name = models.CharField(max_length=100, blank=True, null=True, verbose_name="Last Name")
    mobile_number = models.CharField(max_length=20, blank=True, null=True, verbose_name="Mobile Number")
    pan_number = models.CharField(max_length=20, blank=True, null=True, verbose_name="PAN Number")
    want_80g = models.BooleanField(default=False, verbose_name="80G Benefit")

    owner = models.ForeignKey(
        DonorVolunteer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='donation_payments'
    )    
    donation_box = models.ForeignKey('DonationBox', on_delete=models.CASCADE, related_name='payment')
    address = models.CharField(max_length=255, blank=True, null=True)
    opened_by = models.ForeignKey('heart_charity.DonorVolunteer',related_name='opened_payments',on_delete=models.SET_NULL,null=True,blank=True)
    opened_by_employee = models.ForeignKey('Employee', related_name='opened_donation_payments', on_delete=models.SET_NULL, null=True, blank=True)
    received_by = models.ForeignKey('heart_charity.DonorVolunteer',related_name='received_payments',on_delete=models.SET_NULL,null=True,blank=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_mode = models.ForeignKey(Lookup,on_delete=models.SET_NULL,null=True,related_name='payment_modes_box')
    date_time = models.DateTimeField(default=timezone.now, db_index=True)
    i_witness = models.CharField(max_length=100, blank=True, null=True)
    name_of_bank = models.CharField(max_length=100,null=True,blank=True,verbose_name="Bank Name")
    branch = models.CharField(max_length=100,null=True,blank=True,verbose_name="Branch")
    transaction_id = models.CharField(max_length=100,null=True,blank=True,verbose_name="Transaction ID")
    razorpay_order_id = models.CharField(max_length=100, null=True, blank=True, verbose_name="Razorpay Order ID")
    payment_status = models.CharField(
        max_length=20,
        default='Pending',
        choices=[('Pending', 'Pending'), ('Paid', 'Paid'), ('Failed', 'Failed')],
        verbose_name="Payment Status"
    )
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_donation_payments')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='updated_donation_payments')
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    verified = models.BooleanField(default=False)
    verified_by = models.ForeignKey(User, on_delete=models.SET_NULL,null=True, blank=True,related_name='verified_donation_payments')
    verified_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")

    @property
    def collector_display_name(self):
        if self.opened_by_employee:
            name = f"{self.opened_by_employee.first_name or ''} {self.opened_by_employee.last_name or ''}".strip()
            if name:
                return name
        if self.opened_by:
            name = f"{self.opened_by.first_name or ''} {self.opened_by.last_name or ''}".strip()
            if name:
                return name
        if self.donation_box:
            box_collector = self.donation_box.collector_display_name
            if box_collector:
                return box_collector
        if self.verified_by:
            return str(self.verified_by)
        return ""

    def __str__(self):
        return f"{self.donation_box} - ₹{self.amount} by {self.owner}"  

class Donation_Hist(models.Model):
    hist_id = models.AutoField(primary_key=True)
    donation = models.ForeignKey('Donation',on_delete=models.CASCADE,related_name='history' )
    donor = models.ForeignKey(DonorVolunteer, on_delete=models.SET_NULL, null=True)
    donation_date = models.DateField(null=True)
    donation_category = models.ForeignKey(Lookup, on_delete=models.SET_NULL, null=True, related_name='+')
    donation_sub_category = models.ForeignKey(Lookup, on_delete=models.SET_NULL, null=True, related_name='+')
    payment_method = models.ForeignKey(Lookup, on_delete=models.SET_NULL, null=True, related_name='+')
    payment_status = models.ForeignKey(Lookup, on_delete=models.SET_NULL, null=True, related_name='+')
    transaction_id = models.CharField(max_length=50, null=True, blank=True)
    receipt_id = models.CharField(max_length=50, null=True, blank=True)
    place_of_donation = models.CharField(max_length=200, null=True, blank=True)
    check_no = models.CharField(max_length=50, null=True, blank=True)
    donation_received_by = models.CharField(max_length=150, null=True, blank=True)
    reference_name = models.CharField(max_length=150, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    donation_amount_declared = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    donation_amount_paid = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(null=True)
    updated_at = models.DateTimeField(null=True)
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    action = models.CharField(max_length=20)
    action_at = models.DateTimeField(auto_now_add=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")
    def __str__(self):
        return f"History of Donation {self.donation_id} - {self.action}"

class DonationPaymentBox_Hist(models.Model):
    id = models.AutoField(primary_key=True)
    payment = models.ForeignKey('DonationPaymentBox', on_delete=models.CASCADE, related_name='history')
    donor_type = models.CharField(max_length=20, blank=True, null=True)
    first_name = models.CharField(max_length=100, blank=True, null=True)
    middle_name = models.CharField(max_length=100, blank=True, null=True)
    last_name = models.CharField(max_length=100, blank=True, null=True)
    mobile_number = models.CharField(max_length=20, blank=True, null=True)
    pan_number = models.CharField(max_length=20, blank=True, null=True)
    want_80g = models.BooleanField(default=False)
    owner = models.ForeignKey('DonorVolunteer',on_delete=models.SET_NULL, null=True,blank=True,related_name='donation_payment_history')
    donation_box = models.ForeignKey('DonationBox', on_delete=models.SET_NULL, null=True, blank=True)
    address = models.CharField(max_length=255, blank=True, null=True)
    opened_by = models.ForeignKey('heart_charity.DonorVolunteer', on_delete=models.SET_NULL,null=True,blank=True,related_name='+')
    received_by = models.ForeignKey('heart_charity.DonorVolunteer',on_delete=models.SET_NULL,null=True,blank=True, related_name='+')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_mode = models.CharField(max_length=100, null=True, blank=True)   
    date_time = models.DateTimeField(null=True, blank=True)
    i_witness = models.CharField(max_length=100, blank=True, null=True)
    transaction_id = models.CharField(max_length=100, null=True, blank=True)
    razorpay_order_id = models.CharField(max_length=100, null=True, blank=True)
    payment_status = models.CharField(max_length=20, null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(null=True, blank=True)
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")
    mobile_number = models.CharField(max_length=20, blank=True, null=True)
    action = models.CharField(max_length=20)
    action_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "DonationPaymentBox_Hist"

    def __str__(self):
        return f"History for Payment {self.payment.id} ({self.action})"

class UserRole_Hist(models.Model):
    hist_id = models.AutoField(primary_key=True)
    user_role = models.ForeignKey('UserRole',on_delete=models.CASCADE,related_name="history")
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    role = models.ForeignKey(UserModuleAccess, on_delete=models.SET_NULL, null=True, blank=True)
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    created_date = models.DateTimeField(null=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='+')
    updated_date = models.DateTimeField(null=True)
    deleted_by = models.ForeignKey(User,on_delete=models.SET_NULL,null=True,blank=True,related_name="%(class)s_deleted_by")
    action = models.CharField(max_length=20)
    action_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"History of UserRole {self.user_role_id} - {self.action}"

class OwnerDetail(models.Model):
    # Business Details (from user specification)
    business_name = models.CharField(max_length=200, blank=True, null=True, db_index=True)
    gst_number = models.CharField(max_length=30, blank=True, null=True, db_index=True)

    # Address Details
    address_line_1 = models.CharField(max_length=255, blank=True, null=True)
    address_line_2 = models.CharField(max_length=255, blank=True, null=True)
    area = models.CharField(max_length=100, blank=True, null=True)
    zone = models.CharField(max_length=100, blank=True, null=True)
    city = models.CharField(max_length=100, blank=True, null=True)
    state = models.CharField(max_length=100, blank=True, null=True)
    country = models.CharField(max_length=100, default='India', blank=True, null=True)
    postal_code = models.CharField(max_length=20, blank=True, null=True)

    # Personal Details (matches DonorVolunteer structure)
    salutation = models.CharField(max_length=20, blank=True, null=True)
    first_name = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    middle_name = models.CharField(max_length=100, blank=True, null=True)
    last_name = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    gender = models.CharField(max_length=10, blank=True, null=True)
    blood_group = models.CharField(max_length=5, blank=True, null=True)
    contact_number = models.CharField(max_length=20, blank=True, null=True, db_index=True)
    whatsapp_number = models.CharField(max_length=20, blank=True, null=True)
    email = models.EmailField(null=True, blank=True)
    date_of_birth = models.DateField(blank=True, null=True)
    age = models.IntegerField(blank=True, null=True)
    native_place = models.CharField(max_length=200, blank=True, null=True)

    id_type = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="owner_id_type_lookup")
    id_number = models.CharField(max_length=30, blank=True, null=True)
    id_proof_image = models.ImageField(upload_to='id_proofs/', blank=True, null=True)
    pan_number = models.CharField(max_length=20, blank=True, null=True, db_index=True)
    pan_card_image = models.ImageField(upload_to='pan_cards/', blank=True, null=True)

    # Audit & Soft Delete
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="owner_detail_created_by")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="owner_detail_updated_by")
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="%(class)s_deleted_by")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['gst_number'],
                condition=models.Q(is_deleted=False, gst_number__isnull=False) & ~models.Q(gst_number=''),
                name='unique_active_ownerdetail_gst_number',
            )
        ]

    def save(self, *args, **kwargs):
        if self.gst_number is not None:
            normalized_gst = self.gst_number.strip().upper()
            self.gst_number = normalized_gst or None
        super().save(*args, **kwargs)

    def __str__(self):
        full_name = f"{self.first_name or ''} {self.last_name or ''}".strip()
        if self.business_name and full_name:
            return f"{self.business_name} ({full_name})"
        return self.business_name or full_name or f"Owner #{self.id}"

class Employee(models.Model):
    BLOOD_GROUP_CHOICES = [
        ('A+', 'A+'), ('A-', 'A-'),
        ('B+', 'B+'), ('B-', 'B-'),
        ('AB+', 'AB+'), ('AB-', 'AB-'),
        ('O+', 'O+'), ('O-', 'O-'),
    ]

    salutation = models.CharField(max_length=20, blank=True, null=True)
    first_name = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    middle_name = models.CharField(max_length=100, blank=True, null=True)
    last_name = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    gender = models.CharField(max_length=10, blank=True, null=True)
    blood_group = models.CharField(max_length=5, choices=BLOOD_GROUP_CHOICES, blank=True, null=True)
    contact_number = models.CharField(max_length=20, blank=True, null=True, db_index=True)
    whatsapp_number = models.CharField(max_length=20, blank=True, null=True)
    email = models.EmailField(null=True, blank=True)
    date_of_birth = models.DateField(blank=True, null=True)
    age = models.IntegerField(blank=True, null=True)
    
    address = models.CharField(max_length=255, blank=True, null=True)
    area = models.CharField(max_length=100, blank=True, null=True)
    city = models.CharField(max_length=50, blank=True, null=True)
    state = models.CharField(max_length=50, blank=True, null=True)
    country = models.CharField(max_length=50, default='India', blank=True, null=True)
    postal_code = models.CharField(max_length=20, blank=True, null=True)
    native_place = models.CharField(max_length=200, blank=True, null=True)

    department = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="emp_department_lookup")
    position = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="emp_position_lookup")
    designation = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="emp_designation_lookup")

    id_type = models.ForeignKey("Lookup", on_delete=models.SET_NULL, null=True, blank=True, related_name="emp_id_type_lookup")
    id_number = models.CharField(max_length=20, blank=True, null=True)
    id_proof_image = models.ImageField(upload_to='emp_id_proofs/', blank=True, null=True)
    pan_number = models.CharField(max_length=20, blank=True, null=True, db_index=True)
    pan_card_image = models.ImageField(upload_to='emp_pan_cards/', blank=True, null=True)
    
    # Audit & Soft Delete
    is_deleted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, related_name='emp_created_by', on_delete=models.SET_NULL, null=True, blank=True)
    updated_by = models.ForeignKey(User, related_name='emp_updated_by', on_delete=models.SET_NULL, null=True, blank=True)
    deleted_by = models.ForeignKey(User, related_name='emp_deleted_by', on_delete=models.SET_NULL, null=True, blank=True)

    def __str__(self):
        return f"{self.first_name or ''} {self.last_name or ''}".strip()


# ==============================================================================
# WhatsApp OTP Authentication Model
# ==============================================================================
class WhatsAppOTP(models.Model):
    """
    Stores cryptographically salted hashes of login OTPs for 11za WhatsApp verification.
    Security protections:
    - 6-digit dynamic OTP stored strictly as a salted SHA-256 hash.
    - 5-minute time-to-live (expires_at).
    - Single-use only (is_used=True once verified).
    - Rate-limiting (max 3 verification attempts).
    - Invalidation on new OTP generation.
    """
    mobile = models.CharField(max_length=20, db_index=True)
    otp_hash = models.CharField(max_length=128)
    otp_salt = models.CharField(max_length=32)
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='whatsapp_otps')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    is_used = models.BooleanField(default=False, db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=3)
    last_sent_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['mobile', 'is_used', 'expires_at']),
        ]

    def __str__(self):
        return f"WhatsAppOTP({self.mobile}, used={self.is_used})"

# ==============================================================================
# WhatsApp Donation Receipt Tracking Model
# ==============================================================================
class DonationWhatsAppReceipt(models.Model):
    """
    Tracks WhatsApp donation receipt delivery status, PDF attachments, and 11za responses.
    Prevents duplicate deliveries, maintains delivery logs, and supports controlled retries.
    """
    STATUS_CHOICES = [
        ('PENDING', 'Pending'),
        ('SENT', 'Sent'),
        ('FAILED', 'Failed'),
    ]

    receipt_id = models.CharField(max_length=50, unique=True, db_index=True)
    donation = models.ForeignKey(Donation, on_delete=models.SET_NULL, null=True, blank=True, related_name='whatsapp_receipts')
    donation_payment_box = models.ForeignKey(DonationPaymentBox, on_delete=models.SET_NULL, null=True, blank=True, related_name='whatsapp_receipts')
    recipient_phone = models.CharField(max_length=20, db_index=True)
    donor_name = models.CharField(max_length=150)
    amount = models.CharField(max_length=50)
    donation_date = models.CharField(max_length=50)
    gcs_path = models.CharField(max_length=255, blank=True, null=True)
    document_url = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING', db_index=True)
    message_id = models.CharField(max_length=100, blank=True, null=True)
    error_message = models.TextField(blank=True, null=True)
    response_payload = models.JSONField(null=True, blank=True)
    retry_count = models.PositiveIntegerField(default=0)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['receipt_id', 'status']),
            models.Index(fields=['recipient_phone', 'status']),
        ]

    def __str__(self):
        return f"DonationWhatsAppReceipt({self.receipt_id}, {self.recipient_phone}, status={self.status})"


class RazorpaySubscriptionPlan(models.Model):
    razorpay_key_id = models.CharField(max_length=100, db_index=True)
    amount_paise = models.PositiveIntegerField(db_index=True)
    plan_id = models.CharField(max_length=100, unique=True)
    period = models.CharField(max_length=20, default='monthly')
    interval = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('razorpay_key_id', 'amount_paise', 'period', 'interval')

    def __str__(self):
        return f"Plan {self.plan_id} (₹{self.amount_paise / 100:.2f}/{self.period})"


class DonationMandate(models.Model):
    STATUS_CHOICES = [
        ('created', 'Created'),
        ('authorization_pending', 'Authorization Pending'),
        ('authenticated', 'Authenticated'),
        ('active', 'Active'),
        ('pending', 'Pending'),
        ('failed', 'Failed'),
        ('halted', 'Halted'),
        ('paused', 'Paused'),
        ('cancelled', 'Cancelled'),
        ('completed', 'Completed'),
        ('expired', 'Expired'),
    ]
    AUTH_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('authenticated', 'Authenticated'),
        ('failed', 'Failed'),
    ]

    donor = models.ForeignKey('DonorVolunteer', on_delete=models.CASCADE, related_name='mandates')
    scheme_name = models.CharField(max_length=150, default='SETUP e-ACH')
    purpose_category = models.CharField(max_length=120, blank=True, null=True)
    plan_id = models.CharField(max_length=100, blank=True, null=True)
    razorpay_customer_id = models.CharField(max_length=120, blank=True, null=True, db_index=True)
    registration_link_id = models.CharField(max_length=120, blank=True, null=True, db_index=True)
    razorpay_order_id = models.CharField(max_length=120, blank=True, null=True, db_index=True)
    subscription_id = models.CharField(max_length=100, unique=True, db_index=True)
    mandate_id = models.CharField(max_length=120, blank=True, null=True, db_index=True)
    payment_method_type = models.CharField(max_length=40, blank=True, null=True)
    razorpay_payment_id = models.CharField(max_length=100, blank=True, null=True)
    razorpay_signature = models.CharField(max_length=255, blank=True, null=True)
    monthly_amount = models.DecimalField(max_digits=12, decimal_places=2)
    max_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    frequency = models.CharField(max_length=20, default='monthly')
    duration_months = models.PositiveIntegerField(default=12)
    donation_day = models.PositiveIntegerField(default=5)
    start_at = models.DateTimeField(null=True, blank=True)
    end_at = models.DateTimeField(null=True, blank=True)
    next_debit_at = models.DateTimeField(null=True, blank=True)
    reference = models.TextField(blank=True, null=True)
    name_on_receipt = models.CharField(max_length=255, blank=True, null=True)
    aadhaar_number = models.CharField(max_length=20, blank=True, null=True)
    want_80g = models.BooleanField(default=False)
    place_of_donation = models.CharField(max_length=200, blank=True, null=True)
    authorization_status = models.CharField(max_length=30, choices=AUTH_STATUS_CHOICES, default='pending', db_index=True)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='created', db_index=True)
    paid_count = models.PositiveIntegerField(default=0)
    remaining_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    short_url = models.URLField(max_length=500, blank=True, null=True)
    last_error_code = models.CharField(max_length=100, blank=True, null=True)
    last_error_description = models.TextField(blank=True, null=True)
    paused_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_mandates')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @property
    def is_pause_resume_supported(self):
        return (self.payment_method_type or '').strip().lower() in {'upi', 'card'}

    def __str__(self):
        return f"Mandate {self.subscription_id} - {self.donor} (₹{self.monthly_amount}/mo, {self.status})"


class DonationMandateInstallment(models.Model):
    """Tracks every recurring debit / payment attempt associated with a DonationMandate."""

    STATUS_CHOICES = [
        ('created', 'Created'),
        ('authorized', 'Authorized'),
        ('captured', 'Captured'),
        ('failed', 'Failed'),
        ('refunded', 'Refunded'),
    ]

    mandate = models.ForeignKey(DonationMandate, on_delete=models.CASCADE, related_name='installments')
    donor = models.ForeignKey('DonorVolunteer', on_delete=models.PROTECT, related_name='mandate_installments')
    donation = models.OneToOneField(
        'Donation', on_delete=models.SET_NULL, null=True, blank=True, related_name='mandate_installment'
    )
    installment_number = models.PositiveIntegerField(default=1)
    subscription_id = models.CharField(max_length=120, blank=True, null=True, db_index=True)
    razorpay_payment_id = models.CharField(max_length=120, unique=True, db_index=True)
    razorpay_invoice_id = models.CharField(max_length=120, blank=True, null=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=10, default='INR')
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='created', db_index=True)
    payment_method = models.CharField(max_length=40, blank=True, null=True)
    failure_code = models.CharField(max_length=100, blank=True, null=True)
    failure_reason = models.TextField(blank=True, null=True)
    receipt_number = models.CharField(max_length=50, blank=True, null=True, db_index=True)
    scheduled_debit_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    webhook_event_id = models.CharField(max_length=150, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Installment #{self.installment_number} ({self.razorpay_payment_id}) - {self.status}"


class RazorpayWebhookEvent(models.Model):
    """Idempotent audit log of verified Razorpay webhook deliveries (never stores secrets)."""

    STATUS_CHOICES = [
        ('processed', 'Processed'),
        ('ignored', 'Ignored'),
        ('failed', 'Failed'),
    ]

    event_id = models.CharField(max_length=180, unique=True, db_index=True)
    event_type = models.CharField(max_length=80, db_index=True)
    subscription_id = models.CharField(max_length=120, blank=True, null=True, db_index=True)
    razorpay_payment_id = models.CharField(max_length=120, blank=True, null=True, db_index=True)
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='processed')
    payload_summary = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True, null=True)
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-received_at']

    def __str__(self):
        return f"Webhook {self.event_type} ({self.event_id}) [{self.status}]"
