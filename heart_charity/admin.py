from django.contrib import admin
from .models import (
    DonationBox,
    Employee,
    OwnerDetail,
    Donation,
    DonorVolunteer,
    Lookup,
    LookupType,
    DonationMandate,
    DonationMandateInstallment,
    RazorpaySubscriptionPlan,
    RazorpayWebhookEvent,
)


@admin.register(DonationBox)
class DonationBoxAdmin(admin.ModelAdmin):
    list_display = (
        'donation_id',
        'key_id',
        'box_size',
        'status',
        'get_collector_name',
        'get_owner_name',
        'box_percentage',
        'created_at',
        'is_deleted',
    )
    list_filter = ('status', 'box_size', 'is_deleted')
    search_fields = (
        'donation_id',
        'key_id',
        'old_box_id',
        'box_owner',
        'collector__first_name',
        'collector__last_name',
        'owner_detail__business_name',
        'owner_detail__first_name',
        'owner_detail__last_name',
    )
    raw_id_fields = ('collector', 'owner_detail', 'created_by', 'updated_by', 'deleted_by', 'uploaded_by')

    @admin.display(description='Collector')
    def get_collector_name(self, obj):
        if obj.collector:
            return f"{obj.collector.first_name or ''} {obj.collector.last_name or ''}".strip()
        return obj.box_owner or '—'

    @admin.display(description='Box Owner')
    def get_owner_name(self, obj):
        if obj.owner_detail:
            return str(obj.owner_detail)
        return '—'


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ('id', 'first_name', 'last_name', 'department', 'designation', 'contact_number', 'is_deleted')
    search_fields = ('first_name', 'last_name', 'contact_number', 'email', 'pan_number')
    list_filter = ('is_deleted', 'department', 'designation')


@admin.register(OwnerDetail)
class OwnerDetailAdmin(admin.ModelAdmin):
    list_display = ('id', 'business_name', 'first_name', 'last_name', 'contact_number', 'is_deleted')
    search_fields = ('business_name', 'first_name', 'last_name', 'contact_number', 'pan_number')
    list_filter = ('is_deleted', 'city', 'state')


@admin.register(RazorpaySubscriptionPlan)
class RazorpaySubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ('plan_id', 'amount_paise', 'period', 'interval', 'razorpay_key_id', 'created_at')
    search_fields = ('plan_id', 'razorpay_key_id')


@admin.register(DonationMandate)
class DonationMandateAdmin(admin.ModelAdmin):
    list_display = (
        'subscription_id',
        'donor',
        'monthly_amount',
        'duration_months',
        'donation_day',
        'authorization_status',
        'status',
        'paid_count',
        'remaining_count',
        'failed_count',
        'start_at',
        'next_debit_at',
        'created_at',
    )
    list_filter = ('status', 'authorization_status', 'duration_months', 'donation_day', 'want_80g', 'payment_method_type')
    search_fields = (
        'subscription_id',
        'plan_id',
        'razorpay_customer_id',
        'mandate_id',
        'razorpay_payment_id',
        'donor__first_name',
        'donor__last_name',
        'donor__contact_number',
        'donor__email',
    )
    raw_id_fields = ('donor', 'created_by')


@admin.register(DonationMandateInstallment)
class DonationMandateInstallmentAdmin(admin.ModelAdmin):
    list_display = (
        'installment_number',
        'mandate',
        'subscription_id',
        'donor',
        'razorpay_payment_id',
        'receipt_number',
        'amount',
        'status',
        'payment_method',
        'scheduled_debit_at',
        'paid_at',
        'created_at',
    )
    list_filter = ('status', 'payment_method')
    search_fields = (
        'razorpay_payment_id',
        'razorpay_invoice_id',
        'subscription_id',
        'receipt_number',
        'mandate__subscription_id',
        'donor__first_name',
        'donor__last_name',
    )
    raw_id_fields = ('mandate', 'donor', 'donation')


@admin.register(RazorpayWebhookEvent)
class RazorpayWebhookEventAdmin(admin.ModelAdmin):
    list_display = ('event_type', 'event_id', 'subscription_id', 'razorpay_payment_id', 'status', 'received_at')
    list_filter = ('status', 'event_type')
    search_fields = ('event_id', 'event_type', 'subscription_id', 'razorpay_payment_id')
    readonly_fields = ('received_at',)
