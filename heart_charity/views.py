import logging
import re
logger = logging.getLogger(__name__)
import hashlib
import secrets
import datetime
from django.http import JsonResponse
from .models import WhatsAppOTP
from .whatsapp_service import send_login_otp_whatsapp, normalize_phone_10_digits

from django.forms import ValidationError
from django.contrib.auth.decorators import login_required
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from django.contrib.auth import authenticate, login, logout
import random
from django.shortcuts import get_object_or_404
from requests import request
from .models import DonationBox, DonationPaymentBox, User ,Donation
from heart_charity.models import LookupType,Lookup,UserModuleAccess,Module,UserRole,User, DonationOwner, DonorVolunteer, OwnerDetail, Employee
from django.conf import settings
from django.contrib import messages
import csv
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.db.models import Q, Value, CharField
from django.db.models.functions import Concat, Cast
from datetime import datetime, date
import json
from .utils import generate_receipt_id, generate_ach_receipt_id
from django.shortcuts import render, redirect


def home(req):
    if req.user.is_authenticated:
        return redirect('welcome')
    return render(req, 'home.html')

def signin_view(request):
    # If the user is already authenticated (e.g., via Google OAuth), send them to the dashboard.
    if request.user.is_authenticated:
        return redirect('welcome')
    return render(request, 'signin.html', {"errmsg": ""})

def access_control(request):
    modules = Module.objects.all()
    if request.method == "POST":
        role_name = request.POST.get("role_name")
        role_desc = request.POST.get("roleDescription")
        selected_modules = request.POST.getlist("selected_modules")
        # Fallback to single selected_module just in case
        if not selected_modules:
            single_module = request.POST.get("selected_module")
            if single_module:
                selected_modules = [single_module]

        can_access = bool(request.POST.get("access_permission"))
        can_add = bool(request.POST.get("add_permission"))
        can_edit = bool(request.POST.get("edit_permission"))
        can_delete = bool(request.POST.get("delete_permission"))
        can_view = bool(request.POST.get("view_permission"))

        if not role_name:
            messages.error(request, "Role name is required.")
            return redirect("access_control")
        if not selected_modules:
            messages.error(request, "Select at least one module.")
            return redirect("access_control")

        for module_id in selected_modules:
            try:
                module = Module.objects.get(id=module_id)
                role_obj, created = UserModuleAccess.objects.get_or_create(name=role_name, module=module)
                role_obj.description = role_desc
                role_obj.can_access = can_access
                role_obj.can_add = can_add
                role_obj.can_edit = can_edit
                role_obj.can_delete = can_delete
                role_obj.can_view = can_view
                if request.user.is_authenticated:
                    if created:
                        role_obj.created_by = request.user
                    role_obj.updated_by = request.user
                role_obj.save()
            except Module.DoesNotExist:
                continue

        messages.success(request, "Role & Permissions saved successfully!")
        return redirect("access_control")
    return render(request, "access_control.html", {
        "modules": modules,
    })

from django.db.models import Q
from django.utils.timezone import now
from django.utils import timezone
def show_lookup_data(request):
    lookup_types = LookupType.objects.filter(is_deleted=False).order_by("-updated_at", "-id")
    lookups = Lookup.objects.select_related("lookup_type").filter(is_deleted=False).order_by("-updated_at", "-id")

    return render(request, "lookup_display.html", {
        "lookup_types": lookup_types,
        "lookups": lookups
    })
from django.core.paginator import Paginator as DjangoPaginator
import hashlib
import time

_counts_cache = {}

class FastPaginator(DjangoPaginator):
    def __init__(self, object_list, per_page, orphans=0, allow_empty_first_page=True, ttl=10):
        self.ttl = ttl
        super().__init__(object_list, per_page, orphans, allow_empty_first_page)

    @property
    def count(self):
        c = getattr(self, '_count', None)
        if c is None:
            try:
                # Generate unique key based on SQL query
                sql = str(self.object_list.query)
                cache_key = hashlib.md5(sql.encode('utf-8')).hexdigest()
                now = time.time()
                cached_val, expiry = _counts_cache.get(cache_key, (None, 0))
                if cached_val is not None and now < expiry:
                    self._count = cached_val
                else:
                    self._count = self.object_list.count()
                    _counts_cache[cache_key] = (self._count, now + self.ttl)
            except Exception:
                # Fallback to default behavior if query cannot be stringified
                self._count = self.object_list.count()
            c = self._count
        return c

Paginator = FastPaginator

def get_page_size(request, prefix):
    size = request.GET.get(f'{prefix}_page_size') or request.GET.get('page_size')
    try:
        size = int(size)
        if size in [10, 25, 50, 75, 100]:
            return size
    except (ValueError, TypeError):
        pass
    return 10

from .helpers import get_user_permissions

def apply_column_filters(queryset, request, prefix, mapping):
    for key, fields in mapping.items():
        param_name = f"{prefix}_col_{key}"
        val = request.GET.get(param_name, "").strip()
        if val:
            if isinstance(fields, list):
                q_obj = Q()
                for field in fields:
                    if field.endswith('__is_deleted') or field == 'is_deleted' or field.endswith('__is_active') or field == 'is_active' or field == 'is_superuser':
                        if val.lower() in ['yes', 'true', '1', 'active']:
                            q_obj |= Q(**{field: True})
                        elif val.lower() in ['no', 'false', '0', 'inactive']:
                            q_obj |= Q(**{field: False})
                    else:
                        q_obj |= Q(**{field + "__icontains": val})
                queryset = queryset.filter(q_obj)
            else:
                field = fields
                if field.endswith('__is_deleted') or field == 'is_deleted' or field.endswith('__is_active') or field == 'is_active' or field == 'is_superuser' or field == 'can_access' or field == 'can_add' or field == 'can_edit' or field == 'can_delete' or field == 'can_view':
                    if val.lower() in ['yes', 'true', '1', 'active']:
                        queryset = queryset.filter(**{field: True})
                    elif val.lower() in ['no', 'false', '0', 'inactive']:
                        queryset = queryset.filter(**{field: False})
                else:
                    if '__icontains' not in field and not field.endswith('__year') and not field.endswith('__month') and not field.endswith('__day'):
                        queryset = queryset.filter(**{field + "__icontains": val})
                    else:
                        queryset = queryset.filter(**{field: val})
    return queryset


def order_queryset(queryset, request, prefix, mapping, default_order='id'):
    sort_col = request.GET.get(f"{prefix}_sort")
    order = request.GET.get(f"{prefix}_order", "asc")
    
    if sort_col and sort_col in mapping:
        fields = mapping[sort_col]
        if not isinstance(fields, list):
            fields = [fields]
            
        ordering_fields = []
        for field in fields:
            if order == "desc":
                ordering_fields.append("-" + field)
            else:
                ordering_fields.append(field)
        
        secondary = default_order[0] if isinstance(default_order, (list, tuple)) else default_order
        if secondary.startswith('-'):
            secondary = secondary[1:]
        if order == "desc":
            ordering_fields.append("-" + secondary)
        else:
            ordering_fields.append(secondary)
            
        return queryset.order_by(*ordering_fields)
        
    if isinstance(default_order, (list, tuple)):
        return queryset.order_by(*default_order)
    return queryset.order_by(default_order)


donor_mapping = {
    '2': 'id',
    '3': 'person_type__lookup_name',
    '4': 'first_name',
    '5': 'middle_name',
    '6': 'last_name',
    '7': 'gender',
    '8': 'date_of_birth',
    '9': 'contact_number',
    '10': 'email',
    '11': 'donor_box__donation_id',
    '12': 'id_type__lookup_name',
    '13': 'id_number',
    '14': 'occupation_name',
    '15': 'occupation_nature__lookup_name',
    '16': 'occupation_type__lookup_name',
    '17': 'gst_number',
    '18': 'address',
    '19': 'city',
    '20': 'state',
    '21': 'country',
    '22': 'postal_code',
    '23': 'native_place',
    '24': 'created_by__username',
    '25': 'created_at',
    '26': 'updated_by__username',
    '27': 'updated_at',
    '28': 'is_deleted',
    '29': 'deleted_by__username',
    '30': 'deleted_at',
}

owner_mapping = {
    '2': 'id',
    '3': 'business_name',
    '4': 'gst_number',
    '5': 'salutation',
    '6': 'first_name',
    '7': 'middle_name',
    '8': 'last_name',
    '9': 'gender',
    '10': 'blood_group',
    '11': 'contact_number',
    '12': 'whatsapp_number',
    '13': 'email',
    '14': 'date_of_birth',
    '15': 'age',
    '16': 'native_place',
    '17': 'address_line_1',
    '18': 'address_line_2',
    '19': 'area',
    '20': 'city',
    '21': 'country',
    '22': 'state',
    '23': 'postal_code',
    '24': 'created_by__username',
    '25': 'created_at',
    '26': 'updated_by__username',
    '27': 'updated_at',
    '28': 'is_deleted',
    '29': 'deleted_by__username',
    '30': 'deleted_at',
    '31': 'is_active',
}

donation_mapping = {
    '1': 'id',
    '2': 'receipt_id',
    '3': ['donor__first_name', 'donor__last_name'],
    '4': 'donor__city',
    '5': 'donation_amount_declared',
    '6': 'donation_amount_paid',
    '7': 'donation_date',
    '8': 'donation_category__lookup_name',
    '9': 'payment_method__lookup_name',
    '10': 'transaction_id',
    '11': 'payment_status__lookup_name',
    '12': 'check_no',
    '13': 'place_of_donation',
    '14': 'description',
    '15': 'name_of_bank',
    '16': 'branch',
    '17': 'created_by__username',
    '18': 'created_at',
    '19': 'updated_by__username',
    '20': 'updated_at',
    '21': 'is_deleted',
    '22': 'deleted_by__username',
    '23': 'deleted_at',
    '24': 'verified_by__username',
}

user_mapping = {
    '1': 'userrole__role__name',
    '2': 'id',
    '3': 'username',
    '4': 'first_name',
    '5': 'last_name',
    '6': 'email',
    '7': 'is_active',
    '8': 'is_superuser',
    '9': 'date_joined',
}

roles_mapping = {
    '1': 'id',
    '2': 'module__id',
    '3': 'module__module_name',
    '4': 'description',
    '5': 'name',
    '6': 'can_access',
    '7': 'can_add',
    '8': 'can_delete',
    '9': 'can_edit',
    '10': 'can_view',
    '11': 'created_by__username',
    '12': 'created_at',
    '13': 'updated_by__username',
    '14': 'updated_at',
}

lt_mapping = {
    '1': 'id',
    '2': 'type_name',
    '3': 'created_by__username',
    '4': 'created_at',
    '5': 'updated_by__username',
    '6': 'updated_at',
    '7': 'is_deleted',
    '8': 'deleted_by__username',
    '9': 'deleted_at',
}

lu_mapping = {
    '1': 'id',
    '2': 'lookup_name',
    '3': 'lookup_type__type_name',
    '4': 'created_by__username',
    '5': 'created_at',
    '6': 'updated_by__username',
    '7': 'updated_at',
    '8': 'is_deleted',
    '9': 'deleted_by__username',
    '10': 'deleted_at',
}

payments_mapping = {
    '1': 'id',
    '2': 'receipt_id',
    '3': ['owner__first_name', 'owner__last_name'],
    '4': 'donation_box__donation_id',
    '5': 'amount',
    '6': 'payment_mode__lookup_name',
    '7': ['opened_by__first_name', 'opened_by__last_name'],
    '8': ['received_by__first_name', 'received_by__last_name'],
    '9': 'i_witness',
    '10': 'name_of_bank',
    '11': 'branch',
    '12': 'transaction_id',
    '13': 'created_by__username',
    '14': 'created_at',
    '15': 'updated_by__username',
    '16': 'updated_at',
    '17': 'deleted_by__username',
    '18': 'is_deleted',
    '19': 'deleted_at',
}

box_mapping = {
    '1': 'donation_id',
    '3': 'key_id',
    '4': 'box_size',
    '5': 'status',
    '6': 'status',
    '7': ['collector__first_name', 'collector__last_name', 'box_owner'],
    '8': [
        'owner_detail__business_name',
        'owner_detail__first_name',
        'owner_detail__last_name',
    ],
    '9': 'box_percentage',
    '10': 'created_by__username',
    '11': 'created_at',
    '12': 'updated_by__username',
    '13': 'updated_at',
    '14': 'is_deleted',
    '15': 'deleted_by__username',
    '16': 'deleted_at',
}

employee_mapping = {
    '2': 'id',
    '3': 'department__lookup_name',
    '4': 'designation__lookup_name',
    '5': 'position__lookup_name',
    '6': 'first_name',
    '7': 'middle_name',
    '8': 'last_name',
    '9': 'gender',
    '10': 'date_of_birth',
    '11': 'contact_number',
    '12': 'whatsapp_number',
    '13': 'email',
    '14': 'id_type__lookup_name',
    '15': 'id_number',
    '16': 'address',
    '17': 'city',
    '18': 'state',
    '19': 'country',
    '20': 'postal_code',
    '21': 'created_by__username',
    '22': 'created_at',
    '23': 'updated_by__username',
    '24': 'updated_at',
    '25': 'is_deleted',
    '26': 'deleted_by__username',
    '27': 'deleted_at',
}

def filter_donor_volunteer_queryset(donorvolunteer, query_str):
    if not query_str:
        return donorvolunteer
    query_str = str(query_str).strip()
    if not query_str:
        return donorvolunteer

    month_map = {
        "jan": 1, "january": 1,
        "feb": 2, "february": 2,
        "mar": 3, "march": 3,
        "apr": 4, "april": 4,
        "may": 5,
        "jun": 6, "june": 6,
        "jul": 7, "july": 7,
        "aug": 8, "august": 8,
        "sep": 9, "sept": 9, "september": 9,
        "oct": 10, "october": 10,
        "nov": 11, "november": 11,
        "dec": 12, "december": 12,
    }

    qlow = query_str.lower()
    donorvolunteer = donorvolunteer.annotate(
        id_str=Cast('id', CharField()),
        full_name=Concat('first_name', Value(' '), 'last_name'),
        full_name_mid=Concat('first_name', Value(' '), 'middle_name', Value(' '), 'last_name'),
    )

    filters = (
        Q(id_str__icontains=query_str) |
        Q(person_type__lookup_name__icontains=query_str) |
        Q(first_name__icontains=query_str) |
        Q(middle_name__icontains=query_str) |
        Q(last_name__icontains=query_str) |
        Q(full_name__icontains=query_str) |
        Q(full_name_mid__icontains=query_str) |
        Q(gender__icontains=query_str) |
        Q(blood_group__icontains=query_str) |
        Q(email__icontains=query_str) |
        Q(contact_number__icontains=query_str) |
        Q(whatsapp_number__icontains=query_str) |
        Q(donor_box__donation_id__icontains=query_str) |
        Q(donor_box__key_id__icontains=query_str) |
        Q(old_box_id__icontains=query_str) |
        Q(address__icontains=query_str) |
        Q(area__icontains=query_str) |
        Q(city__icontains=query_str) |
        Q(state__icontains=query_str) |
        Q(country__icontains=query_str) |
        Q(postal_code__icontains=query_str) |
        Q(native_place__icontains=query_str) |
        Q(id_type__lookup_name__icontains=query_str) |
        Q(id_number__icontains=query_str) |
        Q(pan_number__icontains=query_str) |
        Q(occupation_name__icontains=query_str) |
        Q(occupation_nature__lookup_name__icontains=query_str) |
        Q(occupation_type__lookup_name__icontains=query_str) |
        Q(gst_number__icontains=query_str) |
        Q(created_by__username__icontains=query_str) |
        Q(updated_by__username__icontains=query_str)
    )

    if query_str.isdigit():
        try:
            num = int(query_str)
            filters |= (
                Q(id=num) |
                Q(age=num) |
                Q(donor_box_id=num)
            )
        except ValueError:
            pass

    truthy = {"true", "yes", "active", "1"}
    falsy = {"false", "no", "inactive", "0"}
    if qlow in truthy or qlow in falsy:
        if qlow in truthy:
            filters |= Q(is_deleted=False)
        else:
            filters |= Q(is_deleted=True)

    if qlow in month_map:
        month_num = month_map[qlow]
        filters |= (
            Q(date_of_birth__month=month_num) |
            Q(created_at__month=month_num) |
            Q(updated_at__month=month_num) |
            Q(deleted_at__month=month_num)
        )

    try:
        import re
        date_parsed = False
        clean_query = re.sub(r'[-./\s]+', ' ', query_str).strip()
        for fmt in ("%d %m %Y", "%d %m %y", "%Y %m %d", "%d %b %Y", "%d %B %Y", "%d %b %y", "%d %B %y"):
            try:
                parsed = datetime.strptime(clean_query, fmt).date()
                filters |= (
                    Q(date_of_birth=parsed) |
                    Q(created_at__date=parsed) |
                    Q(updated_at__date=parsed) |
                    Q(deleted_at__date=parsed)
                )
                date_parsed = True
                break
            except ValueError:
                pass

        if not date_parsed:
            if len(query_str) == 4 and query_str.isdigit():
                y = int(query_str)
                filters |= (
                    Q(date_of_birth__year=y) |
                    Q(created_at__year=y) |
                    Q(updated_at__year=y) |
                    Q(deleted_at__year=y)
                )

            match_dd_mm = re.match(r'^(\d{1,2})[-/.](\d{1,2})$', query_str)
            if match_dd_mm:
                d = int(match_dd_mm.group(1))
                m = int(match_dd_mm.group(2))
                if 1 <= d <= 31 and 1 <= m <= 12:
                    filters |= (
                        Q(date_of_birth__day=d, date_of_birth__month=m) |
                        Q(created_at__day=d, created_at__month=m) |
                        Q(updated_at__day=d, updated_at__month=m) |
                        Q(deleted_at__day=d, deleted_at__month=m)
                    )

            match_mm_yyyy = re.match(r'^(\d{1,2})[-/.](\d{4})$', query_str)
            if match_mm_yyyy:
                m = int(match_mm_yyyy.group(1))
                y = int(match_mm_yyyy.group(2))
                if 1 <= m <= 12:
                    filters |= (
                        Q(date_of_birth__month=m, date_of_birth__year=y) |
                        Q(created_at__month=m, created_at__year=y) |
                        Q(updated_at__month=m, updated_at__year=y) |
                        Q(deleted_at__month=m, deleted_at__year=y)
                    )

            for month_name, month_num in month_map.items():
                if month_name in qlow:
                    year_match = re.search(r'\b(\d{4})\b', qlow)
                    if year_match:
                        y_val = int(year_match.group(1))
                        filters |= (
                            Q(date_of_birth__month=month_num, date_of_birth__year=y_val) |
                            Q(created_at__month=month_num, created_at__year=y_val) |
                            Q(updated_at__month=month_num, updated_at__year=y_val) |
                            Q(deleted_at__month=month_num, deleted_at__year=y_val)
                        )
                    text_to_search_day = qlow
                    if year_match:
                        text_to_search_day = qlow.replace(year_match.group(1), '')
                    day_match = re.search(r'\b(\d{1,2})\b', text_to_search_day)
                    if day_match:
                        d_val = int(day_match.group(1))
                        if 1 <= d_val <= 31:
                            filters |= (
                                Q(date_of_birth__day=d_val, date_of_birth__month=month_num) |
                                Q(created_at__day=d_val, created_at__month=month_num) |
                                Q(updated_at__day=d_val, updated_at__month=month_num) |
                                Q(deleted_at__day=d_val, deleted_at__month=month_num)
                            )
    except Exception:
        pass

    return donorvolunteer.filter(filters).distinct().order_by("-updated_at", "-id")

def get_welcome_context(request, donors=None, donations=None, roles_qs=None, users=None, lookup_types=None, lookups=None, donation_boxes=None, donation_payment=None, employees=None, owner_details=None, extra_context=None):
    user = request.user
    permissions = get_user_permissions(user)
    if user.is_superuser:
        class SuperPerm:
            can_add = True
            can_edit = True
            can_delete = True
            can_view = True
            can_access = True
        permissions = SuperPerm()

    if users is None:
        users = User.objects.all()
    users = users.select_related('userrole__role').order_by('-date_joined', '-id')

    if roles_qs is None:
        roles_qs = UserModuleAccess.objects.all()
    roles_qs = roles_qs.select_related('module', 'created_by', 'updated_by', 'deleted_by').order_by('-updated_at', '-id')

    if donations is None:
        donations = Donation.objects.all()
    donations = donations.select_related('donor', 'donation_category', 'donation_sub_category', 'payment_method', 'payment_status', 'created_by', 'updated_by', 'deleted_by', 'verified_by').order_by('-updated_at', '-id')

    donor_q = request.GET.get('q', '').strip()
    active_tab_param = request.GET.get('active_tab') or request.GET.get('tab')

    if donors is None:
        donors = DonorVolunteer.objects.all()
        if donor_q and (active_tab_param == 'Donor/Volunteer Management System' or not active_tab_param or request.path.endswith('search_donor_volunteer/')):
            donors = filter_donor_volunteer_queryset(donors, donor_q)
    elif donor_q:
        donors = filter_donor_volunteer_queryset(donors, donor_q)

    donors = donors.select_related("person_type", "donor_box", "id_type", "occupation_nature", "occupation_type", "created_by", "updated_by", "deleted_by").order_by('-updated_at', '-id')

    if owner_details is None:
        owner_details = OwnerDetail.objects.all()
    owner_details = owner_details.select_related("id_type", "created_by", "updated_by", "deleted_by").order_by('-updated_at', '-id')

    if employees is None:
        employees = Employee.objects.all()
    employees = employees.select_related("department", "position", "designation", "id_type", "created_by", "updated_by", "deleted_by").order_by('-updated_at', '-id')

    emp_q = request.GET.get('emp_q', '').strip()
    if emp_q:
        employees = employees.filter(
            Q(first_name__icontains=emp_q) |
            Q(middle_name__icontains=emp_q) |
            Q(last_name__icontains=emp_q) |
            Q(contact_number__icontains=emp_q) |
            Q(whatsapp_number__icontains=emp_q) |
            Q(email__icontains=emp_q) |
            Q(department__lookup_name__icontains=emp_q) |
            Q(designation__lookup_name__icontains=emp_q) |
            Q(position__lookup_name__icontains=emp_q) |
            Q(city__icontains=emp_q)
        )

    if lookup_types is None:
        lookup_types = LookupType.objects.all()
    lookup_types = lookup_types.select_related('created_by', 'updated_by', 'deleted_by').order_by("-updated_at", "-id")

    if lookups is None:
        lookups = Lookup.objects.all()
    lookups = lookups.select_related("lookup_type", "created_by", "updated_by", "deleted_by").order_by("-updated_at", "-id")

    if donation_boxes is None:
        donation_boxes = DonationBox.objects.all()
    donation_boxes = donation_boxes.select_related('collector', 'owner_detail', 'uploaded_by', 'created_by', 'deleted_by').order_by("-updated_at", "-id")

    if donation_payment is None:
        donation_payment = DonationPaymentBox.objects.all()
    donation_payment = donation_payment.select_related("owner", "donation_box", "opened_by", "received_by", "payment_mode", "verified_by", "created_by", "updated_by", "deleted_by").order_by("-updated_at", "-id")

    donation_owners = DonationOwner.objects.select_related('owner_name', 'donation_box').all()
    roles_qss = UserModuleAccess.objects.values_list("name", flat=True)
    clean_roles = sorted(set(roles_qss))
    role_names = roles_qs.values_list("name", flat=True).order_by().distinct()

    users = apply_column_filters(users, request, 'user', user_mapping)
    roles_qs = apply_column_filters(roles_qs, request, 'roles', roles_mapping)
    donations = apply_column_filters(donations, request, 'donation', donation_mapping)
    donors = apply_column_filters(donors, request, 'donor', donor_mapping)
    employees = apply_column_filters(employees, request, 'emp', employee_mapping)
    lookup_types = apply_column_filters(lookup_types, request, 'lt', lt_mapping)
    lookups = apply_column_filters(lookups, request, 'lu', lu_mapping)
    donation_boxes = apply_column_filters(donation_boxes, request, 'box', box_mapping)
    donation_payment = apply_column_filters(donation_payment, request, 'payments', payments_mapping)
    owner_details = apply_column_filters(owner_details, request, 'owner', owner_mapping)

    # Pagination
    donors = order_queryset(donors, request, 'donor', donor_mapping, ['-updated_at', '-id'])
    employees = order_queryset(employees, request, 'emp', employee_mapping, ['-updated_at', '-id'])
    owner_details = order_queryset(owner_details, request, 'owner', owner_mapping, ['-updated_at', '-id'])
    donations = order_queryset(donations, request, 'donation', donation_mapping, ['-updated_at', '-id'])
    users = order_queryset(users, request, 'user', user_mapping, ['-date_joined', '-id'])
    roles_qs = order_queryset(roles_qs, request, 'roles', roles_mapping, ['-updated_at', '-id'])
    lookup_types = order_queryset(lookup_types, request, 'lt', lt_mapping, ['-updated_at', '-id'])
    lookups = order_queryset(lookups, request, 'lu', lu_mapping, ['-updated_at', '-id'])
    donation_payment = order_queryset(donation_payment, request, 'payments', payments_mapping, ['-updated_at', '-id'])
    donation_boxes = order_queryset(donation_boxes, request, 'box', box_mapping, ['-updated_at', '-id'])

    donor_page_size = get_page_size(request, 'donor')
    employee_page_size = get_page_size(request, 'employee')
    owner_page_size = get_page_size(request, 'owner')
    donation_page_size = get_page_size(request, 'donation')
    user_page_size = get_page_size(request, 'user')
    roles_page_size = get_page_size(request, 'roles')
    lt_page_size = get_page_size(request, 'lt')
    lu_page_size = get_page_size(request, 'lu')
    payments_page_size = get_page_size(request, 'payments')
    box_page_size = get_page_size(request, 'box')

    page_obj = Paginator(donors, donor_page_size).get_page(request.GET.get('donor_page'))
    employee_page_obj = Paginator(employees, employee_page_size).get_page(request.GET.get('employee_page'))
    owner_page_obj = Paginator(owner_details, owner_page_size).get_page(request.GET.get('owner_page'))
    donation_page_obj = Paginator(donations, donation_page_size).get_page(request.GET.get('donation_page'))
    user_page_obj = Paginator(users, user_page_size).get_page(request.GET.get('user_page'))
    roles_page_obj = Paginator(roles_qs, roles_page_size).get_page(request.GET.get('roles_page'))
    lookup_page_obj = Paginator(lookup_types, lt_page_size).get_page(request.GET.get("lt_page"))
    lookup_table_obj = Paginator(lookups, lu_page_size).get_page(request.GET.get("lu_page"))
    payments_page_obj = Paginator(donation_payment, payments_page_size).get_page(request.GET.get("payments_page"))
    box_page_obj = Paginator(donation_boxes, box_page_size).get_page(request.GET.get("box_page"))

    icon_map = {
        "User": "bi bi-person",
        "Roles": "bi bi-shield-lock",
        "Donation Module": "bi bi-cash-coin",
        "Donation Box Module": "bi bi-box",
        "Owner Details Module": "bi bi-person-badge",
        "Donor/Volunteer Management System": "bi bi-heart",
        "Employee Management System": "bi bi-person-workspace",
        "Event Management System": "bi bi-calendar-event",
        "Timesheet System": "bi bi-clock",
        "Leave Management System": "bi bi-calendar-x",
        "Visitor Management System": "bi bi-person-badge",
        "Vendor Management System": "bi bi-truck",
        "Request Management System": "bi bi-clipboard-check",
        "Inventory Management System": "bi bi-boxes",
        "Asset Management System": "bi bi-pc-display",
        "Fleet Management System": "bi bi-truck",
        "Financial Asset Module": "bi bi-graph-up",
        "Expense Module": "bi bi-receipt",
        "Medical Module": "fa-solid fa-syringe",
        "Rehabilitation Module": "bi bi-hand-thumbs-up",
        "Adoption Module": "bi bi-people-fill",
        "Trees Module": "bi bi-tree",
        "Seeds Module": "bi bi-flower1",
    }

    context = {
        'user': user,
        'username': user.username if user.is_authenticated else "",
        'first_name': user.first_name if user.is_authenticated else "",
        'donation_payment': donation_payment,
        'permissions': permissions,  
        'donation_owners': donation_owners,
        'roles_qss': roles_qss,
        'role_names': role_names,
        'clean_roles': clean_roles,
        'page_obj': page_obj,
        'employees': employees,
        'employee_page_obj': employee_page_obj,
        'emp_q': emp_q,
        'owner_details': owner_details,
        'owner_page_obj': owner_page_obj,
        'donations': donations,
        'today': now().date(),
        'donation_page_obj': donation_page_obj,
        'user_page_obj': user_page_obj,
        'roles_page_obj': roles_page_obj,
        'lookup_types': lookup_types,
        'lookups': lookups,
        'lookup_page_obj': lookup_page_obj,
        'lookup_table_obj': lookup_table_obj,
        'showall': users.exclude(is_superuser=True),
        'donation_boxes': donation_boxes,
        'payments_page_obj': payments_page_obj,
        'box_page_obj': box_page_obj,
        'icon_map': icon_map,
        'donor_page_size': donor_page_size,
        'employee_page_size': employee_page_size,
        'owner_page_size': owner_page_size,
        'donation_page_size': donation_page_size,
        'user_page_size': user_page_size,
        'roles_page_size': roles_page_size,
        'lt_page_size': lt_page_size,
        'lu_page_size': lu_page_size,
        'payments_page_size': payments_page_size,
        'box_page_size': box_page_size,
        'page_size_options': [10, 25, 50, 75, 100],
        'query': donor_q if (active_tab_param == 'Donor/Volunteer Management System' or not active_tab_param or request.path.endswith('search_donor_volunteer/')) else '',
        'query2': donor_q if (active_tab_param == 'Donor/Volunteer Management System' or not active_tab_param or request.path.endswith('search_donor_volunteer/')) else '',
    }

    # Pass column filter parameters back to the context
    for prefix in ['lt', 'lu', 'user', 'roles', 'payments', 'donor', 'box', 'donation', 'emp', 'owner']:
        for col_idx in range(1, 36):
            param_name = f"{prefix}_col_{col_idx}"
            val = request.GET.get(param_name, "")
            if val:
                context[param_name] = val

    tab_param = request.GET.get('active_tab') or request.GET.get('tab')
    if tab_param:
        context['active_tab'] = tab_param
        if tab_param == "Donation Box Module":
            context['page_mode'] = 'box'
        elif tab_param == "Danpeti Module":
            context['page_mode'] = 'danpeti'
        elif tab_param == "Owner Details Module":
            context['page_mode'] = 'owner_details'
    elif request.GET.get('donor_page') or any(k.startswith('donor_') for k in request.GET.keys()):
        context['active_tab'] = 'Donor/Volunteer Management System'
    elif request.GET.get('employee_page') or any(k.startswith('emp_') for k in request.GET.keys()) or request.GET.get('emp_q'):
        context['active_tab'] = 'Employee Management System'
    elif request.GET.get('owner_page') or any(k.startswith('owner_') for k in request.GET.keys()) or request.GET.get('owner_query') or request.GET.get('owner_query2'):
        context['active_tab'] = 'Owner Details Module'
        context['page_mode'] = 'owner_details'
    elif request.GET.get('donation_page') or any(k.startswith('donation_') for k in request.GET.keys()) or request.GET.get('query3'):
        context['active_tab'] = 'Donation Module'
    elif request.GET.get('box_page') or any(k.startswith('box_') for k in request.GET.keys()):
        req_page_mode = request.GET.get('page_mode')
        if req_page_mode == 'danpeti':
            context['active_tab'] = 'Danpeti Module'
            context['page_mode'] = 'danpeti'
        else:
            context['active_tab'] = 'Donation Box Module'
            context['page_mode'] = 'box'
    elif request.GET.get('user_page') or any(k.startswith('user_') for k in request.GET.keys()):
        context['active_tab'] = 'user'
    elif request.GET.get('roles_page') or any(k.startswith('roles_') for k in request.GET.keys()):
        context['active_tab'] = 'roles'
    elif request.GET.get('lt_page') or any(k.startswith('lt_') for k in request.GET.keys()) or request.GET.get('lu_page') or any(k.startswith('lu_') for k in request.GET.keys()) or request.GET.get('lookup_query') or request.GET.get('sub_lookup_query'):
        context['active_tab'] = 'MDM'

    if user.is_authenticated and user.is_superuser:
        all_modules = Module.objects.all().values_list('module_name', flat=True)
        context['allowed_modules'] = list(all_modules)
    elif user.is_authenticated:
        user_role = UserRole.objects.filter(user=user).select_related('role').first()
        if user_role and user_role.role:
            allowed_modules = (
                UserModuleAccess.objects.filter(
                    name=user_role.role.name,
                    can_access=True
                ).select_related('module')
                .values_list('module__module_name', flat=True)
            )
            context['allowed_modules'] = list(allowed_modules)
        else:
            context['allowed_modules'] = []
            messages.warning(request, "⚠️ No role assigned. Contact admin.")
    else:
        context['allowed_modules'] = []

    if extra_context:
        context.update(extra_context)

    # Force active_tab to the one explicitly requested in GET (if any)
    # This prevents search views from trapping users in their own tabs
    req_tab = request.GET.get('active_tab') or request.GET.get('tab')
    if req_tab:
        context['active_tab'] = req_tab
        if req_tab == "Donation Box Module":
            context['page_mode'] = 'box'
        elif req_tab == "Danpeti Module":
            context['page_mode'] = 'danpeti'
        elif req_tab == "Owner Details Module":
            context['page_mode'] = 'owner_details'
    elif not context.get('active_tab'):
        context['active_tab'] = 'default-user'

    return context

@login_required
def welcome_view(request):
    user = request.user
    permissions = get_user_permissions(user)
    if user.is_superuser:
        class SuperPerm:
            can_add = True
            can_edit = True
            can_delete = True
            can_view = True
            can_access = True
        permissions = SuperPerm()

    if request.method == "POST" and "save_user_role" in request.POST:
        user_id = request.POST.get("user_id")
        role_name = request.POST.get("role")

        if not user_id or not role_name:
            messages.error(request, "❌ Please select both user and role.")
            return redirect(reverse("welcome") + "?active_tab=roles")
        selected_user = get_object_or_404(User, id=user_id)
        previous_super_state = selected_user.is_superuser

        selected_role = UserModuleAccess.objects.filter(name=role_name).first()
        if not selected_role:
            messages.error(request, "❌ Invalid role selected.")
            return redirect(reverse("welcome") + "?active_tab=roles")

        user_role, created = UserRole.objects.get_or_create(user=selected_user)
        user_role.role = selected_role
        user_role.save()

        if selected_user.is_superuser != previous_super_state:
            selected_user.is_superuser = previous_super_state
            selected_user.save(update_fields=["is_superuser"])

        messages.success(
            request,
            f"✅ Role '{role_name}' has been assigned to {selected_user.username}."
        )
        return redirect(reverse("welcome") + "?active_tab=roles")

    context = get_welcome_context(request)
    return render(request, "welcome.html", context)

@login_required
def danpeti_page(request):
    context = get_welcome_context(request, extra_context={
        "active_tab": "Danpeti Module",
        "page_mode": "danpeti",
    })
    return render(request, "welcome.html", context)

@login_required
def donation_box_page(request):
    context = get_welcome_context(request, extra_context={
        "active_tab": "Donation Box Module",
        "page_mode": "box",
    })
    return render(request, "welcome.html", context)

@login_required
def owner_details_page(request):
    context = get_welcome_context(request, extra_context={
        "active_tab": "Owner Details Module",
        "page_mode": "owner_details",
    })
    return render(request, "welcome.html", context)

def logout_view(req):
    logout(req)
    return redirect("home")

# ==============================================================================
# WhatsApp OTP Authentication Views (11za API Integration)
# ==============================================================================

def find_eligible_user_by_mobile(raw_phone):
    """
    Searches for an active Ahinsadham User associated strictly with the given mobile number.
    Checks in sequence:
    1. Active UserRole.mobile_number matching the 10-digit canonical mobile number.
    2. Active User.username matching canonical 10-digit mobile number or 'user_{phone10}'.
    
    Security & Superuser Protection Rules:
    - Does NOT hardcode any credentials, mobile numbers, or superuser accounts.
    - Does NOT infer or map users through third-party donor, owner, or employee email addresses.
    - Ensures each mobile number is strictly mapped to its own authentic user account.
    Returns (user, 10_digit_phone) or (None, 10_digit_phone/None).
    """
    phone10 = normalize_phone_10_digits(raw_phone)
    if not phone10:
        return None, None

    # 1. Match UserRole.mobile_number (exact canonical 10 digits or standard country prefix)
    user_role = (
        UserRole.objects.filter(is_deleted=False)
        .filter(
            Q(mobile_number=phone10)
            | Q(mobile_number=f"+91{phone10}")
            | Q(mobile_number=f"91{phone10}")
            | Q(mobile_number=f"0{phone10}")
        )
        .select_related("user")
        .first()
    )
    if user_role and user_role.user:
        if user_role.user.is_active:
            return user_role.user, phone10

    # 2. Match User.username (exact 10 digits or user_{phone10})
    candidate_usernames = [
        phone10,
        f"user_{phone10}",
    ]
    user = User.objects.filter(is_active=True, username__in=candidate_usernames).first()
    if user:
        try:
            ur, _ = UserRole.objects.get_or_create(user=user)
            if ur.mobile_number != phone10:
                ur.mobile_number = phone10
                ur.save(update_fields=["mobile_number"])
        except Exception:
            pass
        return user, phone10

    return None, phone10


def send_whatsapp_login_otp(request):
    """
    Initiates WhatsApp OTP login for an Ahinsadham user.
    - Validates 10-digit Indian mobile number.
    - Enforces 60-second resend cooldown.
    - Resolves existing user if already registered (None for first-time user).
    - Generates cryptographically secure 6-digit OTP using secrets.
    - Hashes OTP with random salt (never stored or logged in plaintext).
    - Dispatches message using approved 'otp' template via 11za WhatsApp API.
    - Persists WhatsAppOTP record ONLY after the provider confirms acceptance.
    - Does NOT create a database user before OTP verification.
    - Returns success only when the provider confirms acceptance.
    """
    is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest" or "application/json" in request.headers.get("Accept", "")

    if request.user.is_authenticated:
        if is_ajax:
            return JsonResponse({"success": True, "redirect_url": reverse("welcome")})
        return redirect("welcome")

    if request.method != "POST":
        return redirect("login")

    raw_mobile = (request.POST.get("mobile") or "").strip()
    if not raw_mobile and request.body:
        import json
        try:
            body_data = json.loads(request.body.decode("utf-8"))
            raw_mobile = str(body_data.get("mobile", "")).strip()
        except Exception:
            pass

    phone10 = normalize_phone_10_digits(raw_mobile)
    if not phone10:
        err = "Please enter a valid 10-digit mobile number."
        if is_ajax:
            return JsonResponse({"success": False, "error": err}, status=400)
        messages.error(request, err)
        return redirect("login")

    # 60-second resend cooldown check
    now = timezone.now()
    recent_otp = (
        WhatsAppOTP.objects.filter(mobile=phone10, is_used=False)
        .order_by("-created_at")
        .first()
    )
    if recent_otp:
        elapsed = (now - recent_otp.created_at).total_seconds()
        if elapsed < 60:
            remaining = int(60 - elapsed)
            err = f"Please wait {remaining} seconds before requesting a new OTP."
            if is_ajax:
                return JsonResponse({"success": False, "error": err, "cooldown_remaining": remaining}, status=429)
            messages.warning(request, err)
            return redirect("login")

    # Look up existing registered user (may be None for first-time user)
    user, _ = find_eligible_user_by_mobile(phone10)

    # Generate secure 6-digit OTP and salted hash
    otp = f"{secrets.SystemRandom().randint(100000, 999999)}"
    salt = secrets.token_hex(16)
    otp_hash = hashlib.sha256(f"{otp}:{salt}".encode()).hexdigest()
    from datetime import timedelta
    expires_at = now + timedelta(minutes=5)

    # Dispatch via 11za WhatsApp API using approved 'otp' template
    wa_result = send_login_otp_whatsapp(phone10, otp, user=user)
    if not wa_result.get("success"):
        logger.error(f"[auth wa error] Delivery failed for mobile {phone10}: {wa_result.get('error')}")
        err = wa_result.get("error") or "Failed to deliver OTP to your WhatsApp number. Please check your number or try again later."
        if is_ajax:
            return JsonResponse({"success": False, "error": err}, status=502)
        messages.error(request, err)
        return redirect("login")

    # Invalidate any previously unused OTPs for this mobile number ONLY AFTER provider confirms message acceptance
    WhatsAppOTP.objects.filter(mobile=phone10, is_used=False).update(is_used=True)

    # Persist secure OTP record ONLY AFTER provider confirms message acceptance (no user created yet for new numbers)
    WhatsAppOTP.objects.create(
        mobile=phone10,
        otp_hash=otp_hash,
        otp_salt=salt,
        user=user,
        expires_at=expires_at,
        is_used=False,
    )

    request.session["login_otp_mobile"] = phone10
    request.session["login_otp_sent_at"] = now.timestamp()
    request.session["login_otp_verified"] = False

    success_msg = f"OTP has been sent to your WhatsApp number (+91 {phone10[:5]} {phone10[5:]})."
    if is_ajax:
        return JsonResponse({
            "success": True,
            "message": success_msg,
            "mobile": phone10,
            "resend_after": 60,
        })
    messages.success(request, success_msg)
    return redirect("login")


def verify_whatsapp_login_otp(request):
    """
    Verifies the WhatsApp OTP submitted by the user.
    - Validates 6 digits.
    - Validates expiry (5 minutes).
    - Enforces attempt limit (max 3).
    - Verifies cryptographic hash with stored salt.
    - Marks OTP as used (single-use protection).
    - If user does not exist, auto-registers a new permanent user record in database.
    - If user exists, retrieves the existing user without creating duplicates.
    - Saves the verified mobile number permanently in UserRole table.
    - Authenticates user and establishes normal Django session.
    - Preserves user roles, module permissions, and redirects to dashboard.
    """
    is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest" or "application/json" in request.headers.get("Accept", "")

    if request.user.is_authenticated:
        if is_ajax:
            return JsonResponse({"success": True, "redirect_url": reverse("welcome")})
        return redirect("welcome")

    if request.method != "POST":
        return redirect("login")

    raw_otp = (request.POST.get("otp") or "").strip()
    raw_mobile = (request.POST.get("mobile") or "").strip() or request.session.get("login_otp_mobile")

    if not raw_otp and request.body:
        import json
        try:
            body_data = json.loads(request.body.decode("utf-8"))
            raw_otp = str(body_data.get("otp", "")).strip()
            if not raw_mobile:
                raw_mobile = str(body_data.get("mobile", "")).strip()
        except Exception:
            pass

    phone10 = normalize_phone_10_digits(raw_mobile)
    if not phone10 or not raw_otp:
        err = "Mobile number and 6-digit OTP are required."
        if is_ajax:
            return JsonResponse({"success": False, "error": err}, status=400)
        messages.error(request, err)
        return redirect("login")

    if len(raw_otp) != 6 or not raw_otp.isdigit():
        err = "Please enter a valid 6-digit OTP code."
        if is_ajax:
            return JsonResponse({"success": False, "error": err}, status=400)
        messages.error(request, err)
        return redirect("login")

    otp_record = (
        WhatsAppOTP.objects.filter(mobile=phone10, is_used=False)
        .order_by("-created_at")
        .first()
    )

    if not otp_record:
        err = "No active OTP found. Please request a new OTP."
        if is_ajax:
            return JsonResponse({"success": False, "error": err}, status=400)
        messages.error(request, err)
        return redirect("login")

    now = timezone.now()
    if now > otp_record.expires_at:
        otp_record.is_used = True
        otp_record.save(update_fields=["is_used"])
        err = "OTP has expired. Please request a new one."
        if is_ajax:
            return JsonResponse({"success": False, "error": err}, status=400)
        messages.error(request, err)
        return redirect("login")

    # Increment and check verification attempts
    otp_record.attempts += 1
    otp_record.save(update_fields=["attempts"])

    if otp_record.attempts > otp_record.max_attempts:
        otp_record.is_used = True
        otp_record.save(update_fields=["is_used"])
        err = "Maximum OTP verification attempts exceeded. Please request a new OTP."
        if is_ajax:
            return JsonResponse({"success": False, "error": err}, status=429)
        messages.error(request, err)
        return redirect("login")

    # Constant-time comparison of salted SHA-256 hash
    computed_hash = hashlib.sha256(f"{raw_otp}:{otp_record.otp_salt}".encode()).hexdigest()
    if not secrets.compare_digest(computed_hash, otp_record.otp_hash):
        remaining_attempts = max(0, otp_record.max_attempts - otp_record.attempts)
        err = (
            f"Invalid verification code. {remaining_attempts} attempt{'s' if remaining_attempts != 1 else ''} remaining."
            if remaining_attempts > 0
            else "Maximum attempts exceeded. Please request a new OTP."
        )
        if remaining_attempts == 0:
            otp_record.is_used = True
            otp_record.save(update_fields=["is_used"])

        if is_ajax:
            return JsonResponse({"success": False, "error": err, "remaining_attempts": remaining_attempts}, status=400)
        messages.error(request, err)
        return redirect("login")

    # Successful verification -> invalidate OTP
    otp_record.is_used = True
    otp_record.save(update_fields=["is_used"])
    request.session.pop("login_otp_mobile", None)
    request.session.pop("login_otp_sent_at", None)

    # Database User Resolution & Auto-Registration (Atomic)
    with transaction.atomic():
        # Check whether user with that mobile already exists
        user, _ = find_eligible_user_by_mobile(phone10)

        # If user does not exist, create new user record permanently
        if not user:
            if not User.objects.filter(username=phone10).exists():
                username = phone10
            elif not User.objects.filter(username=f"user_{phone10}").exists():
                username = f"user_{phone10}"
            else:
                counter = 1
                while User.objects.filter(username=f"user_{phone10}_{counter}").exists():
                    counter += 1
                username = f"user_{phone10}_{counter}"

            first_name = ""
            last_name = ""
            email = ""

            matched_profile = None
            donor = (
                DonorVolunteer.objects.filter(is_deleted=False)
                .filter(Q(contact_number__icontains=phone10) | Q(whatsapp_number__icontains=phone10))
                .order_by("-id")
                .first()
            )
            if donor:
                matched_profile = donor
            else:
                owner = (
                    OwnerDetail.objects.filter(is_deleted=False)
                    .filter(Q(contact_number__icontains=phone10) | Q(whatsapp_number__icontains=phone10))
                    .order_by("-id")
                    .first()
                )
                if owner:
                    matched_profile = owner
                else:
                    emp = (
                        Employee.objects.filter(is_deleted=False)
                        .filter(Q(contact_number__icontains=phone10) | Q(whatsapp_number__icontains=phone10))
                        .order_by("-id")
                        .first()
                    )
                    if emp:
                        matched_profile = emp

            if matched_profile:
                first_name = (getattr(matched_profile, "first_name", "") or "").strip()
                last_name = (getattr(matched_profile, "last_name", "") or "").strip()
                cand_email = (getattr(matched_profile, "email", "") or "").strip()
                # Strict Superuser Protection: Never reuse or copy an email if another User already has it
                if cand_email and not User.objects.filter(email__iexact=cand_email).exists():
                    email = cand_email

            try:
                user = User.objects.create_user(
                    username=username,
                    first_name=first_name,
                    last_name=last_name,
                    email=email,
                )
                user.set_unusable_password()
                user.is_superuser = False
                user.is_staff = False
                user.is_active = True
                user.save()
                logger.info(f"[auth] Created permanent database user '{user.username}' for verified mobile {phone10}.")
            except IntegrityError:
                user = User.objects.filter(username=username).first()
                if not user:
                    user, _ = find_eligible_user_by_mobile(phone10)

        # Superuser Protection check: WhatsApp login must NEVER authenticate as a superuser
        # unless that exact mobile number is already explicitly and safely associated in UserRole
        if user and user.is_superuser:
            ur_check = UserRole.objects.filter(user=user, is_deleted=False, mobile_number=phone10).first()
            if not ur_check:
                logger.error(f"[auth security] Prevented unauthorized superuser login attempt for mobile {phone10} as '{user.username}'.")
                user = User.objects.filter(username=phone10, is_superuser=False).first()
                if not user:
                    user = User.objects.create_user(
                        username=f"user_{phone10}",
                        is_active=True
                    )
                    user.set_unusable_password()
                    user.is_superuser = False
                    user.is_staff = False
                    user.save()

        # Permanently save verified mobile in UserRole table
        user_role, _ = UserRole.objects.get_or_create(user=user)
        if user_role.mobile_number != phone10:
            user_role.mobile_number = phone10
            user_role.is_deleted = False
            user_role.save(update_fields=["mobile_number", "is_deleted"])

        # Link OTP record to user
        if otp_record.user != user:
            otp_record.user = user
            otp_record.save(update_fields=["user"])

    if not user or not user.is_active:
        err = "User account not found or is currently inactive. Please contact the administrator."
        if is_ajax:
            return JsonResponse({"success": False, "error": err}, status=403)
        messages.error(request, err)
        return redirect("login")

    # Authenticate using standard Django auth backend
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    logger.info(f"[auth] User '{user.username}' (id={user.id}) successfully authenticated via WhatsApp OTP.")

    redirect_url = reverse("welcome")
    if is_ajax:
        return JsonResponse({
            "success": True,
            "message": "Login successful! Redirecting...",
            "redirect_url": redirect_url,
        })
    messages.success(request, f"Welcome back, {user.first_name or user.username}!")
    return redirect(redirect_url)


def resend_whatsapp_login_otp(request):
    """
    Resend endpoint enforcing 60-second cooldown and regenerating single-use OTP.
    """
    return send_whatsapp_login_otp(request)


def send_otp(request):
    """
    Backward-compatible alias for existing route 'send-otp/'.
    """
    return send_whatsapp_login_otp(request)

# ------------Globle All Search-------------------

def _csv_user(user_obj):
    return user_obj.username if user_obj else ""


def _csv_lookup(lookup_obj):
    return lookup_obj.lookup_name if lookup_obj else ""


def _csv_file_url(file_field):
    if not file_field:
        return ""
    try:
        return file_field.url
    except Exception:
        return getattr(file_field, "name", "") or ""


@login_required
def search_lookup_type(request):
    lookup_query = request.GET.get('lookup_query', '').strip()
    active_tab = request.GET.get('active_tab', 'MDM')
    lookup_types = LookupType.objects.select_related('created_by', 'updated_by', 'deleted_by').all().order_by('-updated_at', '-id')
    if lookup_query:
        filters = (
            Q(type_name__icontains=lookup_query) |
            Q(created_by__username__icontains=lookup_query) |
            Q(updated_by__username__icontains=lookup_query) |
            Q(created_at__icontains=lookup_query) |
            Q(updated_at__icontains=lookup_query) |
            Q(deleted_at__icontains=lookup_query)
        )

        # Boolean search ("true/false/yes/no")
        if lookup_query.lower() in ["true", "false", "yes", "no"]:
            filters |= Q(is_deleted=(lookup_query.lower() in ["true", "yes"]))

        # Numeric → search by ID
        if lookup_query.isdigit():
            filters |= Q(id=int(lookup_query))
        lookup_types = lookup_types.filter(filters)

    # 🟢 DOWNLOAD SEARCHED DATA
    if request.GET.get('download') == '1':
        filename = f"lookup_types_{lookup_query or 'all'}.csv"
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Type Name',
            'Created By', 'Created At', 'Updated By', 'Updated At',
            'Deleted By', 'Deleted At', 'Is Deleted',
        ])

        for lookup in lookup_types:
            writer.writerow([
                lookup.id,
                lookup.type_name,
                _csv_user(lookup.created_by),
                lookup.created_at or '',
                _csv_user(lookup.updated_by),
                lookup.updated_at or '',
                _csv_user(lookup.deleted_by),
                lookup.deleted_at or '',
                lookup.is_deleted,
            ])

        return response

    context = get_welcome_context(request, lookup_types=lookup_types, extra_context={
        "lookup_query": lookup_query,
        "active_tab": active_tab,
    })
    return render(request, "welcome.html", context)

@login_required
def search_lookup_table(request):
    sub_lookup_query = request.GET.get('sub_lookup_query', '').strip()
    active_tab = request.GET.get('active_tab', 'MDM')
    lookups = Lookup.objects.select_related("lookup_type", "created_by", "updated_by", "deleted_by").all().order_by('-updated_at', '-id')
    if sub_lookup_query:
        month_map = {
            "jan": 1, "january": 1,
            "feb": 2, "february": 2,
            "mar": 3, "march": 3,
            "apr": 4, "april": 4,
            "may": 5,
            "jun": 6, "june": 6,
            "jul": 7, "july": 7,
            "aug": 8, "august": 8,
            "sep": 9, "sept": 9, "september": 9,
            "oct": 10, "october": 10,
            "nov": 11, "november": 11,
            "dec": 12, "december": 12,
        }

        filters = (
            Q(lookup_name__icontains=sub_lookup_query) |
            Q(lookup_type__type_name__icontains=sub_lookup_query) |
            Q(created_by__username__icontains=sub_lookup_query) |
            Q(updated_by__username__icontains=sub_lookup_query) |
            Q(created_at__icontains=sub_lookup_query) |
            Q(updated_at__icontains=sub_lookup_query) |
            Q(deleted_at__icontains=sub_lookup_query)
        )

        # Numeric → ID support
        if sub_lookup_query.isdigit():
            filters |= Q(id=int(sub_lookup_query))

        # Boolean search
        if sub_lookup_query.lower() in ["true", "false", "yes", "no"]:
            filters |= Q(is_deleted=(sub_lookup_query.lower() in ["true", "yes"]))

        # Month search (Dec, January, etc.)
        q_lower = sub_lookup_query.lower()
        if q_lower in month_map:
            month = month_map[q_lower]
            filters |= (
                Q(created_at__month=month) |
                Q(updated_at__month=month) |
                Q(deleted_at__month=month)
            )

        lookups = lookups.filter(filters)

    # 🟢 DOWNLOAD CSV (same style & naming like search_lookup_type)
    if request.GET.get('download') == '1':
        filename = f"lookup_table_{sub_lookup_query or 'all'}.csv"
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        writer.writerow([
            "ID", "Lookup Name", "Lookup Type",
            "Created By", "Created At", "Updated By", "Updated At",
            "Deleted By", "Deleted At", "Is Deleted",
        ])

        for l in lookups:
            writer.writerow([
                l.id,
                l.lookup_name,
                l.lookup_type.type_name if l.lookup_type else "",
                _csv_user(l.created_by),
                l.created_at or "",
                _csv_user(l.updated_by),
                l.updated_at or "",
                _csv_user(l.deleted_by),
                l.deleted_at or "",
                l.is_deleted,
            ])

        return response
    context = get_welcome_context(request, lookups=lookups, extra_context={
        "sub_lookup_query": sub_lookup_query,
        "active_tab": active_tab,
    })
    return render(request, "welcome.html", context)

from django.contrib.auth.models import User

@login_required
def search_users(request):
    query = request.GET.get("user_query", "")
    active_tab = request.GET.get("active_tab", "user")
    download = request.GET.get("download")
    users = User.objects.select_related(
        "userrole__role", "userrole__created_by", "userrole__updated_by", "userrole__deleted_by"
    ).all().order_by("-date_joined", "-id")
    if query:
        users = users.filter(
            Q(username__icontains=query) |
            Q(first_name__icontains=query) |
            Q(last_name__icontains=query) |
            Q(email__icontains=query)
        )

    # ✅ If download clicked → return CSV, DO NOT REDIRECT
    if download == "1":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="users.csv"'

        writer = csv.writer(response)
        writer.writerow([
            "ID", "Username", "First Name", "Last Name", "Email",
            "Role", "Mobile Number", "Active", "Superuser",
            "Date Joined", "Last Login",
            "Created By", "Created At", "Updated By", "Updated At",
            "Deleted By", "Deleted At", "Is Deleted",
        ])

        for u in users:
            try:
                ur = u.userrole
            except UserRole.DoesNotExist:
                ur = None
            writer.writerow([
                u.id,
                u.username,
                u.first_name,
                u.last_name,
                u.email,
                ur.role.name if (ur and ur.role) else "",
                ur.mobile_number if ur and ur.mobile_number else "",
                u.is_active,
                u.is_superuser,
                u.date_joined or "",
                u.last_login or "",
                _csv_user(ur.created_by) if ur else "",
                ur.created_at if ur and ur.created_at else "",
                _csv_user(ur.updated_by) if ur else "",
                ur.updated_at if ur and ur.updated_at else "",
                _csv_user(ur.deleted_by) if ur else "",
                ur.deleted_at if ur and ur.deleted_at else "",
                ur.is_deleted if ur else False,
            ])

        return response  # ⬅️ No redirect, download starts directly

    context = get_welcome_context(request, users=users, extra_context={
        "user_query": query,
        "active_tab": active_tab,
    })
    return render(request, "welcome.html", context)

@login_required
def search_roles(request):
    query1 = request.GET.get('query1', '').strip()
    active_tab = "roles"
    roles = UserModuleAccess.objects.select_related('module', 'created_by', 'updated_by', 'deleted_by').all().order_by('-updated_at', '-id')
    if query1:
        month_map = {
            "jan": 1, "january": 1,
            "feb": 2, "february": 2,
            "mar": 3, "march": 3,
            "apr": 4, "april": 4,
            "may": 5,
            "jun": 6, "june": 6,
            "jul": 7, "july": 7,
            "aug": 8, "august": 8,
            "sep": 9, "sept": 9, "september": 9,
            "oct": 10, "october": 10,
            "nov": 11, "november": 11,
            "dec": 12, "december": 12,
        }

        filters = (
            Q(name__icontains=query1) |
            Q(description__icontains=query1) |
            Q(module__module_name__icontains=query1) |
            Q(created_by__username__icontains=query1) |
            Q(updated_by__username__icontains=query1) |
            # Q(created_at__icontains=query1) |
            # Q(updated_at__icontains=query1) |
            Q(deleted_at__icontains=query1)
        )
        if query1.isdigit():
            filters |= (
                Q(id=int(query1)) |
                Q(module_id=int(query1))
            )
        truthy = ["true", "yes", "enable", "enabled"]
        falsy = ["false", "no", "disable", "disabled"]
        qlow = query1.lower()

        if qlow in truthy or qlow in falsy:
            val = qlow in truthy
            filters |= (
                Q(can_access=val) |
                Q(can_add=val) |
                Q(can_edit=val) |
                Q(can_delete=val) |
                Q(can_view=val) |
                Q(is_deleted=val)
            )
        if qlow in month_map:
            month_num = month_map[qlow]
            filters |= (
                Q(created_at__month=month_num) |
                Q(updated_at__month=month_num) |
                Q(deleted_at__month=month_num)
            )
        roles = roles.filter(filters)
    if request.GET.get('download') == '1':
        filename = f"roles_{query1 or 'all'}.csv"
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Module', 'Role', 'Description',
            'Can Access', 'Can Add', 'Can Edit', 'Can Delete', 'Can View',
            'Created By', 'Created At', 'Updated By', 'Updated At',
            'Deleted By', 'Deleted At', 'Is Deleted',
        ])

        for role in roles:
            writer.writerow([
                role.id,
                role.module.module_name if role.module else '',
                role.name,
                role.description or '',
                role.can_access,
                role.can_add,
                role.can_edit,
                role.can_delete,
                role.can_view,
                _csv_user(role.created_by),
                role.created_at or '',
                _csv_user(role.updated_by),
                role.updated_at or '',
                _csv_user(role.deleted_by),
                role.deleted_at or '',
                role.is_deleted,
            ])

        return response
    context = get_welcome_context(request, roles_qs=roles, extra_context={
        "query1": query1,
        "active_tab": active_tab,
    })
    return render(request, "welcome.html", context)

def manage_user_roles(request):
    users = User.objects.all()
    roles = UserModuleAccess.objects.select_related('module').all()
    user_roles = {ur.user_id: ur for ur in UserRole.objects.select_related('user', 'role__module').all()}

    if request.method == "POST":
        user_id = request.POST.get('user_id')
        role_id = request.POST.get('role_id')

        if user_id:
            user = User.objects.get(id=user_id)

            if role_id:
                access_role = UserModuleAccess.objects.get(id=role_id)
                user_role, created = UserRole.objects.get_or_create(user=user)
                user_role.role = access_role
                user_role.save()
                messages.success(request, f"Role '{access_role.role.name}' assigned to {user.username}.")
            else:
                UserRole.objects.filter(user=user).delete()
                messages.warning(request, f"Role removed for {user.username}.")

        return redirect('manage_user_roles')

    return render(request, 'manage_user_roles.html', {
        'users': users,
        'roles': roles,
        'user_roles': user_roles,
    })

def assign_role(request):
    users = User.objects.all()

    # Fetch UNIQUE role names only
    roles = UserModuleAccess.objects.values_list('name', flat=True).order_by().distinct()

    if request.method == "POST":
        user_id = request.POST.get("user_id")
        selected_role_name = request.POST.get("role")  # from <select name="role">

        print("🟡 POST DATA:", request.POST)
        print(f"➡️ user_id={user_id}, role={selected_role_name}")

        if user_id and selected_role_name:
            user = User.objects.get(id=user_id)

            # Get the role object based on name
            role = UserModuleAccess.objects.filter(name=selected_role_name).first()

            if role:
                user_role, created = UserRole.objects.get_or_create(user=user)
                user_role.role = role
                user_role.save()
                print(f"✅ Saved: {user.username} → {role.name}")
            else:
                print("❌ Role not found!")

        else:
            print("❌ Missing user_id or role value!")

        return redirect(reverse('welcome') + '?active_tab=roles')

    return render(request, "welcome.html", {"users": users, "roles": roles})

from datetime import datetime, date

def search_donor_volunteer(request):
    donorvolunteer = DonorVolunteer.objects.select_related(
        "person_type", "referred_by", "id_type", "donor_box",
        "created_by", "updated_by", "occupation_nature", "occupation_type",
        "department", "position", "designation", "deleted_by"
    ).all().order_by("-updated_at", "-id")

    query2 = request.GET.get('q', '').strip()
    if query2:
        donorvolunteer = filter_donor_volunteer_queryset(donorvolunteer, query2)

    # ---- DOWNLOAD CSV ----
    if request.GET.get('download') == '1':
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="donor_volunteer.csv"'
        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Person Type', 'Salutation', 'First Name', 'Middle Name', 'Last Name',
            'Gender', 'Blood Group', 'DOB', 'Age', 'DOA', 'Years to Marriage',
            'Contact Number', 'WhatsApp Number', 'Email', 'Referred By',
            'Donor Box', 'Old Box ID',
            'Address', 'Area', 'City', 'State', 'Country', 'Postal Code', 'Native Place',
            'Occupation Salutation', 'Occupation Type', 'Occupation Nature', 'Occupation Name', 'GST Number',
            'Department', 'Position', 'Designation',
            'ID Type', 'ID Number', 'ID Proof Image', 'PAN Number', 'PAN Card Image',
            'Created By', 'Created At', 'Updated By', 'Updated At',
            'Deleted By', 'Deleted At', 'Is Deleted',
        ])

        for dv in donorvolunteer:
            referred_name = (
                f"{dv.referred_by.first_name or ''} {dv.referred_by.last_name or ''}".strip()
                if dv.referred_by else ''
            )
            writer.writerow([
                dv.id,
                _csv_lookup(dv.person_type),
                dv.salutation or '',
                dv.first_name or '',
                dv.middle_name or '',
                dv.last_name or '',
                dv.gender or '',
                dv.blood_group or '',
                dv.date_of_birth or '',
                dv.age if dv.age is not None else '',
                dv.doa or '',
                dv.years_to_marriage if dv.years_to_marriage is not None else '',
                dv.contact_number or '',
                dv.whatsapp_number or '',
                dv.email or '',
                referred_name,
                dv.donor_box.donation_id if dv.donor_box else '',
                dv.old_box_id or '',
                dv.address or '',
                dv.area or '',
                dv.city or '',
                dv.state or '',
                dv.country or '',
                dv.postal_code or '',
                dv.native_place or '',
                dv.occupation_salutation or '',
                _csv_lookup(dv.occupation_type),
                _csv_lookup(dv.occupation_nature),
                dv.occupation_name or '',
                dv.gst_number or '',
                _csv_lookup(dv.department),
                _csv_lookup(dv.position),
                _csv_lookup(dv.designation),
                _csv_lookup(dv.id_type),
                dv.id_number or '',
                _csv_file_url(dv.id_proof_image),
                dv.pan_number or '',
                _csv_file_url(dv.pan_card_image),
                _csv_user(dv.created_by),
                dv.created_at or '',
                _csv_user(dv.updated_by),
                dv.updated_at or '',
                _csv_user(dv.deleted_by),
                dv.deleted_at or '',
                dv.is_deleted,
            ])

        return response
    context = get_welcome_context(request, donors=donorvolunteer, extra_context={
        "active_tab": "Donor/Volunteer Management System",
        "query": query2 if query2 else "",
        "query2": query2 if query2 else "",
    })
    return render(request, "welcome.html", context)

from django.db.models import Value
from django.db.models.functions import Concat

def search_donation(request):
    donations = Donation.objects.select_related(
        'donor', 'donation_category', 'donation_sub_category',
        'payment_method', 'payment_status', 'created_by', 'updated_by',
        'deleted_by', 'verified_by'
    ).all().order_by('-updated_at', '-id')
    query3 = request.GET.get('q', '').strip()

    if query3:
        donations = donations.annotate(
            full_name=Concat(
                'donor__first_name',
                Value(' '),
                'donor__last_name'
            )
        ).filter(
            Q(full_name__icontains=query3) |
            Q(donation_date__icontains=query3) |
            Q(donation_amount_declared__icontains=query3) |
            Q(donation_amount_paid__icontains=query3) |
            Q(transaction_id__icontains=query3) |
            Q(payment_status__lookup_name__icontains=query3) |
            Q(receipt_id__icontains=query3) |
            Q(donation_category__lookup_name__icontains=query3) |
            Q(payment_method__lookup_name__icontains=query3)
        ).distinct()

    # ---- DOWNLOAD CSV ----
    if request.GET.get('download') == '1':
        filename = f"donations_{query3 if query3 else 'all'}.csv"
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        writer.writerow([
            'ID',
            'Receipt No.',
            'Donor Name',
            'Display Name',
            'Reference Name',
            'Donation Date',
            'Category',
            'Sub Category',
            'Amount Declared',
            'Amount Paid',
            'Payment Method',
            'Bank Name',
            'Branch',
            'Transaction ID',
            'Check No',
            'Place of Donation',
            'Donation Received By',
            'Description',
            'Status',
            'Verified',
            'Verified By',
            'Verified At',
            'Created By',
            'Created At',
            'Updated By',
            'Updated At',
            'Deleted By',
            'Deleted At',
            'Is Deleted',
        ])

        for d in donations:
            donor_name = f"{d.donor.first_name or ''} {d.donor.last_name or ''}".strip() if d.donor else ""
            writer.writerow([
                d.id,
                d.receipt_id or "",
                donor_name,
                d.display_name or "",
                d.reference_name or "",
                d.donation_date or "",
                _csv_lookup(d.donation_category),
                _csv_lookup(d.donation_sub_category),
                d.donation_amount_declared if d.donation_amount_declared is not None else "",
                d.donation_amount_paid if d.donation_amount_paid is not None else "",
                _csv_lookup(d.payment_method),
                d.name_of_bank or "",
                d.branch or "",
                d.transaction_id or "",
                d.check_no or "",
                d.place_of_donation or "",
                d.donation_received_by or "",
                d.description or "",
                _csv_lookup(d.payment_status),
                d.verified,
                _csv_user(d.verified_by),
                d.verified_at or "",
                _csv_user(d.created_by),
                d.created_at or "",
                _csv_user(d.updated_by),
                d.updated_at or "",
                _csv_user(d.deleted_by),
                d.deleted_at or "",
                d.is_deleted,
            ])
        return response

    context = get_welcome_context(request, donations=donations, extra_context={
        "active_tab": "Donation Module",
        'query3': query3,
    })
    return render(request, 'welcome.html', context)

@login_required
def search_donation_payment(request):
    payments_query = request.GET.get("payments_query", "").strip()
    page_mode = request.GET.get("page_mode", "")
    payments = DonationPaymentBox.objects.select_related(
        'owner', 'donation_box', 'donation_box__collector',
        'opened_by', 'opened_by_employee', 'received_by', 'payment_mode',
        'verified_by', 'created_by', 'updated_by', 'deleted_by'
    ).filter(is_deleted=False).order_by("-updated_at", "-id")
    if payments_query:
        q = payments_query.lower()
        month_map = {
            "jan": 1, "january": 1,
            "feb": 2, "february": 2,
            "mar": 3, "march": 3,
            "apr": 4, "april": 4,
            "may": 5,
            "jun": 6, "june": 6,
            "jul": 7, "july": 7,
            "aug": 8, "august": 8,
            "sep": 9, "sept": 9, "september": 9,
            "oct": 10, "october": 10,
            "nov": 11, "november": 11,
            "dec": 12, "december": 12,
        }

        filters = (
            Q(donation_box__donation_id__icontains=payments_query) |
            Q(donation_box__key_id__icontains=payments_query) |
            Q(donation_box__box_size__icontains=payments_query) |
            Q(donation_box__status__icontains=payments_query) |
            Q(opened_by__first_name__icontains=payments_query) |
            Q(opened_by__last_name__icontains=payments_query) |
            Q(opened_by__contact_number__icontains=payments_query) |
            Q(received_by__first_name__icontains=payments_query) |
            Q(received_by__last_name__icontains=payments_query) |
            Q(received_by__contact_number__icontains=payments_query) |
            Q(address__icontains=payments_query) |
            Q(i_witness__icontains=payments_query) |
            Q(owner__first_name__icontains=payments_query) |
            Q(owner__last_name__icontains=payments_query) |
            Q(created_by__username__icontains=payments_query) |
            Q(updated_by__username__icontains=payments_query)
        )
        if payments_query.replace('.', '', 1).isdigit():
            try:
                from decimal import Decimal
                amt = Decimal(payments_query)
                filters |= (
                    Q(amount=amt) |
                    Q(id=int(float(payments_query)))
                )
            except Exception:
                try:
                    filters |= Q(id=int(float(payments_query)))
                except Exception:
                    pass
        active_values = {"true", "yes", "active", "1"}
        inactive_values = {"false", "no", "inactive", "0"}

        if q in active_values:
            filters |= Q(is_deleted=False)
        elif q in inactive_values:
            filters |= Q(is_deleted=True)
        if len(payments_query) == 4 and payments_query.isdigit():
            y = int(payments_query)
            filters |= (
                Q(date_time__year=y) |
                Q(created_at__year=y) |
                Q(updated_at__year=y) |
                Q(deleted_at__year=y)
            )
        if q in month_map:
            m = month_map[q]
            filters |= (
                Q(date_time__month=m) |
                Q(created_at__month=m) |
                Q(updated_at__month=m) |
                Q(deleted_at__month=m)
            )
        for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y"):
            try:
                parsed = datetime.strptime(payments_query, fmt).date()
                filters |= (
                    Q(date_time__date=parsed) |
                    Q(created_at__date=parsed) |
                    Q(updated_at__date=parsed) |
                    Q(deleted_at__date=parsed)
                )
                break
            except:
                pass

        payments = payments.filter(filters).distinct().order_by("-updated_at", "-id")
    if request.GET.get("download") == "1":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="donation_payments.csv"'

        writer = csv.writer(response)
        writer.writerow([
            "ID",
            "Receipt ID",
            "Donation Box ID",
            "Contributor Type",
            "Owner",
            "First Name",
            "Middle Name",
            "Last Name",
            "Mobile Number",
            "PAN Number",
            "80G Benefit",
            "Opened By / Collector",
            "Received By",
            "Amount",
            "Payment Mode",
            "Date & Time",
            "Address",
            "Witness",
            "Bank Name",
            "Branch",
            "Transaction / Cheque ID",
            "Razorpay Order ID",
            "Payment Status",
            "Verified",
            "Verified By",
            "Verified On",
            "Created By",
            "Created At",
            "Updated By",
            "Updated At",
            "Deleted By",
            "Deleted At",
            "Is Deleted",
        ])

        for p in payments:
            writer.writerow([
                p.id,
                p.receipt_id or "",
                p.donation_box.donation_id if p.donation_box else "",
                p.donor_type or "",
                f"{p.owner.first_name or ''} {p.owner.last_name or ''}".strip() if p.owner else "",
                p.first_name or "",
                p.middle_name or "",
                p.last_name or "",
                p.mobile_number or "",
                p.pan_number or "",
                p.want_80g,
                p.collector_display_name,
                f"{p.received_by.first_name or ''} {p.received_by.last_name or ''}".strip() if p.received_by else "",
                p.amount,
                _csv_lookup(p.payment_mode),
                p.date_time or "",
                p.address or "",
                p.i_witness or "",
                p.name_of_bank or "",
                p.branch or "",
                p.transaction_id or "",
                p.razorpay_order_id or "",
                p.payment_status or "",
                p.verified,
                _csv_user(p.verified_by),
                p.verified_at or "",
                _csv_user(p.created_by),
                p.created_at or "",
                _csv_user(p.updated_by),
                p.updated_at or "",
                _csv_user(p.deleted_by),
                p.deleted_at or "",
                p.is_deleted,
            ])
        return response

    context = get_welcome_context(request, donation_payment=payments, extra_context={
        "payments_query": payments_query,
        "page_mode": page_mode,
        "active_tab": "Danpeti Module" if page_mode == "danpeti" else "Donation Box Module",
    })
    return render(request, "welcome.html", context)

@login_required
def search_donation_box(request):

    box_query = request.GET.get("box_query", "").strip()
    page_mode = request.GET.get("page_mode", "")
    boxes = DonationBox.objects.select_related(
        'collector', 'owner_detail', 'uploaded_by', 'created_by', 'updated_by', 'deleted_by'
    ).filter(is_deleted=False).order_by("-updated_at", "-id")
    if box_query:
        qlow = box_query.lower()
        month_map = {
            "jan": 1, "january": 1,
            "feb": 2, "february": 2,
            "mar": 3, "march": 3,
            "apr": 4, "april": 4,
            "may": 5,
            "jun": 6, "june": 6,
            "jul": 7, "july": 7,
            "aug": 8, "august": 8,
            "sep": 9, "sept": 9, "september": 9,
            "oct": 10, "october": 10,
            "nov": 11, "november": 11,
            "dec": 12, "december": 12,
        }
        filters = (
            Q(donation_id__icontains=box_query) |
            Q(key_id__icontains=box_query) |
            Q(box_size__icontains=box_query) |
            Q(status__icontains=box_query) |
            Q(box_owner__icontains=box_query) |
            Q(collector__first_name__icontains=box_query) |
            Q(collector__last_name__icontains=box_query) |
            Q(owner_detail__business_name__icontains=box_query) |
            Q(owner_detail__first_name__icontains=box_query) |
            Q(owner_detail__last_name__icontains=box_query) |
            Q(uploaded_by__username__icontains=box_query) |
            Q(created_by__username__icontains=box_query)
        )
        if box_query.isdigit():
            filters |= Q(id=int(box_query))
        truthy = {"true", "yes", "active", "1"}
        falsy = {"false", "no", "inactive", "0"}
        if qlow in truthy:
            filters |= Q(is_deleted=False)
        elif qlow in falsy:
            filters |= Q(is_deleted=True)
        if len(box_query) == 4 and box_query.isdigit():
            y = int(box_query)
            filters |= (
                Q(created_at__year=y) |
                Q(updated_at__year=y) |
                Q(deleted_at__year=y)
            )
        if qlow in month_map:
            m = month_map[qlow]
            filters |= (
                Q(created_at__month=m) |
                Q(updated_at__month=m) |
                Q(deleted_at__month=m)
            )
        for fmt in ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y"):
            try:
                parsed = datetime.strptime(box_query, fmt).date()
                filters |= (
                    Q(created_at__date=parsed) |
                    Q(updated_at__date=parsed) |
                    Q(deleted_at__date=parsed)
                )
                break
            except:
                pass

        boxes = boxes.filter(filters).distinct().order_by("-updated_at", "-id")
    # ---------------------------------------
    # 📥 CSV DOWNLOAD
    # ---------------------------------------
    if request.GET.get("download") == "1":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="donation_boxes.csv"'

        writer = csv.writer(response)
        writer.writerow([
            "ID",
            "Donation ID",
            "Key ID",
            "Old Box ID",
            "Box Size",
            "Commission %",
            "Collector",
            "Owner",
            "Status",
            "QR Code",
            "Created By",
            "Created At",
            "Uploaded By",
            "Updated By",
            "Updated At",
            "Deleted By",
            "Deleted At",
            "Is Deleted",
        ])

        for b in boxes:
            writer.writerow([
                b.id,
                b.donation_id,
                b.key_id or "",
                b.old_box_id or "",
                b.box_size or "",
                b.box_percentage if b.box_percentage is not None else "",
                b.collector_display_name,
                b.owner_display_name,
                b.status or "",
                b.safe_qr_code_url,
                _csv_user(b.created_by),
                b.created_at or "",
                _csv_user(b.uploaded_by),
                _csv_user(b.updated_by),
                b.updated_at or "",
                _csv_user(b.deleted_by),
                b.deleted_at or "",
                b.is_deleted,
            ])
        return response

    context = get_welcome_context(request, donation_boxes=boxes, extra_context={
        "box_query": box_query,
        "page_mode": page_mode,
        "active_tab": "Donation Box Module",
    })
    return render(request, "welcome.html", context)

#----------------Globle End Search--------------
from django.core.files.storage import default_storage
from .models import DonorVolunteer, DonationBox, Lookup

def add_donor_volunteer(request):

    person_type_options = Lookup.objects.filter(lookup_type__type_name__iexact='Person Type')
    id_type_options = Lookup.objects.filter(lookup_type__type_name__iexact='ID Type')

    occupation_types = Lookup.objects.filter(lookup_type__type_name__iexact="Occupation Type")
    occupation_natures = Lookup.objects.filter(lookup_type__type_name__iexact="Occupation Nature")

    departments = Lookup.objects.filter(lookup_type__type_name__iexact="Department")
    positions = Lookup.objects.filter(lookup_type__type_name__iexact="Position")
    designations = Lookup.objects.filter(lookup_type__type_name__iexact="Designation")

    org_types = Lookup.objects.filter(lookup_type__type_name__iexact="Organization Type")

    assigned_box_ids = DonorVolunteer.objects.filter(
        is_deleted=False,
        donor_box__isnull=False
    ).values_list('donor_box_id', flat=True)
    donation_boxes = DonationBox.objects.filter(is_deleted=False).exclude(id__in=assigned_box_ids)
    all_donors = DonorVolunteer.objects.filter(is_deleted=False).order_by('-id')[:50]

    blood_groups = [
        ("A+", "A+"), ("A-", "A-"),
        ("B+", "B+"), ("B-", "B-"),
        ("AB+", "AB+"), ("AB-", "AB-"),
        ("O+", "O+"), ("O-", "O-"),
    ]

    def get_lookup(field):
        value = request.POST.get(field)
        return Lookup.objects.get(id=value) if value and value.isdigit() else None

    def get_donor(field):
        value = request.POST.get(field)
        return DonorVolunteer.objects.get(id=value) if value and value.isdigit() else None

    def get_box(field):
        value = request.POST.get(field)
        return DonationBox.objects.get(id=value) if value and value.isdigit() else None

    if request.method == "POST":
        try:
            email = request.POST.get("email") or None

            donor_box_obj = get_box("donor_box")
            if donor_box_obj and DonorVolunteer.objects.filter(is_deleted=False, donor_box=donor_box_obj).exists():
                messages.error(request, f"Donor Box '{donor_box_obj.donation_id}' is already assigned to another owner.")
                return redirect("add_donor_volunteer")

            # CONTACT
            contact_code = request.POST.get("contact_country_code")
            contact_number = request.POST.get("contact_number")
            full_contact = f"{contact_code}{contact_number}" if contact_code and contact_number else None

            # WHATSAPP
            whatsapp_code = request.POST.get("whatsapp_country_code")
            whatsapp_number = request.POST.get("whatsapp_number")
            full_whatsapp = f"{whatsapp_code}{whatsapp_number}" if whatsapp_code and whatsapp_number else None
            gst_number = request.POST.get("gst_number")

            donor = DonorVolunteer.objects.create(

                # BASIC
                person_type=get_lookup("person_type"),
                referred_by=get_donor("referred_by"),
                donor_box=get_box("donor_box"),
                old_box_id=request.POST.get("old_box_id") or None,

                first_name=request.POST.get("first_name"),
                middle_name=request.POST.get("middle_name"),
                last_name=request.POST.get("last_name"),
                gender=request.POST.get("gender"),
                blood_group=request.POST.get("blood_group"),

                # CONTACT
                contact_number=full_contact,
                whatsapp_number=full_whatsapp,
                email=email,

                # PERSONAL
                date_of_birth=request.POST.get("date_of_birth") or None,
                age=request.POST.get("age") or None,
                doa=request.POST.get("doa") or None,
                years_to_marriage=request.POST.get("years_to_marriage") or None,

                # ADDRESS
                address=(", ".join(filter(None, [request.POST.get("address_line_1"), request.POST.get("address_line_2")]))
                         if (request.POST.get("address_line_1") or request.POST.get("address_line_2"))
                         else request.POST.get("address")),
                city=request.POST.get("city"),
                area=request.POST.get("area"),
                state=request.POST.get("state") or request.POST.get("state_text"),
                country=request.POST.get("country") or "India",
                postal_code=request.POST.get("postal_code"),
                native_place=request.POST.get("native_place"),

                # OCCUPATION
                occupation_salutation=request.POST.get("occupation_salutation"),
                occupation_type=get_lookup("occupation_type"),
                occupation_name=request.POST.get("occupation_name"),
                occupation_nature=get_lookup("occupation_nature"),
                gst_number=request.POST.get("gst_number"),

                # JOB
                department=get_lookup("department"),

                designation=get_lookup("designation"),

                # ID
                id_type=get_lookup("id_type"),
                id_number=request.POST.get("id_number") or None,
                pan_number=request.POST.get("pan_number") or None,

                created_by=request.user,
                updated_by=request.user,
            )

            donor.save()

            messages.success(request, "Saved successfully!")
            return redirect(reverse("welcome") + "?active_tab=Donor/Volunteer Management System")

        except Exception as e:
            print("ERROR:", e)
            messages.error(request, str(e))

    return render(request, "add_donor_volunteer.html", {
        "person_type_options": person_type_options,
        "id_type_options": id_type_options,
        "donation_boxes": donation_boxes,
        "all_donors": all_donors,
        "occupation_types": occupation_types,
        "occupation_natures": occupation_natures,
        "departments": departments,
        "positions": positions,
        "designations": designations,
        "org_types": org_types,
        "blood_groups": blood_groups,
    })


from django.db import IntegrityError, transaction, DatabaseError
from django.db.models import Sum

def adddonation(request):
    donors = DonorVolunteer.objects.filter(is_deleted=False).order_by('-id')[:50]
    today = now().date()
    donation_categories = Lookup.objects.filter(
        lookup_type__type_name__iexact="Donation Category",
        is_deleted=False
    )
    donation_sub_categories = Lookup.objects.filter(
        lookup_type__type_name__iexact="Donation-Sub-Category",
        is_deleted=False
    )
    payment_methods = Lookup.objects.filter(
        lookup_type__type_name__iexact="Payment Method",
        is_deleted=False
    )
    payment_statuses = Lookup.objects.filter(
        lookup_type__type_name__iexact="Payment Status",
        is_deleted=False
    )
    if request.method == "POST":
        donor_id = request.POST.get("donor")
        if not donor_id or not donor_id.isdigit():
            messages.error(request, "Please select a valid donor.")
            return redirect("adddonation")
        donor_obj = DonorVolunteer.objects.get(id=donor_id)
        def fk(val):
            return val if val not in ("", None) else None

        category_id = fk(request.POST.get("donation_category"))
        sub_category_id = fk(request.POST.get("donation_sub_category"))
        declared_amount = float(request.POST.get("donation_amount_declared") or 0)
        paid_amount = float(request.POST.get("donation_amount_paid") or 0)
        previous_donations = Donation.objects.filter(donor=donor_obj)

        if previous_donations.exists():
            used_categories = previous_donations.values_list("donation_category_id", flat=True)
            used_sub_categories = previous_donations.values_list("donation_sub_category_id", flat=True)
            totals = previous_donations.aggregate(
                total_declared=Sum("donation_amount_declared"),
                total_paid=Sum("donation_amount_paid")
            )
            remaining = (totals["total_declared"] or 0) - (totals["total_paid"] or 0)
            if remaining > 0 and category_id not in used_categories:
                messages.error(request,"This donation category is not allowed for this donor.")
                return redirect("adddonation")
            if remaining > 0 and sub_category_id and sub_category_id not in used_sub_categories:
                messages.error(request,"This donation sub-category is not allowed for this donor.")
                return redirect("adddonation")
        if paid_amount > declared_amount:
            messages.error(request, "Paid amount cannot exceed declared amount.")
            return redirect("adddonation")
        donation_date_raw = request.POST.get("donation_date")

        if donation_date_raw:
            donation_date = donation_date_raw
        else:
            donation_date = timezone.now().date()

        transaction_id = request.POST.get("transaction_id")
        payment_status_id = fk(request.POST.get("payment_status"))
        payment_method_id = fk(request.POST.get("payment_method"))

        payment_method_obj = Lookup.objects.filter(id=payment_method_id).first() if payment_method_id else None
        if payment_method_obj and payment_method_obj.lookup_name.strip().lower() in ["razorpay", "online"]:
            if not transaction_id:
                messages.error(request, "Online payment is required when payment method is Online.")
                return redirect("adddonation")
            if not payment_status_id:
                payment_status_id = Lookup.objects.filter(
                    lookup_type__type_name__iexact="Payment Status",
                    lookup_name__in=["Completed", "Paid", "Success"]
                ).values_list("id", flat=True).first()

        # Clean display_name so it never retains the dropdown " - PAN" suffix
        raw_display_name = (request.POST.get("display_name") or "").strip()
        canonical_donor_name = f"{donor_obj.first_name or ''} {donor_obj.last_name or ''}".strip()
        donor_pan = (donor_obj.pan_number or "").strip().upper()
        clean_display_name = raw_display_name
        if donor_pan:
            clean_display_name = re.sub(rf"\s*-\s*{re.escape(donor_pan)}\s*$", "", clean_display_name, flags=re.IGNORECASE).strip()
        if not clean_display_name:
            clean_display_name = canonical_donor_name

        Donation.objects.create(
            donor=donor_obj,
            display_name=clean_display_name,
            donation_amount_declared=declared_amount,
            donation_amount_paid=paid_amount,
            donation_date=donation_date,
            donation_category_id=category_id,
            donation_sub_category_id=sub_category_id,
            place_of_donation=request.POST.get("place_of_donation"),
            donation_received_by=request.POST.get("donation_received_by"),
            reference_name=request.POST.get("reference_name"),
            description=request.POST.get("description"),
            payment_method_id=payment_method_id,
            payment_status_id=payment_status_id,
            name_of_bank=request.POST.get("name_of_bank"),
            branch=request.POST.get("branch"),
            transaction_id=transaction_id,
            check_no=request.POST.get("check_no"),
            created_by=request.user,
        )
        messages.success(request, "Donation added successfully!")
        return redirect(reverse("welcome") + "?active_tab=Donation Module")

    return render(request, "adddonation.html", {
        "donors": donors,
        "donation_categories": donation_categories,
        "donation_sub_categories": donation_sub_categories,
        "payment_methods": payment_methods,
        "payment_statuses": payment_statuses,
        "today": today,
        "RAZORPAY_KEY_ID": settings.RAZORPAY_KEY_ID,
    })

def donation_summary(request, id):
    donation = get_object_or_404(
        Donation.objects.select_related(
            'donor', 'donation_category', 'donation_sub_category',
            'payment_method', 'payment_status', 'created_by', 'updated_by'
        ),
        id=id
    )
    donors = [donation.donor] if donation.donor else []
    today = timezone.now().date()
    donation_categories = Lookup.objects.filter(
        lookup_type__type_name__iexact="Donation Category",
        is_deleted=False
    )
    donation_sub_categories = Lookup.objects.filter(
        lookup_type__type_name__iexact="Donation-Sub-Category",
        is_deleted=False
    )
    payment_methods = Lookup.objects.filter(
        lookup_type__type_name__iexact="Payment Method",
        is_deleted=False
    )
    payment_statuses = Lookup.objects.filter(
        lookup_type__type_name__iexact="Payment Status",
        is_deleted=False
    )
    if request.method == "POST":
        def fk(val):
            return val if val not in ("", None) else None
        donation.donor_id = request.POST.get("donor")
        donor_obj = DonorVolunteer.objects.filter(id=donation.donor_id, is_deleted=False).first()
        raw_display_name = (request.POST.get("display_name") or "").strip()
        clean_display_name = raw_display_name
        if donor_obj:
            canonical_donor_name = f"{donor_obj.first_name or ''} {donor_obj.last_name or ''}".strip()
            donor_pan = (donor_obj.pan_number or "").strip().upper()
            if donor_pan:
                clean_display_name = re.sub(rf"\s*-\s*{re.escape(donor_pan)}\s*$", "", clean_display_name, flags=re.IGNORECASE).strip()
            if not clean_display_name:
                clean_display_name = canonical_donor_name
        donation.display_name = clean_display_name
        donation.reference_name = request.POST.get("reference_name")
        donation.donation_category_id = fk(request.POST.get("donation_category"))
        donation.donation_sub_category_id = fk(request.POST.get("donation_sub_category"))
        donation.donation_amount_declared = float(request.POST.get("donation_amount_declared") or 0)
        donation.donation_amount_paid = float(request.POST.get("donation_amount_paid") or 0)
        donation_date_raw = request.POST.get("donation_date")
        donation.donation_date = (donation_date_raw if donation_date_raw else timezone.now().date())
        donation.place_of_donation = request.POST.get("place_of_donation")
        donation.donation_received_by = request.POST.get("donation_received_by")
        donation.description = request.POST.get("description")
        donation.payment_method_id = fk(request.POST.get("payment_method"))
        donation.payment_status_id = fk(request.POST.get("payment_status"))
        donation.name_of_bank = request.POST.get("name_of_bank")
        donation.branch = request.POST.get("branch")
        donation.transaction_id = request.POST.get("transaction_id")
        donation.check_no = request.POST.get("check_no")
        donation.save()

        messages.success(request, "Donation updated successfully!")
        return redirect("donation_summary", donation.id)
    return render(request, "donation_summary.html", {
        "donation": donation,
        "donors": donors,
        "donation_categories": donation_categories,
        "donation_sub_categories": donation_sub_categories,
        "payment_methods": payment_methods,
        "payment_statuses": payment_statuses,
        "today": today,
    })

from django.http import JsonResponse

def donation_detail_ajax(request, donation_id):
    donation = get_object_or_404(Donation, id=donation_id)
    return JsonResponse({
        "donor": donation.donor_id,
        "display_name": donation.display_name,
        "reference_name": donation.reference_name,
        "donation_category": donation.donation_category_id,
        "donation_sub_category": donation.donation_sub_category_id,
        "declared_amount": donation.donation_amount_declared,
        "paid_amount": donation.donation_amount_paid,
        "payment_method": donation.payment_method_id,
        "payment_status": donation.payment_status_id,
        "donation_date": donation.donation_date.strftime("%Y-%m-%d") if donation.donation_date else "",
        "place_of_donation": donation.place_of_donation,
        "donation_received_by": donation.donation_received_by,
        "description": donation.description,
    })

def donation_summary_ajax(request, donor_id):
    donations = Donation.objects.filter(donor_id=donor_id)
    totals = donations.aggregate(
        total_declared=Sum("donation_amount_declared"),
        total_paid=Sum("donation_amount_paid")
    )
    total_declared = totals["total_declared"] or 0
    total_paid = totals["total_paid"] or 0
    remaining = total_declared - total_paid
    last_donation = donations.order_by("-id").first()

    return JsonResponse({
        "total_declared": total_declared,
        "total_paid": total_paid,
        "remaining": remaining,
        "last_category": (
            last_donation.donation_category_id if last_donation else None
        ),
        "last_sub_category": (
            last_donation.donation_sub_category_id if last_donation else None
        ),
        "last_payment_method": (
            last_donation.payment_method_id if last_donation else None
        ),
        "last_payment_status": (
            last_donation.payment_status_id if last_donation else None
        ),
        "transaction_id": last_donation.transaction_id if last_donation else "",
        "check_no": last_donation.check_no if last_donation else "",
    })

def donation_list(request):
    donations = Donation.objects.all().select_related('donor')
    return render(request, 'donation-list.html', {'donations': donations})

from xhtml2pdf import pisa
import os
from django.conf import settings
def link_callback(uri, rel):
    """
    Convert HTML image paths to absolute filesystem paths for xhtml2pdf
    """
    if uri.startswith(settings.STATIC_URL):
        path = os.path.join(settings.STATIC_ROOT, uri.replace(settings.STATIC_URL, ""))
    elif uri.startswith(settings.MEDIA_URL):
        path = os.path.join(settings.MEDIA_ROOT, uri.replace(settings.MEDIA_URL, ""))
    else:
        return uri

    if not os.path.isfile(path):
        raise Exception(f"Media URI must start with {settings.STATIC_URL} or {settings.MEDIA_URL}")
    return path

from io import BytesIO
from django.core.files.base import ContentFile
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A5
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader

def donation_receipt_preview(request, id):
    donation = get_object_or_404(
        Donation.objects.select_related(
            'donor', 'donation_category', 'donation_sub_category',
            'payment_method', 'payment_status', 'created_by', 'updated_by'
        ),
        id=id
    )
    logo_url = request.build_absolute_uri(settings.STATIC_URL + "images/alogo.png")
    signature_url = request.build_absolute_uri(settings.STATIC_URL + "images/signature.png")
    facebook_icon = request.build_absolute_uri(settings.STATIC_URL + "images/facebook.png")
    instagram_icon = request.build_absolute_uri(settings.STATIC_URL + "images/instagram.png")
    youtube_icon = request.build_absolute_uri(settings.STATIC_URL + "images/youtube.png")
    globe_icon = request.build_absolute_uri(settings.STATIC_URL + "images/globe.png")
    return render(request, "donation_receipt.html", {
        "donation": donation,
        "signature_url": signature_url,
        "facebook_icon": facebook_icon,
        "instagram_icon": instagram_icon,
        "youtube_icon": youtube_icon,
        "globe_icon": globe_icon,
        "preview": True,
        "logo_url": logo_url,
    })
from django.template.loader import render_to_string
from reportlab.lib.colors import HexColor, black
from xhtml2pdf import pisa
from reportlab.lib.pagesizes import A5, landscape
import os
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib import colors

def download_receipt_pdf(request, id):
    donation = get_object_or_404(
        Donation.objects.select_related(
            'donor', 'donation_category', 'donation_sub_category',
            'payment_method', 'payment_status', 'created_by', 'updated_by'
        ),
        id=id
    )

    logo_url = request.build_absolute_uri(
        settings.STATIC_URL + "images/alogo.png"
    )
    signature_url = request.build_absolute_uri(
        settings.STATIC_URL + "images/signature.png"
    )
    facebook_icon = request.build_absolute_uri(
        settings.STATIC_URL + "images/facebook.png"
    )
    instagram_icon = request.build_absolute_uri(
        settings.STATIC_URL + "images/instagram.png"
    )
    youtube_icon = request.build_absolute_uri(
        settings.STATIC_URL + "images/youtube.png"
    )
    globe_icon = request.build_absolute_uri(
        settings.STATIC_URL + "images/globe.png"
    )

    html = render_to_string(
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

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="donation_receipt_{donation.receipt_id or donation.id}.pdf"'
    )

    pisa.CreatePDF(html, dest=response)

    return response

def donation_payment_receipt_view(request, id):
    payment = get_object_or_404(
        DonationPaymentBox.objects.select_related(
            "owner", "donation_box", "donation_box__collector",
            "opened_by", "opened_by_employee", "received_by", "payment_mode",
            "verified_by", "created_by", "updated_by"
        ),
        id=id,
        is_deleted=False
    )
    donor = payment.owner
    owner = payment.owner
    logo_url = request.build_absolute_uri(settings.STATIC_URL + "images/alogo.png")
    signature_url = request.build_absolute_uri(settings.STATIC_URL + "images/signature.png")
    facebook_icon = request.build_absolute_uri(settings.STATIC_URL + "images/facebook.png")
    instagram_icon = request.build_absolute_uri(settings.STATIC_URL + "images/instagram.png")
    youtube_icon = request.build_absolute_uri(settings.STATIC_URL + "images/youtube.png")
    globe_icon = request.build_absolute_uri(settings.STATIC_URL + "images/globe.png")

    return render(
        request,
        "donation_owner_receipt_pdf.html",
        {
            "payment": payment,
            "donor":donor,
            "owner": owner,
            "logo_url": logo_url,
            "signature_url": signature_url,
            "facebook_icon": facebook_icon,
            "instagram_icon": instagram_icon,
            "youtube_icon": youtube_icon,
            "globe_icon": globe_icon,
            "preview": True,
        }
    )

def donation_payment_receipt_pdf(request, id):
    payment = get_object_or_404(
        DonationPaymentBox.objects.select_related(
            "owner", "donation_box", "donation_box__collector",
            "opened_by", "opened_by_employee", "received_by", "payment_mode",
            "verified_by", "created_by", "updated_by"
        ),
        id=id,
        is_deleted=False
    )
    donor = payment.owner
    owner = payment.owner
    logo_url = request.build_absolute_uri(settings.STATIC_URL + "images/alogo.png")
    signature_url = request.build_absolute_uri(settings.STATIC_URL + "images/signature.png")
    facebook_icon = request.build_absolute_uri(
        settings.STATIC_URL + "images/facebook.png"
    )
    instagram_icon = request.build_absolute_uri(
        settings.STATIC_URL + "images/instagram.png"
    )
    youtube_icon = request.build_absolute_uri(
        settings.STATIC_URL + "images/youtube.png"
    )
    globe_icon = request.build_absolute_uri(
        settings.STATIC_URL + "images/globe.png"
    )
    owner = payment.owner
    owner_contact = payment.mobile_number
    if not owner_contact and owner:
        for attr in ("contact_number", "whatsapp_number", "mobile_no", "phone", "username", "email"):
            owner_contact = getattr(owner, attr, None)
            if owner_contact:
                break
    html = render_to_string("donation_owner_receipt_pdf.html", {
        "payment": payment,
        "donor":donor,
        "logo_url": logo_url,
        "owner_contact": owner_contact,
        "pdf": True,
        "signature_url": signature_url,
        "facebook_icon": facebook_icon,
        "instagram_icon": instagram_icon,
        "youtube_icon": youtube_icon,
        "globe_icon": globe_icon,
    })
    response = HttpResponse(content_type="application/pdf")
    response['Content-Disposition'] = f'attachment; filename="donation_payment_{payment.id}.pdf"'
    try:
        pisa_status = pisa.CreatePDF(html, dest=response, link_callback=link_callback)
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        return HttpResponse(f"PDF generation error: {e}\n\n{tb}", status=500)

    if getattr(pisa_status, 'err', False):
        return HttpResponse("Error generating PDF", status=500)

    return response

from datetime import date, timedelta
@login_required
def search_employee(request):
    emp_q = request.GET.get('emp_q', '').strip()
    employees = Employee.objects.select_related(
        "department", "position", "designation", "id_type",
        "created_by", "updated_by", "deleted_by",
    ).all().order_by("-updated_at", "-id")

    if emp_q:
        employees = employees.filter(
            Q(first_name__icontains=emp_q) |
            Q(middle_name__icontains=emp_q) |
            Q(last_name__icontains=emp_q) |
            Q(contact_number__icontains=emp_q) |
            Q(whatsapp_number__icontains=emp_q) |
            Q(email__icontains=emp_q) |
            Q(department__lookup_name__icontains=emp_q) |
            Q(designation__lookup_name__icontains=emp_q) |
            Q(position__lookup_name__icontains=emp_q) |
            Q(city__icontains=emp_q)
        )

    if request.GET.get('download') == '1':
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="employees.csv"'
        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Salutation', 'First Name', 'Middle Name', 'Last Name',
            'Gender', 'Blood Group', 'Contact Number', 'WhatsApp Number', 'Email',
            'DOB', 'Age', 'Native Place',
            'Department', 'Designation', 'Position',
            'Address', 'Area', 'City', 'State', 'Country', 'Postal Code',
            'ID Type', 'ID Number', 'ID Proof Image', 'PAN Number', 'PAN Card Image',
            'Created By', 'Created At', 'Updated By', 'Updated At',
            'Deleted By', 'Deleted At', 'Is Deleted',
        ])
        for emp in employees:
            writer.writerow([
                emp.id,
                emp.salutation or '',
                emp.first_name or '',
                emp.middle_name or '',
                emp.last_name or '',
                emp.gender or '',
                emp.blood_group or '',
                emp.contact_number or '',
                emp.whatsapp_number or '',
                emp.email or '',
                emp.date_of_birth or '',
                emp.age if emp.age is not None else '',
                emp.native_place or '',
                _csv_lookup(emp.department),
                _csv_lookup(emp.designation),
                _csv_lookup(emp.position),
                emp.address or '',
                emp.area or '',
                emp.city or '',
                emp.state or '',
                emp.country or '',
                emp.postal_code or '',
                _csv_lookup(emp.id_type),
                emp.id_number or '',
                _csv_file_url(emp.id_proof_image),
                emp.pan_number or '',
                _csv_file_url(emp.pan_card_image),
                _csv_user(emp.created_by),
                emp.created_at or '',
                _csv_user(emp.updated_by),
                emp.updated_at or '',
                _csv_user(emp.deleted_by),
                emp.deleted_at or '',
                emp.is_deleted,
            ])
        return response

    context = get_welcome_context(request, employees=employees, extra_context={
        "active_tab": "Employee Management System",
        "emp_q": emp_q,
    })
    return render(request, "welcome.html", context)


def download_donor_report(request):
    if request.GET.get('type') == 'Employee':
        q = request.GET.copy()
        q['download'] = '1'
        request.GET = q
        return search_employee(request)

    days = request.GET.get('days')
    donors = []
    label = ""

    if days:
        days = int(days)
        start_date = date.today() - timedelta(days=days)
        donors = DonorVolunteer.objects.filter(created_at__date__gte=start_date)
        label = f"Last {days} Days"
        response = HttpResponse(content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="donor_report_{days}_days.pdf"'
        p = canvas.Canvas(response, pagesize=A5)
        width, height = A5
        p.setFont("Helvetica-Bold", 16)
        p.drawString(180, height - 50, f"Donor Report - {label}")
        p.setFont("Helvetica-Bold", 12)
        y = height - 100
        p.drawString(50, y, "Name")
        p.drawString(250, y, "Person Type")
        p.drawString(400, y, "City")
        y -= 20
        p.setFont("Helvetica", 11)
        for donor in donors:
            full_name = f"{donor.first_name} {donor.last_name}"
            p.drawString(50, y, full_name)
            p.drawString(250, y, donor.person_type)
            p.drawString(400, y, donor.city)
            y -= 20

            if y < 50:
                p.showPage()
                p.setFont("Helvetica", 11)
                y = height - 50

        p.showPage()
        p.save()
        return response

    return render(request, 'download_donor_report.html')

def user_list(request):
    users = User.objects.filter(userprofile__is_deleted=False)
    return render(request, 'user_list.html', {'users': users})

GREEN = HexColor("#0c6d34")
LIGHT_GREEN = HexColor("#f0f7f3")
GRAY = HexColor("#666666")
def donation_receipt_view(request, donation_id):
    """Generate a PDF receipt for the donation, save it to the model, and return it as an HTTP response."""
    donation = get_object_or_404(Donation, id=donation_id)
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A5)
    width, height = A5
    margin = 15 * mm
    y = height - margin
    line = 14
    # ================= HEADER BAR =================
    c.setFillColor(GREEN)
    c.rect(0, height - 12, width, 12, stroke=0, fill=1)
    c.setFillColor(black)
    # ================= LOGO =================
    logo_path = os.path.join(settings.BASE_DIR, "static/images/logo.png")
    if os.path.exists(logo_path):
        c.drawImage(
            ImageReader(logo_path),
            width - margin - 40,
            y - 40,
            width=35,
            height=35,
            preserveAspectRatio=True,
            mask="auto",
        )

    # ================= TITLE =================
    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(width / 2, y, "BHAGWAN MAHAVIR PASHU RAKSHA KENDRA")

    y -= line + 4
    c.setFont("Helvetica", 9)
    c.drawCentredString(width / 2, y, "Organised by : Sheth Shri Lalji Velji Shah")
    y -= line
    c.drawCentredString(width / 2, y, "Inspired by : Shri Jadavji Ravji Gangar")
    y -= line
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(width / 2, y, "'Anchorwala Ahinsadham'")
    y -= line * 1.5
    # ================= RECEIPT META =================
    c.setFont("Helvetica", 9)
    c.drawString(margin, y, f"Receipt No : {donation.receipt_id}")
    c.drawRightString(width - margin, y, f"Date : {donation.donation_date}")
    if donation.place_of_donation:
        y -= 10
        c.drawString(margin, y, f"({donation.place_of_donation})")
        y -= (line * 1.5 - 10)
    else:
        y -= line * 1.5
    # ================= SECTION: DONOR =================
    c.setFillColor(LIGHT_GREEN)
    c.rect(margin, y - 12, width - 2 * margin, 14, stroke=0, fill=1)
    c.setFillColor(GREEN)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(margin + 6, y - 8, "Donor Details")
    c.setFillColor(black)
    y -= line * 1.5
    c.setFont("Helvetica", 9)
    donor = getattr(donation, "donor", None)
    donor_name = ""
    donor_mobile = ""
    donor_address = ""
    if donor:
        donor_name = f"{donor.first_name or ''} {donor.last_name or ''}".strip()
        donor_mobile = getattr(donor, "contact_number", "")
        donor_address = getattr(donor, "address", "")
    c.drawString(margin, y, f"Name : {donor_name}")
    y -= line
    c.drawString(margin, y, f"Mobile : {donor_mobile}")
    y -= line
    c.drawString(margin, y, f"Address : {donor_address}")
    y -= line * 1.5
    # ================= SECTION: DONATION =================
    c.setFillColor(LIGHT_GREEN)
    c.rect(margin, y - 12, width - 2 * margin, 14, stroke=0, fill=1)
    c.setFillColor(GREEN)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(margin + 6, y - 8, "Donation Details")
    c.setFillColor(black)
    y -= line * 1.5
    c.setFont("Helvetica", 9)
    c.drawString(margin, y, f"Category : {getattr(donation, 'donation_category', '')}")
    y -= line
    c.drawString(margin, y, f"Payment Mode : {getattr(donation, 'payment_method', '')}")
    y -= line
    c.drawString(margin, y, f"Payment Status : {getattr(donation, 'payment_status', '')}")

    y -= line * 1.2

    # ================= AMOUNT =================
    c.setFont("Helvetica-Bold", 11)
    c.setFillColor(GREEN)
    total_paid = getattr(donation, 'donation_amount_paid', 0)
    c.drawRightString(width - margin, y, f"TOTAL : ₹ {total_paid}")
    c.setFillColor(black)

    y -= line * 2

    # ================= FOOTER =================
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(width / 2, y, "Thank you for your valuable Donation")

    y -= line * 2
    c.setFont("Helvetica", 9)
    c.drawRightString(width - margin, y, "Authorized Signatory")
    c.showPage()
    c.save()
    buffer.seek(0)
    pdf_data = buffer.getvalue()
    try:
        if hasattr(donation, 'receipt') and donation.receipt:
            try:
                donation.receipt.delete(save=False)
            except Exception:
                pass
    except Exception:
        pass
    file_name = f"donation_receipt_{getattr(donation, 'receipt_id', donation_id)}.pdf"
    if hasattr(donation, 'receipt'):
        try:
            donation.receipt.save(file_name, ContentFile(pdf_data))
            donation.save()
        except Exception:
            receipts_dir = os.path.join(settings.MEDIA_ROOT, 'receipts')
            os.makedirs(receipts_dir, exist_ok=True)
            file_path = os.path.join(receipts_dir, file_name)
            with open(file_path, 'wb') as f:
                f.write(pdf_data)
    else:
        receipts_dir = os.path.join(settings.MEDIA_ROOT, 'receipts')
        os.makedirs(receipts_dir, exist_ok=True)
        file_path = os.path.join(receipts_dir, file_name)
        with open(file_path, 'wb') as f:
            f.write(pdf_data)
    buffer.close()
    response = HttpResponse(pdf_data, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{file_name}"'
    return response

from .models import DonationPaymentBox, DonationBox
from django.core.mail import send_mail
from django.utils import timezone
from django.core.serializers.json import DjangoJSONEncoder
import json
def _resolve_danpeti_opened_by(opened_by_id):
    """
    Resolve Opened By from the Daanpeti form.
    The form's Opened By dropdown submits Employee IDs; keep DonorVolunteer
    as fallback for legacy callers.
    """
    if not opened_by_id:
        return None, None
    emp = Employee.objects.filter(id=opened_by_id, is_deleted=False).first()
    if emp:
        return emp, None
    dv = DonorVolunteer.objects.filter(id=opened_by_id, is_deleted=False).first()
    return None, dv


def _mapped_active_donation_boxes_qs():
    """Return active DonationBoxes that have an active mapped Box Owner (OwnerDetail)."""
    return DonationBox.objects.filter(
        is_deleted=False,
        status="Active",
        owner_detail__isnull=False,
        owner_detail__is_deleted=False,
    ).select_related("owner_detail").order_by("donation_id")


def _serialize_mapped_box_owner(box):
    """Build owner autofill dictionary for a DonationBox using its mapped OwnerDetail (or DonorVolunteer fallback)."""
    if not box:
        return None
    od = getattr(box, "owner_detail", None)
    if od and not od.is_deleted:
        address = ", ".join(filter(None, [
            od.address_line_1,
            od.address_line_2,
            od.area,
            od.city,
            od.state,
            od.postal_code,
        ]))
        return {
            "box_id": box.id,
            "owner_id": od.id,
            "owner_name": str(od),
            "first_name": od.first_name or "",
            "middle_name": od.middle_name or "",
            "last_name": od.last_name or "",
            "mobile_number": od.whatsapp_number or od.contact_number or "",
            "pan_number": od.pan_number or "",
            "address": address,
        }
    dv = DonorVolunteer.objects.filter(donor_box=box, is_deleted=False).first()
    if dv:
        address = ", ".join(filter(None, [dv.address, dv.city, dv.state, dv.postal_code]))
        return {
            "box_id": box.id,
            "owner_id": dv.id,
            "owner_name": f"{dv.first_name or ''} {dv.last_name or ''}".strip(),
            "first_name": dv.first_name or "",
            "middle_name": dv.middle_name or "",
            "last_name": dv.last_name or "",
            "mobile_number": dv.whatsapp_number or dv.contact_number or "",
            "pan_number": dv.pan_number or "",
            "address": address,
        }
    return None


def search_mapped_donation_boxes(request):
    """Paginated Select2 search endpoint returning only Active boxes mapped to an OwnerDetail."""
    from django.core.paginator import Paginator

    q = (request.GET.get("q") or "").strip()
    try:
        page_num = max(1, int(request.GET.get("page") or 1))
    except (TypeError, ValueError):
        page_num = 1

    qs = _mapped_active_donation_boxes_qs()
    if q:
        qs = qs.filter(
            Q(donation_id__icontains=q)
            | Q(owner_detail__business_name__icontains=q)
            | Q(owner_detail__first_name__icontains=q)
            | Q(owner_detail__middle_name__icontains=q)
            | Q(owner_detail__last_name__icontains=q)
            | Q(owner_detail__contact_number__icontains=q)
            | Q(owner_detail__whatsapp_number__icontains=q)
        )

    paginator = Paginator(qs, 30)
    page_obj = paginator.get_page(page_num)

    results = []
    for box in page_obj.object_list:
        owner_display = box.owner_display_name or box.box_owner or "Donation Box"
        results.append({
            "id": box.id,
            "text": f"{owner_display} (ID: {box.donation_id})",
            "owner_info": _serialize_mapped_box_owner(box),
        })

    return JsonResponse({
        "results": results,
        "pagination": {"more": page_obj.has_next()},
    })


def add_donation_payment(request, box_id=None):
    import re
    from decimal import Decimal, InvalidOperation

    # If accessed without a specific box_id (internal CRM route), require login
    if not box_id and not request.user.is_authenticated:
        return redirect(f"{settings.LOGIN_URL}?next={request.path}")

    current_box = None
    if box_id:
        if str(box_id).isdigit():
            current_box = DonationBox.objects.filter(id=int(box_id), is_deleted=False).first()
        if not current_box:
            current_box = DonationBox.objects.filter(donation_id__iexact=str(box_id).strip(), is_deleted=False).first()

        if not current_box:
            return render(request, "danpeti_box_invalid.html", {
                "error_title": "Donation Box Not Found",
                "error_message": f"The requested Donation Box (ID: '{box_id}') does not exist or has been removed.",
                "box_id": box_id,
            }, status=404)

        if current_box.status != "Active":
            return render(request, "danpeti_box_invalid.html", {
                "error_title": "Donation Box Inactive",
                "error_message": f"This Donation Box ({current_box.donation_id}) is currently {current_box.status.lower()} and not active for donations.",
                "box_id": box_id,
                "current_box": current_box,
            }, status=400)
    else:
        selected_donation_box_id = request.session.get("selected_donation_box_id")
        if selected_donation_box_id:
            current_box = _mapped_active_donation_boxes_qs().filter(id=selected_donation_box_id).first()

    payment_type = LookupType.objects.filter(
        Q(type_name__iexact="payment_mode") | Q(type_name__iexact="Payment Method"),
        is_deleted=False
    ).first()

    payment_modes = Lookup.objects.filter(
        lookup_type=payment_type,
        is_deleted=False
    ) if payment_type else Lookup.objects.none()

    mapped_boxes_qs = _mapped_active_donation_boxes_qs()
    donation_boxes = list(mapped_boxes_qs[:50])

    donor_volunteers = Employee.objects.filter(
        is_deleted=False
    ).only('id', 'first_name', 'last_name', 'contact_number', 'whatsapp_number')

    box_owner_map = []
    seen_box_ids = set()
    for ob in donation_boxes:
        serialized = _serialize_mapped_box_owner(ob)
        if serialized:
            box_owner_map.append(serialized)
            seen_box_ids.add(ob.id)

    if current_box and current_box.id not in seen_box_ids:
        serialized = _serialize_mapped_box_owner(current_box)
        if not serialized:
            owner_name = current_box.owner_display_name or current_box.box_owner or ""
            serialized = {
                "box_id": current_box.id,
                "owner_id": current_box.owner_detail_id,
                "owner_name": owner_name,
                "first_name": owner_name,
                "middle_name": "",
                "last_name": "",
                "mobile_number": "",
                "pan_number": "",
                "address": "",
            }
        box_owner_map.append(serialized)
        seen_box_ids.add(current_box.id)

    selected_donation_box_id = current_box.id if current_box else request.session.get("selected_donation_box_id")

    def _render_form(form_data):
        boxes_for_render = list(donation_boxes)
        map_for_render = list(box_owner_map)
        render_seen_ids = set(seen_box_ids)

        posted_box_raw = (form_data or {}).get("donation_box")
        if posted_box_raw and str(posted_box_raw).isdigit():
            posted_box_id = int(posted_box_raw)
            if not any(b.id == posted_box_id for b in boxes_for_render):
                extra_box = mapped_boxes_qs.filter(id=posted_box_id).first()
                if extra_box:
                    boxes_for_render.insert(0, extra_box)
                    if extra_box.id not in render_seen_ids:
                        extra_serialized = _serialize_mapped_box_owner(extra_box)
                        if extra_serialized:
                            map_for_render.append(extra_serialized)
                            render_seen_ids.add(extra_box.id)

        ctx = {
            "current_box": current_box,
            "donation_boxes": boxes_for_render,
            "payment_modes": payment_modes,
            "donor_volunteers": donor_volunteers,
            "box_owner_map": json.dumps(map_for_render, cls=DjangoJSONEncoder),
            "current_time": timezone.localtime(timezone.now()),
            "RAZORPAY_KEY_ID": settings.RAZORPAY_KEY_ID,
            "form_data": form_data,
            "selected_box_id": current_box.id if current_box else selected_donation_box_id,
        }
        return render(request, "add_donationbox_payment.html", ctx)

    if request.method == "POST":
        donor_type = request.POST.get("donor_type", "").strip()
        if donor_type == "Daanpeti Donor":
            donor_type = "Danpeti Owner"
        first_name = request.POST.get("first_name", "").strip()
        middle_name = request.POST.get("middle_name", "").strip()
        last_name = request.POST.get("last_name", "").strip()
        mobile_number = request.POST.get("mobile_number", "").strip()
        amount_raw = request.POST.get("amount", "").strip()
        want_80g = request.POST.get("want_80g") in ["true", "on", "1", True]
        pan_number = request.POST.get("pan_number", "").strip().upper()
        # When current_box is defined from URL, bind to it directly!
        donation_box_id = current_box.id if current_box else request.POST.get("donation_box")
        opened_by_id = request.POST.get("opened_by")
        received_by_id = request.POST.get("received_by")
        payment_mode_id = request.POST.get("payment_mode")
        name_of_bank = request.POST.get("name_of_bank", "").strip()
        branch = request.POST.get("branch", "").strip()
        transaction_id = request.POST.get("transaction_id", "").strip()
        date_time = request.POST.get("date_time")
        i_witness = request.POST.get("i_witness", "").strip()
        address = request.POST.get("address", "").strip()

        form_data = {
            "donor_type": donor_type or "Danpeti Owner",
            "first_name": first_name,
            "middle_name": middle_name,
            "last_name": last_name,
            "mobile_number": mobile_number,
            "amount": amount_raw,
            "want_80g": want_80g,
            "pan_number": pan_number,
            "donation_box": str(donation_box_id) if donation_box_id else "",
            "opened_by": opened_by_id,
            "received_by": received_by_id,
            "payment_mode": payment_mode_id,
            "name_of_bank": name_of_bank,
            "branch": branch,
            "transaction_id": transaction_id,
            "date_time": date_time,
            "i_witness": i_witness,
            "address": address,
        }

        # 1. Contributor Type Validation
        if donor_type not in ["Donor", "Danpeti Owner"]:
            messages.error(request, "Please select contributor type: Donor or Danpeti Owner.")
            return _render_form(form_data)

        # 2. First Name & Last Name Mandatory
        if not first_name:
            messages.error(request, "First Name is mandatory.")
            return _render_form(form_data)

        if not last_name:
            messages.error(request, "Last Name is mandatory.")
            return _render_form(form_data)

        # 3. Mobile Number Mandatory (10 digits, strip +91/country code if present)
        clean_mobile = re.sub(r'\D', '', mobile_number)
        if len(clean_mobile) >= 10:
            clean_mobile = clean_mobile[-10:]
        if len(clean_mobile) != 10:
            messages.error(request, "Please provide a valid 10-digit Mobile / WhatsApp number to receive receipts.")
            return _render_form(form_data)

        # 4. Amount Mandatory (in INR)
        try:
            amount = Decimal(amount_raw)
            if amount <= 0:
                raise ValueError("Amount must be greater than zero.")
        except (ValueError, TypeError, InvalidOperation):
            messages.error(request, "Please enter a valid donation amount in ₹.")
            return _render_form(form_data)

        # 5. PAN Card Logic (Conditional):
        # Mandatory when Amount > 5000 OR 80G benefit checkbox is selected.
        is_pan_required = (amount > Decimal('5000')) or want_80g
        pan_regex = r'^[A-Z]{5}[0-9]{4}[A-Z]{1}$'

        if is_pan_required:
            if not pan_number:
                reasons = []
                if amount > Decimal('5000'):
                    reasons.append("donation amount is more than ₹5,000")
                if want_80g:
                    reasons.append("80G benefit is selected")
                messages.error(request, f"PAN Card Number is mandatory when {' and '.join(reasons)}.")
                return _render_form(form_data)
            elif not re.match(pan_regex, pan_number):
                messages.error(request, "Please enter a valid 10-character PAN Card Number (e.g. ABCDE1234F).")
                return _render_form(form_data)
        else:
            if pan_number and not re.match(pan_regex, pan_number):
                messages.error(request, "Please enter a valid 10-character PAN Card Number (e.g. ABCDE1234F).")
                return _render_form(form_data)

        # 6. Donation Box: Strict resolution from URL context or validated POST
        if current_box:
            donation_box = current_box
        else:
            if not donation_box_id and donor_type == "Donor":
                donation_box = (
                    _mapped_active_donation_boxes_qs().first()
                    or DonationBox.objects.filter(status="Active", is_deleted=False).first()
                )
            elif not donation_box_id:
                messages.error(request, "Please select a Donation Box.")
                return _render_form(form_data)
            else:
                donation_box = get_object_or_404(DonationBox, id=donation_box_id, is_deleted=False)

        if not donation_box or donation_box.status != "Active":
            messages.error(request, f"Donation Box ({donation_box.donation_id if donation_box else ''}) is inactive or not found.")
            return _render_form(form_data)

        if donor_type == "Danpeti Owner" and (not donation_box.owner_detail or donation_box.owner_detail.is_deleted):
            messages.error(request, f"Donation Box ({donation_box.donation_id}) does not have a mapped Box Owner (Daanpeti Donor).")
            return _render_form(form_data)

        # 7. Payment Mode
        if not payment_mode_id and donor_type == "Donor":
            default_mode = Lookup.objects.filter(
                Q(lookup_name__icontains="online") | Q(lookup_name__icontains="upi") | Q(lookup_name__icontains="cash"),
                lookup_type=payment_type,
                is_deleted=False
            ).first() or payment_modes.first()
            if default_mode:
                payment_mode_id = default_mode.id

        if not payment_mode_id:
            messages.error(request, "Please select payment mode.")
            return _render_form(form_data)

        payment_mode = Lookup.objects.filter(id=payment_mode_id).first()

        opened_by_employee, opened_by = _resolve_danpeti_opened_by(opened_by_id)
        received_by = DonorVolunteer.objects.filter(id=received_by_id).first() if received_by_id else None

        # Link/Update DonorVolunteer record
        user_for_audit = request.user if request.user.is_authenticated else None
        if donor_type == "Danpeti Owner":
            owner = DonorVolunteer.objects.filter(
                donor_box=donation_box,
                is_deleted=False
            ).first()
            if owner:
                updated_owner = False
                if clean_mobile and not owner.whatsapp_number:
                    owner.whatsapp_number = clean_mobile
                    updated_owner = True
                if clean_mobile and not owner.contact_number:
                    owner.contact_number = clean_mobile
                    updated_owner = True
                if pan_number and not owner.pan_number:
                    owner.pan_number = pan_number
                    updated_owner = True
                if updated_owner:
                    owner.save()
        else:
            owner = DonorVolunteer.objects.filter(contact_number=clean_mobile, is_deleted=False).first()
            if not owner:
                donor_type_lookup = Lookup.objects.filter(lookup_name__iexact="Donor", is_deleted=False).first()
                owner = DonorVolunteer.objects.create(
                    first_name=first_name,
                    middle_name=middle_name or None,
                    last_name=last_name,
                    contact_number=clean_mobile,
                    whatsapp_number=clean_mobile,
                    pan_number=pan_number or None,
                    address=address or None,
                    person_type=donor_type_lookup,
                    created_by=user_for_audit,
                )
            else:
                updated_owner = False
                if pan_number and not owner.pan_number:
                    owner.pan_number = pan_number
                    updated_owner = True
                if updated_owner:
                    owner.save()

        payment = DonationPaymentBox.objects.create(
            donor_type=donor_type,
            first_name=first_name,
            middle_name=middle_name or None,
            last_name=last_name,
            mobile_number=clean_mobile,
            pan_number=pan_number or None,
            want_80g=want_80g,
            owner=owner,
            donation_box=donation_box,
            address=address or (owner.address if owner else ""),
            opened_by=opened_by,
            opened_by_employee=opened_by_employee,
            received_by=received_by,
            amount=amount,
            payment_mode=payment_mode,
            name_of_bank=name_of_bank or None,
            branch=branch or None,
            transaction_id=transaction_id or None,
            date_time=date_time or timezone.now(),
            i_witness=i_witness or None,
            created_by=user_for_audit,
            updated_by=user_for_audit,
        )

        request.session.pop("selected_donation_box_id", None)
        if request.user.is_authenticated:
            messages.success(request, f"Danpeti Donation of ₹{amount} added successfully!")
            return redirect("danpeti_page")
        else:
            messages.success(request, f"Thank you! Your Danpeti Donation of ₹{amount} was submitted successfully.")
            return redirect("donation_payment_receipt_view", id=payment.id)

    form_data = {"donor_type": "Danpeti Owner"}
    return _render_form(form_data)


@require_POST
def danpeti_create_order(request):
    import re
    from decimal import Decimal, InvalidOperation
    import razorpay

    try:
        first_name = request.POST.get("first_name", "").strip()
        middle_name = request.POST.get("middle_name", "").strip()
        last_name = request.POST.get("last_name", "").strip()
        mobile_number = request.POST.get("mobile_number", "").strip()
        amount_raw = request.POST.get("amount", "").strip()
        want_80g = request.POST.get("want_80g") in ["true", "on", "1", True]
        pan_number = request.POST.get("pan_number", "").strip().upper()
        donation_box_id = request.POST.get("donation_box", "").strip()
        address = request.POST.get("address", "").strip()

        # 1. Validation
        if not first_name:
            return JsonResponse({"success": False, "error": "First Name is mandatory."}, status=400)
        if not last_name:
            return JsonResponse({"success": False, "error": "Last Name is mandatory."}, status=400)

        clean_mobile = re.sub(r'\D', '', mobile_number)
        if len(clean_mobile) >= 10:
            clean_mobile = clean_mobile[-10:]
        if len(clean_mobile) != 10:
            return JsonResponse({"success": False, "error": "Valid 10-digit mobile number is mandatory."}, status=400)

        try:
            amount = Decimal(amount_raw)
            if amount <= 0:
                raise ValueError()
        except (ValueError, TypeError, InvalidOperation):
            return JsonResponse({"success": False, "error": "Please enter a valid donation amount in ₹."}, status=400)

        is_pan_required = (amount > Decimal('5000')) or want_80g
        pan_regex = r'^[A-Z]{5}[0-9]{4}[A-Z]{1}$'
        if is_pan_required:
            if not pan_number or not re.match(pan_regex, pan_number):
                return JsonResponse({"success": False, "error": "Valid 10-character PAN is mandatory when amount ≥ ₹5,000 or 80G benefit is selected."}, status=400)
        elif pan_number and not re.match(pan_regex, pan_number):
            return JsonResponse({"success": False, "error": "Please enter a valid 10-character PAN."}, status=400)

        # 2. Resolve Donation Box
        donation_box = None
        if donation_box_id:
            if str(donation_box_id).isdigit():
                donation_box = DonationBox.objects.filter(id=int(donation_box_id), is_deleted=False).first()
            if not donation_box:
                donation_box = DonationBox.objects.filter(donation_id__iexact=str(donation_box_id).strip(), is_deleted=False).first()

        if not donation_box:
            donation_box = DonationBox.objects.filter(status="Active", is_deleted=False).first()

        if not donation_box or donation_box.status != "Active":
            return JsonResponse({"success": False, "error": "Selected donation box is inactive or not found."}, status=400)

        # 3. Resolve or Create DonorVolunteer
        user_for_audit = request.user if request.user.is_authenticated else None
        donor = DonorVolunteer.objects.filter(contact_number=clean_mobile, is_deleted=False).first()
        if not donor:
            donor_type_lookup = Lookup.objects.filter(lookup_name__iexact="Donor", is_deleted=False).first()
            donor = DonorVolunteer.objects.create(
                first_name=first_name,
                middle_name=middle_name or None,
                last_name=last_name,
                contact_number=clean_mobile,
                whatsapp_number=clean_mobile,
                pan_number=pan_number or None,
                address=address or None,
                person_type=donor_type_lookup,
                created_by=user_for_audit,
            )
        else:
            updated_donor = False
            if pan_number and not donor.pan_number:
                donor.pan_number = pan_number
                updated_donor = True
            if address and not donor.address:
                donor.address = address
                updated_donor = True
            if updated_donor:
                donor.save()

        # 4. Resolve Payment Mode Lookup (Razorpay / Online)
        payment_type = LookupType.objects.filter(
            Q(type_name__iexact="Payment Method") | Q(type_name__iexact="payment_mode"),
            is_deleted=False
        ).first()
        razorpay_mode = None
        if payment_type:
            razorpay_mode = Lookup.objects.filter(lookup_name__iexact="Online").first()
            if not razorpay_mode:
                razorpay_mode = Lookup.objects.filter(lookup_name__iexact="Razorpay").first()
            if not razorpay_mode:
                razorpay_mode = Lookup.objects.create(
                    lookup_name="Online",
                    lookup_type=payment_type,
                    created_by=user_for_audit
                )

        # 5. Create Pending DonationPaymentBox record
        payment = DonationPaymentBox.objects.create(
            donor_type="Donor",
            first_name=first_name,
            middle_name=middle_name or None,
            last_name=last_name,
            mobile_number=clean_mobile,
            pan_number=pan_number or None,
            want_80g=want_80g,
            owner=donor,
            donation_box=donation_box,
            address=address or (donor.address if donor else ""),
            amount=amount,
            payment_mode=razorpay_mode,
            date_time=timezone.now(),
            verified=False,
            payment_status="Pending",
            created_by=user_for_audit,
            updated_by=user_for_audit,
        )

        # 6. Create Razorpay Order on server side (amount converted to paise)
        amount_paise = int(amount * 100)
        key_id, key_secret = _get_razorpay_credentials()
        client = razorpay.Client(auth=(key_id, key_secret))
        order = client.order.create({
            "amount": amount_paise,
            "currency": "INR",
            "receipt": f"danpeti_{payment.id}",
            "payment_capture": "1",
            "notes": {
                "danpeti_payment_id": str(payment.id),
                "donation_box_id": str(donation_box.id),
                "donation_box_uid": str(donation_box.donation_id),
                "donor_name": f"{first_name} {last_name}".strip(),
                "mobile": clean_mobile,
            }
        })

        payment.razorpay_order_id = order["id"]
        payment.save(update_fields=["razorpay_order_id"])

        return JsonResponse({
            "success": True,
            "payment_id": payment.id,
            "order_id": order["id"],
            "amount": amount_paise,
            "key_id": key_id,
            "donor_name": f"{first_name} {last_name}".strip(),
            "mobile": clean_mobile,
            "box_uid": donation_box.donation_id,
            "box_id": donation_box.id,
        })

    except Exception as e:
        import traceback
        print("Error in danpeti_create_order:", traceback.format_exc())
        return JsonResponse({"success": False, "error": str(e)}, status=500)


@require_POST
def danpeti_verify_payment(request):
    import razorpay

    try:
        payment_id = request.POST.get("payment_id")
        razorpay_payment_id = request.POST.get("razorpay_payment_id", "").strip()
        razorpay_order_id = request.POST.get("razorpay_order_id", "").strip()
        razorpay_signature = request.POST.get("razorpay_signature", "").strip()

        if not payment_id or not razorpay_payment_id or not razorpay_order_id or not razorpay_signature:
            return JsonResponse({"success": False, "error": "Missing payment verification parameters."}, status=400)

        payment = get_object_or_404(DonationPaymentBox, id=payment_id, is_deleted=False)

        key_id, key_secret = _get_razorpay_credentials()
        client = razorpay.Client(auth=(key_id, key_secret))

        # Verify Razorpay signature
        try:
            client.utility.verify_payment_signature({
                "razorpay_order_id": razorpay_order_id,
                "razorpay_payment_id": razorpay_payment_id,
                "razorpay_signature": razorpay_signature
            })
        except Exception as sig_err:
            payment.payment_status = "Failed"
            payment.transaction_id = razorpay_payment_id
            payment.save(update_fields=["payment_status", "transaction_id"])
            return JsonResponse({"success": False, "error": "Payment signature verification failed."}, status=400)

        # Signature is verified! Update record to Paid & Verified
        payment.transaction_id = razorpay_payment_id
        payment.razorpay_order_id = razorpay_order_id
        payment.payment_status = "Paid"
        payment.verified = True
        payment.verified_at = timezone.now()
        payment.save()  # Triggers generate_danpeti_receipt signal to assign receipt_id
        payment.refresh_from_db()

        try:
            from .receipt_service import deliver_donation_receipt_whatsapp
            deliver_donation_receipt_whatsapp(payment, force_resend=True)
        except Exception as wa_err:
            import logging
            logging.getLogger(__name__).error(f"[danpeti receipt] Error delivering WhatsApp receipt for online payment {payment.id}: {wa_err}", exc_info=True)

        receipt_url = reverse("donation_payment_receipt_view", kwargs={"id": payment.id})
        return JsonResponse({
            "success": True,
            "receipt_id": payment.receipt_id,
            "redirect_url": receipt_url
        })

    except Exception as e:
        import traceback
        print("Error in danpeti_verify_payment:", traceback.format_exc())
        return JsonResponse({"success": False, "error": str(e)}, status=500)


@require_POST
def danpeti_payment_failure(request):
    try:
        payment_id = request.POST.get("payment_id")
        if payment_id:
            payment = DonationPaymentBox.objects.filter(id=payment_id, is_deleted=False).first()
            if payment and payment.payment_status != "Paid":
                payment.payment_status = "Failed"
                payment.save(update_fields=["payment_status"])
        return JsonResponse({"success": True})
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=500)


def send_whatsapp_otp(phone_number, otp, person_name=None):
    """
    Sends WhatsApp OTP using 11za WhatsApp Business Cloud API (template: 'otp'),
    the exact same service and configuration used for login WhatsApp OTP.
    """
    import logging
    logger = logging.getLogger(__name__)

    from .whatsapp_service import send_login_otp_whatsapp, normalize_phone_10_digits

    clean_phone = normalize_phone_10_digits(phone_number)
    if not clean_phone:
        logger.warning(f"[danpeti otp] Invalid phone number provided: {phone_number}")
        return {"success": False, "sent": False, "error": f"Invalid phone number: {phone_number}"}

    res = send_login_otp_whatsapp(
        phone=clean_phone,
        otp=otp,
        person_name=person_name,
        tags="danpeti_owner_otp"
    )

    sent = bool(res.get("success"))
    masked = f"{clean_phone[:4]}****{clean_phone[-2:]}" if len(clean_phone) >= 6 else "****"
    logger.info(f"[WHATSAPP OTP] Contact: +91{masked} | Name: {person_name} | Success: {sent}")
    return {
        "success": sent,
        "sent": sent,
        "phone": clean_phone,
        "otp": otp,
        "message_id": res.get("message_id"),
        "error": res.get("error")
    }


@require_POST
def danpeti_send_owner_otp(request):
    import re
    import random
    from django.utils import timezone
    from .models import DonorVolunteer

    try:
        opened_by_id = request.POST.get("opened_by")
        if not opened_by_id:
            return JsonResponse({"success": False, "error": "Please select the 'Opened By' employee to send OTP."}, status=400)

        from .models import Employee, DonorVolunteer

        # Check Employee table first since 'opened_by' options in the form are Employees
        opened_by = Employee.objects.filter(id=opened_by_id, is_deleted=False).first()
        if not opened_by:
            opened_by = DonorVolunteer.objects.filter(id=opened_by_id, is_deleted=False).first()

        if not opened_by:
            return JsonResponse({"success": False, "error": "Selected 'Opened By' employee not found."}, status=400)

        contact = (getattr(opened_by, 'whatsapp_number', None) or getattr(opened_by, 'contact_number', None) or "").strip()
        digits = re.sub(r'\D', '', contact)
        clean_10 = digits[-10:] if len(digits) >= 10 else None
        emp_name = f"{getattr(opened_by, 'first_name', '') or ''} {getattr(opened_by, 'last_name', '') or ''}".strip()

        if not clean_10:
            return JsonResponse({
                "success": False,
                "error": f"Employee {emp_name} does not have a valid 10-digit mobile number for WhatsApp OTP."
            }, status=400)

        otp = str(random.randint(100000, 999999))

        request.session['danpeti_owner_otp'] = {
            'otp': otp,
            'opened_by_id': opened_by.id,
            'employee_name': emp_name,
            'phone': clean_10,
            'timestamp': timezone.now().timestamp(),
        }

        wa_result = send_whatsapp_otp(clean_10, otp, person_name=emp_name)
        if not wa_result.get("success"):
            err_msg = wa_result.get("error") or "Failed to deliver WhatsApp OTP. Please check your mobile number or try again."
            logger.error(f"[danpeti wa error] Delivery failed for mobile {clean_10}: {err_msg}")
            return JsonResponse({
                "success": False,
                "error": f"WhatsApp OTP delivery failed: {err_msg}"
            }, status=502)

        masked_phone = f"+91 ******{clean_10[-4:]}"
        return JsonResponse({
            "success": True,
            "employee_name": emp_name,
            "masked_phone": masked_phone,
            "otp_debug": None,
            "message": f"OTP successfully sent via WhatsApp to {emp_name} ({masked_phone})."
        })

    except Exception as e:
        import traceback
        print("Error in danpeti_send_owner_otp:", traceback.format_exc())
        return JsonResponse({"success": False, "error": str(e)}, status=500)


@require_POST
def danpeti_verify_owner_otp(request):
    import re
    from decimal import Decimal, InvalidOperation
    from django.utils import timezone
    import razorpay
    from .models import DonationBox, DonationPaymentBox, DonorVolunteer, Lookup, LookupType

    try:
        entered_otp = request.POST.get("otp", "").strip()
        if not entered_otp:
            return JsonResponse({"success": False, "error": "Please enter the 6-digit OTP."}, status=400)

        session_otp_data = request.session.get("danpeti_owner_otp")
        if not session_otp_data:
            return JsonResponse({"success": False, "error": "Session expired or OTP not requested. Please request a new OTP."}, status=400)

        sent_time = session_otp_data.get("timestamp", 0)
        if (timezone.now().timestamp() - sent_time) > 600:
            return JsonResponse({"success": False, "error": "OTP has expired (valid 10 minutes). Please click Resend OTP."}, status=400)

        expected_otp = str(session_otp_data.get("otp")).strip()
        if entered_otp != expected_otp:
            return JsonResponse({"success": False, "error": "Incorrect OTP. Please enter the valid OTP sent on WhatsApp."}, status=400)

        # OTP is VALID! Process the Danpeti Owner donation
        first_name = request.POST.get("first_name", "").strip()
        middle_name = request.POST.get("middle_name", "").strip()
        last_name = request.POST.get("last_name", "").strip()
        mobile_number = request.POST.get("mobile_number", "").strip()
        amount_raw = request.POST.get("amount", "").strip()
        want_80g = request.POST.get("want_80g") in ["true", "on", "1", True]
        pan_number = request.POST.get("pan_number", "").strip().upper()
        donation_box_id = request.POST.get("donation_box")
        opened_by_id = request.POST.get("opened_by") or session_otp_data.get("opened_by_id")
        received_by_id = request.POST.get("received_by")
        payment_mode_id = request.POST.get("payment_mode")
        name_of_bank = request.POST.get("name_of_bank", "").strip()
        branch = request.POST.get("branch", "").strip()
        transaction_id = request.POST.get("transaction_id", "").strip()
        date_time_raw = request.POST.get("date_time")
        i_witness = request.POST.get("i_witness", "").strip()
        address = request.POST.get("address", "").strip()

        if not first_name:
            return JsonResponse({"success": False, "error": "Owner First Name is mandatory."}, status=400)
        if not last_name:
            return JsonResponse({"success": False, "error": "Owner Last Name is mandatory."}, status=400)

        clean_mobile = re.sub(r'\D', '', mobile_number)
        if len(clean_mobile) >= 10:
            clean_mobile = clean_mobile[-10:]
        if len(clean_mobile) != 10:
            return JsonResponse({"success": False, "error": "Valid 10-digit mobile number is mandatory."}, status=400)

        try:
            amount = Decimal(amount_raw)
            if amount <= 0:
                raise ValueError()
        except (ValueError, TypeError, InvalidOperation):
            return JsonResponse({"success": False, "error": "Please enter a valid donation amount in ₹."}, status=400)

        is_pan_required = (amount > Decimal('5000')) or want_80g
        pan_regex = r'^[A-Z]{5}[0-9]{4}[A-Z]{1}$'
        if is_pan_required:
            if not pan_number or not re.match(pan_regex, pan_number):
                return JsonResponse({"success": False, "error": "Valid 10-character PAN is mandatory when amount > ₹5,000 or 80G benefit is selected."}, status=400)
        elif pan_number and not re.match(pan_regex, pan_number):
            return JsonResponse({"success": False, "error": "Please enter a valid 10-character PAN."}, status=400)

        donation_box = None
        if donation_box_id:
            if str(donation_box_id).isdigit():
                donation_box = DonationBox.objects.filter(id=int(donation_box_id), is_deleted=False).first()
            if not donation_box:
                donation_box = DonationBox.objects.filter(donation_id__iexact=str(donation_box_id).strip(), is_deleted=False).first()

        if not donation_box or donation_box.status != "Active":
            return JsonResponse({"success": False, "error": "Selected donation box is inactive or not found."}, status=400)

        if not donation_box.owner_detail or donation_box.owner_detail.is_deleted:
            return JsonResponse({"success": False, "error": "Selected donation box does not have a mapped Box Owner (Daanpeti Donor)."}, status=400)

        payment_mode = Lookup.objects.filter(id=payment_mode_id, is_deleted=False).first() if payment_mode_id else None
        if not payment_mode:
            payment_type = LookupType.objects.filter(
                Q(type_name__iexact="Payment Method") | Q(type_name__iexact="payment_mode"),
                is_deleted=False
            ).first()
            payment_mode = Lookup.objects.filter(lookup_type=payment_type, is_deleted=False).first()

        opened_by_employee, opened_by = _resolve_danpeti_opened_by(opened_by_id)
        received_by = DonorVolunteer.objects.filter(id=received_by_id, is_deleted=False).first() if received_by_id else None
        user_for_audit = request.user if request.user.is_authenticated else None

        # Resolve or update Owner
        owner = DonorVolunteer.objects.filter(donor_box=donation_box, is_deleted=False).first()
        if owner:
            updated_owner = False
            if clean_mobile and not owner.whatsapp_number:
                owner.whatsapp_number = clean_mobile
                updated_owner = True
            if clean_mobile and not owner.contact_number:
                owner.contact_number = clean_mobile
                updated_owner = True
            if pan_number and not owner.pan_number:
                owner.pan_number = pan_number
                updated_owner = True
            if updated_owner:
                owner.save()
        else:
            owner = DonorVolunteer.objects.filter(contact_number=clean_mobile, is_deleted=False).first()

        is_online = payment_mode and ("online" in payment_mode.lookup_name.lower() or "razorpay" in payment_mode.lookup_name.lower())

        if is_online:
            # Create Pending record and Razorpay Order
            payment = DonationPaymentBox.objects.create(
                donor_type="Danpeti Owner",
                first_name=first_name,
                middle_name=middle_name or None,
                last_name=last_name,
                mobile_number=clean_mobile,
                pan_number=pan_number or None,
                want_80g=want_80g,
                owner=owner,
                donation_box=donation_box,
                address=address or (owner.address if owner else ""),
                opened_by=opened_by,
                opened_by_employee=opened_by_employee,
                received_by=received_by,
                amount=amount,
                payment_mode=payment_mode,
                name_of_bank=name_of_bank or None,
                branch=branch or None,
                transaction_id=transaction_id or None,
                date_time=timezone.now(),
                i_witness=i_witness or None,
                verified=False,
                payment_status="Pending",
                created_by=user_for_audit,
                updated_by=user_for_audit,
            )

            amount_paise = int(amount * 100)
            key_id, key_secret = _get_razorpay_credentials()
            client = razorpay.Client(auth=(key_id, key_secret))
            order = client.order.create({
                "amount": amount_paise,
                "currency": "INR",
                "receipt": f"danpeti_{payment.id}",
                "payment_capture": "1",
                "notes": {
                    "danpeti_payment_id": str(payment.id),
                    "donation_box_id": str(donation_box.id),
                    "donation_box_uid": str(donation_box.donation_id),
                    "donor_name": f"{first_name} {last_name}".strip(),
                    "mobile": clean_mobile,
                }
            })
            payment.razorpay_order_id = order["id"]
            payment.save(update_fields=["razorpay_order_id"])
            request.session.pop("danpeti_owner_otp", None)

            return JsonResponse({
                "success": True,
                "is_online": True,
                "payment_id": payment.id,
                "order_id": order["id"],
                "amount": amount_paise,
                "key_id": key_id,
                "donor_name": f"{first_name} {last_name}".strip(),
                "mobile": clean_mobile,
                "box_uid": donation_box.donation_id,
                "box_id": donation_box.id,
            })

        else:
            # Offline collection (Cash / Cheque / Bank Transfer) -> Marked Verified & Paid
            payment = DonationPaymentBox.objects.create(
                donor_type="Danpeti Owner",
                first_name=first_name,
                middle_name=middle_name or None,
                last_name=last_name,
                mobile_number=clean_mobile,
                pan_number=pan_number or None,
                want_80g=want_80g,
                owner=owner,
                donation_box=donation_box,
                address=address or (owner.address if owner else ""),
                opened_by=opened_by,
                opened_by_employee=opened_by_employee,
                received_by=received_by,
                amount=amount,
                payment_mode=payment_mode,
                name_of_bank=name_of_bank or None,
                branch=branch or None,
                transaction_id=transaction_id or None,
                date_time=timezone.now(),
                i_witness=i_witness or None,
                verified=True,
                verified_at=timezone.now(),
                payment_status="Paid",
                created_by=user_for_audit,
                updated_by=user_for_audit,
            )

            # Ensure receipt_id is generated immediately
            if not payment.receipt_id:
                from .utils import generate_receipt_id
                payment.receipt_id = generate_receipt_id()
                payment.verified = True
                payment.verified_at = timezone.now()
                payment.save(update_fields=["receipt_id", "verified", "verified_at"])
            else:
                payment.save()
            payment.refresh_from_db()

            # Retrieve OTP session data
            otp_phone = session_otp_data.get("phone") if session_otp_data else None
            otp_emp_name = session_otp_data.get("employee_name") if session_otp_data else None

            request.session.pop("danpeti_owner_otp", None)

            # Automatically dispatch WhatsApp receipt PDF to the phone where OTP was sent
            from .receipt_service import deliver_donation_receipt_whatsapp
            import logging
            wa_logger = logging.getLogger(__name__)

            donor_display = f"{first_name} {last_name}".strip() or otp_emp_name or "Donor"

            if otp_phone:
                try:
                    wa_logger.info(f"[danpeti receipt] Auto-dispatching WhatsApp receipt {payment.receipt_id} to OTP number {otp_phone}")
                    deliver_donation_receipt_whatsapp(
                        payment,
                        force_resend=True,
                        target_phone=otp_phone,
                        donor_name_override=donor_display
                    )
                except Exception as wa_err:
                    wa_logger.error(f"[danpeti receipt] Non-blocking error delivering WhatsApp receipt to OTP phone {otp_phone}: {wa_err}", exc_info=True)

            # Also deliver to the donor's mobile number from the form if different
            if clean_mobile and clean_mobile != otp_phone:
                try:
                    wa_logger.info(f"[danpeti receipt] Auto-dispatching WhatsApp receipt {payment.receipt_id} to donor mobile {clean_mobile}")
                    deliver_donation_receipt_whatsapp(
                        payment,
                        force_resend=True,
                        target_phone=clean_mobile,
                        donor_name_override=donor_display
                    )
                except Exception as wa_err:
                    wa_logger.error(f"[danpeti receipt] Non-blocking error delivering WhatsApp receipt to donor {clean_mobile}: {wa_err}", exc_info=True)

            receipt_url = reverse("donation_payment_receipt_view", kwargs={"id": payment.id})
            return JsonResponse({
                "success": True,
                "is_online": False,
                "message": f"Danpeti Donation of ₹{amount} verified and recorded successfully!",
                "receipt_id": payment.receipt_id,
                "redirect_url": receipt_url
            })

    except Exception as e:
        import traceback
        print("Error in danpeti_verify_owner_otp:", traceback.format_exc())
        return JsonResponse({"success": False, "error": str(e)}, status=500)


from django.contrib.auth.decorators import login_required
from django.utils import timezone
from .models import DonationBox

@login_required
def add_donation_box(request):
    if request.method == "POST":
        key_id = request.POST.get("key_id")
        old_box_id = request.POST.get("old_box_id")
        box_size = request.POST.get("box_size")
        status = request.POST.get("status")
        box_percentage = request.POST.get("box_percentage")
        collector_raw = request.POST.get("collector") or request.POST.get("collector_id") or request.POST.get("box_owner")
        owner_raw = request.POST.get("owner_detail") or request.POST.get("owner_detail_id") or request.POST.get("assigned_to")

        if not collector_raw or not box_percentage:
            messages.error(request, "Collector and Commission % are required!")
            return redirect("add_donation_box")

        try:
            box_percentage = float(box_percentage)
            if box_percentage < 0 or box_percentage > 100:
                messages.error(request, "Box % must be between 0 and 100!")
                return redirect("add_donation_box")
        except ValueError:
            messages.error(request, "Invalid Box % value!")
            return redirect("add_donation_box")

        collector_obj = None
        box_owner_str = None
        if collector_raw:
            if str(collector_raw).isdigit():
                collector_obj = Employee.objects.filter(id=int(collector_raw), is_deleted=False).first()
            if collector_obj:
                box_owner_str = f"{collector_obj.first_name or ''} {collector_obj.last_name or ''}".strip()
            else:
                collector_obj = Employee.objects.filter(
                    is_deleted=False
                ).filter(
                    Q(first_name__iexact=str(collector_raw).strip()) |
                    Q(first_name__iexact=str(collector_raw).split()[0])
                ).first()
                box_owner_str = str(collector_raw).strip()

        owner_detail_obj = None
        if owner_raw and str(owner_raw).isdigit():
            owner_detail_obj = OwnerDetail.objects.filter(id=int(owner_raw), is_deleted=False).first()

        box = DonationBox(
            key_id=key_id,
            old_box_id=old_box_id or None,
            box_size=box_size,
            status=status,
            collector=collector_obj,
            owner_detail=owner_detail_obj,
            box_owner=box_owner_str,
            box_percentage=box_percentage,
            uploaded_by=request.user,
            created_by=request.user,
            created_at=timezone.now(),
        )

        try:
            box.save()
        except Exception as exc:
            logger.exception("Failed to create DonationBox and upload QR code: %s", exc)
            messages.error(request, f"Failed to create Donation Box: QR code generation/upload failed ({exc})")
            return redirect("add_donation_box")

        messages.success(request, f"Donation Box ({box.donation_id}) added successfully with unique QR code!")
        return redirect("donation_box_page")

    employees = Employee.objects.filter(
        is_deleted=False
    ).select_related("department", "designation").order_by('first_name', 'last_name')

    owners = OwnerDetail.objects.filter(is_deleted=False).order_by('first_name', 'last_name')

    context = {
        "status_choices": DonationBox.status_choices,
        "employees": employees,
        "owners": owners,
    }
    return render(request, "add_donation_box.html", context)
def all_donations(request):
    q = request.GET.get('q', '').strip()
    donations = Donation.objects.filter(is_deleted=False).order_by('-updated_at', '-id')

    if q:
        donations = donations.filter(
            Q(donor__first_name__icontains=q) |
            Q(donor__last_name__icontains=q) |
            Q(donation_category__icontains=q) |
            Q(donation_mode__icontains=q) |
            Q(payment_method__icontains=q) |
            Q(transaction_id__icontains=q)
        ).distinct()
    message = None
    if q and not donations.exists():
        message = f'No matching records found for "{q}".'

    return render(request, 'donation-list.html', {
        'donations': donations,
        'query': q,
        'message': message
    })

def donation_list(request):
    donations = Donation.objects.all().order_by('-updated_at', '-id')
    page = request.GET.get('page', 1) 
    paginator = Paginator(donations, 10)
    donations_page = paginator.get_page(page)
    return render(request, 'donation_list.html', {'donations': donations_page})

def lookup_type_create(request):
    if request.method == "POST":
        type_name = request.POST.get("type_name").strip()
        if LookupType.objects.filter(type_name__iexact=type_name, is_deleted=False).exists():
            messages.error(
                request,
                f"Lookup Type '{type_name}' already exists!"
            )
            return render(request, "lookup_type_form.html", {"lookup_type": None})
        deleted_record = LookupType.objects.filter(type_name__iexact=type_name, is_deleted=True).first()
        if deleted_record:
            deleted_record.is_deleted = False
            deleted_record.deleted_at = None
            deleted_record.updated_by = request.user
            deleted_record.save()

            messages.success(request, f"Lookup Type '{type_name}' restored successfully!")
            return redirect(reverse("welcome") + "?active_tab=MDM")
        lookup_type = LookupType(
            type_name=type_name,
            created_by=request.user,
            updated_by=request.user,
        )
        lookup_type.save()
        messages.success(request, "Lookup Type added successfully!")
        return redirect(reverse("welcome") + "?active_tab=MDM")
    return render(request, "lookup_type_form.html", {"lookup_type": None})

def lookup_create(request):
    lookup_types = LookupType.objects.filter(is_deleted=False)
    if request.method == "POST":
        name = request.POST.get("lookup_name")
        type_id = request.POST.get("lookup_type")
        if Lookup.objects.filter(lookup_name=name, lookup_type_id=type_id).exists():
            messages.error(request, "This Lookup already exists!")
            return render(request, "lookup_form.html", {
                "lookup_types": lookup_types,
                "lookup_name": name,
                "lookup_type_id": type_id,
                "lookup": None
            })

        try:
            lookup = Lookup(
                lookup_name=name,
                lookup_type_id=type_id,
                created_by=request.user,
                updated_by=request.user
            )
            lookup.save()

            messages.success(request, "Lookup added successfully!")
            return redirect(reverse("welcome") + "?active_tab=MDM")
        except IntegrityError:
            messages.error(request, "Error: Duplicate or invalid data!")
            return render(request, "lookup_form.html", {
                "lookup_types": lookup_types,
                "lookup_name": name,
                "lookup_type_id": type_id,
                "lookup": None
            })
    return render(request, "lookup_form.html", {
        "lookup_types": lookup_types,
        "lookup": None
    })
# ************* Edit Data Start *************
def edit_lookup_type(request, id):
    lookup_type = get_object_or_404(
        LookupType,
        id=id,
        is_deleted=False 
    )
    if request.method == "POST":
        lookup_type.type_name = request.POST.get("type_name", lookup_type.type_name)
        lookup_type.updated_by = request.user
        lookup_type.save()
        messages.success(request, "Lookup Type updated successfully!")
        return redirect(reverse("welcome") + "?active_tab=MDM")
    return render(request, "edit_lookup_type.html", {
        "lookup_type": lookup_type
    })
def edit_lookup(request, id):
    lookup = get_object_or_404(Lookup, id=id)
    types = LookupType.objects.all()
    if request.method == "POST":
        lookup.lookup_name = request.POST.get("lookup_name")
        lookup.lookup_type_id = request.POST.get("lookup_type")
        lookup.updated_by = request.user
        lookup.save()
        return redirect(reverse("welcome") + "?active_tab=MDM")
    return render(request, "edit_lookup.html", {
        "lookup": lookup,
        "types": types
    })

@login_required
def edit_user(request, id):
    user_obj = get_object_or_404(User, id=id)
    user_role_obj, created = UserRole.objects.get_or_create(user=user_obj)
    roles = UserModuleAccess.objects.values_list('name', flat=True).order_by().distinct()

    if request.method == 'POST':
        new_username = request.POST.get('username')

        if User.objects.filter(username=new_username).exclude(id=user_obj.id).exists():
            messages.error(request, "Username already exists! Please choose a different one.")
            return redirect(request.path)

        user_obj.first_name = request.POST.get('first_name')
        user_obj.last_name  = request.POST.get('last_name')
        user_obj.username   = new_username
        user_obj.email      = request.POST.get('email')
        mobile_val = (request.POST.get('mobile_number') or '').strip()
        user_role_obj.mobile_number = mobile_val or None
        user_role_obj.save()

        role_name_selected = request.POST.get('role')
        if role_name_selected in ["", "none", "None", None]:
            user_role_obj.role = None
            user_role_obj.save()
        else:
            if not request.user.is_superuser:
                messages.error(request, "❌ You are not allowed to assign roles.")
                return redirect(reverse("welcome") + "?active_tab=user")

            selected_role = UserModuleAccess.objects.filter(name=role_name_selected).first()
            if not selected_role:
                messages.error(request, "❌ Selected role does not exist.")
                return redirect(reverse("welcome") + "?active_tab=user")
            user_role_obj.role = selected_role
            user_role_obj.save()

        user_obj.save()
        messages.success(request, "User updated successfully!")
        return redirect(reverse("welcome") + "?active_tab=user")

    return render(
        request,
        'edit_user.html',
        {
            'edit_user': user_obj,
            'roles': roles,
            'user_role': user_role_obj,
        }
    )

def edit_usermoduleaccess(request, id):
    record = get_object_or_404(UserModuleAccess, id=id)
    if request.method == 'POST':
        record.name = request.POST.get("name") or record.name
        record.description = request.POST.get("description") or record.description
        record.can_access = bool(request.POST.get("can_access"))
        record.can_add = bool(request.POST.get("can_add"))
        record.can_edit = bool(request.POST.get("can_edit"))
        record.can_delete = bool(request.POST.get("can_delete"))
        record.can_view = bool(request.POST.get("can_view"))
        record.save()
        return redirect(reverse("welcome") + "?active_tab=roles")
    return render(request, "edit_usermoduleaccess.html", {"access": record})

from .models import DonationBox
from django.contrib.auth.decorators import login_required

@login_required
def edit_donor(request, donor_id):
    donor = get_object_or_404(DonorVolunteer, id=donor_id)

    donors = [donor.referred_by] if donor.referred_by and not donor.referred_by.is_deleted else []

    person_type_options = Lookup.objects.filter(lookup_type__type_name__iexact='Person Type')
    id_types = Lookup.objects.filter(lookup_type__type_name="ID Type", is_deleted=False)

    occupation_types = Lookup.objects.filter(lookup_type__type_name="Occupation Type", is_deleted=False)
    occupation_natures = Lookup.objects.filter(lookup_type__type_name="Occupation Nature", is_deleted=False)

    departments = Lookup.objects.filter(lookup_type__type_name="Department", is_deleted=False)
    positions = Lookup.objects.filter(lookup_type__type_name="Position", is_deleted=False)
    designations = Lookup.objects.filter(lookup_type__type_name="Designation", is_deleted=False)

    assigned_box_ids = DonorVolunteer.objects.filter(
        is_deleted=False,
        donor_box__isnull=False
    ).exclude(id=donor.id).values_list('donor_box_id', flat=True)
    donation_boxes = DonationBox.objects.filter(is_deleted=False).exclude(id__in=assigned_box_ids)

    if request.method == "POST":
        try:
            submitted_box_id = request.POST.get("donor_box") or None
            if submitted_box_id and str(submitted_box_id).isdigit():
                submitted_box_id_int = int(submitted_box_id)
                if DonorVolunteer.objects.filter(is_deleted=False, donor_box_id=submitted_box_id_int).exclude(id=donor.id).exists():
                    box_obj = DonationBox.objects.filter(id=submitted_box_id_int).first()
                    box_label = box_obj.donation_id if box_obj else "selected"
                    messages.error(request, f"Donor Box '{box_label}' is already assigned to another owner.")
                    return redirect("edit_donor", donor_id=donor.id)

            donor.person_type_id = request.POST.get("person_type") or None
            donor.referred_by_id = request.POST.get("referred_by") or None
            donor.donor_box_id = request.POST.get("donor_box") or None
            donor.old_box_id = request.POST.get("old_box_id") or None

            donor.salutation = request.POST.get("salutation")
            donor.first_name = request.POST.get("first_name")
            donor.middle_name = request.POST.get("middle_name")
            donor.last_name = request.POST.get("last_name")
            donor.gender = request.POST.get("gender")
            donor.blood_group = request.POST.get("blood_group")

            contact_code = request.POST.get("contact_country_code")
            contact_number = request.POST.get("contact_number")
            donor.contact_number = f"{contact_code}{contact_number}" if contact_code and contact_number else None

            whatsapp_code = request.POST.get("whatsapp_country_code")
            whatsapp_number = request.POST.get("whatsapp_number")
            donor.whatsapp_number = f"{whatsapp_code}{whatsapp_number}" if whatsapp_code and whatsapp_number else None

            donor.email = request.POST.get("email") or None
            donor.date_of_birth = request.POST.get("date_of_birth") or None
            donor.age = request.POST.get("age") or None
            donor.doa = request.POST.get("doa") or None
            donor.years_to_marriage = request.POST.get("years_to_marriage") or None

            donor.address = (", ".join(filter(None, [request.POST.get("address_line_1"), request.POST.get("address_line_2")]))
                             if (request.POST.get("address_line_1") or request.POST.get("address_line_2"))
                             else request.POST.get("address"))
            donor.city = request.POST.get("city")
            donor.area = request.POST.get("area")
            donor.state = request.POST.get("state")
            donor.country = request.POST.get("country") or "India"
            donor.postal_code = request.POST.get("postal_code")
            donor.native_place = request.POST.get("native_place")

            donor.occupation_salutation = request.POST.get("occupation_salutation")
            donor.occupation_type_id = request.POST.get("occupation_type") or None
            donor.occupation_name = request.POST.get("occupation_name")
            donor.occupation_nature_id = request.POST.get("occupation_nature") or None
            donor.gst_number = request.POST.get("gst_number")

            donor.department_id = request.POST.get("department") or None
            donor.position_id = request.POST.get("position") or None
            donor.designation_id = request.POST.get("designation") or None

            donor.id_type_id = request.POST.get("id_type") or None
            donor.id_number = request.POST.get("id_number") or None
            donor.pan_number = request.POST.get("pan_number") or None

            if request.FILES.get("id_proof_image"):
                donor.id_proof_image = request.FILES["id_proof_image"]

            if request.FILES.get("pan_card_image"):
                donor.pan_card_image = request.FILES["pan_card_image"]

            donor.updated_by = request.user
            donor.save()

            messages.success(request, "Updated successfully!")
            if donor.person_type and donor.person_type.lookup_name.lower() == 'employee':
                return redirect(reverse("welcome") + "?active_tab=Employee Management System")
            return redirect(reverse("welcome") + "?active_tab=Donor/Volunteer Management System")

        except Exception as e:
            print("ERROR:", e)
            messages.error(request, str(e))

    return render(request, "edit_donor.html", {
        "donor": donor,
        "donors": donors,
        "person_type_options": person_type_options,
        "id_types": id_types,
        "donation_boxes": donation_boxes,
        "occupation_types": occupation_types,
        "occupation_natures": occupation_natures,
        "departments": departments,
        "positions": positions,
        "designations": designations,
        "gst_number": donor.gst_number,
        "blood_groups": DonorVolunteer.BLOOD_GROUP_CHOICES,
    })



def edit_donation(request, id):
    donation = get_object_or_404(Donation, id=id)
    donors = [donation.donor] if donation.donor else []
    donation_categories = Lookup.objects.filter(
        lookup_type__type_name="Donation Category"
    )
    donation_modes = Lookup.objects.filter(
        lookup_type__type_name="Donation Mode"
    )
    payment_methods = Lookup.objects.filter(
        lookup_type__type_name="Payment Method"
    )
    payment_statuses = Lookup.objects.filter(
        lookup_type__type_name="Payment Status"
    )

    if request.method == "POST":
        donation.donor_id = request.POST.get("donor")
        donation.donation_date = request.POST.get("donation_date")
        donation.donation_category_id = request.POST.get("donation_category")
        donation.donation_mode_id = request.POST.get("donation_mode")
        donation.payment_method_id = request.POST.get("payment_method")
        donation.payment_status_id = request.POST.get("payment_status")

        donation.transaction_id = request.POST.get("transaction_id")
        donation.receipt_id = request.POST.get("receipt_id")
        donation.check_no = request.POST.get("check_no")
        donation.place_of_donation = request.POST.get("place_of_donation")
        donation.description = request.POST.get("description")

        donation.donation_amount_declared = request.POST.get("donation_amount_declared") or 0
        donation.donation_amount_paid = request.POST.get("donation_amount_paid") or 0
        donation.updated_by = request.user
        donation.save()

        messages.success(request, "Donation updated successfully!")
        return redirect(reverse("welcome") + "?active_tab=Donation Module")

    return render(request, "edit_donation.html", {
        "donation": donation,
        "donors": donors,
        "donation_categories": donation_categories,
        "donation_modes": donation_modes,
        "payment_methods": payment_methods,
        "payment_statuses": payment_statuses,
    })

from django.utils.dateparse import parse_datetime

def edit_box_payment(request, id):
    payment = get_object_or_404(DonationPaymentBox, id=id)

    if request.method == 'POST':

        # Text / numeric fields
        payment.address = request.POST.get('address')
        payment.amount = request.POST.get('amount')
        payment.i_witness = request.POST.get('i_witness')
        payment.name_of_bank = request.POST.get('name_of_bank')
        payment.branch = request.POST.get('branch')
        payment.transaction_id = request.POST.get('transaction_id')

        # Foreign keys (IMPORTANT)
        method_val = request.POST.get('payment_method') or request.POST.get('payment_mode')
        payment.payment_mode_id = int(method_val) if method_val else None

        payment.opened_by_id = (
            int(request.POST.get('opened_by'))
            if request.POST.get('opened_by') else None
        )

        payment.received_by_id = (
            int(request.POST.get('received_by'))
            if request.POST.get('received_by') else None
        )

        # Datetime (VERY IMPORTANT)
        date_time = request.POST.get('date_time')
        if date_time:
            payment.date_time = parse_datetime(date_time)

        # Audit
        payment.updated_by = request.user
        payment.updated_at = timezone.now()

        payment.save()

        messages.success(request, "Payment updated successfully!")
        return redirect('danpeti_page')

    return render(request, 'BoxPayment.html', {
        'payment': payment,
        'payment_methods': Lookup.objects.filter(
            Q(lookup_type__type_name__iexact='Payment Method') | Q(lookup_type__type_name__iexact='payment_mode'),
            is_deleted=False
        ),
        'donors': DonorVolunteer.objects.filter(is_deleted=False).only('id', 'first_name', 'last_name')
    })

from decimal import Decimal

def edit_donation_box(request, id):
    box = get_object_or_404(DonationBox, id=id)

    if request.method == 'POST':
        box.key_id = request.POST.get('key_id')
        box.old_box_id = request.POST.get('old_box_id') or None
        box.box_size = request.POST.get('box_size')

        collector_raw = request.POST.get('collector') or request.POST.get('collector_id') or request.POST.get('box_owner')
        if collector_raw:
            if str(collector_raw).isdigit():
                emp_obj = Employee.objects.filter(id=int(collector_raw), is_deleted=False).first()
                if emp_obj:
                    box.collector = emp_obj
                    box.box_owner = f"{emp_obj.first_name or ''} {emp_obj.last_name or ''}".strip()
            else:
                emp_obj = Employee.objects.filter(
                    is_deleted=False
                ).filter(
                    Q(first_name__iexact=str(collector_raw).strip()) |
                    Q(first_name__iexact=str(collector_raw).split()[0])
                ).first()
                if emp_obj:
                    box.collector = emp_obj
                box.box_owner = str(collector_raw).strip()
        elif collector_raw == "":
            box.collector = None

        owner_raw = request.POST.get('owner_detail') or request.POST.get('owner_detail_id') or request.POST.get('assigned_to')
        if owner_raw and str(owner_raw).isdigit():
            owner_obj = OwnerDetail.objects.filter(id=int(owner_raw), is_deleted=False).first()
            if owner_obj:
                box.owner_detail = owner_obj
        elif owner_raw == "":
            box.owner_detail = None

        percentage = request.POST.get('box_percentage')
        if percentage:
            box.box_percentage = Decimal(percentage)
        else:
            box.box_percentage = None

        box.status = request.POST.get('status')

        regenerate_qr = bool(request.POST.get('regenerate_qr'))
        if regenerate_qr or not box.qr_code:
            base_url = request.build_absolute_uri('/')[:-1]
            try:
                box.generate_qr_code(base_url=base_url, force=regenerate_qr)
            except Exception as exc:
                logger.exception("Failed to generate/upload QR code for DonationBox id=%s: %s", box.id, exc)
                messages.error(request, f"Failed to generate/upload QR code: {exc}")
                return redirect("edit_donation_box", id=box.id)

        box.updated_by = request.user
        box.save()
        messages.success(request, "Donation Box updated successfully!")
        return redirect("donation_box_page")

    current_owner = box.owner_detail
    current_assigned = current_owner.id if current_owner else None

    employees = Employee.objects.filter(
        is_deleted=False
    ).select_related("department", "designation").order_by('first_name', 'last_name')

    owners = OwnerDetail.objects.filter(is_deleted=False).order_by('first_name', 'last_name')

    return render(request, 'DonationBoxedit.html', {
        'box': box,
        'status_choices': DonationBox.status_choices,
        'box_sizes': DonationBox.BOX_SIZES,
        'employees': employees,
        'owners': owners,
        'current_assigned': current_assigned,
    })
# ************* End Edit Data Start *************

# ************* delete Data Start *************

def delete_user(request, user_id):
    print("Delete function triggered for:", user_id)
    user_to_delete = get_object_or_404(User, id=user_id)
    user_to_delete.is_active = False 
    user_to_delete.save()
    return redirect(reverse('welcome') + '?active_tab=user')

from django.urls import reverse
@login_required
def delete_lookup_type(request, lookup_type_id):
    if request.method == "POST":
        lookup_type = get_object_or_404(LookupType, id=lookup_type_id)
        lookup_type.is_deleted = True
        lookup_type.deleted_at = timezone.now()
        lookup_type.updated_by = request.user
        lookup_type.deleted_by = request.user
        lookup_type.save()
        messages.success(request, f"🗑 Lookup Type '{lookup_type.type_name}' deleted successfully.")
        page = request.POST.get("lt_page", 1)
        return redirect(reverse("welcome") + f"?lt_page={page}&active_tab=MDM")

    return redirect(reverse("welcome") + "?active_tab=MDM")

@login_required
def delete_lookup(request, lookup_id):
    if request.method == "POST":
        lookup = get_object_or_404(Lookup, id=lookup_id)
        lookup.is_deleted = True
        lookup.deleted_at = timezone.now()
        lookup.deleted_by = request.user
        lookup.save()
        messages.success(request, f"✅ Lookup '{lookup.lookup_name}' deactivated.")
        page = request.GET.get("lu_page", 1)
        return redirect(reverse("welcome") + f"?lu_page={page}&active_tab=MDM")
    return redirect(reverse("welcome") + "?active_tab=MDM")

@login_required
def delete_user_module_access(request, access_id):
    if request.method == "POST":
        access = get_object_or_404(UserModuleAccess, id=access_id)
        access.is_deleted = True
        access.deleted_at = timezone.now()
        access.updated_by = request.user
        access.deleted_by = request.user
        access.save()
        messages.success(request, f"🗑️ Role '{access.name}' has been deleted successfully.")
        page = request.GET.get("uma_page", 1)
        return redirect(reverse("welcome") + f"?uma_page={page}&active_tab=roles")
    return redirect(reverse("welcome") + "?active_tab=roles")

@login_required
def delete_donor_volunteer(request, donor_id):
    if request.method == "POST":
        donor = get_object_or_404(DonorVolunteer, id=donor_id)
        donor.is_deleted = True
        donor.deleted_at = timezone.now()
        donor.updated_by = request.user
        donor.deleted_by = request.user
        donor.save()
        messages.success(request, f"🗑️ '{donor.first_name} {donor.last_name}' has been deleted successfully.")
        page = request.GET.get("dv_page", 1)
        return redirect(reverse("welcome") + f"?dv_page={page}&active_tab=Donor/Volunteer Management System")

    return redirect(reverse("welcome") + "?active_tab=Donor/Volunteer Management System")
@login_required
def delete_donation(request, donation_id):
    if request.method == "POST":
        donation = get_object_or_404(Donation, id=donation_id)
        donation.is_deleted = True
        donation.deleted_at = timezone.now()
        donation.updated_by = request.user
        donation.deleted_by = request.user
        donation.save()
        messages.success(request, f"🗑 Donation receipt '{donation.receipt_id}' deleted successfully.")
        page = request.GET.get("donation_page", 1)
        return redirect(reverse("welcome") + f"?donation_page={page}&active_tab=Donation Module")

    return redirect(reverse("welcome") + "?active_tab=Donation Module")

from .models import DonationPaymentBox

@login_required
def delete_box_payment(request, id):
    if request.method == "POST":
        payment = get_object_or_404(DonationPaymentBox,id=id,is_deleted=False)
        payment.is_deleted = True
        payment.deleted_at = now()
        payment.updated_by = request.user
        payment.deleted_by = request.user
        payment.save()
        messages.success(request, "Donation Box Payment deleted successfully!")
    return redirect("danpeti_page")

def delete_donation_box(request, id):
    if request.method == "POST":
        box = get_object_or_404(DonationBox, id=id,is_deleted=False)
        box.is_deleted = True
        box.deleted_at = now()
        box.deleted_by = request.user
        box.save()
        messages.success(request, "Donation box deleted successfully!")
        return redirect("donation_box_page")
# ************* delete Data end *************

# donationbox eidt view------------------------------

@login_required
def verify_donation(request, donation_id):
    donation = get_object_or_404(Donation, id=donation_id)
    if not donation.verified:
        donation.verified = True
        donation.verified_by = request.user
        donation.save(update_fields=["verified", "verified_by"])
    messages.success(request, "Donation verified successfully.")
    return redirect(reverse("welcome") + "?active_tab=Donation Module")

@login_required
def verify_payment(request, payment_id):
    try:
        payment = get_object_or_404(DonationPaymentBox, id=payment_id)
        payment.verified = True
        payment.verified_by = request.user
        payment.verified_at = timezone.now()
        payment.save()
        messages.success(request, "Payment has been verified successfully!")

    except Exception as e:
        messages.error(request, f"Error verifying payment: {str(e)}")

    return redirect(reverse("welcome") + "?active_tab=Danpeti Module")

def select_donation_box(request):
    if request.method == "POST":
        donation_box_id = request.POST.get("donation_box_id", "").strip()
        # If full scanned URL was submitted, extract the box ID
        if "/danpeti/donation/" in donation_box_id:
            parts = [p for p in donation_box_id.split("/") if p]
            if parts:
                donation_box_id = parts[-1]
        elif "Donation ID:" in donation_box_id:
            donation_box_id = donation_box_id.replace("Donation ID:", "").strip()
        elif "Donation ID" in donation_box_id:
            donation_box_id = donation_box_id.replace("Donation ID", "").strip()

        if not donation_box_id:
            messages.error(
                request,"Please scan the QR code or enter a valid Donation Box ID."
            )
            return redirect("select_donation_box")

        donation_box = None
        if donation_box_id.isdigit():
            donation_box = DonationBox.objects.filter(id=int(donation_box_id), is_deleted=False).first()
        if not donation_box:
            donation_box = DonationBox.objects.filter(donation_id__iexact=donation_box_id, is_deleted=False).first()

        if donation_box:
            return redirect("danpeti_donation_form", box_id=donation_box.id)
        else:
            messages.error(
                request,"Invalid Donation Box ID. Please scan the correct QR code or re-enter the ID."
            )
            return redirect("select_donation_box")

    return render(request, "donation_box_input.html")

from django.http import JsonResponse

def get_donation_boxes_data(request):
    """Returns all donation boxes for the modal dropdown"""
    boxes = DonationBox.objects.filter(is_deleted=False).values(
        'id', 'donation_id', 'key_id', 'box_size', 'box_owner'
    ).order_by('-created_at')
    
    return JsonResponse({
        'boxes': list(boxes)
    })

def get_donation_box_details(request, box_id):
    """Returns auto-fill data for a selected donation box"""
    try:
        box = DonationBox.objects.get(id=box_id, is_deleted=False)
        last_payment = DonationPaymentBox.objects.filter(
            donation_box=box,
            is_deleted=False
        ).order_by('-created_at').first()
        
        last_donation = Donation.objects.filter(
            is_deleted=False
        ).order_by('-created_at').first()
        
        data = {
            'donation_id': box.donation_id,
            'key_id': box.key_id or '',
            'box_owner': box.box_owner or '',
            'collector_id': box.collector_id,
            'collector_name': box.collector_display_name,
            'owner_detail_id': box.owner_detail_id,
            'owner_name': box.owner_display_name,
            'box_size': box.box_size,
            'payment_id': f"PAY_{box.donation_id}_{DonationPaymentBox.objects.filter(donation_box=box).count() + 1:03d}",
            'last_payment_method': last_payment.payment_method_id if last_payment else (last_donation.payment_method_id if last_donation else None),
            'last_payment_status': last_payment.payment_status_id if last_payment else None,
            'bank_name': last_payment.name_of_bank if last_payment else (last_donation.name_of_bank if last_donation else ''),
            'branch': last_payment.branch if last_payment else (last_donation.branch if last_donation else ''),
            'transaction_id': last_payment.transaction_id if last_payment else '',
        }
        
        return JsonResponse(data)
    
    except DonationBox.DoesNotExist:
        return JsonResponse({'error': 'Donation box not found'}, status=404)

def get_donation_data(request, donation_id):
    """Returns auto-fill data for a selected donation"""
    try:
        donation = Donation.objects.get(id=donation_id, is_deleted=False)
        
        data = {
            'donation_id': donation.id,
            'donor_name': f"{donation.donor.first_name} {donation.donor.last_name}",
            'donor_pan': donation.donor.pan_number or '',
            'display_name': donation.display_name or '',
            'donation_amount_declared': str(donation.donation_amount_declared or 0),
            'donation_amount_paid': str(donation.donation_amount_paid or 0),
            'payment_method': donation.payment_method_id,
            'payment_status': donation.payment_status_id,
            'bank_name': donation.name_of_bank or '',
            'branch': donation.branch or '',
            'transaction_id': donation.transaction_id or '',
            'check_no': donation.check_no or '',
            'donation_date': str(donation.donation_date),
        }
        
        return JsonResponse(data)
    
    except Donation.DoesNotExist:
        return JsonResponse({'error': 'Donation not found'}, status=404)
    
def add_event(request):
    if request.method == "POST":
        Event.objects.create(
            event_name = request.POST.get('event_name'),
            event_type = request.POST.get('event_type'),
            event_date = request.POST.get('event_date'),
            start_time = request.POST.get('start_time'),
            end_time = request.POST.get('end_time'),
            venue = request.POST.get('venue'),
            organizer_name = request.POST.get('organizer_name'),
            organizer_contact = request.POST.get('organizer_contact'),
            description = request.POST.get('description'),
        )
        return redirect('welcome')

    return render(request, 'add_event.html')

import razorpay
from django.conf import settings
from django.http import JsonResponse

client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
def create_order(request):
    amount = int(request.GET.get("amount")) * 100
    payment = client.order.create({
        "amount": amount,
        "currency": "INR",
        "payment_capture": "1"
    })

    return JsonResponse({
        "order_id": payment["id"],
        "amount": payment["amount"]
    })


from django.shortcuts import render

def add_leave(request):
    return render(request, "add_leave.html")


def add_timesheet(request):
    return render(request,"add_timesheet.html")

def add_visitor(request):
    return render(request,"add_visitor.html")

def add_vendor(request):
    return render(request, "add_vendor.html")

def add_request(request):
    return render(request, "add_request.html")

def add_inventory(request):
    return render(request, "add_inventory.html")

def add_assets(request):
    return render(request, "add_assets.html")

def add_fleet(request):
    return render(request, "add_fleet.html")

def add_financial_asset(request):
    return render(request, "add_financial_asset.html")

def add_expense(request):
    return render(request, "add_expense.html")

def add_medical(request):
    return render(request, "add_medical.html")

def add_rehabilitation(request):
    return render(request, "add_rehabilitation.html")

def add_adoption(request):
    return render(request, "add_adoption.html")   

def add_trees(request):
    return render(request, "add_trees.html")

def add_seeds(request):
    return render(request, "add_seeds.html") 


import os
import json
import uuid
from decimal import Decimal, InvalidOperation

import razorpay
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static as static_url
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

import calendar
import hashlib
import hmac
from django.db import transaction
from .models import (
    Donation,
    DonorVolunteer,
    DonationMandate,
    DonationMandateInstallment,
    RazorpaySubscriptionPlan,
    RazorpayWebhookEvent,
)
from .email_utils import send_mandate_status_email


def _is_each_scheme(scheme_name=None, scheme_id=None):
    name_norm = (scheme_name or '').strip().lower()
    if (
        name_norm in {'setup e-ach', 'e-ach', 'ach', 'setup e-mandate', 'e-mandate'}
        or 'e-ach' in name_norm
        or 'e-mandate' in name_norm
        or 'emandate' in name_norm
    ):
        return True
    if scheme_id and str(scheme_id).isdigit():
        lookup = Lookup.objects.filter(id=int(scheme_id)).first()
        if lookup and ('ach' in lookup.lookup_name.lower() or 'mandate' in lookup.lookup_name.lower()):
            return True
    return False


def _add_months_to_dt(dt_val, months):
    if not dt_val:
        return None
    month_idx = (dt_val.month - 1) + int(months)
    year = dt_val.year + month_idx // 12
    month = (month_idx % 12) + 1
    max_day = calendar.monthrange(year, month)[1]
    return dt_val.replace(year=year, month=month, day=min(dt_val.day, max_day))


def _compute_next_mandate_start(donation_day):
    from datetime import timedelta

    now_local = timezone.localtime(timezone.now())
    year = now_local.year
    month = now_local.month
    candidate = now_local.replace(
        year=year, month=month, day=int(donation_day), hour=10, minute=0, second=0, microsecond=0
    )
    if candidate <= now_local + timedelta(minutes=15):
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
        candidate = candidate.replace(year=year, month=month, day=int(donation_day))
    return candidate


def _get_ach_purpose_categories():
    defaults = [
        "Schemes",
        "Gaushala Seva",
        "Medical Aid",
        "Sanctuary Support",
        "General Charity",
    ]
    seen = []
    for name in defaults:
        if name not in seen:
            seen.append(name)
    try:
        db_names = list(
            Lookup.objects.filter(
                lookup_type__type_name__iexact="Donation Category",
                is_deleted=False,
            )
            .order_by("lookup_name")
            .values_list("lookup_name", flat=True)
        )
        for name in db_names:
            cleaned = (name or "").strip()
            if cleaned and cleaned not in seen:
                seen.append(cleaned)
    except Exception:
        pass
    return seen


def _get_or_create_razorpay_customer(client, donor):
    if not donor:
        return None
    existing = (
        DonationMandate.objects.filter(donor=donor)
        .exclude(razorpay_customer_id__isnull=True)
        .exclude(razorpay_customer_id="")
        .values_list("razorpay_customer_id", flat=True)
        .first()
    )
    if existing and client:
        try:
            fetched_cust = client.customer.fetch(existing)
            if isinstance(fetched_cust, dict):
                if fetched_cust.get("id") == existing:
                    return existing
            else:
                # Non-dict response in mocked unit tests
                return existing
        except Exception as fetch_exc:
            logger.info(
                "Cached Razorpay customer %s is not valid for active credentials (%s); creating a new customer.",
                existing,
                fetch_exc,
            )
    if not client:
        return None
    full_name = " ".join(filter(None, [donor.first_name, donor.middle_name, donor.last_name])).strip() or "Donor"
    contact = (donor.contact_number or donor.whatsapp_number or "").strip()
    email = (donor.email or "").strip()
    payload = {"name": full_name[:50], "fail_existing": 0}
    if email:
        payload["email"] = email[:255]
    if contact:
        payload["contact"] = contact[:15]
    try:
        res = client.customer.create(payload)
        if isinstance(res, dict) and isinstance(res.get("id"), str) and res["id"]:
            return res["id"]
    except Exception as exc:
        logger.debug("Razorpay customer.create skipped/fallback for donor %s: %s", donor.id, exc)
    return None


def _get_or_create_razorpay_plan(client, key_id, amount_paise):
    existing = RazorpaySubscriptionPlan.objects.filter(
        razorpay_key_id=key_id,
        amount_paise=amount_paise,
        period='monthly',
        interval=1,
    ).first()
    if existing:
        return existing.plan_id

    amount_rs = amount_paise // 100
    plan = client.plan.create({
        'period': 'monthly',
        'interval': 1,
        'item': {
            'name': f'Ahinsadham Monthly e-ACH Rs {amount_rs}',
            'amount': amount_paise,
            'currency': 'INR',
            'description': f'Monthly recurring donation of Rs {amount_rs} to Ahinsadham',
        },
    })
    if not isinstance(plan, dict) or not isinstance(plan.get('id'), str) or not plan.get('id'):
        raise ValueError("Invalid response received from Razorpay Plan API.")
    plan_id = plan['id']
    RazorpaySubscriptionPlan.objects.get_or_create(
        razorpay_key_id=key_id,
        amount_paise=amount_paise,
        period='monthly',
        interval=1,
        defaults={'plan_id': plan_id},
    )
    return plan_id


def _validate_donation_post(post_data, is_each=False):
    """Validate and normalize the donation form (supports both e-ACH and one-time flows)."""
    import re
    field_names = (
        'donor_name', 'first_name', 'middle_name', 'last_name',
        'pan_number', 'aadhaar_number', 'mobile_number', 'email',
        'name_on_receipt',
        'address_line_1', 'address_line_2', 'address', 'area',
        'city', 'state', 'country', 'postal_code', 'native_place', 'native_postal_code',
        'donation_amount', 'reference', 'want_80g', 'purpose_category', 'start_date', 'frequency',
    )
    cleaned_data = {
        field: (post_data.get(field) or '').strip()
        for field in field_names
    }
    errors = {}

    want_80g_val = post_data.get('want_80g')
    want_80g = want_80g_val in ('true', 'True', '1', 'on', True)
    cleaned_data['want_80g'] = want_80g

    # Support single 'donor_name' (per donation.ahinsadham.org/donate) OR split first/middle/last
    full_donor_name = cleaned_data.get('donor_name') or ''
    if full_donor_name:
        parts = [p for p in full_donor_name.split() if p]
        if not cleaned_data.get('first_name'):
            cleaned_data['first_name'] = parts[0] if parts else ''
        if len(parts) == 2 and not cleaned_data.get('last_name'):
            cleaned_data['last_name'] = parts[1]
        elif len(parts) >= 3:
            if not cleaned_data.get('middle_name'):
                cleaned_data['middle_name'] = ' '.join(parts[1:-1])
            if not cleaned_data.get('last_name'):
                cleaned_data['last_name'] = parts[-1]
    else:
        combined_name = ' '.join(filter(None, [
            cleaned_data.get('first_name'),
            cleaned_data.get('middle_name'),
            cleaned_data.get('last_name'),
        ])).strip()
        cleaned_data['donor_name'] = combined_name

    # Alias billing_name from reference form if supplied
    if not cleaned_data.get('name_on_receipt') and post_data.get('billing_name'):
        cleaned_data['name_on_receipt'] = str(post_data.get('billing_name') or '').strip()

    # Core required personal fields (keep original form requirements; PAN mandatory for e-ACH)
    for field in ('first_name', 'last_name', 'mobile_number'):
        if not cleaned_data[field]:
            errors[field] = ['This field is required.']

    try:
        ach_min_amt = Decimal(str(max(1, int(getattr(settings, 'ACH_MIN_AMOUNT', 1)))))
    except Exception:
        ach_min_amt = Decimal('1')
    try:
        ach_step_amt = Decimal(str(max(1, int(getattr(settings, 'ACH_AMOUNT_STEP', 1)))))
    except Exception:
        ach_step_amt = Decimal('1')

    amount = cleaned_data['donation_amount']
    amount_decimal = None
    if not amount:
        errors['donation_amount'] = ['This field is required.']
    else:
        try:
            amount_decimal = Decimal(amount)
            if not amount_decimal.is_finite() or amount_decimal <= 0:
                raise InvalidOperation
            if len(amount_decimal.as_tuple().digits) > 12:
                errors['donation_amount'] = [
                    'Ensure that there are no more than 12 digits in total.'
                ]
            elif abs(amount_decimal.as_tuple().exponent) > 2:
                errors['donation_amount'] = [
                    'Ensure that there are no more than 2 decimal places.'
                ]
            elif is_each and (
                amount_decimal < ach_min_amt
                or amount_decimal % Decimal('1') != 0
                or ((amount_decimal - ach_min_amt) % ach_step_amt != 0)
            ):
                errors['donation_amount'] = [
                    f'Monthly donation amount must be at least ₹{int(ach_min_amt)} and in multiples of ₹{int(ach_step_amt)}.'
                ]
            else:
                cleaned_data['donation_amount'] = amount_decimal
        except (InvalidOperation, ValueError):
            errors['donation_amount'] = ['Enter a valid amount.']

    if is_each:
        duration_raw = str(post_data.get('duration') or '12').strip()
        if duration_raw not in ('12', '24'):
            errors['duration'] = ['Please select a valid donation duration (1 year or 2 years).']
        else:
            cleaned_data['duration'] = int(duration_raw)

        day_raw = str(post_data.get('donation_day') or '10').strip()
        if day_raw != '10':
            errors['donation_day'] = ['Please select a valid donation day (10th of Month).']
        else:
            cleaned_data['donation_day'] = int(day_raw)

        cleaned_data['frequency'] = 'monthly'
        purpose_val = cleaned_data.get('purpose_category') or 'Schemes'
        cleaned_data['purpose_category'] = purpose_val[:120]

        start_date_raw = cleaned_data.get('start_date')
        if start_date_raw:
            try:
                parsed_start_date = datetime.strptime(start_date_raw, '%Y-%m-%d').date()
                if parsed_start_date < timezone.localdate():
                    errors['start_date'] = ['Start date cannot be in the past.']
                else:
                    now_local = timezone.localtime(timezone.now())
                    cleaned_data['start_at_dt'] = now_local.replace(
                        year=parsed_start_date.year,
                        month=parsed_start_date.month,
                        day=parsed_start_date.day,
                        hour=10,
                        minute=0,
                        second=0,
                        microsecond=0,
                    )
                    if cleaned_data['start_at_dt'] <= now_local + timezone.timedelta(minutes=5):
                        cleaned_data['start_at_dt'] = now_local + timezone.timedelta(minutes=15)
            except ValueError:
                errors['start_date'] = ['Enter a valid start date (YYYY-MM-DD).']

    amount_num = float(amount_decimal) if amount_decimal is not None else 0
    is_pan_required = is_each or (amount_num >= 5000) or want_80g

    pan = cleaned_data['pan_number']
    if is_pan_required and not pan:
        errors['pan_number'] = [
            'PAN Card is required for monthly e-Mandate registration.'
            if is_each
            else 'PAN is mandatory when amount > ₹5,000 or 80G benefit is selected.'
        ]
    elif pan:
        pan = pan.upper()
        cleaned_data['pan_number'] = pan
        if not re.match(r'^[A-Z]{5}[0-9]{4}[A-Z]$', pan):
            errors['pan_number'] = ['Enter a valid 10-character PAN (e.g. ABCDE1234F).']

    # Optional 12-digit Aadhaar validation for e-ACH (store only masked last-4 format cleanly)
    raw_aadhaar = re.sub(r'[\s\-]', '', cleaned_data.get('aadhaar_number') or '')
    if raw_aadhaar:
        if not re.match(r'^\d{12}$', raw_aadhaar):
            errors['aadhaar_number'] = ['Enter a valid 12-digit Aadhaar number.']
        else:
            cleaned_data['aadhaar_number'] = f"XXXX-XXXX-{raw_aadhaar[-4:]}"
    else:
        cleaned_data['aadhaar_number'] = ''

    # Address is mandatory only when amount >= 5000 (Step 2)
    if amount_num >= 5000:
        line1 = cleaned_data.get('address_line_1') or cleaned_data.get('address')
        if not line1:
            errors['address_line_1'] = ['This field is required.']
        if not cleaned_data.get('area'):
            errors['area'] = ['This field is required.']
        if not cleaned_data.get('postal_code'):
            errors['postal_code'] = ['This field is required.']
        if not cleaned_data.get('country'):
            errors['country'] = ['This field is required.']
        if not cleaned_data.get('state'):
            errors['state'] = ['This field is required.']
        if not cleaned_data.get('city'):
            errors['city'] = ['This field is required.']

    postal = cleaned_data.get('postal_code')
    if postal:
        if not postal.isdigit() or len(postal) != 6:
            errors['postal_code'] = ['Enter a valid 6-digit postal code.']

    native_postal = cleaned_data.get('native_postal_code')
    if native_postal:
        if not native_postal.isdigit() or len(native_postal) != 6:
            errors['native_postal_code'] = ['Enter a valid 6-digit postal code.']

    mobile = cleaned_data['mobile_number']
    if mobile:
        clean_mob = re.sub(r'[\s\-()]', '', mobile)
        mobile_to_check = clean_mob[1:] if clean_mob.startswith('+') else clean_mob
        if not mobile_to_check.isdigit() or not 10 <= len(mobile_to_check) <= 15:
            errors['mobile_number'] = [
                'Enter a valid mobile number between 10 and 15 digits.'
            ]
        else:
            cleaned_data['mobile_number'] = clean_mob

    email = cleaned_data['email']
    if email:
        try:
            validate_email(email)
        except ValidationError:
            errors['email'] = ['Enter a valid email address.']

    line1 = cleaned_data.get('address_line_1')
    line2 = cleaned_data.get('address_line_2')
    addr_parts = [p for p in [line1, line2] if p]
    if addr_parts:
        cleaned_data['address'] = ", ".join(addr_parts)
    elif not cleaned_data.get('address'):
        cleaned_data['address'] = ''

    return cleaned_data, errors


def _is_ajax(request):
    return request.headers.get('x-requested-with') == 'XMLHttpRequest'


def _get_razorpay_credentials():
    key_id = getattr(settings, 'RAZORPAY_KEY_ID', None) or os.getenv(
        'RAZORPAY_KEY_ID'
    )
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', None) or os.getenv(
        'RAZORPAY_KEY_SECRET'
    )
    return key_id, key_secret


def _find_or_create_donor_from_data(donation_data, logger):
    import traceback

    first_name = donation_data.get('first_name', '') or None
    middle_name = donation_data.get('middle_name', '') or None
    last_name = donation_data.get('last_name', '') or None

    email = donation_data.get('email')
    mobile = donation_data.get('mobile_number')

    email_norm = email.strip().lower() if isinstance(email, str) and email.strip() else None
    mobile_norm = mobile.strip() if isinstance(mobile, str) and mobile.strip() else None

    logger.info("Preparing to save donation. Email: %s, Mobile: %s", email_norm, mobile_norm)

    donor = None
    try:
        if email_norm:
            logger.info("Searching for existing donor by email: %s", email_norm)
            donor = DonorVolunteer.objects.filter(email__iexact=email_norm).first()
        if not donor and mobile_norm:
            logger.info("Searching for existing donor by mobile: %s", mobile_norm)
            donor = DonorVolunteer.objects.filter(contact_number=mobile_norm).first()

        if not donor:
            try:
                logger.info("No matching donor found. Creating new DonorVolunteer...")
                donor = DonorVolunteer.objects.create(
                    first_name=first_name or None,
                    middle_name=middle_name or None,
                    last_name=last_name or None,
                    email=email_norm or None,
                    contact_number=mobile_norm or None,
                    whatsapp_number=mobile_norm or None,
                    address=(str(donation_data.get('address'))[:255] if donation_data.get('address') else None),
                    area=donation_data.get('area') or None,
                    city=donation_data.get('city') or None,
                    state=donation_data.get('state') or None,
                    country=donation_data.get('country') or None,
                    postal_code=donation_data.get('postal_code') or None,
                    native_place=donation_data.get('native_place') or None,
                    pan_number=donation_data.get('pan_number') or None,
                )
                logger.info("New DonorVolunteer created successfully with ID: %s", donor.id)
            except IntegrityError as e:
                logger.warning("IntegrityError encountered (race condition during donor creation). Retrying lookup. Details: %s", e)
                donor = None
                if email_norm:
                    donor = DonorVolunteer.objects.filter(email__iexact=email_norm).first()
                if not donor and mobile_norm:
                    donor = DonorVolunteer.objects.filter(contact_number=mobile_norm).first()
                if not donor:
                    raise e
        else:
            logger.info("Existing donor found with ID: %s", donor.id)
    except Exception as e:
        logger.error("Exception occurred during donor search/creation: %s. Traceback:\n%s", e, traceback.format_exc())
        donor = None

    if donor:
        try:
            updated = False
            new_pan = (donation_data.get('pan_number') or '').strip()
            if new_pan and getattr(donor, 'pan_number', None) != new_pan:
                donor.pan_number = new_pan
                updated = True
            if mobile_norm and not getattr(donor, 'whatsapp_number', None):
                donor.whatsapp_number = mobile_norm
                updated = True
            if first_name and not getattr(donor, 'first_name', None):
                donor.first_name = first_name
                updated = True
            if middle_name and not getattr(donor, 'middle_name', None):
                donor.middle_name = middle_name
                updated = True
            if last_name and not getattr(donor, 'last_name', None):
                donor.last_name = last_name
                updated = True

            for field in ['address', 'area', 'city', 'state', 'country', 'postal_code', 'native_place']:
                val = donation_data.get(field) or None
                if val and not getattr(donor, field, None):
                    setattr(donor, field, val)
                    updated = True

            if email_norm and getattr(donor, 'email', None) != email_norm:
                if not DonorVolunteer.objects.filter(email__iexact=email_norm).exists():
                    donor.email = email_norm
                    updated = True

            if updated:
                logger.info("Updating fields for DonorVolunteer ID: %s", donor.id)
                donor.save()
        except Exception as e:
            logger.error("Swallowed exception during DonorVolunteer update/save: %s. Traceback:\n%s", e, traceback.format_exc())

    display_name = ' '.join(filter(None, [first_name, middle_name, last_name])) or None
    return donor, email_norm, display_name


def _resolve_donation_lookups(scheme_id=None, scheme_name=None, creator=None, fallback_payment_method=None, fallback_payment_status=None, logger=None, purpose_category=None):
    import traceback

    def safe_int(val):
        try:
            return int(val)
        except Exception:
            return None

    donation_category_id = None
    try:
        category_type = LookupType.objects.filter(type_name__iexact="Donation Category").first()
        if category_type:
            cat_name = (purpose_category or "").strip() or "Schemes"
            schemes_cat_lookup, _ = Lookup.objects.get_or_create(
                lookup_name=cat_name,
                lookup_type=category_type
            )
            donation_category_id = schemes_cat_lookup.id
    except Exception as e:
        if logger:
            logger.error("Error resolving Donation Category: %s. Traceback:\n%s", e, traceback.format_exc())

    s_mapping = {
        's1': 12,
        's2': 13,
        's3': 14,
        's4': 15,
        's5': 16,
        's6': 17,
        's7': 18,
        's8': 19,
    }
    if scheme_id in s_mapping:
        candidate_sub_id = s_mapping[scheme_id]
    else:
        candidate_sub_id = safe_int(scheme_id)

    donation_sub_category_id = None
    if candidate_sub_id and Lookup.objects.filter(id=candidate_sub_id).exists():
        donation_sub_category_id = candidate_sub_id
    elif scheme_name:
        sub_lookup = Lookup.objects.filter(lookup_name__iexact=scheme_name.strip()).first()
        if sub_lookup:
            donation_sub_category_id = sub_lookup.id

    payment_method_id = None
    payment_method_lookup_type = LookupType.objects.filter(type_name__iexact="Payment Method").first()
    if payment_method_lookup_type:
        razorpay_lookup, _ = Lookup.objects.get_or_create(
            lookup_name="Razorpay",
            lookup_type=payment_method_lookup_type,
            defaults={'created_by': creator}
        )
        payment_method_id = razorpay_lookup.id
    if not payment_method_id:
        payment_method_id = safe_int(fallback_payment_method)

    payment_status_id = safe_int(fallback_payment_status)
    if not payment_status_id:
        try:
            status_type = LookupType.objects.filter(type_name__iexact="Payment Status").first()
            if status_type:
                payment_status_lookup, _ = Lookup.objects.get_or_create(
                    lookup_name="Successful",
                    lookup_type=status_type
                )
                payment_status_id = payment_status_lookup.id
        except Exception as e:
            if logger:
                logger.error("Failed to resolve 'Successful' payment status lookup: %s", e)

    return donation_category_id, donation_sub_category_id, payment_method_id, payment_status_id


def _get_online_creator(request, logger):
    if request and getattr(request, 'user', None) and request.user.is_authenticated:
        return request.user
    try:
        from django.contrib.auth.models import User
        creator, _ = User.objects.get_or_create(username='Online Donation')
        return creator
    except Exception as e:
        if logger:
            logger.error("Failed to get/create 'Online Donation' user: %s", e)
        return None


def _send_donation_receipt_notifications(donation, email_norm, display_name, amount, transaction_id, logger):
    import traceback

    email_clean = (email_norm or '').strip()
    if email_clean:
        try:
            from django.core.mail import EmailMultiAlternatives
            from django.template.loader import render_to_string
            from django.conf import settings as django_settings
            from .receipt_service import generate_receipt_pdf_bytes, resolve_receipt_image_paths

            logger.info("Starting email receipt sending process. Recipient: %s", email_clean)
            images = resolve_receipt_image_paths()
            html_content = render_to_string(
                "donation_receipt.html",
                {
                    "donation": donation,
                    "donor_name": display_name,
                    "amount": amount,
                    "transaction_id": transaction_id,
                    "logo_url": images.get("logo_url"),
                    "signature_url": images.get("signature_url"),
                    "facebook_icon": images.get("facebook_icon"),
                    "instagram_icon": images.get("instagram_icon"),
                    "youtube_icon": images.get("youtube_icon"),
                    "globe_icon": images.get("globe_icon"),
                    "preview": False,
                },
            )

            email = EmailMultiAlternatives(
                subject="Payment Successful - Ahinsadham",
                body="Thank you for your generous donation to Ahinsadham. Your official receipt is attached with this email.",
                from_email=django_settings.EMAIL_HOST_USER,
                to=[email_clean],
            )
            email.attach_alternative(html_content, "text/html")

            try:
                pdf_data = generate_receipt_pdf_bytes(donation)
                attachment_name = f"Donation_Receipt_{donation.receipt_id or donation.id}.pdf"
                email.attach(attachment_name, pdf_data, "application/pdf")
            except Exception as pdf_err:
                logger.warning("PDF attachment skipped for Donation ID %s (sending HTML email anyway): %s", donation.id, pdf_err)

            sent_count = email.send()
            logger.info("email.send() call complete. Result code (sent count): %s", sent_count)
        except Exception as e:
            logger.error("Failed to send email receipt! Exception: %s. Traceback:\n%s", e, traceback.format_exc())
    else:
        logger.info("Skipping email receipt because recipient email is empty/not provided.")

    try:
        from .receipt_service import deliver_donation_receipt_whatsapp
        logger.info("Triggering automatic WhatsApp receipt delivery for Donation ID: %s", donation.id)
        wa_result = deliver_donation_receipt_whatsapp(donation)
        logger.info("WhatsApp receipt delivery completed for Donation ID %s: status=%s, success=%s", donation.id, wa_result.get('status'), wa_result.get('success'))
    except Exception as wa_err:
        logger.error("Non-blocking error delivering WhatsApp receipt for Donation ID %s: %s", donation.id, wa_err, exc_info=True)


def donation_view(request):
    form_data = {}
    initial_amount = ''

    if request.method == 'POST':
        scheme_id = request.POST.get('scheme_id') or (request.session.get('selected_scheme') or {}).get('id')
        scheme_name = request.POST.get('scheme_name') or (request.session.get('selected_scheme') or {}).get('name')
        is_each = _is_each_scheme(scheme_name, scheme_id)

        donation_data, errors = _validate_donation_post(request.POST, is_each=is_each)
        form_data = request.POST.dict()
        if not errors:
            try:
                if 'donation_amount' in donation_data:
                    donation_data['donation_amount'] = str(donation_data['donation_amount'])

                if scheme_id:
                    donation_data['scheme_id'] = scheme_id
                if scheme_name:
                    donation_data['scheme_name'] = scheme_name
                donation_data['is_each'] = is_each

                if scheme_id or scheme_name:
                    request.session['selected_scheme'] = {'id': scheme_id, 'name': scheme_name}

                key_id, key_secret = _get_razorpay_credentials()
                amount_paise = int(Decimal(donation_data['donation_amount']) * 100)

                if is_each:
                    duration_months = int(donation_data.get('duration') or 12)
                    donation_day = int(donation_data.get('donation_day') or 10)
                    start_dt = donation_data.pop('start_at_dt', None) or _compute_next_mandate_start(donation_day)
                    end_dt = _add_months_to_dt(start_dt, duration_months)
                    start_at_ts = int(start_dt.timestamp())
                    donation_data['start_at_iso'] = start_dt.isoformat()
                    donation_data['end_at_iso'] = end_dt.isoformat() if end_dt else ''
                    donation_data['frequency'] = 'monthly'
                    donation_data['purpose_category'] = donation_data.get('purpose_category') or 'Schemes'

                    donor_obj, _, _ = _find_or_create_donor_from_data(donation_data, logger)
                    request.session['donation_data'] = donation_data
                    request.session.pop('razorpay_order', None)

                    utm_params = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id']
                    utm_values = [request.session.get(param) for param in utm_params if request.session.get(param)]
                    place_of_donation = ", ".join(utm_values) if utm_values else None

                    if not key_id or not key_secret:
                        logger.error("Razorpay credentials missing during e-ACH subscription creation.")
                        err_msg = "Razorpay credentials are not configured. Cannot create a recurring e-Mandate subscription."
                        if _is_ajax(request):
                            return JsonResponse({'success': False, 'error': err_msg}, status=503)
                        form_data['error'] = err_msg
                        return render(request, 'ACHdonation.html', {'errors': {'__all__': [err_msg]}, 'form_data': form_data, 'is_each': True})

                    from .ach_razorpay import ContactValidationError, create_emandate_registration_link

                    client = razorpay.Client(auth=(key_id, key_secret))
                    try:
                        callback_url = request.build_absolute_uri(reverse('payment_auth_callback'))
                        auth_link, customer_id, max_amount_decimal = create_emandate_registration_link(
                            client=client,
                            donor=donor_obj,
                            amount_decimal=Decimal(donation_data['donation_amount']),
                            end_dt=end_dt,
                            donation_data=donation_data,
                            callback_url=callback_url,
                            source="Public ACH",
                        )
                        reg_id = auth_link['id']
                        order_id = auth_link.get('order_id') if isinstance(auth_link.get('order_id'), str) else None
                        short_url = auth_link.get('short_url') if isinstance(auth_link.get('short_url'), str) else None
                        if customer_id:
                            donation_data['razorpay_customer_id'] = customer_id
                        if short_url:
                            donation_data['short_url'] = short_url
                        donation_data['registration_link_id'] = reg_id
                        donation_data['max_amount'] = str(max_amount_decimal)
                        request.session['donation_data'] = donation_data
                    except ContactValidationError as exc:
                        logger.warning("Invalid donor contact for e-Mandate registration link: %s", exc)
                        return JsonResponse({
                            'success': False,
                            'error': str(exc),
                        }, status=400)
                    except razorpay.errors.BadRequestError as exc:
                        logger.warning("Razorpay rejected e-Mandate registration link creation: %s", exc)
                        return JsonResponse({
                            'success': False,
                            'error': f'Razorpay rejected the e-Mandate request: {exc}'
                        }, status=400)
                    except (razorpay.errors.GatewayError, razorpay.errors.ServerError) as exc:
                        logger.error("Razorpay gateway/auth error during e-Mandate creation: %s", exc)
                        return JsonResponse({
                            'success': False,
                            'error': f'Razorpay service error while creating e-Mandate: {exc}'
                        }, status=502)
                    except Exception as exc:
                        logger.exception("Unable to create Razorpay e-Mandate registration link: %s", exc)
                        return JsonResponse({
                            'success': False,
                            'error': 'Unable to create the e-Mandate registration link. Please try again.'
                        }, status=500)

                    full_name_display = (
                        donation_data.get('donor_name')
                        or ' '.join(filter(None, [
                            donation_data.get('first_name'),
                            donation_data.get('middle_name'),
                            donation_data.get('last_name'),
                        ]))
                    ).strip()
                    if donor_obj:
                        mandate_obj, _ = DonationMandate.objects.update_or_create(
                            subscription_id=reg_id,
                            defaults={
                                'donor': donor_obj,
                                'scheme_name': scheme_name or 'SETUP e-ACH',
                                'purpose_category': donation_data['purpose_category'],
                                'plan_id': None,
                                'razorpay_customer_id': donation_data.get('razorpay_customer_id'),
                                'registration_link_id': reg_id,
                                'razorpay_order_id': order_id,
                                'payment_method_type': 'emandate',
                                'monthly_amount': Decimal(donation_data['donation_amount']),
                                'max_amount': max_amount_decimal,
                                'frequency': 'monthly',
                                'duration_months': duration_months,
                                'donation_day': donation_day,
                                'start_at': start_dt,
                                'end_at': end_dt,
                                'next_debit_at': start_dt,
                                'reference': donation_data.get('reference') or None,
                                'name_on_receipt': donation_data.get('name_on_receipt') or None,
                                'aadhaar_number': donation_data.get('aadhaar_number') or None,
                                'want_80g': bool(donation_data.get('want_80g')),
                                'place_of_donation': place_of_donation,
                                'authorization_status': 'pending',
                                'status': 'authorization_pending',
                                'remaining_count': duration_months,
                                'short_url': short_url,
                                'created_by': request.user if getattr(request, 'user', None) and request.user.is_authenticated else None,
                            },
                        )

                    request.session['razorpay_auth_link'] = auth_link
                    request.session.pop('razorpay_subscription', None)
                    request.session['last_mandate_info'] = {
                        'subscription_id': reg_id,
                        'registration_link_id': reg_id,
                        'monthly_amount': str(donation_data['donation_amount']),
                        'max_amount': str(max_amount_decimal),
                        'duration_months': duration_months,
                        'donation_day': donation_day,
                        'donor_name': full_name_display,
                        'start_date': timezone.localtime(start_dt).strftime('%d %b %Y') if start_dt else '',
                        'authorization_status': 'pending',
                        'status': 'authorization_pending',
                        'short_url': short_url or '',
                    }
                    if _is_ajax(request):
                        return JsonResponse({
                            'success': True,
                            'is_subscription': True,
                            'is_auth_link': True,
                            'registration_link_id': reg_id,
                            'auth_link_url': short_url,
                            'redirect_url': reverse('payment'),
                            'auth_link': auth_link,
                            'key_id': key_id,
                            'is_mock': False,
                        })
                    return redirect('payment')

                # Standard one-time donation flow
                request.session['donation_data'] = donation_data
                request.session.pop('razorpay_subscription', None)
                receipt = donation_data.get('reference') or f"donation_{timezone.now().timestamp()}"

                if not key_id or not key_secret:
                    mock_order_id = f"mock_order_{uuid.uuid4().hex[:10]}"
                    order = {
                        'id': mock_order_id,
                        'amount': amount_paise,
                        'currency': 'INR',
                        'receipt': receipt
                    }
                    request.session['razorpay_order'] = order
                    if _is_ajax(request):
                        return JsonResponse({'success': True, 'order': order, 'is_mock': True})
                    return redirect('payment')

                client = razorpay.Client(auth=(key_id, key_secret))
                try:
                    order = client.order.create({
                        'amount': amount_paise,
                        'currency': 'INR',
                        'receipt': receipt,
                        'payment_capture': '1'
                    })
                except Exception:
                    return JsonResponse({
                        'success': False,
                        'error': 'Unable to create the payment order. Please try again.'
                    }, status=500)

                request.session['razorpay_order'] = order

                if _is_ajax(request):
                    return JsonResponse({'success': True, 'order': order, 'key_id': key_id, 'is_mock': False})

                return redirect('payment')

            except Exception:
                return JsonResponse({
                    'success': False,
                    'error': 'Unable to process the donation. Please try again.'
                }, status=500)
        else:
            if _is_ajax(request):
                return JsonResponse({'success': False, 'errors': errors}, status=400)
    else:
        scheme_id = request.GET.get('scheme_id')
        scheme_name = request.GET.get('scheme_name')
        scheme_image = request.GET.get('image')
        amount = request.GET.get('amount')
        if amount:
            try:
                if float(amount) == 0:
                    initial_amount = '0'
                else:
                    initial_amount = str(float(amount))
            except Exception:
                pass
        if scheme_id or scheme_name or scheme_image:
            selected_scheme = {'id': scheme_id, 'name': scheme_name, 'amount': amount, 'image': scheme_image}
            request.session['selected_scheme'] = selected_scheme

    default_start_dt = _compute_next_mandate_start(int(form_data.get('donation_day') or 10))
    context = {
        'form_data': form_data,
        'initial_amount': initial_amount,
        'ach_categories': _get_ach_purpose_categories(),
        'ach_min_amount': getattr(settings, 'ACH_MIN_AMOUNT', 1),
        'ach_amount_step': getattr(settings, 'ACH_AMOUNT_STEP', 1),
        'default_start_date': default_start_dt.strftime('%Y-%m-%d'),
        'min_start_date': timezone.localdate().strftime('%Y-%m-%d'),
    }
    if 'selected_scheme' in request.session:
        context['selected_scheme'] = request.session.get('selected_scheme')

    selected = context.get('selected_scheme') or {}
    context['is_each'] = _is_each_scheme(selected.get('name'), selected.get('id'))

    scheme_image_url = None
    if selected and selected.get('image'):
        img = selected.get('image')
        try:
            if isinstance(img, str) and (img.startswith('http://') or img.startswith('https://') or img.startswith('/')):
                scheme_image_url = img
            else:
                scheme_image_url = static_url(img)
        except Exception:
            scheme_image_url = None

    if not scheme_image_url:
        scheme_image_url = '/static/donation_app/images/s1.svg'

    context['scheme_image'] = scheme_image_url
    return render(request, 'ACHdonation.html', context)


def payment_view(request):
    donation_data = request.session.get('donation_data')
    order = request.session.get('razorpay_order')
    subscription = request.session.get('razorpay_subscription')
    auth_link = request.session.get('razorpay_auth_link')
    is_auth_link = bool(donation_data and donation_data.get('is_each') and auth_link)
    is_subscription = bool(donation_data and donation_data.get('is_each') and subscription)

    if not donation_data or (not order and not is_subscription and not is_auth_link):
        return redirect(reverse('donation_form'))

    first_name = donation_data.get('first_name', '')
    middle_name = donation_data.get('middle_name', '')
    last_name = donation_data.get('last_name', '')
    donation_data['name'] = ' '.join(filter(None, [first_name, middle_name, last_name]))

    key_id, _ = _get_razorpay_credentials()
    auth_link_url = (
        auth_link.get('short_url')
        if isinstance(auth_link, dict)
        else donation_data.get('short_url')
    )
    reg_id = (
        auth_link.get('id')
        if isinstance(auth_link, dict)
        else donation_data.get('registration_link_id')
    )
    context = {
        'donation': donation_data,
        'order': json.dumps(order or {}),
        'subscription': json.dumps(subscription or {}),
        'is_auth_link': is_auth_link,
        'auth_link_url': auth_link_url or '',
        'registration_link_id': reg_id or '',
        'max_amount': donation_data.get('max_amount') or donation_data.get('donation_amount'),
        'is_subscription': is_subscription,
        'key_id': key_id or 'mock_key',
    }
    return render(request, 'ACHpayment.html', context)


def payment_auth_callback(request):
    """Callback endpoint for Razorpay e-Mandate Registration Auth Link redirects."""
    from .ach_razorpay import sync_mandate_from_razorpay, verify_auth_link_callback_signature

    params = request.GET.dict() if request.method == 'GET' else request.POST.dict()
    inv_id = (
        params.get('razorpay_invoice_id')
        or params.get('payment_link_id')
        or (request.session.get('razorpay_auth_link') or {}).get('id')
        or ''
    ).strip()
    pay_id = (params.get('razorpay_payment_id') or '').strip()

    mandate = None
    if inv_id:
        mandate = DonationMandate.objects.filter(
            Q(registration_link_id=inv_id) | Q(subscription_id=inv_id)
        ).first()

    if not mandate:
        return redirect('payment_failed')

    key_id, key_secret = _get_razorpay_credentials()
    if not key_id or not key_secret:
        return redirect('payment_failed')

    client = razorpay.Client(auth=(key_id, key_secret))
    if params.get('razorpay_signature'):
        if not verify_auth_link_callback_signature(client, params, key_secret):
            logger.warning("Invalid Razorpay auth link callback signature for mandate %s", mandate.subscription_id)
            return redirect('payment_failed')

    if pay_id and not mandate.razorpay_payment_id:
        mandate.razorpay_payment_id = pay_id
        mandate.save(update_fields=['razorpay_payment_id', 'updated_at'])

    try:
        sync_mandate_from_razorpay(client, mandate)
    except Exception as exc:
        logger.warning("Could not sync auth link mandate %s on callback: %s", mandate.subscription_id, exc)

    donor = mandate.donor
    donor_name = ' '.join(filter(None, [donor.first_name, donor.middle_name, donor.last_name])).strip() if donor else ''
    request.session['last_mandate_info'] = {
        'subscription_id': mandate.subscription_id,
        'registration_link_id': mandate.registration_link_id or mandate.subscription_id,
        'monthly_amount': str(mandate.monthly_amount),
        'max_amount': str(mandate.max_amount or mandate.monthly_amount),
        'duration_months': mandate.duration_months,
        'donation_day': mandate.donation_day,
        'donor_name': (mandate.name_on_receipt or '').strip() or donor_name,
        'start_date': timezone.localtime(mandate.start_at).strftime('%d %b %Y') if mandate.start_at else '',
        'authorization_status': mandate.authorization_status,
        'status': mandate.status,
        'mandate_id': mandate.mandate_id or '',
        'short_url': mandate.short_url or '',
    }

    if mandate.authorization_status == 'authenticated':
        send_mandate_status_email(mandate, 'authorized', extra={'payment_id': mandate.razorpay_payment_id or '-'})

    request.session.pop('donation_data', None)
    request.session.pop('razorpay_auth_link', None)
    request.session.pop('razorpay_subscription', None)
    request.session.pop('razorpay_order', None)
    request.session.pop('selected_scheme', None)

    if mandate.authorization_status == 'failed' or mandate.status in ('failed', 'expired', 'cancelled'):
        return redirect('payment_failed')
    return redirect('payment_success')


@require_POST
def payment_verify(request):
    import logging
    import traceback
    logger = logging.getLogger('heart_charity.views.payment_verify')

    payload = request.POST
    razorpay_payment_id = payload.get('razorpay_payment_id')
    razorpay_order_id = payload.get('razorpay_order_id')
    razorpay_subscription_id = payload.get('razorpay_subscription_id')
    razorpay_signature = payload.get('razorpay_signature')
    is_mock = payload.get('is_mock') == 'true'

    donation_data = request.session.get('donation_data')
    order = request.session.get('razorpay_order')
    subscription = request.session.get('razorpay_subscription')
    is_subscription = bool(
        donation_data
        and donation_data.get('is_each')
        and (subscription or razorpay_subscription_id)
    )

    logger.info(
        "payment_verify view triggered. is_mock=%s, is_subscription=%s, razorpay_payment_id=%s, razorpay_order_id=%s, razorpay_subscription_id=%s",
        is_mock, is_subscription, razorpay_payment_id, razorpay_order_id, razorpay_subscription_id
    )

    if not donation_data or (not is_subscription and not order) or (is_subscription and not subscription):
        logger.error("Session expired or missing required payment/donation details in session.")
        return JsonResponse({'success': False, 'error': 'Session expired.', 'redirect_url': reverse('payment_failed')}, status=400)

    key_id, key_secret = _get_razorpay_credentials()

    if is_subscription:
        sub_id = razorpay_subscription_id or subscription.get('id')
        sub_status = 'authenticated'
        paid_count = 0
        remaining_count = int(donation_data.get('duration') or 12)

        if is_mock or not key_id or not key_secret or (isinstance(sub_id, str) and sub_id.startswith('mock_')):
            logger.error("Rejected mock/unconfigured subscription verification for sub_id=%s", sub_id)
            return JsonResponse({
                'success': False,
                'error': 'Razorpay credentials are required to verify subscription authorization.',
                'redirect_url': reverse('payment_failed'),
            }, status=400 if is_mock else 503)

        client = razorpay.Client(auth=(key_id, key_secret))
        try:
            params_dict = {
                'razorpay_subscription_id': sub_id,
                'razorpay_payment_id': razorpay_payment_id,
                'razorpay_signature': razorpay_signature,
            }
            logger.info("Verifying Razorpay subscription signature...")
            client.utility.verify_subscription_payment_signature(params_dict)
            logger.info("Razorpay subscription signature verified successfully.")
            fetched_sub = {}
            fetched_pay = {}
            try:
                res_sub = client.subscription.fetch(sub_id)
                if isinstance(res_sub, dict):
                    fetched_sub = res_sub
                    sub_status = fetched_sub.get('status') or sub_status
                    paid_count = int(fetched_sub['paid_count']) if fetched_sub.get('paid_count') is not None else 0
                    remaining_count = int(fetched_sub['remaining_count']) if fetched_sub.get('remaining_count') is not None else remaining_count
            except Exception as fetch_err:
                logger.warning("Could not fetch updated Razorpay subscription %s: %s", sub_id, fetch_err)
            try:
                if razorpay_payment_id:
                    res_pay = client.payment.fetch(razorpay_payment_id)
                    if isinstance(res_pay, dict):
                        fetched_pay = res_pay
            except Exception:
                fetched_pay = {}
        except Exception:
            logger.error("Razorpay subscription signature verification failed! Traceback:\n%s", traceback.format_exc())
            if sub_id:
                DonationMandate.objects.filter(subscription_id=sub_id).update(
                    authorization_status='failed',
                    status='failed',
                    last_error_description='Razorpay subscription signature verification failed',
                )
            request.session.pop('donation_data', None)
            request.session.pop('razorpay_subscription', None)
            return JsonResponse({'success': False, 'redirect_url': reverse('payment_failed')})

        try:
            donor, email_norm, display_name = _find_or_create_donor_from_data(donation_data, logger)
            if not donor:
                raise RuntimeError("Unable to create or resolve DonorVolunteer for e-Mandate.")

            utm_params = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id']
            utm_values = [request.session.get(param) for param in utm_params if request.session.get(param)]
            place_of_donation = ", ".join(utm_values) if utm_values else None

            monthly_amount = Decimal(str(donation_data.get('donation_amount')))
            duration_months = int(donation_data.get('duration') or 12)
            donation_day = int(donation_data.get('donation_day') or 10)

            start_at_dt = None
            start_at_iso = donation_data.get('start_at_iso')
            if start_at_iso:
                try:
                    from datetime import datetime as dt
                    start_at_dt = dt.fromisoformat(start_at_iso)
                except Exception:
                    start_at_dt = None

            end_at_dt = None
            end_at_iso = donation_data.get('end_at_iso')
            if end_at_iso:
                try:
                    from datetime import datetime as dt
                    end_at_dt = dt.fromisoformat(end_at_iso)
                except Exception:
                    end_at_dt = None
            if not end_at_dt and start_at_dt:
                end_at_dt = _add_months_to_dt(start_at_dt, duration_months)

            sub_dict = locals().get('fetched_sub') or {}
            pay_dict = locals().get('fetched_pay') or {}
            resolved_customer_id = (
                sub_dict.get('customer_id')
                or pay_dict.get('customer_id')
                or donation_data.get('razorpay_customer_id')
            )
            if not isinstance(resolved_customer_id, str):
                resolved_customer_id = None
            resolved_mandate_id = pay_dict.get('token_id') or sub_dict.get('mandate_id')
            if not isinstance(resolved_mandate_id, str):
                resolved_mandate_id = None
            resolved_method_type = pay_dict.get('method') or sub_dict.get('payment_method')
            if not isinstance(resolved_method_type, str):
                resolved_method_type = None
            resolved_short_url = sub_dict.get('short_url') or donation_data.get('short_url')
            if not isinstance(resolved_short_url, str):
                resolved_short_url = None

            mandate, _ = DonationMandate.objects.update_or_create(
                subscription_id=sub_id,
                defaults={
                    'donor': donor,
                    'scheme_name': donation_data.get('scheme_name') or 'SETUP e-ACH',
                    'purpose_category': donation_data.get('purpose_category') or 'Schemes',
                    'plan_id': subscription.get('plan_id'),
                    'razorpay_customer_id': resolved_customer_id,
                    'mandate_id': resolved_mandate_id,
                    'payment_method_type': resolved_method_type,
                    'razorpay_payment_id': razorpay_payment_id,
                    'razorpay_signature': razorpay_signature or '',
                    'monthly_amount': monthly_amount,
                    'frequency': donation_data.get('frequency') or 'monthly',
                    'duration_months': duration_months,
                    'donation_day': donation_day,
                    'start_at': start_at_dt,
                    'end_at': end_at_dt,
                    'next_debit_at': start_at_dt,
                    'reference': donation_data.get('reference') or None,
                    'name_on_receipt': donation_data.get('name_on_receipt') or None,
                    'aadhaar_number': donation_data.get('aadhaar_number') or None,
                    'want_80g': bool(donation_data.get('want_80g')),
                    'place_of_donation': place_of_donation,
                    'authorization_status': 'authenticated' if sub_status in ('authenticated', 'active') else ('pending' if sub_status in ('created', 'authorization_pending', 'pending') else 'failed'),
                    'status': 'authorization_pending' if sub_status == 'created' else sub_status,
                    'paid_count': paid_count,
                    'remaining_count': remaining_count,
                    'short_url': resolved_short_url,
                },
            )
            if mandate.authorization_status == 'authenticated':
                send_mandate_status_email(mandate, 'authorized', extra={'payment_id': razorpay_payment_id})
            logger.info("DonationMandate saved successfully. Subscription ID: %s, Status: %s", mandate.subscription_id, mandate.status)

            request.session['last_mandate_info'] = {
                'subscription_id': mandate.subscription_id,
                'monthly_amount': str(mandate.monthly_amount),
                'duration_months': mandate.duration_months,
                'donation_day': mandate.donation_day,
                'donor_name': display_name or '',
                'start_date': timezone.localtime(mandate.start_at).strftime('%d %b %Y') if mandate.start_at else '',
            }
        except Exception:
            logger.critical("Critical database save failure for e-Mandate in payment_verify! Traceback:\n%s", traceback.format_exc())
            return JsonResponse({
                'success': False,
                'error_msg': 'Unable to save the e-Mandate authorization.',
                'redirect_url': reverse('payment_failed')
            }, status=500)

        request.session.pop('donation_data', None)
        request.session.pop('razorpay_order', None)
        request.session.pop('razorpay_subscription', None)
        request.session.pop('selected_scheme', None)
        for param in ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id']:
            request.session.pop(param, None)

        return JsonResponse({'success': True, 'redirect_url': reverse('payment_success')})

    # One-time Order verification flow
    if not is_mock and key_id and key_secret:
        client = razorpay.Client(auth=(key_id, key_secret))
        try:
            params_dict = {
                'razorpay_order_id': razorpay_order_id,
                'razorpay_payment_id': razorpay_payment_id,
                'razorpay_signature': razorpay_signature
            }
            logger.info("Verifying signature via Razorpay Client API...")
            client.utility.verify_payment_signature(params_dict)
            logger.info("Razorpay payment signature verified successfully.")
        except Exception:
            logger.error("Razorpay signature verification failed! Traceback:\n%s", traceback.format_exc())
            request.session.pop('donation_data', None)
            request.session.pop('razorpay_order', None)
            return JsonResponse({'success': False, 'redirect_url': reverse('payment_failed')})
    else:
        logger.info("Using mock/local verification flow.")
        razorpay_payment_id = f"mock_payment_{uuid.uuid4().hex[:10]}"

    try:
        donor, email_norm, display_name = _find_or_create_donor_from_data(donation_data, logger)

        declared_amount = donation_data.get('donation_amount')
        try:
            declared_amount_decimal = float(declared_amount) if declared_amount is not None else None
        except Exception as e:
            logger.error("Failed to parse declared_amount: %s. Exception: %s", declared_amount, e)
            declared_amount_decimal = None

        description_parts = []
        if donation_data.get('scheme_name'):
            description_parts.append(f"Scheme: {donation_data.get('scheme_name')}")
        if donation_data.get('reference'):
            description_parts.append(f"Reference: {donation_data.get('reference')}")
        if donation_data.get('want_80g'):
            description_parts.append("80G Benefit: Yes")
        description = '\n'.join(description_parts) if description_parts else donation_data.get('description')

        creator = _get_online_creator(request, logger)
        donation_category_id, donation_sub_category_id, payment_method_id, payment_status_id = _resolve_donation_lookups(
            scheme_id=donation_data.get('scheme_id'),
            scheme_name=donation_data.get('scheme_name'),
            creator=creator,
            fallback_payment_method=donation_data.get('payment_method'),
            fallback_payment_status=donation_data.get('payment_status'),
            logger=logger,
        )

        utm_params = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id']
        utm_values = [request.session.get(param) for param in utm_params if request.session.get(param)]
        place_of_donation = ", ".join(utm_values) if utm_values else None

        logger.info("Creating Donation record in database...")
        donation = Donation.objects.create(
            donor=donor,
            display_name=display_name,
            donation_date=timezone.now(),
            donation_category_id=donation_category_id,
            donation_sub_category_id=donation_sub_category_id,
            payment_method_id=payment_method_id,
            payment_status_id=payment_status_id,
            transaction_id=razorpay_payment_id,
            receipt_id=generate_ach_receipt_id(),
            place_of_donation=place_of_donation,
            check_no=None,
            donation_received_by=None,
            reference_name=donation_data.get('reference') or None,
            description=description or None,
            donation_amount_declared=declared_amount_decimal,
            donation_amount_paid=declared_amount_decimal,
            name_of_bank=None,
            branch=None,
            created_by=creator,
            updated_by=creator,
            verified=True,
        )
        logger.info("Donation record created successfully. ID: %s, Receipt ID: %s", donation.id, donation.receipt_id)

        _send_donation_receipt_notifications(
            donation=donation,
            email_norm=email_norm,
            display_name=display_name,
            amount=declared_amount_decimal,
            transaction_id=razorpay_payment_id,
            logger=logger,
        )

    except Exception as e:
        logger.critical("Critical database save or processing failure in payment_verify view! Exception: %s. Traceback:\n%s", e, traceback.format_exc())
        return JsonResponse({
            'success': False,
            'error_msg': 'Unable to save the donation.',
            'redirect_url': reverse('payment_failed')
        }, status=500)

    request.session.pop('donation_data', None)
    request.session.pop('razorpay_order', None)
    request.session.pop('razorpay_subscription', None)
    request.session.pop('selected_scheme', None)
    for param in ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id']:
        request.session.pop(param, None)

    logger.info("payment_verify view successfully finished. Session cleared. Redirecting to success page.")

    return JsonResponse({'success': True, 'redirect_url': reverse('payment_success')})


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    import logging
    webhook_logger = logging.getLogger('heart_charity.views.razorpay_webhook')

    raw_body = request.body.decode('utf-8', errors='replace')
    signature = request.headers.get('X-Razorpay-Signature', '')
    webhook_secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', None) or os.getenv('RAZORPAY_WEBHOOK_SECRET')

    if not webhook_secret:
        webhook_logger.error("RAZORPAY_WEBHOOK_SECRET is not configured.")
        return JsonResponse({'error': 'Webhook secret not configured'}, status=500)

    key_id, key_secret = _get_razorpay_credentials()
    client = razorpay.Client(auth=(key_id or '', key_secret or ''))
    try:
        client.utility.verify_webhook_signature(raw_body, signature, webhook_secret)
    except Exception as exc:
        webhook_logger.warning("Invalid Razorpay webhook signature: %s", exc)
        return JsonResponse({'error': 'Invalid signature'}, status=400)

    try:
        payload = json.loads(raw_body)
    except ValueError:
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({'error': 'Invalid JSON payload'}, status=400)

    event = str(payload.get('event') or '').strip()
    if not event:
        return JsonResponse({'error': 'Missing webhook event'}, status=400)

    payload_data = payload.get('payload')
    if payload_data is None:
        payload_data = {}
    if not isinstance(payload_data, dict):
        return JsonResponse({'error': 'Invalid webhook payload structure'}, status=400)

    sub_entity = (payload_data.get('subscription') or {}).get('entity') or {}
    pay_entity = (payload_data.get('payment') or {}).get('entity') or {}
    token_entity = (payload_data.get('token') or {}).get('entity') or {}
    inv_entity = (payload_data.get('invoice') or {}).get('entity') or {}
    if (
        not isinstance(sub_entity, dict)
        or not isinstance(pay_entity, dict)
        or not isinstance(token_entity, dict)
        or not isinstance(inv_entity, dict)
    ):
        return JsonResponse({'error': 'Invalid webhook entity structure'}, status=400)

    header_event_id = (request.headers.get('X-Razorpay-Event-Id') or '').strip()
    pay_notes = pay_entity.get('notes') if isinstance(pay_entity.get('notes'), dict) else {}
    inv_id_in_payload = inv_entity.get('id') or pay_entity.get('invoice_id')
    order_id_in_payload = inv_entity.get('order_id') or pay_entity.get('order_id')

    sub_id = (
        sub_entity.get('id')
        or pay_entity.get('subscription_id')
        or inv_entity.get('subscription_id')
        or pay_notes.get('subscription_id')
        or pay_notes.get('registration_link_id')
    )
    if not sub_id and isinstance(inv_id_in_payload, str) and inv_id_in_payload:
        matched_reg = (
            DonationMandate.objects.filter(
                Q(registration_link_id=inv_id_in_payload) | Q(subscription_id=inv_id_in_payload)
            )
            .values_list('subscription_id', flat=True)
            .first()
        )
        if matched_reg:
            sub_id = matched_reg
    if not sub_id and isinstance(order_id_in_payload, str) and order_id_in_payload:
        matched_ord = (
            DonationMandate.objects.filter(razorpay_order_id=order_id_in_payload)
            .values_list('subscription_id', flat=True)
            .first()
        )
        if matched_ord:
            sub_id = matched_ord
    if not sub_id and pay_notes.get('mandate_db_id') and str(pay_notes.get('mandate_db_id')).isdigit():
        matched_db = (
            DonationMandate.objects.filter(id=int(pay_notes['mandate_db_id']))
            .values_list('subscription_id', flat=True)
            .first()
        )
        if matched_db:
            sub_id = matched_db
    if not sub_id and isinstance(token_entity.get('entity_id'), str) and token_entity.get('entity_id'):
        tok_eid = token_entity['entity_id'].strip()
        sub_id = tok_eid if tok_eid.startswith('sub_') else f"sub_{tok_eid}"
    if not sub_id and isinstance(pay_entity.get('invoice_id'), str) and pay_entity.get('invoice_id') and key_id and key_secret:
        try:
            inv_obj = client.invoice.fetch(pay_entity['invoice_id'])
            if isinstance(inv_obj, dict) and isinstance(inv_obj.get('subscription_id'), str) and inv_obj.get('subscription_id'):
                sub_id = inv_obj['subscription_id']
        except Exception as inv_err:
            webhook_logger.debug("Could not fetch invoice %s for subscription lookup: %s", pay_entity.get('invoice_id'), inv_err)

    token_id_lookup = token_entity.get('id') or pay_entity.get('token_id')
    if not sub_id and isinstance(token_id_lookup, str) and token_id_lookup:
        matched_sub = DonationMandate.objects.filter(mandate_id=token_id_lookup).values_list('subscription_id', flat=True).first()
        if matched_sub:
            sub_id = matched_sub

    customer_id_lookup = (
        token_entity.get('customer_id')
        or inv_entity.get('customer_id')
        or pay_entity.get('customer_id')
    )
    if not sub_id and isinstance(customer_id_lookup, str) and customer_id_lookup:
        matched_sub = (
            DonationMandate.objects.filter(razorpay_customer_id=customer_id_lookup)
            .exclude(status__in=['cancelled', 'completed', 'expired'])
            .order_by('-created_at')
            .values_list('subscription_id', flat=True)
            .first()
        )
        if matched_sub:
            sub_id = matched_sub
    if not sub_id and event in ('invoice.paid', 'invoice.expired') and isinstance(inv_entity.get('id'), str) and inv_entity.get('id'):
        sub_id = inv_entity['id']

    pay_id = pay_entity.get('id') or inv_entity.get('payment_id')
    fallback_event_key = hashlib.sha256(
        f"{event}:{sub_id or ''}:{pay_id or ''}:{token_entity.get('id') or ''}:{inv_entity.get('id') or ''}:{raw_body}".encode('utf-8')
    ).hexdigest()[:48]
    event_record_id = header_event_id or f"evt_{fallback_event_key}"

    if header_event_id and RazorpayWebhookEvent.objects.filter(event_id=header_event_id, status='processed').exists():
        webhook_logger.info("Duplicate Razorpay webhook header event_id=%s skipped", header_event_id)
        return JsonResponse({'status': 'already_processed'})

    is_payment_event = event in ('subscription.charged', 'payment.captured', 'payment.authorized', 'payment.failed')
    if is_payment_event:
        if not pay_id:
            webhook_logger.warning("Webhook %s rejected: missing payment ID (sub=%s)", event, sub_id)
            RazorpayWebhookEvent.objects.get_or_create(
                event_id=f"{event_record_id}_{uuid.uuid4().hex[:6]}",
                defaults={
                    'event_type': event,
                    'subscription_id': sub_id,
                    'status': 'failed',
                    'payload_summary': {'event': event, 'subscription_id': sub_id},
                    'error_message': 'Missing payment ID',
                },
            )
            return JsonResponse({'error': 'Missing payment ID'}, status=400)

        amount_paise = pay_entity.get('amount')
        if amount_paise is not None:
            try:
                amount_paise_num = int(amount_paise)
                is_zero_emandate_auth = (
                    amount_paise_num == 0
                    and (pay_entity.get('method') == 'emandate' or event in ('payment.authorized', 'payment.failed'))
                )
                if isinstance(amount_paise, bool) or amount_paise_num < 0 or (amount_paise_num == 0 and not is_zero_emandate_auth):
                    raise ValueError("Amount must be positive")
            except (TypeError, ValueError):
                webhook_logger.warning("Webhook %s rejected: invalid payment amount %r (pay_id=%s)", event, amount_paise, pay_id)
                RazorpayWebhookEvent.objects.get_or_create(
                    event_id=f"{event_record_id}_{uuid.uuid4().hex[:6]}",
                    defaults={
                        'event_type': event,
                        'subscription_id': sub_id,
                        'razorpay_payment_id': pay_id,
                        'status': 'failed',
                        'payload_summary': {'event': event, 'payment_id': pay_id},
                        'error_message': 'Invalid payment amount',
                    },
                )
                return JsonResponse({'error': 'Invalid payment amount'}, status=400)

    if not sub_id:
        RazorpayWebhookEvent.objects.get_or_create(
            event_id=event_record_id,
            defaults={
                'event_type': event,
                'razorpay_payment_id': pay_id,
                'status': 'ignored',
                'payload_summary': {'event': event, 'reason': 'No subscription_id in payload'},
            },
        )
        return JsonResponse({'status': 'ignored'})

    notify_success_args = None
    notify_status_args = None

    with transaction.atomic():
        mandate = (
            DonationMandate.objects.select_for_update()
            .select_related('donor')
            .filter(subscription_id=sub_id)
            .first()
        )
        if not mandate:
            webhook_logger.info("Webhook %s received for unknown subscription %s", event, sub_id)
            RazorpayWebhookEvent.objects.get_or_create(
                event_id=event_record_id,
                defaults={
                    'event_type': event,
                    'subscription_id': sub_id,
                    'razorpay_payment_id': pay_id,
                    'status': 'ignored',
                    'payload_summary': {'event': event, 'subscription_id': sub_id, 'reason': 'Unknown subscription'},
                },
            )
            return JsonResponse({'status': 'unknown_subscription'})

        event_status_map = {
            'subscription.created': 'created',
            'subscription.authenticated': 'authenticated',
            'subscription.pending': 'pending',
            'subscription.activated': 'active',
            'subscription.charged': 'active',
            'subscription.paused': 'paused',
            'subscription.resumed': 'active',
            'subscription.halted': 'halted',
            'subscription.cancelled': 'cancelled',
            'subscription.completed': 'completed',
        }

        update_fields = []
        target_status = sub_entity.get('status') or event_status_map.get(event)
        if target_status and mandate.status != target_status:
            mandate.status = target_status
            update_fields.append('status')

        if event == 'subscription.authenticated' or target_status in ('authenticated', 'active'):
            if mandate.authorization_status != 'authenticated':
                mandate.authorization_status = 'authenticated'
                update_fields.append('authorization_status')

        if event == 'subscription.paused' or target_status == 'paused':
            mandate.paused_at = timezone.now()
            update_fields.append('paused_at')
        elif event == 'subscription.resumed':
            mandate.paused_at = None
            update_fields.append('paused_at')
        elif event == 'subscription.cancelled' or target_status == 'cancelled':
            mandate.cancelled_at = timezone.now()
            mandate.next_debit_at = None
            update_fields.extend(['cancelled_at', 'next_debit_at'])
        elif event == 'subscription.completed' or target_status == 'completed':
            mandate.remaining_count = 0
            mandate.next_debit_at = None
            update_fields.extend(['remaining_count', 'next_debit_at'])

        if 'paid_count' in sub_entity and sub_entity.get('paid_count') is not None:
            mandate.paid_count = int(sub_entity.get('paid_count') or 0)
            update_fields.append('paid_count')
        if 'remaining_count' in sub_entity and sub_entity.get('remaining_count') is not None:
            mandate.remaining_count = int(sub_entity.get('remaining_count') or 0)
            update_fields.append('remaining_count')

        extracted_customer = sub_entity.get('customer_id') or inv_entity.get('customer_id') or pay_entity.get('customer_id') or token_entity.get('customer_id')
        if isinstance(extracted_customer, str) and extracted_customer and mandate.razorpay_customer_id != extracted_customer:
            mandate.razorpay_customer_id = extracted_customer
            update_fields.append('razorpay_customer_id')

        extracted_token = token_entity.get('id') or pay_entity.get('token_id') or sub_entity.get('mandate_id')
        if isinstance(extracted_token, str) and extracted_token and mandate.mandate_id != extracted_token:
            mandate.mandate_id = extracted_token
            update_fields.append('mandate_id')

        extracted_method = pay_entity.get('method') or sub_entity.get('payment_method') or token_entity.get('method')
        if isinstance(extracted_method, str) and extracted_method and mandate.payment_method_type != extracted_method:
            mandate.payment_method_type = extracted_method
            update_fields.append('payment_method_type')

        if pay_id and not mandate.razorpay_payment_id and (
            (order_id_in_payload and order_id_in_payload == mandate.razorpay_order_id)
            or event in ('invoice.paid', 'subscription.authenticated')
        ):
            mandate.razorpay_payment_id = pay_id
            update_fields.append('razorpay_payment_id')

        response_status = 'ok'
        amount_paise_cap = pay_entity.get('amount')
        expected_paise_cap = int((mandate.monthly_amount or Decimal('0')) * 100)
        is_reg_order_payment = bool(
            mandate.razorpay_order_id
            and pay_entity.get('order_id') == mandate.razorpay_order_id
        )
        is_initial_verification_charge = (
            event == 'payment.captured'
            and (
                is_reg_order_payment
                or (
                    not pay_entity.get('invoice_id')
                    and mandate.paid_count == 0
                    and amount_paise_cap is not None
                    and int(amount_paise_cap) in (0, 100, 200, 500)
                    and int(amount_paise_cap) != expected_paise_cap
                )
            )
        )
        if is_initial_verification_charge:
            if is_reg_order_payment and mandate.registration_link_id:
                tok_confirmed = bool(token_entity.get('recurring') is True)
                if not tok_confirmed and mandate.mandate_id and mandate.razorpay_customer_id and key_id and key_secret:
                    try:
                        from .ach_razorpay import _apply_token_snapshot_to_mandate
                        fetched_t = client.token.fetch(mandate.razorpay_customer_id, mandate.mandate_id)
                        if _apply_token_snapshot_to_mandate(mandate, fetched_t):
                            update_fields.extend(['authorization_status', 'status', 'mandate_id', 'payment_method_type', 'max_amount'])
                        tok_confirmed = (mandate.authorization_status == 'authenticated')
                    except Exception:
                        pass
                if tok_confirmed:
                    if mandate.authorization_status != 'authenticated':
                        mandate.authorization_status = 'authenticated'
                        update_fields.append('authorization_status')
                    if mandate.status in ('created', 'authorization_pending', 'pending', 'authenticated'):
                        mandate.status = 'active'
                        update_fields.append('status')
                    mandate.last_error_code = None
                    mandate.last_error_description = None
                    update_fields.extend(['last_error_code', 'last_error_description'])
                    notify_status_args = (mandate, 'authorized', {'payment_id': pay_id})
                    response_status = 'authorization_verified'
                else:
                    if mandate.authorization_status != 'authenticated' and mandate.status != 'authorization_pending':
                        mandate.status = 'authorization_pending'
                        update_fields.append('status')
                    response_status = 'pending_token'
            else:
                if mandate.authorization_status != 'authenticated':
                    mandate.authorization_status = 'authenticated'
                    update_fields.append('authorization_status')
                if mandate.status in ('created', 'authorization_pending', 'pending'):
                    mandate.status = 'authenticated'
                    update_fields.append('status')
                mandate.last_error_code = None
                mandate.last_error_description = None
                update_fields.extend(['last_error_code', 'last_error_description'])
                notify_status_args = (mandate, 'authorized', {'payment_id': pay_id})
                response_status = 'authorization_verified'

        elif event in ('subscription.charged', 'payment.captured'):
            if Donation.objects.filter(transaction_id=pay_id).exists() or DonationMandateInstallment.objects.filter(
                razorpay_payment_id=pay_id, status='captured'
            ).exists():
                if update_fields:
                    mandate.save(update_fields=list(dict.fromkeys(update_fields)) + ['updated_at'])
                return JsonResponse({'status': 'already_processed'})

            amount_paise = amount_paise_cap
            expected_paise = expected_paise_cap
            if amount_paise is not None and expected_paise > 0 and int(amount_paise) != expected_paise:
                webhook_logger.warning(
                    "Webhook %s rejected: amount mismatch for sub=%s pay_id=%s (expected_paise=%s, got=%s)",
                    event,
                    mandate.subscription_id,
                    pay_id,
                    expected_paise,
                    amount_paise,
                )
                RazorpayWebhookEvent.objects.update_or_create(
                    event_id=event_record_id,
                    defaults={
                        'event_type': event,
                        'subscription_id': sub_id,
                        'razorpay_payment_id': pay_id,
                        'status': 'failed',
                        'payload_summary': {'event': event, 'subscription_id': sub_id, 'payment_id': pay_id},
                        'error_message': 'Amount mismatch',
                    },
                )
                return JsonResponse({'error': 'Amount mismatch'}, status=400)

            amount_paid = (
                Decimal(str(amount_paise)) / Decimal('100')
                if amount_paise is not None
                else mandate.monthly_amount
            )

            donor = mandate.donor
            donor_full_name = ' '.join(
                filter(None, [donor.first_name, donor.middle_name, donor.last_name])
            ).strip()
            display_name = (mandate.name_on_receipt or '').strip() or donor_full_name or None
            creator = _get_online_creator(None, webhook_logger)
            donation_category_id, donation_sub_category_id, payment_method_id, payment_status_id = _resolve_donation_lookups(
                scheme_name=mandate.scheme_name,
                creator=creator,
                logger=webhook_logger,
                purpose_category=mandate.purpose_category,
            )

            description_parts = [
                f"Scheme: {mandate.scheme_name}",
                f"Category: {mandate.purpose_category or 'Schemes'}",
                f"Subscription ID: {mandate.subscription_id}",
                f"Monthly e-ACH ({mandate.duration_months} months, {mandate.donation_day}th of month)",
            ]
            if mandate.reference:
                description_parts.append(f"Reference: {mandate.reference}")
            if mandate.want_80g:
                description_parts.append("80G Benefit: Yes")

            donation = Donation.objects.create(
                donor=donor,
                display_name=display_name,
                donation_mandate=mandate,
                donation_date=timezone.now(),
                donation_category_id=donation_category_id,
                donation_sub_category_id=donation_sub_category_id,
                payment_method_id=payment_method_id,
                payment_status_id=payment_status_id,
                transaction_id=pay_id,
                receipt_id=generate_ach_receipt_id(),
                place_of_donation=mandate.place_of_donation,
                reference_name=mandate.reference or None,
                description='\n'.join(description_parts),
                donation_amount_declared=amount_paid,
                donation_amount_paid=amount_paid,
                created_by=creator,
                updated_by=creator,
                verified=True,
            )

            if 'paid_count' not in sub_entity:
                mandate.paid_count = mandate.paid_count + 1
                update_fields.append('paid_count')
                if mandate.remaining_count > 0:
                    mandate.remaining_count = mandate.remaining_count - 1
                    update_fields.append('remaining_count')

            installment_no = max(1, mandate.paid_count or (mandate.installments.filter(status='captured').count() + 1))
            scheduled_dt = mandate.next_debit_at or mandate.start_at
            if mandate.remaining_count > 0:
                base_dt = scheduled_dt or timezone.localtime(timezone.now())
                mandate.next_debit_at = _add_months_to_dt(base_dt, 1)
                update_fields.append('next_debit_at')
            else:
                mandate.next_debit_at = None
                update_fields.append('next_debit_at')

            mandate.last_error_code = None
            mandate.last_error_description = None
            update_fields.extend(['last_error_code', 'last_error_description'])

            DonationMandateInstallment.objects.update_or_create(
                razorpay_payment_id=pay_id,
                defaults={
                    'mandate': mandate,
                    'subscription_id': mandate.subscription_id,
                    'donor': donor,
                    'donation': donation,
                    'installment_number': installment_no,
                    'razorpay_invoice_id': pay_entity.get('invoice_id') if isinstance(pay_entity.get('invoice_id'), str) else None,
                    'amount': amount_paid,
                    'currency': pay_entity.get('currency') or 'INR',
                    'status': 'captured',
                    'payment_method': extracted_method if isinstance(extracted_method, str) else mandate.payment_method_type,
                    'failure_code': None,
                    'failure_reason': None,
                    'receipt_number': donation.receipt_id,
                    'scheduled_debit_at': scheduled_dt,
                    'paid_at': timezone.now(),
                    'webhook_event_id': event_record_id,
                },
            )
            pay_email = pay_entity.get('email') if isinstance(pay_entity.get('email'), str) else None
            effective_email = (donor.email or '').strip() or (pay_email or '').strip() or None
            notify_success_args = (donation, effective_email, display_name, float(amount_paid), pay_id)

        elif event == 'payment.failed':
            if DonationMandateInstallment.objects.filter(razorpay_payment_id=pay_id, status='failed').exists():
                if update_fields:
                    mandate.save(update_fields=list(dict.fromkeys(update_fields)) + ['updated_at'])
                return JsonResponse({'status': 'already_processed'})

            err_code = str(pay_entity.get('error_code') or '')[:100]
            err_desc = str(pay_entity.get('error_description') or pay_entity.get('error_reason') or 'Recurring payment failed')
            amount_paise = pay_entity.get('amount')
            failed_amount = (
                Decimal(str(amount_paise)) / Decimal('100')
                if amount_paise is not None
                else mandate.monthly_amount
            )
            next_installment_no = mandate.paid_count + 1
            DonationMandateInstallment.objects.update_or_create(
                razorpay_payment_id=pay_id,
                defaults={
                    'mandate': mandate,
                    'subscription_id': mandate.subscription_id,
                    'donor': mandate.donor,
                    'installment_number': next_installment_no,
                    'razorpay_invoice_id': pay_entity.get('invoice_id') if isinstance(pay_entity.get('invoice_id'), str) else None,
                    'amount': failed_amount,
                    'currency': pay_entity.get('currency') or 'INR',
                    'status': 'failed',
                    'payment_method': extracted_method if isinstance(extracted_method, str) else mandate.payment_method_type,
                    'failure_code': err_code,
                    'failure_reason': err_desc,
                    'scheduled_debit_at': mandate.next_debit_at or mandate.start_at,
                    'webhook_event_id': event_record_id,
                },
            )
            mandate.failed_count = mandate.failed_count + 1
            mandate.last_error_code = err_code
            mandate.last_error_description = err_desc
            update_fields.extend(['failed_count', 'last_error_code', 'last_error_description'])
            webhook_logger.warning(
                "Recurring debit failed for subscription=%s payment_id=%s code=%s",
                mandate.subscription_id,
                pay_id,
                err_code,
            )
            notify_status_args = (mandate, 'failed', {'payment_id': pay_id, 'reason': err_desc})

        elif event == 'payment.authorized':
            auth_amount_paise = pay_entity.get('amount')
            auth_amount = (
                Decimal(str(auth_amount_paise)) / Decimal('100')
                if auth_amount_paise is not None
                else mandate.monthly_amount
            )
            if not DonationMandateInstallment.objects.filter(razorpay_payment_id=pay_id, status='captured').exists():
                DonationMandateInstallment.objects.update_or_create(
                    razorpay_payment_id=pay_id,
                    defaults={
                        'mandate': mandate,
                        'subscription_id': mandate.subscription_id,
                        'donor': mandate.donor,
                        'installment_number': max(1, mandate.paid_count + 1),
                        'razorpay_invoice_id': pay_entity.get('invoice_id') if isinstance(pay_entity.get('invoice_id'), str) else None,
                        'amount': auth_amount,
                        'currency': pay_entity.get('currency') or 'INR',
                        'status': 'authorized',
                        'payment_method': extracted_method if isinstance(extracted_method, str) else mandate.payment_method_type,
                        'scheduled_debit_at': mandate.next_debit_at or mandate.start_at,
                        'webhook_event_id': event_record_id,
                    },
                )
            if pay_entity.get('method') == 'emandate' and mandate.authorization_status != 'authenticated':
                mandate.authorization_status = 'pending'
                update_fields.append('authorization_status')

        elif event == 'invoice.paid':
            inv_amount_paid = inv_entity.get('amount_paid')
            is_reg_inv = bool(
                (mandate.registration_link_id and inv_entity.get('id') == mandate.registration_link_id)
                or inv_entity.get('type') == 'link'
                or (inv_amount_paid is not None and int(inv_amount_paid) == 0)
            )
            if is_reg_inv:
                tok_confirmed_now = False
                if not mandate.mandate_id and pay_id and key_id and key_secret:
                    try:
                        fetched_p = client.payment.fetch(pay_id)
                        if isinstance(fetched_p, dict):
                            if isinstance(fetched_p.get('token_id'), str) and fetched_p.get('token_id'):
                                mandate.mandate_id = fetched_p['token_id']
                                update_fields.append('mandate_id')
                            if isinstance(fetched_p.get('method'), str) and fetched_p.get('method'):
                                mandate.payment_method_type = fetched_p['method']
                                update_fields.append('payment_method_type')
                    except Exception:
                        pass
                if mandate.mandate_id and mandate.razorpay_customer_id and key_id and key_secret:
                    try:
                        from .ach_razorpay import _apply_token_snapshot_to_mandate
                        fetched_t = client.token.fetch(mandate.razorpay_customer_id, mandate.mandate_id)
                        if _apply_token_snapshot_to_mandate(mandate, fetched_t):
                            update_fields.extend(['authorization_status', 'status', 'mandate_id', 'payment_method_type', 'max_amount'])
                        if mandate.authorization_status == 'authenticated':
                            tok_confirmed_now = True
                    except Exception:
                        pass
                if tok_confirmed_now:
                    notify_status_args = (mandate, 'authorized', {'payment_id': pay_id or '-'})
                elif mandate.authorization_status != 'authenticated' and mandate.status != 'authorization_pending':
                    mandate.status = 'authorization_pending'
                    update_fields.append('status')

        elif event == 'invoice.expired':
            if mandate.authorization_status != 'authenticated':
                mandate.status = 'expired'
                mandate.authorization_status = 'failed'
                mandate.last_error_description = 'e-Mandate registration link expired before authorization'
                update_fields.extend(['status', 'authorization_status', 'last_error_description'])
                notify_status_args = (mandate, 'failed', {'reason': mandate.last_error_description})

        elif event == 'token.confirmed':
            from .ach_razorpay import _apply_token_snapshot_to_mandate
            _apply_token_snapshot_to_mandate(mandate, token_entity)
            if mandate.authorization_status != 'authenticated':
                mandate.authorization_status = 'authenticated'
            if mandate.status in ('created', 'authorization_pending', 'pending'):
                mandate.status = 'active' if mandate.registration_link_id else 'authenticated'
            mandate.last_error_code = None
            mandate.last_error_description = None
            update_fields.extend(['authorization_status', 'status', 'mandate_id', 'payment_method_type', 'max_amount', 'last_error_code', 'last_error_description'])
            notify_status_args = (mandate, 'authorized', {'payment_id': token_entity.get('id') or '-'})

        elif event == 'token.rejected':
            tok_rec = token_entity.get('recurring_details') if isinstance(token_entity.get('recurring_details'), dict) else {}
            tok_reason = str(
                tok_rec.get('failure_reason')
                or token_entity.get('error_description')
                or 'Token registration was rejected by the bank or customer'
            )
            mandate.authorization_status = 'failed'
            mandate.status = 'failed'
            mandate.last_error_description = tok_reason
            update_fields.extend(['authorization_status', 'status', 'last_error_description'])
            notify_status_args = (mandate, 'failed', {'reason': tok_reason})

        elif event == 'token.cancelled':
            if mandate.status not in ('cancelled', 'completed'):
                mandate.status = 'cancelled'
                mandate.cancelled_at = timezone.now()
                mandate.next_debit_at = None
                update_fields.extend(['status', 'cancelled_at', 'next_debit_at'])
                notify_status_args = (mandate, 'cancelled', {'reason': 'Recurring token cancelled'})

        elif event in ('subscription.halted', 'subscription.cancelled', 'subscription.paused', 'subscription.resumed'):
            kind = event.split('.', 1)[1]
            notify_status_args = (mandate, kind, {'reason': mandate.last_error_description or ''})

        if update_fields:
            mandate.save(update_fields=list(dict.fromkeys(update_fields)) + ['updated_at'])

        RazorpayWebhookEvent.objects.update_or_create(
            event_id=event_record_id,
            defaults={
                'event_type': event,
                'subscription_id': sub_id,
                'razorpay_payment_id': pay_id,
                'status': 'processed',
                'payload_summary': {
                    'event': event,
                    'subscription_id': sub_id,
                    'subscription_status': mandate.status,
                    'payment_id': pay_id,
                    'payment_status': pay_entity.get('status'),
                },
                'error_message': None,
            },
        )

    if notify_success_args:
        d_obj, d_email, d_name, d_amt, d_pay_id = notify_success_args
        _send_donation_receipt_notifications(
            donation=d_obj,
            email_norm=d_email,
            display_name=d_name,
            amount=d_amt,
            transaction_id=d_pay_id,
            logger=webhook_logger,
        )
    elif notify_status_args:
        m_obj, m_kind, m_extra = notify_status_args
        send_mandate_status_email(m_obj, m_kind, extra=m_extra)

    return JsonResponse({'status': response_status})


def payment_success(request):
    mandate_info = request.session.pop('last_mandate_info', None)
    if isinstance(mandate_info, dict) and mandate_info.get('subscription_id'):
        m_obj = DonationMandate.objects.filter(subscription_id=mandate_info['subscription_id']).first()
        if m_obj:
            mandate_info['authorization_status'] = m_obj.authorization_status
            mandate_info['status'] = m_obj.status
            mandate_info['mandate_id'] = m_obj.mandate_id or ''
            mandate_info['short_url'] = m_obj.short_url or mandate_info.get('short_url', '')
            if m_obj.max_amount is not None:
                mandate_info['max_amount'] = str(m_obj.max_amount)
    return render(request, 'ACHdonation.html', {
        'payment_result': 'success',
        'mandate_info': mandate_info,
    })


def payment_failed(request):
    return render(request, 'ACHdonation.html', {'payment_result': 'failed'})


from heart_charity.models import Lookup

def schemes_view(request):

    general_scheme = Lookup.objects.filter(lookup_name="GENERAL SCHEME").first()
    each_scheme = Lookup.objects.filter(lookup_name__iexact="SETUP e-ACH").first() or Lookup.objects.filter(lookup_name__icontains="ACH").first()
    foundation_scheme = Lookup.objects.filter(id=12).first()
    icu_scheme = Lookup.objects.filter(id=13).first()
    sanctuary_scheme = Lookup.objects.filter(id=14).first()
    medical_scheme = Lookup.objects.filter(id=15).first()
    special_day_scheme = Lookup.objects.filter(id=16).first()
    fresh_grass_scheme = Lookup.objects.filter(id=17).first()
    adopt_cow_scheme = Lookup.objects.filter(id=18).first()
    plant_tree_scheme = Lookup.objects.filter(id=19).first()

    schemes = [
        {
            'id': each_scheme.id if each_scheme else 20,
            'name': each_scheme.lookup_name if each_scheme else 'SETUP e-ACH',
            'amount': 0,
            'amount_display': '0',
            'image': 'images/setup_each.jpg',
            'slider_image': 'images/setup_each.jpg',
            'description': 'Setup automated monthly recurring donation (e-ACH / e-mandate) to ensure continuous food, shelter, and medical care for rescued animals.'
        },
        {
            'id': general_scheme.id if general_scheme else 21,
            'name': general_scheme.lookup_name if general_scheme else 'GENERAL SCHEME',
            'amount': 0,
            'amount_display': '0',
            'image': 'images/hands.png',
            'slider_image': None,
            'description': 'Your contribution supports our general fund, enabling emergency rescue operations, veterinary care, and daily shelter needs for all animals.'
        },
        {
            'id': foundation_scheme.id if foundation_scheme else 12,
            'name': foundation_scheme.lookup_name if foundation_scheme else 'FOUNDATION PILLAR SUPPORT',
            'amount': 500000,
            'amount_display': '500,000',
            'image': 'images/FOUNDATION.png',
            'slider_image': 'images/slider/foundation_pillar_support.jpg',
            'description': 'Become a pillar of compassion—your name will stand tall on our Donor Wall, honoring your lasting impact on rescued lives.'
        },
        {
            'id': icu_scheme.id if icu_scheme else 13,
            'name': icu_scheme.lookup_name if icu_scheme else 'ICU ANIMAL CARE - ONE MONTH',
            'amount': 351000,
            'amount_display': '351,000',
            'image': 'images/ICU_ANIMAL_CARE.png',
            'slider_image': 'images/slider/icu_animal_care_one_month.jpg',
            'description': 'We provide nutritious diets and therapies to ICU animals-your support speeds up their healing and recovery.'
        },
        {
            'id': sanctuary_scheme.id if sanctuary_scheme else 14,
            'name': sanctuary_scheme.lookup_name if sanctuary_scheme else 'SANCTUARY ABHYARANYA SUPPORT',
            'amount': 108000,
            'amount_display': '108,000',
            'image': 'images/SANCTUARY_ABHYARANYA.png',
            'slider_image': 'images/slider/sanctuary_support.jpg',
            'description': "Join our Rs. 10 lakh tree plantation mission - your donation nurtures the sanctuary's soul and shelters every life within."
        },
        {
            'id': medical_scheme.id if medical_scheme else 15,
            'name': medical_scheme.lookup_name if medical_scheme else 'MEDICAL AID - ONE MONTH',
            'amount': 108000,
            'amount_display': '108,000',
            'image': 'images/MEDICAL_AID.png',
            'slider_image': 'images/slider/medical_aid_one_month.jpg',
            'description': 'Support life-saving medicines, emergency kits, injections, and creams for animals and birds in need.'
        },
        {
            'id': special_day_scheme.id if special_day_scheme else 16,
            'name': special_day_scheme.lookup_name if special_day_scheme else 'SPECIAL DAY TRIBUTE (KAYMITITHI)',
            'amount': 54000,
            'amount_display': '54,000',
            'image': 'images/SPECIAL_DAY.png',
            'slider_image': 'images/slider/special_tribute.jpg',
            'description': 'Celebrate a birthday, anniversary, or memorial-your tribute will be displayed annually on our premise.'
        },
        {
            'id': fresh_grass_scheme.id if fresh_grass_scheme else 17,
            'name': fresh_grass_scheme.lookup_name if fresh_grass_scheme else 'ONE TRUCK OF FRESH GRASS',
            'amount': 27000,
            'amount_display': '27,000',
            'image': 'images/ONE_TRUCK.png',
            'slider_image': 'images/slider/1_truck_of_fresh_grass.jpg',
            'description': 'One truck full of grass can feed hundreds of rescued animals - sponsor their next meal today.'
        },
        {
            'id': adopt_cow_scheme.id if adopt_cow_scheme else 18,
            'name': adopt_cow_scheme.lookup_name if adopt_cow_scheme else 'ADOPT A COW - 1 YEAR',
            'amount': 12000,
            'amount_display': '12,000',
            'image': 'images/ADOPTCOW.png',
            'slider_image': 'images/slider/adopt_a_cow.jpg',
            'description': 'Adopt a divine soul - Support monthly cow care-food, checkups, and vaccinations that ensure her comfort and wellbeing.'
        },
        {
            'id': plant_tree_scheme.id if plant_tree_scheme else 19,
            'name': plant_tree_scheme.lookup_name if plant_tree_scheme else 'PLANT A TREE',
            'amount': 2700,
            'amount_display': '2,700',
            'image': 'images/PLANT.png',
            'slider_image': 'images/slider/plant_a_tree.jpg',
            'description': 'Plant a tree to expand our green habitat-your gift creates shade, shelter, and serenity for all life.'
        },
    ]
    schemes = sorted(schemes, key=lambda x: x['amount'])
    return render(request, 'ACHschemas.html', {'schemes': schemes})

from django.http import JsonResponse
from django.db.models import Q

def donor_autocomplete_ajax(request):
    q = request.GET.get('q', '').strip()
    person_type = request.GET.get('person_type', '').strip()
    
    if person_type == 'Employee':
        donors = Employee.objects.filter(is_deleted=False)
        if q:
            donors = donors.filter(
                Q(first_name__icontains=q) | 
                Q(last_name__icontains=q) |
                Q(contact_number__icontains=q) |
                Q(pan_number__icontains=q)
            )
        results = []
        for d in donors.only('id', 'first_name', 'last_name', 'pan_number').order_by('-id')[:50]:
            pan_val = (d.pan_number or "").strip()
            pan_suffix = f" - {pan_val}" if pan_val else ""
            name = f"{d.first_name} {d.last_name}".strip()
            results.append({
                "id": d.id,
                "text": f"{name}{pan_suffix}".strip(),
                "donor_id": d.id,
                "donor_name": name,
                "pan_number": pan_val,
                "display_label": f"{name}{pan_suffix}".strip(),
            })
        return JsonResponse({"results": results})

    donors = DonorVolunteer.objects.filter(is_deleted=False)
    if person_type == 'donor':
        donors = donors.filter(Q(person_type__lookup_name__icontains='donor') | Q(person_type__isnull=True))
        
    if q:
        donors = donors.filter(
            Q(first_name__icontains=q) | 
            Q(middle_name__icontains=q) |
            Q(last_name__icontains=q) |
            Q(contact_number__icontains=q) |
            Q(pan_number__icontains=q)
        )
    
    results = []
    for d in donors.only('id', 'first_name', 'middle_name', 'last_name', 'pan_number').order_by('-id')[:50]:
        pan_val = (d.pan_number or "").strip()
        pan_suffix = f" - {pan_val}" if pan_val else ""
        mid = f" {d.middle_name}" if d.middle_name else ""
        name = f"{d.first_name}{mid} {d.last_name}".strip()
        results.append({
            "id": d.id,
            "text": f"{name}{pan_suffix}".strip(),
            "donor_id": d.id,
            "donor_name": name,
            "pan_number": pan_val,
            "display_label": f"{name}{pan_suffix}".strip(),
        })
    return JsonResponse({"results": results})


# ==========================================
# OWNER DETAILS MODULE VIEWS
# ==========================================

def _owner_wants_json(request):
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in (request.headers.get("Accept") or "")
    )


def _validate_owner_gst_and_address(post_data, exclude_owner_id=None):
    """Validate normalized GST uniqueness (active records) and Country -> State -> City consistency."""
    import re

    owner_type = (post_data.get("owner_type") or "business").strip().lower()
    raw_gst = (post_data.get("gst_number") or "").strip().upper()
    gst_number_val = None if owner_type == "individual" else (raw_gst or None)

    if gst_number_val:
        if not re.match(r"^[A-Z0-9]{15}$", gst_number_val):
            return None, None, None, None, "GST Number must be exactly 15 alphanumeric characters."
        dup_qs = OwnerDetail.objects.filter(gst_number__iexact=gst_number_val, is_deleted=False)
        if exclude_owner_id:
            dup_qs = dup_qs.exclude(id=exclude_owner_id)
        if dup_qs.exists():
            return None, None, None, None, f"A donor record with GST number '{gst_number_val}' already exists."

    country_val = (post_data.get("country") or "").strip()
    state_val = (post_data.get("state") or "").strip() or (post_data.get("state_text") or "").strip()
    city_val = (post_data.get("city") or "").strip()

    if state_val == "__other__" or city_val == "__other__":
        return None, None, None, None, "Please select or enter a valid State and City."

    if state_val and not country_val:
        return None, None, None, None, "Please select a Country before selecting a State."
    if city_val and (not country_val or not state_val):
        return None, None, None, None, "Please select a Country and State before selecting a City."

    if not country_val:
        return None, None, None, None, "Country is mandatory."
    if not state_val:
        return None, None, None, None, "State is mandatory."
    if not city_val:
        return None, None, None, None, "City is mandatory."

    return gst_number_val, country_val, state_val, city_val, None


@login_required
def check_owner_gst(request):
    """AJAX endpoint for checking live GST uniqueness across active Donor Details records."""
    gst = (request.GET.get("gst") or "").strip().upper()
    exclude_id = (request.GET.get("exclude_id") or "").strip()
    if not gst:
        return JsonResponse({"exists": False})
    qs = OwnerDetail.objects.filter(gst_number__iexact=gst, is_deleted=False)
    if exclude_id.isdigit():
        qs = qs.exclude(id=int(exclude_id))
    exists = qs.exists()
    return JsonResponse({
        "exists": exists,
        "message": f"A donor record with GST number '{gst}' already exists." if exists else "",
    })


@login_required
def add_owner_details(request):
    from django.db import IntegrityError, transaction

    id_type_options = Lookup.objects.filter(lookup_type__type_name__iexact='ID Type', is_deleted=False)

    blood_groups = [
        ("A+", "A+"), ("A-", "A-"),
        ("B+", "B+"), ("B-", "B-"),
        ("AB+", "AB+"), ("AB-", "AB-"),
        ("O+", "O+"), ("O-", "O-"),
    ]

    def get_lookup(field):
        value = request.POST.get(field)
        return Lookup.objects.filter(id=value).first() if value and str(value).isdigit() else None

    form_error = None
    form_data = {}

    if request.method == "POST":
        form_data = request.POST.dict()
        try:
            contact_code = request.POST.get("contact_country_code", "+91")
            contact_number = request.POST.get("contact_number")
            full_contact = f"{contact_code}{contact_number}" if contact_code and contact_number else None

            whatsapp_code = request.POST.get("whatsapp_country_code", "+91")
            whatsapp_number = request.POST.get("whatsapp_number")
            full_whatsapp = f"{whatsapp_code}{whatsapp_number}" if whatsapp_code and whatsapp_number else None

            gst_number_val, country_val, state_val, city_val, err = _validate_owner_gst_and_address(request.POST)
            if err:
                form_error = err
                if _owner_wants_json(request):
                    return JsonResponse({"success": False, "error": err}, status=400)
                messages.error(request, err)
                return render(request, "add_owner_details.html", {
                    "id_type_options": id_type_options,
                    "blood_groups": blood_groups,
                    "form_error": form_error,
                    "form_data": form_data,
                }, status=400)

            owner_type = request.POST.get("owner_type", "business")
            business_name_val = "Individual" if owner_type == "individual" else (request.POST.get("business_name") or None)

            owner = OwnerDetail(
                # Business Details
                business_name=business_name_val,
                gst_number=gst_number_val,

                # Address Details
                address_line_1=request.POST.get("address_line_1") or None,
                address_line_2=request.POST.get("address_line_2") or None,
                area=request.POST.get("area") or None,
                zone=request.POST.get("zone") or None,
                city=city_val,
                state=state_val,
                country=country_val,
                postal_code=request.POST.get("postal_code") or None,

                # Personal Details
                salutation=request.POST.get("salutation") or None,
                first_name=request.POST.get("first_name") or None,
                middle_name=request.POST.get("middle_name") or None,
                last_name=request.POST.get("last_name") or None,
                gender=request.POST.get("gender") or None,
                blood_group=request.POST.get("blood_group") or None,
                contact_number=full_contact,
                whatsapp_number=full_whatsapp,
                email=request.POST.get("email") or None,
                date_of_birth=request.POST.get("date_of_birth") or None,
                age=request.POST.get("age") or None,
                native_place=request.POST.get("native_place") or None,

                # Identity
                id_type=get_lookup("id_type"),
                id_number=request.POST.get("id_number") or None,
                pan_number=request.POST.get("pan_number") or None,

                created_by=request.user,
                updated_by=request.user,
            )

            if request.FILES.get("id_proof_image"):
                owner.id_proof_image = request.FILES["id_proof_image"]
            if request.FILES.get("pan_card_image"):
                owner.pan_card_image = request.FILES["pan_card_image"]

            try:
                with transaction.atomic():
                    owner.save()
                _counts_cache.clear()
            except IntegrityError:
                err_msg = f"A donor record with GST number '{gst_number_val}' already exists."
                form_error = err_msg
                if _owner_wants_json(request):
                    return JsonResponse({"success": False, "error": err_msg}, status=400)
                messages.error(request, err_msg)
                return render(request, "add_owner_details.html", {
                    "id_type_options": id_type_options,
                    "blood_groups": blood_groups,
                    "form_error": form_error,
                    "form_data": form_data,
                }, status=400)

            if _owner_wants_json(request):
                return JsonResponse({"success": True, "id": owner.id})
            messages.success(request, "Owner details saved successfully!")
            return redirect(reverse("owner_details_page"))

        except Exception as e:
            print("ERROR adding owner details:", e)
            form_error = str(e)
            if _owner_wants_json(request):
                return JsonResponse({"success": False, "error": form_error}, status=400)
            messages.error(request, form_error)

    return render(request, "add_owner_details.html", {
        "id_type_options": id_type_options,
        "blood_groups": blood_groups,
        "form_error": form_error,
        "form_data": form_data,
    })


@login_required
def edit_owner_details(request, id):
    from django.db import IntegrityError, transaction

    owner = get_object_or_404(OwnerDetail, id=id)
    id_type_options = Lookup.objects.filter(lookup_type__type_name__iexact='ID Type', is_deleted=False)

    blood_groups = [
        ("A+", "A+"), ("A-", "A-"),
        ("B+", "B+"), ("B-", "B-"),
        ("AB+", "AB+"), ("AB-", "AB-"),
        ("O+", "O+"), ("O-", "O-"),
    ]

    def get_lookup(field):
        value = request.POST.get(field)
        return Lookup.objects.filter(id=value).first() if value and str(value).isdigit() else None

    form_error = None

    if request.method == "POST":
        try:
            contact_code = request.POST.get("contact_country_code", "+91")
            contact_number = request.POST.get("contact_number")
            full_contact = f"{contact_code}{contact_number}" if contact_code and contact_number else None

            whatsapp_code = request.POST.get("whatsapp_country_code", "+91")
            whatsapp_number = request.POST.get("whatsapp_number")
            full_whatsapp = f"{whatsapp_code}{whatsapp_number}" if whatsapp_code and whatsapp_number else None

            gst_number_val, country_val, state_val, city_val, err = _validate_owner_gst_and_address(
                request.POST, exclude_owner_id=owner.id
            )

            # Business Details
            owner_type = request.POST.get("owner_type", "business")
            if owner_type == "individual":
                owner.business_name = "Individual"
                owner.gst_number = None
            else:
                owner.business_name = request.POST.get("business_name") or None
                owner.gst_number = gst_number_val if not err else (request.POST.get("gst_number") or "").strip().upper() or None

            # Address Details (preserve entered fields on validation error without saving)
            owner.address_line_1 = request.POST.get("address_line_1") or None
            owner.address_line_2 = request.POST.get("address_line_2") or None
            owner.area = request.POST.get("area") or None
            owner.zone = request.POST.get("zone") or None
            owner.city = city_val if not err else (request.POST.get("city") or None)
            owner.state = state_val if not err else ((request.POST.get("state") or request.POST.get("state_text")) or None)
            owner.country = country_val if not err else (request.POST.get("country") or None)
            owner.postal_code = request.POST.get("postal_code") or None

            # Personal Details
            owner.salutation = request.POST.get("salutation") or None
            owner.first_name = request.POST.get("first_name") or None
            owner.middle_name = request.POST.get("middle_name") or None
            owner.last_name = request.POST.get("last_name") or None
            owner.gender = request.POST.get("gender") or None
            owner.blood_group = request.POST.get("blood_group") or None
            owner.contact_number = full_contact
            owner.whatsapp_number = full_whatsapp
            owner.email = request.POST.get("email") or None
            owner.date_of_birth = request.POST.get("date_of_birth") or None
            owner.age = request.POST.get("age") or None
            owner.native_place = request.POST.get("native_place") or None

            # Identity
            owner.id_type = get_lookup("id_type")
            owner.id_number = request.POST.get("id_number") or None
            owner.pan_number = request.POST.get("pan_number") or None

            if err:
                form_error = err
                if _owner_wants_json(request):
                    return JsonResponse({"success": False, "error": err}, status=400)
                messages.error(request, err)
                return render(request, "edit_owner_details.html", {
                    "owner": owner,
                    "id_type_options": id_type_options,
                    "blood_groups": blood_groups,
                    "form_error": form_error,
                }, status=400)

            if request.FILES.get("id_proof_image"):
                owner.id_proof_image = request.FILES["id_proof_image"]
            if request.FILES.get("pan_card_image"):
                owner.pan_card_image = request.FILES["pan_card_image"]

            owner.updated_by = request.user
            try:
                with transaction.atomic():
                    owner.save()
                _counts_cache.clear()
            except IntegrityError:
                err_msg = f"A donor record with GST number '{gst_number_val}' already exists."
                form_error = err_msg
                if _owner_wants_json(request):
                    return JsonResponse({"success": False, "error": err_msg}, status=400)
                messages.error(request, err_msg)
                return render(request, "edit_owner_details.html", {
                    "owner": owner,
                    "id_type_options": id_type_options,
                    "blood_groups": blood_groups,
                    "form_error": form_error,
                }, status=400)

            if _owner_wants_json(request):
                return JsonResponse({"success": True, "id": owner.id})
            messages.success(request, "Owner details updated successfully!")
            return redirect(reverse("owner_details_page"))

        except Exception as e:
            print("ERROR updating owner details:", e)
            form_error = str(e)
            if _owner_wants_json(request):
                return JsonResponse({"success": False, "error": form_error}, status=400)
            messages.error(request, form_error)

    return render(request, "edit_owner_details.html", {
        "owner": owner,
        "id_type_options": id_type_options,
        "blood_groups": blood_groups,
        "form_error": form_error,
    })


@login_required
def delete_owner_details(request, id):
    if not request.user.is_superuser:
        if _owner_wants_json(request):
            return JsonResponse({"success": False, "error": "Only superusers can delete donor records."}, status=403)
        return HttpResponseForbidden("Only superusers can delete donor records.")
    if request.method == "POST":
        owner = get_object_or_404(OwnerDetail, id=id)
        owner.is_deleted = True
        owner.deleted_at = timezone.now()
        owner.deleted_by = request.user
        owner.updated_by = request.user
        owner.save()
        _counts_cache.clear()
        if _owner_wants_json(request):
            return JsonResponse({"success": True, "id": owner.id, "is_deleted": True})
        messages.success(request, f"Owner '{owner}' has been deleted successfully.")
    return redirect(reverse("owner_details_page"))


@login_required
def toggle_owner_status(request, id):
    perms = get_user_permissions(request.user)
    if not (request.user.is_superuser or perms.get("can_edit") or perms.get("can_delete")):
        if _owner_wants_json(request):
            return JsonResponse({"success": False, "error": "You do not have permission to change donor status."}, status=403)
        return HttpResponseForbidden("You do not have permission to change donor status.")
    if request.method == "POST":
        owner = get_object_or_404(OwnerDetail, id=id)
        if owner.is_deleted:
            if _owner_wants_json(request):
                return JsonResponse({"success": False, "error": "Deleted donor records cannot change active status."}, status=400)
            messages.error(request, "Deleted donor records cannot change active status.")
            return redirect(reverse("owner_details_page"))
        owner.is_active = not owner.is_active
        owner.updated_by = request.user
        owner.save()
        _counts_cache.clear()
        status_label = "Active" if owner.is_active else "Inactive"
        if _owner_wants_json(request):
            return JsonResponse({"success": True, "id": owner.id, "is_active": owner.is_active, "status": status_label})
        messages.success(request, f"Owner '{owner}' marked as {status_label}.")
    return redirect(reverse("owner_details_page"))


def search_owner_details(request):
    ownerdetails = OwnerDetail.objects.select_related(
        "id_type", "created_by", "updated_by", "deleted_by"
    ).all().order_by("-updated_at", "-id")

    query2 = request.GET.get('q')
    if query2:
        query2 = query2.strip()
        if query2 != "":
            month_map = {
                "jan": 1, "january": 1, "feb": 2, "february": 2,
                "mar": 3, "march": 3, "apr": 4, "april": 4,
                "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
                "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
                "oct": 10, "october": 10, "nov": 11, "november": 11,
                "dec": 12, "december": 12,
            }
            qlow = query2.lower()
            filters = (
                Q(business_name__icontains=query2) |
                Q(gst_number__icontains=query2) |
                Q(first_name__icontains=query2) |
                Q(middle_name__icontains=query2) |
                Q(last_name__icontains=query2) |
                Q(gender__icontains=query2) |
                Q(blood_group__icontains=query2) |
                Q(email__icontains=query2) |
                Q(contact_number__icontains=query2) |
                Q(whatsapp_number__icontains=query2) |
                Q(address_line_1__icontains=query2) |
                Q(address_line_2__icontains=query2) |
                Q(area__icontains=query2) |
                Q(city__icontains=query2) |
                Q(state__icontains=query2) |
                Q(country__icontains=query2) |
                Q(postal_code__icontains=query2) |
                Q(native_place__icontains=query2) |
                Q(id_type__lookup_name__icontains=query2) |
                Q(id_number__icontains=query2) |
                Q(pan_number__icontains=query2) |
                Q(created_by__username__icontains=query2) |
                Q(updated_by__username__icontains=query2)
            )
            if query2.isdigit():
                try:
                    num = int(query2)
                    filters |= (
                        Q(id=num) |
                        Q(age=num)
                    )
                except ValueError:
                    pass
            truthy = {"true", "yes", "active", "1"}
            falsy = {"false", "no", "inactive", "0"}
            if qlow in truthy or qlow in falsy:
                if qlow in truthy:
                    filters |= Q(is_deleted=False, is_active=True)
                else:
                    filters |= (Q(is_active=False) | Q(is_deleted=True))
            if qlow in month_map:
                month_num = month_map[qlow]
                filters |= (
                    Q(date_of_birth__month=month_num) |
                    Q(created_at__month=month_num) |
                    Q(updated_at__month=month_num) |
                    Q(deleted_at__month=month_num)
                )
            ownerdetails = ownerdetails.filter(filters).distinct().order_by("-updated_at", "-id")

    # CSV Download
    if request.GET.get('download') == '1':
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="owner_details.csv"'
        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Business Name', 'GST Number', 'Salutation',
            'First Name', 'Middle Name', 'Last Name', 'Gender', 'Blood Group',
            'Contact Number', 'WhatsApp Number', 'Email', 'DOB', 'Age', 'Native Place',
            'Address Line 1', 'Address Line 2', 'Area', 'Zone', 'City', 'State', 'Country', 'Postal Code',
            'ID Type', 'ID Number', 'ID Proof Image', 'PAN Number', 'PAN Card Image',
            'Created By', 'Created At', 'Updated By', 'Updated At',
            'Deleted By', 'Deleted At', 'Is Deleted', 'Status',
        ])
        def _fmt_local_dt(dt_val):
            return timezone.localtime(dt_val).strftime("%d %b %Y %I:%M %p") if dt_val else ''
        for od in ownerdetails:
            status_str = 'Deleted' if od.is_deleted else ('Active' if od.is_active else 'Inactive')
            writer.writerow([
                od.id,
                od.business_name or '',
                od.gst_number or '',
                od.salutation or '',
                od.first_name or '',
                od.middle_name or '',
                od.last_name or '',
                od.gender or '',
                od.blood_group or '',
                od.contact_number or '',
                od.whatsapp_number or '',
                od.email or '',
                od.date_of_birth or '',
                od.age if od.age is not None else '',
                od.native_place or '',
                od.address_line_1 or '',
                od.address_line_2 or '',
                od.area or '',
                od.zone or '',
                od.city or '',
                od.state or '',
                od.country or '',
                od.postal_code or '',
                _csv_lookup(od.id_type),
                od.id_number or '',
                _csv_file_url(od.id_proof_image),
                od.pan_number or '',
                _csv_file_url(od.pan_card_image),
                _csv_user(od.created_by),
                _fmt_local_dt(od.created_at),
                _csv_user(od.updated_by),
                _fmt_local_dt(od.updated_at),
                _csv_user(od.deleted_by),
                _fmt_local_dt(od.deleted_at),
                od.is_deleted,
                status_str,
            ])
        return response

    context = get_welcome_context(request, owner_details=ownerdetails, extra_context={
        "active_tab": "Owner Details Module",
        "page_mode": "owner_details",
        "owner_query": query2 if query2 else "",
        "owner_query2": query2 if query2 else "",
    })
    return render(request, "welcome.html", context)

def add_employee(request):
    departments = Lookup.objects.filter(lookup_type__type_name__iexact="Department")
    positions = Lookup.objects.filter(lookup_type__type_name__iexact="Position")
    designations = Lookup.objects.filter(lookup_type__type_name__iexact="Designation")
    id_type_options = Lookup.objects.filter(lookup_type__type_name__iexact='ID Type')

    blood_groups = [
        ("A+", "A+"), ("A-", "A-"),
        ("B+", "B+"), ("B-", "B-"),
        ("AB+", "AB+"), ("AB-", "AB-"),
        ("O+", "O+"), ("O-", "O-"),
    ]

    def get_lookup(field):
        value = request.POST.get(field)
        return Lookup.objects.get(id=value) if value and value.isdigit() else None

    if request.method == "POST":
        try:
            email = request.POST.get("email") or None

            # CONTACT
            contact_code = request.POST.get("contact_country_code")
            contact_number = request.POST.get("contact_number")
            full_contact = f"{contact_code}{contact_number}" if contact_code and contact_number else None

            # WHATSAPP
            whatsapp_code = request.POST.get("whatsapp_country_code")
            whatsapp_number = request.POST.get("whatsapp_number")
            full_whatsapp = f"{whatsapp_code}{whatsapp_number}" if whatsapp_code and whatsapp_number else None

            employee = Employee.objects.create(
                first_name=request.POST.get("first_name"),
                middle_name=request.POST.get("middle_name"),
                last_name=request.POST.get("last_name"),
                gender=request.POST.get("gender"),
                blood_group=request.POST.get("blood_group"),

                # CONTACT
                contact_number=full_contact,
                whatsapp_number=full_whatsapp,
                email=email,

                # PERSONAL
                date_of_birth=request.POST.get("date_of_birth") or None,
                age=request.POST.get("age") or None,

                # ADDRESS
                address=(", ".join(filter(None, [request.POST.get("address_line_1"), request.POST.get("address_line_2")]))
                         if (request.POST.get("address_line_1") or request.POST.get("address_line_2"))
                         else request.POST.get("address")),
                city=request.POST.get("city"),
                area=request.POST.get("area"),
                state=request.POST.get("state") or request.POST.get("state_text"),
                country=request.POST.get("country") or "India",
                postal_code=request.POST.get("postal_code"),
                native_place=request.POST.get("native_place"),

                # JOB
                department=get_lookup("department"),

                designation=get_lookup("designation"),

                # ID
                id_type=get_lookup("id_type"),
                id_number=request.POST.get("id_number") or None,
                pan_number=request.POST.get("pan_number") or None,

                created_by=request.user,
                updated_by=request.user,
            )

            employee.save()

            messages.success(request, "Employee added successfully!")
            return redirect(reverse("welcome") + "?active_tab=Employee Management System")

        except Exception as e:
            print("ERROR:", e)
            messages.error(request, str(e))

    return render(request, "add_employee.html", {
        "departments": departments,
        "positions": positions,
        "designations": designations,
        "id_type_options": id_type_options,
        "blood_groups": blood_groups,
    })

@login_required
def edit_employee(request, id):
    employee = get_object_or_404(Employee, id=id)
    departments = Lookup.objects.filter(lookup_type__type_name__iexact="Department", is_deleted=False)
    positions = Lookup.objects.filter(lookup_type__type_name__iexact="Position", is_deleted=False)
    designations = Lookup.objects.filter(lookup_type__type_name__iexact="Designation", is_deleted=False)
    id_type_options = Lookup.objects.filter(lookup_type__type_name__iexact="ID Type", is_deleted=False)

    blood_groups = [
        ("A+", "A+"), ("A-", "A-"),
        ("B+", "B+"), ("B-", "B-"),
        ("AB+", "AB+"), ("AB-", "AB-"),
        ("O+", "O+"), ("O-", "O-"),
    ]

    def get_lookup(field):
        value = request.POST.get(field)
        return Lookup.objects.filter(id=value, is_deleted=False).first() if value and str(value).isdigit() else None

    if request.method == "POST":
        try:
            contact_code = request.POST.get("contact_country_code", "+91")
            contact_number = (request.POST.get("contact_number") or "").strip()
            full_contact = f"{contact_code}{contact_number}" if contact_code and contact_number else None

            whatsapp_code = request.POST.get("whatsapp_country_code", "+91")
            whatsapp_number = (request.POST.get("whatsapp_number") or "").strip()
            full_whatsapp = f"{whatsapp_code}{whatsapp_number}" if whatsapp_code and whatsapp_number else None

            country_val = request.POST.get("country") or "India"
            state_val = request.POST.get("state")
            if not state_val or country_val != "India":
                state_val = request.POST.get("state_text") or state_val

            addr_l1 = (request.POST.get("address_line_1") or "").strip()
            addr_l2 = (request.POST.get("address_line_2") or "").strip()
            combined_address = ", ".join(filter(None, [addr_l1, addr_l2])) if (addr_l1 or addr_l2) else (request.POST.get("address") or None)

            age_raw = (request.POST.get("age") or "").strip()

            employee.salutation = request.POST.get("salutation") or None
            employee.first_name = request.POST.get("first_name") or None
            employee.middle_name = request.POST.get("middle_name") or None
            employee.last_name = request.POST.get("last_name") or None
            employee.gender = request.POST.get("gender") or None
            employee.blood_group = request.POST.get("blood_group") or None

            employee.contact_number = full_contact
            employee.whatsapp_number = full_whatsapp
            employee.email = request.POST.get("email") or None
            employee.date_of_birth = request.POST.get("date_of_birth") or None
            employee.age = int(age_raw) if age_raw.isdigit() else None
            employee.native_place = request.POST.get("native_place") or None

            employee.department = get_lookup("department")
            employee.designation = get_lookup("designation")
            employee.position = get_lookup("position")

            employee.address = combined_address
            employee.area = request.POST.get("area") or None
            employee.city = request.POST.get("city") or None
            employee.state = state_val or None
            employee.country = country_val
            employee.postal_code = request.POST.get("postal_code") or None

            employee.id_type = get_lookup("id_type")
            employee.id_number = request.POST.get("id_number") or None
            employee.pan_number = (request.POST.get("pan_number") or "").strip().upper() or None

            if request.FILES.get("id_proof_image"):
                employee.id_proof_image = request.FILES["id_proof_image"]
            if request.FILES.get("pan_card_image"):
                employee.pan_card_image = request.FILES["pan_card_image"]

            employee.updated_by = request.user
            employee.save()

            messages.success(request, "Employee updated successfully!")
            return redirect(reverse("welcome") + "?active_tab=Employee Management System")
        except Exception as e:
            logger.exception("Error updating Employee id=%s", id)
            messages.error(request, str(e))

    return render(request, "edit_employee.html", {
        "employee": employee,
        "departments": departments,
        "positions": positions,
        "designations": designations,
        "id_type_options": id_type_options,
        "blood_groups": blood_groups,
    })

def delete_employee(request, id):
    employee = get_object_or_404(Employee, id=id)
    if request.method == "POST":
        employee.is_deleted = True
        employee.deleted_at = timezone.now()
        employee.deleted_by = request.user
        employee.save()
        messages.success(request, "Employee deactivated successfully!")
    return redirect(reverse("welcome") + "?active_tab=Employee Management System")


def robots_txt(request):
    """
    Dynamically served robots.txt for Ahinsadham.
    - Allows indexing of public informational and donation routes.
    - Disallows search engine crawlers from indexing private CRM, admin, auth,
      and sensitive user/donor management endpoints.
    - References canonical HTTPS sitemap.xml.
    """
    sitemap_url = getattr(settings, 'SITE_URL', 'https://admin.ahinsadham.org').rstrip('/') + '/sitemap.xml'
    lines = [
        "User-agent: *",
        "Allow: /$",
        "Allow: /schemes/$",
        "Allow: /donate/$",
        "Allow: /static/",
        "Allow: /media/",
        "",
        "# Internal CRM, Admin & Authentication",
        "Disallow: /admin/",
        "Disallow: /welcome/",
        "Disallow: /auth/",
        "Disallow: /access_control/",
        "Disallow: /login/",
        "Disallow: /logout",
        "",
        "# Internal Donors, Donations & Danpeti Management",
        "Disallow: /donations/",
        "Disallow: /donation/",
        "Disallow: /donation-",
        "Disallow: /danpeti/",
        "Disallow: /payment/",
        "Disallow: /donor/",
        "Disallow: /download-donor-report/",
        "",
        "# Internal Search, Lookups & Role Management",
        "Disallow: /search/",
        "Disallow: /search-",
        "Disallow: /search_",
        "Disallow: /lookup/",
        "Disallow: /lookup-",
        "Disallow: /lookup_type_create/",
        "Disallow: /show_lookup_data/",
        "Disallow: /manage_user_roles/",
        "Disallow: /assign_role/",
        "",
        "# Internal CRUD & AJAX Endpoints",
        "Disallow: /add_",
        "Disallow: /add-",
        "Disallow: /adddonation",
        "Disallow: /edit_",
        "Disallow: /edit-",
        "Disallow: /delete_",
        "Disallow: /delete-",
        "Disallow: /events/",
        "Disallow: /create-order/",
        "Disallow: /get-",
        "Disallow: /select_donation_box/",
        "Disallow: /send-otp/",
        "Disallow: /donor-autocomplete-ajax/",
        "",
        f"Sitemap: {sitemap_url}",
    ]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")



# ==============================================================================
# WhatsApp Receipt On-Demand / Resend Views
# ==============================================================================
from functools import wraps

def ajax_login_required(view_func):
    """
    Decorator for views that require authentication.
    - If user is not authenticated:
      * For AJAX / Fetch requests (X-Requested-With, Accept: application/json, or format=json):
        Returns HTTP 401 Unauthorized with JSON payload, preventing unexpected 302 HTML redirects.
      * For standard browser navigation:
        Redirects (HTTP 302) to LOGIN_URL with ?next= query parameter.
    - If user is inactive:
      * Returns HTTP 403 Forbidden with JSON payload for AJAX, or redirects to login for browser.
    """
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        is_ajax = (
            request.headers.get('x-requested-with') == 'XMLHttpRequest'
            or request.GET.get('format') == 'json'
            or request.POST.get('format') == 'json'
            or 'application/json' in request.headers.get('accept', '')
        )
        if not request.user.is_authenticated:
            login_url = f"{reverse('login')}?next={request.path}"
            if is_ajax:
                return JsonResponse({
                    "success": False,
                    "error": "Your session has expired. Please log in again to send WhatsApp receipts.",
                    "session_expired": True,
                    "login_url": login_url,
                }, status=401)
            return redirect(login_url)

        if not request.user.is_active:
            if is_ajax:
                return JsonResponse({
                    "success": False,
                    "error": "Your account is currently inactive. Please contact the administrator.",
                }, status=403)
            messages.error(request, "Your account is currently inactive. Please contact the administrator.")
            return redirect('login')

        return view_func(request, *args, **kwargs)
    return _wrapped_view


@ajax_login_required
def send_receipt_whatsapp_view(request, id):
    """
    Allows staff/admin to manually dispatch or retry WhatsApp receipt delivery for a Donation.
    """
    donation = get_object_or_404(Donation, id=id)
    force = request.GET.get('force', 'false').lower() == 'true' or request.POST.get('force', 'false').lower() == 'true'
    
    from .receipt_service import deliver_donation_receipt_whatsapp
    result = deliver_donation_receipt_whatsapp(donation, force_resend=force)
    
    phone = result.get('phone', 'donor')
    if result.get("success"):
        if result.get("already_sent"):
            messages.info(request, f"WhatsApp receipt already delivered previously to {phone} (Message ID: {result.get('message_id')}).")
        else:
            messages.success(request, f"WhatsApp receipt successfully delivered to {phone}!")
    else:
        messages.error(request, f"WhatsApp receipt delivery failed: {result.get('error')}")

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.GET.get('format') == 'json' or request.POST.get('format') == 'json' or 'application/json' in request.headers.get('accept', ''):
        return JsonResponse(result)

    return redirect(reverse("donation_receipt_preview", kwargs={"id": id}))


@ajax_login_required
def send_danpeti_receipt_whatsapp_view(request, id):
    """
    Allows staff/admin to manually dispatch or retry WhatsApp receipt delivery for a Daanpeti Payment.
    """
    payment = get_object_or_404(DonationPaymentBox, id=id, is_deleted=False)
    force = request.GET.get('force', 'false').lower() == 'true' or request.POST.get('force', 'false').lower() == 'true'
    custom_target = request.GET.get('phone') or request.POST.get('phone')

    from .receipt_service import deliver_donation_receipt_whatsapp
    from .whatsapp_service import normalize_phone_10_digits

    # 1. Dispatch to custom target if provided
    if custom_target:
        result = deliver_donation_receipt_whatsapp(payment, force_resend=force, target_phone=custom_target)
    else:
        # Check if opened_by employee phone is available
        opened_phone = None
        if getattr(payment, 'opened_by_employee', None):
            opened_phone = getattr(payment.opened_by_employee, 'whatsapp_number', None) or getattr(payment.opened_by_employee, 'contact_number', None)
        if not opened_phone and payment.opened_by:
            opened_phone = getattr(payment.opened_by, 'whatsapp_number', None) or getattr(payment.opened_by, 'contact_number', None)
        if not opened_phone and getattr(payment, 'opened_by_id', None):
            from .models import Employee
            emp = Employee.objects.filter(id=payment.opened_by_id, is_deleted=False).first()
            if emp:
                opened_phone = getattr(emp, 'whatsapp_number', None) or getattr(emp, 'contact_number', None)

        opened_10 = normalize_phone_10_digits(opened_phone) if opened_phone else None
        donor_10 = normalize_phone_10_digits(payment.mobile_number) if payment.mobile_number else None

        # Prioritize opened_10 (where OTP went) if available, or donor_10
        primary_phone = opened_10 or donor_10
        result = deliver_donation_receipt_whatsapp(payment, force_resend=force, target_phone=primary_phone)

        # If both are present and different, also deliver to donor_10
        if opened_10 and donor_10 and opened_10 != donor_10:
            try:
                deliver_donation_receipt_whatsapp(payment, force_resend=True, target_phone=donor_10)
            except Exception:
                pass

    phone = result.get('phone', 'donor')
    if result.get("success"):
        if result.get("already_sent"):
            messages.info(request, f"WhatsApp receipt already delivered previously to {phone} (Message ID: {result.get('message_id')}).")
        else:
            messages.success(request, f"WhatsApp receipt successfully delivered to {phone}!")
    else:
        messages.error(request, f"WhatsApp receipt delivery failed: {result.get('error')}")

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.GET.get('format') == 'json' or request.POST.get('format') == 'json' or 'application/json' in request.headers.get('accept', ''):
        return JsonResponse(result)

    return redirect(reverse("donation_payment_receipt_view", kwargs={"id": id}))

def download_box_qr(request, box_id):
    """
    Direct download endpoint for donation box QR code with embedded Box ID on image.
    Served with Content-Disposition: attachment to guarantee direct file saving.
    """
    import re
    from django.http import HttpResponse, Http404
    from .models import DonationBox
    from .qr_service import build_donation_box_qr_bytes

    current_box = None
    if str(box_id).isdigit():
        current_box = DonationBox.objects.filter(id=int(box_id), is_deleted=False).first()
    if not current_box:
        current_box = DonationBox.objects.filter(donation_id__iexact=str(box_id).strip(), is_deleted=False).first()
    if not current_box:
        raise Http404("Donation box not found")

    box_label = current_box.donation_id or str(current_box.id or "")
    safe_filename = re.sub(r'[^a-zA-Z0-9_-]', '_', box_label) or "box"

    png_bytes = build_donation_box_qr_bytes(current_box)
    response = HttpResponse(png_bytes, content_type="image/png")
    response['Content-Disposition'] = f'attachment; filename="DonationBox_QR_{safe_filename}.png"'
    return response

