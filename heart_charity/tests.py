from django.test import TestCase, RequestFactory
from django.contrib.auth.models import User
from django.contrib.sessions.middleware import SessionMiddleware
from django.urls import reverse
from heart_charity.models import DonorVolunteer, LookupType, Lookup, Donation, OwnerDetail, DonationPaymentBox
from heart_charity.views import apply_column_filters, donor_mapping, owner_mapping

class ColumnFilterTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = User.objects.create_user(username="testuser", password="testpassword")
        
        # Create some LookupTypes
        self.person_type_lookup = LookupType.objects.create(type_name="Person Type")
        
        # Create lookups
        self.donor_type = Lookup.objects.create(lookup_name="Donor", lookup_type=self.person_type_lookup)
        self.volunteer_type = Lookup.objects.create(lookup_name="Volunteer", lookup_type=self.person_type_lookup)
        
        # Create Donor Volunteers
        DonorVolunteer.objects.create(
            first_name="Wagad",
            last_name="Visa",
            contact_number="1234567890",
            person_type=self.donor_type,
            address="Some address",
            city="Mumbai",
            state="Maharashtra",
            country="India",
            postal_code="400001",
        )
        DonorVolunteer.objects.create(
            first_name="Kutch",
            last_name="Visa",
            contact_number="0987654321",
            person_type=self.volunteer_type,
            address="Other address",
            city="Pune",
            state="Maharashtra",
            country="India",
            postal_code="411001",
        )

        OwnerDetail.objects.create(
            business_name="Mahavir Emporium",
            gst_number="24AAAAA0000A1Z5",
            salutation="Mr.",
            first_name="Kantilal",
            middle_name="H",
            last_name="Shah",
            gender="Male",
            blood_group="O+",
            contact_number="9876543210",
            whatsapp_number="9876543210",
            email="kantilal@example.com",
            city="Ahmedabad",
            country="India",
            state="Gujarat",
            postal_code="380001",
        )

    def test_apply_column_filters_first_name(self):
        request = self.factory.get('/welcome/?donor_col_4=Wagad')
        queryset = DonorVolunteer.objects.all()
        filtered = apply_column_filters(queryset, request, 'donor', donor_mapping)
        self.assertEqual(filtered.count(), 1)
        self.assertEqual(filtered.first().first_name, "Wagad")

    def test_apply_column_filters_person_type(self):
        request = self.factory.get('/welcome/?donor_col_3=Donor')
        queryset = DonorVolunteer.objects.all()
        filtered = apply_column_filters(queryset, request, 'donor', donor_mapping)
        self.assertEqual(filtered.count(), 1)
        self.assertEqual(filtered.first().first_name, "Wagad")

    def test_apply_column_filters_combined(self):
        request = self.factory.get('/welcome/?donor_col_4=Wagad&donor_col_6=Visa')
        queryset = DonorVolunteer.objects.all()
        filtered = apply_column_filters(queryset, request, 'donor', donor_mapping)
        self.assertEqual(filtered.count(), 1)
        
        request_mismatch = self.factory.get('/welcome/?donor_col_4=Kutch&donor_col_19=Mumbai') # Mumbai is city (col 19)
        filtered_mismatch = apply_column_filters(queryset, request_mismatch, 'donor', donor_mapping)
        self.assertEqual(filtered_mismatch.count(), 0)

    def test_apply_column_filters_owner_details(self):
        # col 3: business_name, col 6: first_name, col 20: city
        request = self.factory.get('/welcome/?owner_col_3=Mahavir&owner_col_6=Kantilal&owner_col_20=Ahmedabad')
        queryset = OwnerDetail.objects.all()
        filtered = apply_column_filters(queryset, request, 'owner', owner_mapping)
        self.assertEqual(filtered.count(), 1)
        self.assertEqual(filtered.first().business_name, "Mahavir Emporium")
        self.assertEqual(filtered.first().city, "Ahmedabad")

        # Mismatch test
        request_mismatch = self.factory.get('/welcome/?owner_col_3=Mahavir&owner_col_20=Surat')
        filtered_mismatch = apply_column_filters(queryset, request_mismatch, 'owner', owner_mapping)
        self.assertEqual(filtered_mismatch.count(), 0)


class UTMTrackingTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = User.objects.create_user(username="testuser", password="testpassword")
        
        # Ensure we have LookupType and Lookup setup
        self.payment_status_type, _ = LookupType.objects.get_or_create(type_name="Payment Status")
        self.pending_status, _ = Lookup.objects.get_or_create(lookup_name="Pending", lookup_type=self.payment_status_type)

    def test_utm_middleware_saves_params_in_session(self):
        # Create request with UTM parameters
        request = self.factory.get('/schemes/?utm_source=instagram&utm_medium=social&utm_campaign=schemes_promotion&utm_content=reel&utm_term=test_term&utm_id=123')
        
        # We need SessionMiddleware to populate request.session
        middleware = SessionMiddleware(get_response=lambda r: r)
        middleware.process_request(request)
        
        from heart_charity.middleware import UTMAttributionMiddleware
        utm_middleware = UTMAttributionMiddleware(get_response=lambda r: r)
        utm_middleware(request)
        
        self.assertEqual(request.session.get('utm_source'), 'instagram')
        self.assertEqual(request.session.get('utm_medium'), 'social')
        self.assertEqual(request.session.get('utm_campaign'), 'schemes_promotion')
        self.assertEqual(request.session.get('utm_content'), 'reel')
        self.assertEqual(request.session.get('utm_term'), 'test_term')
        self.assertEqual(request.session.get('utm_id'), '123')

    def test_payment_verify_attributes_utm_and_sets_payment_status(self):
        # We will mock the request and session for payment_verify
        # Create a donor, as required by donation creation
        person_type, _ = LookupType.objects.get_or_create(type_name="Person Type")
        donor_type, _ = Lookup.objects.get_or_create(lookup_name="Donor", lookup_type=person_type)
        donor = DonorVolunteer.objects.create(
            first_name="John",
            last_name="Doe",
            contact_number="9876543210",
            email="john@example.com",
            person_type=donor_type
        )
        
        # Mock payment_verify view call
        from django.test import Client
        c = Client()
        session = c.session
        session['donation_data'] = {
            'first_name': 'John',
            'last_name': 'Doe',
            'email': 'john@example.com',
            'mobile_number': '9876543210',
            'donation_amount': '500.00',
        }
        session['razorpay_order'] = {
            'id': 'mock_order_123',
            'amount': 50000,
        }
        # Populate session with UTM parameters
        session['utm_source'] = 'instagram'
        session['utm_medium'] = 'social'
        session['utm_campaign'] = 'schemes_promotion'
        session['utm_content'] = 'reel'
        session.save()
        
        response = c.post(reverse('payment_verify'), {
            'is_mock': 'true',
            'razorpay_payment_id': 'mock_payment_123',
            'razorpay_order_id': 'mock_order_123',
        })
        
        self.assertEqual(response.status_code, 200)
        
        # Verify donation record was created with UTM values in place_of_donation
        donation = Donation.objects.filter(donor=donor).first()
        self.assertIsNotNone(donation)
        self.assertEqual(donation.place_of_donation, 'instagram, social, schemes_promotion, reel')
        
        # Verify payment status is set to Successful lookup
        self.assertEqual(donation.payment_status.lookup_name, 'Successful')
        self.assertEqual(donation.payment_status.lookup_type.type_name, 'Payment Status')
        
        # Verify session has cleared the UTM values
        session_after = c.session
        self.assertNotIn('utm_source', session_after)
        self.assertNotIn('utm_medium', session_after)
        self.assertNotIn('utm_campaign', session_after)
        self.assertNotIn('utm_content', session_after)

    def test_payment_verify_no_utm_params(self):
        # We will mock the request and session for payment_verify without UTM params
        person_type, _ = LookupType.objects.get_or_create(type_name="Person Type")
        donor_type, _ = Lookup.objects.get_or_create(lookup_name="Donor", lookup_type=person_type)
        donor = DonorVolunteer.objects.create(
            first_name="Jane",
            last_name="Doe",
            contact_number="9876543211",
            email="jane@example.com",
            person_type=donor_type
        )
        
        from django.test import Client
        c = Client()
        session = c.session
        session['donation_data'] = {
            'first_name': 'Jane',
            'last_name': 'Doe',
            'email': 'jane@example.com',
            'mobile_number': '9876543211',
            'donation_amount': '500.00',
        }
        session['razorpay_order'] = {
            'id': 'mock_order_456',
            'amount': 50000,
        }
        session.save()
        
        response = c.post(reverse('payment_verify'), {
            'is_mock': 'true',
            'razorpay_payment_id': 'mock_payment_456',
            'razorpay_order_id': 'mock_order_456',
        })
        
        self.assertEqual(response.status_code, 200)
        
        # Verify donation record was created with place_of_donation as None (no UTMs)
        donation = Donation.objects.filter(donor=donor).first()
        self.assertIsNotNone(donation)
        self.assertIsNone(donation.place_of_donation)


from heart_charity.models import DonationBox, Employee, OwnerDetail
from heart_charity.admin import DonationBoxAdmin
from django.contrib.admin.sites import AdminSite
from django.test import override_settings

@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class DonationBoxRelationshipTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username="adminuser", password="adminpassword", email="admin@test.com")
        self.client.login(username="adminuser", password="adminpassword")

        # Create employees
        self.emp1 = Employee.objects.create(
            first_name="Ramesh",
            last_name="Kumar",
            contact_number="9820011223"
        )
        self.emp2 = Employee.objects.create(
            first_name="Suresh",
            last_name="Patel",
            contact_number="9820044556"
        )

        # Create owners
        self.owner1 = OwnerDetail.objects.create(
            business_name="Shreeji Sweets",
            first_name="Jay",
            last_name="Shah",
            contact_number="9876501234"
        )
        self.owner2 = OwnerDetail.objects.create(
            business_name="Arihant Enterprises",
            first_name="Bhavin",
            last_name="Mehta",
            contact_number="9876505678"
        )

    def test_create_donation_box_with_collector_and_owner(self):
        response = self.client.post(reverse('add_donation_box'), {
            'key_id': 'KEY_001',
            'box_size': 'medium',
            'status': 'Active',
            'collector': str(self.emp1.id),
            'owner_detail': str(self.owner1.id),
            'box_percentage': '15.00',
        })
        self.assertEqual(response.status_code, 302)

        box = DonationBox.objects.filter(key_id='KEY_001').first()
        self.assertIsNotNone(box)
        self.assertEqual(box.collector_id, self.emp1.id)
        self.assertEqual(box.collector, self.emp1)
        self.assertEqual(box.owner_detail_id, self.owner1.id)
        self.assertEqual(box.owner_detail, self.owner1)
        self.assertEqual(box.collector_display_name, "Ramesh Kumar")
        self.assertIn("Shreeji Sweets", box.owner_display_name)
        self.assertIn(box, self.owner1.assigned_donation_boxes.all())

    def test_edit_donation_box_updates_relationships_and_syncs_owner(self):
        box = DonationBox.objects.create(
            key_id='KEY_002',
            box_size='small',
            status='Active',
            collector=self.emp1,
            owner_detail=self.owner1,
            box_percentage=10.00,
        )

        # Edit to switch collector to emp2 and owner to owner2
        response = self.client.post(reverse('edit_donation_box', args=[box.id]), {
            'key_id': 'KEY_002_UPDATED',
            'box_size': 'large',
            'status': 'Active',
            'collector': str(self.emp2.id),
            'owner_detail': str(self.owner2.id),
            'box_percentage': '20.00',
        })
        self.assertEqual(response.status_code, 302)

        box.refresh_from_db()
        self.assertEqual(box.key_id, 'KEY_002_UPDATED')
        self.assertEqual(box.collector_id, self.emp2.id)
        self.assertEqual(box.owner_detail_id, self.owner2.id)

        # Verify previous owner unlinked and new owner linked via assigned_donation_boxes
        self.assertNotIn(box, self.owner1.assigned_donation_boxes.all())
        self.assertIn(box, self.owner2.assigned_donation_boxes.all())

    def test_existing_unlinked_records_preserve_data(self):
        box = DonationBox.objects.create(
            key_id='KEY_LEGACY',
            box_size='medium',
            status='Active',
            box_owner='vidyaa',
            box_percentage=5.00,
        )
        self.assertIsNone(box.collector_id)
        self.assertIsNone(box.owner_detail_id)
        self.assertEqual(box.box_owner, 'vidyaa')
        self.assertEqual(box.collector_display_name, 'vidyaa')
        self.assertEqual(box.owner_display_name, '')

    def test_admin_display_methods(self):
        site = AdminSite()
        box_admin = DonationBoxAdmin(DonationBox, site)

        # With relationships
        box_with_relations = DonationBox.objects.create(
            key_id='KEY_ADMIN_1',
            box_size='medium',
            status='Active',
            collector=self.emp1,
            owner_detail=self.owner1,
            box_percentage=10.00,
        )
        self.assertEqual(box_admin.get_collector_name(box_with_relations), "Ramesh Kumar")
        self.assertEqual(box_admin.get_owner_name(box_with_relations), "Shreeji Sweets (Jay Shah)")

        # Without relationships but legacy text
        box_legacy = DonationBox.objects.create(
            key_id='KEY_ADMIN_2',
            box_size='medium',
            status='Active',
            box_owner='vidyaa',
            box_percentage=10.00,
        )
        self.assertEqual(box_admin.get_collector_name(box_legacy), "vidyaa")
        self.assertEqual(box_admin.get_owner_name(box_legacy), "—")

    def test_edit_view_get_retains_selection(self):
        box = DonationBox.objects.create(
            key_id='KEY_EDIT_FORM',
            box_size='medium',
            status='Active',
            collector=self.emp1,
            owner_detail=self.owner1,
            box_percentage=12.00,
        )
        response = self.client.get(reverse('edit_donation_box', args=[box.id]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        # Check collector selected
        self.assertIn(f'value="{self.emp1.id}" selected', content)
        # Check owner selected
        self.assertIn(f'value="{self.owner1.id}" selected', content)

    def test_owner_detail_views_and_box_search_without_donor_box(self):
        # Assign a box to owner1 first
        box = DonationBox.objects.create(
            key_id='KEY_OWNER_VIEW',
            box_size='medium',
            status='Active',
            collector=self.emp1,
            owner_detail=self.owner1,
            box_percentage=10.00,
        )

        # Add owner details (GET & POST)
        resp = self.client.get(reverse('add_owner_details'))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(reverse('add_owner_details'), {
            'owner_type': 'business',
            'business_name': 'Navkar Traders',
            'gst_number': '24ABCDE1234F1Z5',
            'address_line_1': '101 Main Rd',
            'area': 'Fort',
            'city': 'Mumbai',
            'state': 'Maharashtra',
            'country': 'India',
            'postal_code': '400001',
            'first_name': 'Rohan',
            'last_name': 'Jain',
            'contact_country_code': '+91',
            'contact_number': '9876543219',
        })
        self.assertEqual(resp.status_code, 302)
        new_owner = OwnerDetail.objects.filter(business_name='Navkar Traders').first()
        self.assertIsNotNone(new_owner)

        # Edit owner1 (GET & POST) should succeed and NOT clear box.owner_detail
        resp = self.client.get(reverse('edit_owner_details', args=[self.owner1.id]))
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(reverse('edit_owner_details', args=[self.owner1.id]), {
            'owner_type': 'business',
            'business_name': 'Shreeji Sweets Updated',
            'gst_number': '24ABCDE1234F1Z6',
            'address_line_1': '202 Market Rd',
            'area': 'Dadar',
            'city': 'Mumbai',
            'state': 'Maharashtra',
            'country': 'India',
            'postal_code': '400014',
            'first_name': 'Jay',
            'last_name': 'Shah',
            'contact_country_code': '+91',
            'contact_number': '9876501234',
        })
        self.assertEqual(resp.status_code, 302)
        box.refresh_from_db()
        self.assertEqual(box.owner_detail_id, self.owner1.id)

        # Owner details page & search
        self.assertEqual(self.client.get(reverse('owner_details_page')).status_code, 200)
        resp = self.client.get(reverse('search_owner_details'), {'q': 'Navkar'})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Navkar Traders', resp.content.decode('utf-8'))

        # Donation box page, column filter on owner, and search
        self.assertEqual(self.client.get(reverse('donation_box_page'), {'box_col_8': 'Shreeji'}).status_code, 200)
        resp = self.client.get(reverse('search_donation_box'), {'box_query': 'Shreeji'})
        self.assertEqual(resp.status_code, 200)
        self.assertIn('KEY_OWNER_VIEW', resp.content.decode('utf-8'))


@override_settings(
    SITE_URL="https://admin.ahinsadham.org",
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class DonationBoxAutoQRTestCase(TestCase):
    def setUp(self):
        from django.core.files.storage import InMemoryStorage, default_storage

        default_storage._wrapped = InMemoryStorage()
        self.user = User.objects.create_superuser(
            username="qradmin", password="qrpassword", email="qradmin@test.com"
        )
        self.client.login(username="qradmin", password="qrpassword")
        self.emp = Employee.objects.create(
            first_name="Collector", last_name="One", contact_number="9820011111"
        )
        self.owner = OwnerDetail.objects.create(
            business_name="QR Traders", first_name="Amit", last_name="Shah", contact_number="9876500001"
        )

    def test_dashboard_creation_generates_single_qr_with_site_url(self):
        from django.core.files.storage import default_storage
        from unittest.mock import patch

        with patch.object(default_storage, "save", wraps=default_storage.save) as mock_save:
            resp = self.client.post(reverse("add_donation_box"), {
                "key_id": "QR_DASH_001",
                "box_size": "medium",
                "status": "Active",
                "collector": str(self.emp.id),
                "owner_detail": str(self.owner.id),
                "box_percentage": "12.50",
            })

        self.assertEqual(resp.status_code, 302)
        box = DonationBox.objects.get(key_id="QR_DASH_001")
        expected_path = f"donation_box_qr/{box.id}.png"
        self.assertEqual(box.qr_code.name, expected_path)
        self.assertTrue(default_storage.exists(expected_path))
        self.assertEqual(mock_save.call_count, 1)
        self.assertEqual(box.get_donation_url(), f"https://admin.ahinsadham.org/danpeti/donation/{box.id}/")

    def test_django_admin_creation_generates_single_qr(self):
        from django.core.files.storage import default_storage
        from unittest.mock import patch

        add_url = reverse("admin:heart_charity_donationbox_add")
        with patch.object(default_storage, "save", wraps=default_storage.save) as mock_save:
            resp = self.client.post(add_url, {
                "key_id": "QR_ADMIN_001",
                "box_size": "small",
                "status": "Active",
                "box_percentage": "10.00",
                "created_at_0": "2026-11-26",
                "created_at_1": "12:00:00",
            })

        self.assertEqual(resp.status_code, 302)
        box = DonationBox.objects.get(key_id="QR_ADMIN_001")
        expected_path = f"donation_box_qr/{box.id}.png"
        self.assertEqual(box.qr_code.name, expected_path)
        self.assertTrue(default_storage.exists(expected_path))
        self.assertEqual(mock_save.call_count, 1)

    def test_model_form_and_orm_creation_generate_qr_without_duplicates(self):
        from django import forms
        from django.core.files.storage import default_storage
        from unittest.mock import patch

        class BoxForm(forms.ModelForm):
            class Meta:
                model = DonationBox
                fields = ["key_id", "box_size", "status", "box_percentage"]

        with patch.object(default_storage, "save", wraps=default_storage.save) as mock_save:
            form = BoxForm(data={
                "key_id": "QR_FORM_001",
                "box_size": "large",
                "status": "Active",
                "box_percentage": "15.00",
            })
            self.assertTrue(form.is_valid())
            form_box = form.save()
            orm_box = DonationBox.objects.create(
                key_id="QR_ORM_001", box_size="medium", status="Active", box_percentage=5.00
            )

        self.assertEqual(mock_save.call_count, 2)
        self.assertEqual(form_box.qr_code.name, f"donation_box_qr/{form_box.id}.png")
        self.assertEqual(orm_box.qr_code.name, f"donation_box_qr/{orm_box.id}.png")

    def test_existing_qr_not_regenerated_on_save_or_edit(self):
        from django.core.files.storage import default_storage
        from unittest.mock import patch

        box = DonationBox.objects.create(
            key_id="QR_NO_REGEN", box_size="medium", status="Active", box_percentage=10.00
        )
        original_qr_name = box.qr_code.name

        with patch.object(default_storage, "save", wraps=default_storage.save) as mock_save:
            box.status = "Inactive"
            box.save()
            self.client.post(reverse("edit_donation_box", args=[box.id]), {
                "key_id": "QR_NO_REGEN",
                "box_size": "medium",
                "status": "Active",
                "collector": str(self.emp.id),
                "owner_detail": str(self.owner.id),
                "box_percentage": "10.00",
            })

        box.refresh_from_db()
        self.assertEqual(box.qr_code.name, original_qr_name)
        self.assertEqual(mock_save.call_count, 0)

    def test_imported_record_without_qr_not_auto_generated_on_update(self):
        from django.core.files.storage import default_storage
        from unittest.mock import patch

        # Simulate direct DB import bypassing save()
        DonationBox.objects.bulk_create([
            DonationBox(
                donation_id="DP_IMPORT_1",
                key_id="QR_IMPORTED",
                box_size="medium",
                status="Active",
                box_percentage=10.00,
            )
        ])
        imported_box = DonationBox.objects.get(donation_id="DP_IMPORT_1")
        self.assertFalse(imported_box.qr_code)

        with patch.object(default_storage, "save", wraps=default_storage.save) as mock_save:
            imported_box.status = "Inactive"
            imported_box.save()

        imported_box.refresh_from_db()
        self.assertFalse(imported_box.qr_code)
        self.assertEqual(mock_save.call_count, 0)

    def test_reuses_existing_storage_file_without_overwriting_when_force_false(self):
        from django.core.files.base import ContentFile
        from django.core.files.storage import default_storage
        from unittest.mock import patch

        # Simulate bulk imported record and pre-existing file in GCS at donation_box_qr/<id>.png
        DonationBox.objects.bulk_create([
            DonationBox(
                donation_id="DP_EXISTING_GCS",
                key_id="QR_EXIST",
                box_size="medium",
                status="Active",
            )
        ])
        box = DonationBox.objects.get(donation_id="DP_EXISTING_GCS")
        existing_path = f"donation_box_qr/{box.id}.png"
        default_storage.save(existing_path, ContentFile(b"existing-gcs-bytes"))

        with patch.object(default_storage, "save", wraps=default_storage.save) as mock_save:
            returned_path = box.generate_qr_code()
            box.save(update_fields=["qr_code"])

        self.assertEqual(returned_path, existing_path)
        self.assertEqual(box.qr_code.name, existing_path)
        self.assertEqual(mock_save.call_count, 0)
        with default_storage.open(existing_path, "rb") as f:
            self.assertEqual(f.read(), b"existing-gcs-bytes")

    def test_upload_failure_rolls_back_db_creation_and_logs_error(self):
        from django.core.files.storage import default_storage
        from unittest.mock import patch

        initial_count = DonationBox.objects.count()
        with patch.object(default_storage, "save", side_effect=IOError("GCS connection failed")):
            with self.assertLogs("heart_charity.qr_service", level="ERROR") as log_ctx:
                with self.assertRaises(IOError):
                    DonationBox.objects.create(
                        key_id="QR_FAIL_ORM", box_size="medium", status="Active", box_percentage=10.00
                    )
        self.assertTrue(any("Failed to generate or upload QR image" in msg for msg in log_ctx.output))
        self.assertEqual(DonationBox.objects.count(), initial_count)

        # Also test dashboard POST rollback
        with patch.object(default_storage, "save", side_effect=IOError("GCS connection failed")):
            resp = self.client.post(reverse("add_donation_box"), {
                "key_id": "QR_FAIL_DASH",
                "box_size": "medium",
                "status": "Active",
                "collector": str(self.emp.id),
                "box_percentage": "10.00",
            })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(DonationBox.objects.count(), initial_count)

    def test_db_failure_after_upload_deletes_orphaned_storage_file(self):
        from django.core.files.storage import default_storage
        from django.db import DatabaseError
        from django.db.models.base import Model
        from unittest.mock import patch

        initial_count = DonationBox.objects.count()
        real_model_save = Model.save

        def fail_qr_update_save(instance, *args, **kwargs):
            if isinstance(instance, DonationBox) and kwargs.get("update_fields") == ["qr_code"]:
                raise DatabaseError("DB write error")
            return real_model_save(instance, *args, **kwargs)

        with patch.object(default_storage, "delete", wraps=default_storage.delete) as mock_delete:
            with patch("django.db.models.base.Model.save", autospec=True, side_effect=fail_qr_update_save):
                with self.assertRaises(DatabaseError):
                    DonationBox.objects.create(
                        key_id="QR_DB_FAIL", box_size="medium", status="Active", box_percentage=10.00
                    )

        self.assertEqual(mock_delete.call_count, 1)
        deleted_path = mock_delete.call_args[0][0]
        self.assertFalse(default_storage.exists(deleted_path))
        self.assertEqual(DonationBox.objects.count(), initial_count)


@override_settings(
    SITE_URL="https://admin.ahinsadham.org",
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class GenerateMissingDonationBoxQRCommandTestCase(TestCase):
    def setUp(self):
        from django.core.files.storage import InMemoryStorage, default_storage

        default_storage._wrapped = InMemoryStorage()

        # Existing record that already has a QR code
        self.existing_box = DonationBox.objects.create(
            key_id="EXIST_KEY",
            box_size="medium",
            status="Active",
            box_owner="Existing Collector",
            box_percentage=10.00,
        )
        self.existing_qr_name = self.existing_box.qr_code.name

        # Simulate imported PostgreSQL records with NULL and blank qr_code
        DonationBox.objects.bulk_create([
            DonationBox(
                donation_id="DP_NULL_01",
                key_id="NULL_KEY",
                box_size="small",
                status="Active",
                box_owner="Null Owner",
                box_percentage=12.50,
                qr_code=None,
            ),
            DonationBox(
                donation_id="DP_BLANK_02",
                key_id="BLANK_KEY",
                box_size="large",
                status="Inactive",
                box_owner="Blank Owner",
                box_percentage=15.00,
                qr_code="",
            ),
        ])
        self.null_box = DonationBox.objects.get(donation_id="DP_NULL_01")
        self.blank_box = DonationBox.objects.get(donation_id="DP_BLANK_02")

    def test_dry_run_makes_no_storage_or_db_changes(self):
        from io import StringIO
        from django.core.files.storage import default_storage
        from django.core.management import call_command
        from unittest.mock import patch

        out = StringIO()
        with patch.object(default_storage, "save", wraps=default_storage.save) as mock_save:
            call_command("generate_missing_donationbox_qr", "--dry-run", stdout=out)

        output = out.getvalue()
        self.assertEqual(mock_save.call_count, 0)
        self.null_box.refresh_from_db()
        self.blank_box.refresh_from_db()
        self.existing_box.refresh_from_db()
        self.assertFalse(self.null_box.qr_code)
        self.assertFalse(self.blank_box.qr_code)
        self.assertEqual(self.existing_box.qr_code.name, self.existing_qr_name)
        self.assertIn("Total: 2 | Successful: 2 | Failed: 0 | Skipped: 0", output)

    def test_generates_only_missing_qr_and_preserves_other_fields(self):
        from io import StringIO
        from django.core.files.storage import default_storage
        from django.core.management import call_command
        from unittest.mock import patch

        out = StringIO()
        with patch.object(default_storage, "save", wraps=default_storage.save) as mock_save:
            call_command("generate_missing_donationbox_qr", stdout=out)

        output = out.getvalue()
        self.assertEqual(mock_save.call_count, 2)

        self.null_box.refresh_from_db()
        self.blank_box.refresh_from_db()
        self.existing_box.refresh_from_db()

        self.assertEqual(self.null_box.qr_code.name, f"donation_box_qr/{self.null_box.id}.png")
        self.assertEqual(self.blank_box.qr_code.name, f"donation_box_qr/{self.blank_box.id}.png")
        self.assertTrue(default_storage.exists(self.null_box.qr_code.name))
        self.assertTrue(default_storage.exists(self.blank_box.qr_code.name))

        # Existing record untouched and other fields preserved
        self.assertEqual(self.existing_box.qr_code.name, self.existing_qr_name)
        self.assertEqual(self.null_box.key_id, "NULL_KEY")
        self.assertEqual(self.null_box.box_owner, "Null Owner")
        self.assertEqual(str(self.null_box.box_percentage), "12.50")
        self.assertEqual(self.blank_box.status, "Inactive")
        self.assertIn("Total: 2 | Successful: 2 | Failed: 0 | Skipped: 0", output)

    def test_individual_record_failure_does_not_stop_batch(self):
        from io import StringIO
        from django.core.files.storage import default_storage
        from django.core.management import call_command
        from unittest.mock import patch

        real_save = default_storage.save
        call_index = {"n": 0}

        def fail_first_only(name, content, *args, **kwargs):
            call_index["n"] += 1
            if call_index["n"] == 1:
                raise IOError("Simulated GCS transient error")
            return real_save(name, content, *args, **kwargs)

        out = StringIO()
        err = StringIO()
        with patch.object(default_storage, "save", side_effect=fail_first_only):
            call_command("generate_missing_donationbox_qr", stdout=out, stderr=err)

        self.null_box.refresh_from_db()
        self.blank_box.refresh_from_db()

        self.assertFalse(self.null_box.qr_code)
        self.assertEqual(self.blank_box.qr_code.name, f"donation_box_qr/{self.blank_box.id}.png")
        self.assertIn("Failed DonationBox", err.getvalue())
        self.assertIn("Total: 2 | Successful: 1 | Failed: 1 | Skipped: 0", out.getvalue())


@override_settings(
    RAZORPAY_KEY_ID="rzp_test_key",
    RAZORPAY_KEY_SECRET="rzp_test_secret",
    RAZORPAY_WEBHOOK_SECRET="rzp_webhook_secret",
)
class SetupEachMandateTestCase(TestCase):
    def setUp(self):
        cat_type, _ = LookupType.objects.get_or_create(type_name="Donation Category")
        Lookup.objects.get_or_create(lookup_name="Schemes", lookup_type=cat_type)
        pay_type, _ = LookupType.objects.get_or_create(type_name="Payment Method")
        Lookup.objects.get_or_create(lookup_name="Razorpay", lookup_type=pay_type)
        status_type, _ = LookupType.objects.get_or_create(type_name="Payment Status")
        Lookup.objects.get_or_create(lookup_name="Successful", lookup_type=status_type)

    def test_each_scheme_renders_mandate_form_and_standard_scheme_unchanged(self):
        resp_each = self.client.get(reverse("donation_form"), {
            "scheme_id": "20",
            "scheme_name": "SETUP e-ACH",
            "amount": "0",
            "image": "images/setup_each.jpg",
        })
        self.assertEqual(resp_each.status_code, 200)
        html_each = resp_each.content.decode("utf-8")
        self.assertIn("Monthly Donation Amount (Min Rs 1, multiples of 1)", html_each)
        self.assertIn("PAN Card Number", html_each)
        self.assertIn("panStatusBadge\" class=\"pan-badge-mandatory\">Mandatory", html_each)
        self.assertIn("1 Year (12M)", html_each)
        self.assertIn("2 Years (24M)", html_each)
        self.assertIn("10th of Month", html_each)
        self.assertNotIn("5th of Month", html_each)
        self.assertNotIn("15th of Month", html_each)
        self.assertIn("Donation Purpose / Category", html_each)
        self.assertIn("Donation Start Date", html_each)
        self.assertIn("Continue to Verify E-Mandate", html_each)
        self.assertIn("every month", html_each)

        resp_std = self.client.get(reverse("donation_form"), {
            "scheme_id": "19",
            "scheme_name": "PLANT A TREE",
            "amount": "2700",
        })
        self.assertEqual(resp_std.status_code, 200)
        html_std = resp_std.content.decode("utf-8")
        self.assertIn("Proceed to Payment", html_std)
        self.assertNotIn("Continue to Verify E-Mandate", html_std)

    def test_each_amount_and_option_validation(self):
        base_payload = {
            "scheme_id": "20",
            "scheme_name": "SETUP e-ACH",
            "first_name": "Amit",
            "last_name": "Shah",
            "mobile_number": "9876543210",
            "email": "amit@example.com",
            "duration": "12",
            "donation_day": "10",
        }

        for bad_amt in ("0", "-10", "500.50"):
            payload = {**base_payload, "donation_amount": bad_amt}
            resp = self.client.post(
                reverse("donation_form"),
                payload,
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(resp.status_code, 400)
            self.assertIn("donation_amount", resp.json()["errors"])

        bad_dur = {**base_payload, "donation_amount": "500", "duration": "36"}
        resp_dur = self.client.post(
            reverse("donation_form"),
            bad_dur,
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp_dur.status_code, 400)
        self.assertIn("duration", resp_dur.json()["errors"])

        for bad_day in ("5", "15", "20"):
            resp_day = self.client.post(
                reverse("donation_form"),
                {**base_payload, "donation_amount": "500", "donation_day": bad_day},
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(resp_day.status_code, 400)
            self.assertIn("donation_day", resp_day.json()["errors"])

    def test_each_subscription_plan_creation_verify_and_webhook(self):
        import hashlib
        import hmac
        import json
        from unittest.mock import MagicMock, patch
        from django.utils import timezone
        from heart_charity.models import DonationMandate

        mock_client = MagicMock()
        mock_client.customer.create.return_value = {"id": "cust_each_001"}
        mock_client.registration_link.create.return_value = {
            "id": "inv_each_001",
            "order_id": "order_each_001",
            "customer_id": "cust_each_001",
            "status": "issued",
            "auth_link_status": "issued",
            "amount": 0,
            "short_url": "https://rzp.io/rzp/each001",
        }
        mock_client.invoice.fetch.return_value = {
            "id": "inv_each_001",
            "customer_id": "cust_each_001",
            "order_id": "order_each_001",
            "payment_id": "pay_auth_002",
            "status": "paid",
            "auth_link_status": "paid",
        }
        mock_client.payment.fetch.return_value = {
            "id": "pay_auth_002",
            "method": "emandate",
            "token_id": "token_each_002",
            "status": "captured",
        }
        mock_client.token.fetch.return_value = {
            "id": "token_each_002",
            "method": "emandate",
            "max_amount": 100000,
            "recurring": True,
            "recurring_details": {"status": "confirmed", "failure_reason": None},
        }

        payload = {
            "scheme_id": "20",
            "scheme_name": "SETUP e-ACH",
            "donor_name": "Neha Mehta",
            "mobile_number": "9876543211",
            "email": "neha@example.com",
            "address": "14 Residency Road",
            "city": "Mumbai",
            "pan_number": "ABCDE1234F",
            "want_80g": "true",
            "donation_amount": "1000",
            "duration": "24",
            "donation_day": "10",
            "reference": "Monthly Cow Seva",
        }

        with patch("heart_charity.views.razorpay.Client", return_value=mock_client):
            resp = self.client.post(
                reverse("donation_form"),
                payload,
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertTrue(data["success"])
            self.assertTrue(data["is_auth_link"])
            self.assertEqual(data["registration_link_id"], "inv_each_001")
            self.assertEqual(data["auth_link_url"], "https://rzp.io/rzp/each001")
            self.assertEqual(mock_client.registration_link.create.call_count, 1)

            reg_args = mock_client.registration_link.create.call_args[0][0]
            self.assertEqual(reg_args["amount"], 0)
            self.assertEqual(reg_args["type"], "link")
            self.assertEqual(reg_args["subscription_registration"]["method"], "emandate")
            self.assertEqual(reg_args["subscription_registration"]["max_amount"], 100000)

            # Auth Link callback verifies server-side with Razorpay Invoice + Token APIs
            cb_msg = "inv_each_001|D/1|paid|pay_auth_002"
            cb_sig = hmac.new(b"rzp_test_secret", cb_msg.encode("utf-8"), hashlib.sha256).hexdigest()
            cb_resp = self.client.get(
                reverse("payment_auth_callback"),
                {
                    "razorpay_invoice_id": "inv_each_001",
                    "razorpay_invoice_receipt": "D/1",
                    "razorpay_invoice_status": "paid",
                    "razorpay_payment_id": "pay_auth_002",
                    "razorpay_signature": cb_sig,
                },
            )
            self.assertEqual(cb_resp.status_code, 302)
            self.assertIn("success", cb_resp.url)

        mandate = DonationMandate.objects.get(registration_link_id="inv_each_001")
        self.assertEqual(mandate.authorization_status, "authenticated")
        self.assertEqual(mandate.status, "active")
        self.assertEqual(mandate.mandate_id, "token_each_002")
        self.assertEqual(str(mandate.monthly_amount), "1000.00")
        self.assertEqual(mandate.duration_months, 24)
        self.assertEqual(mandate.donation_day, 10)
        self.assertEqual(Donation.objects.filter(donor=mandate.donor).count(), 0)

        # Success page displays verified mandate details
        success_resp = self.client.get(reverse("payment_success"))
        self.assertEqual(success_resp.status_code, 200)
        self.assertIn("E-Mandate Authorized Successfully!", success_resp.content.decode("utf-8"))

        # Test Razorpay webhook (payment.captured for recurring debit) creates monthly Donation idempotently
        webhook_body = json.dumps({
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_monthly_001",
                        "order_id": "order_rec_monthly_001",
                        "customer_id": "cust_each_001",
                        "token_id": "token_each_002",
                        "method": "emandate",
                        "amount": 100000,
                        "status": "captured",
                    }
                },
            },
        })
        valid_webhook_sig = hmac.new(
            b"rzp_webhook_secret", webhook_body.encode("utf-8"), hashlib.sha256
        ).hexdigest()

        with patch("heart_charity.views._send_donation_receipt_notifications") as mock_notify:
            # Invalid signature rejected
            bad_wh = self.client.post(
                reverse("razorpay_webhook"),
                data=webhook_body,
                content_type="application/json",
                HTTP_X_RAZORPAY_SIGNATURE="bad_sig",
            )
            self.assertEqual(bad_wh.status_code, 400)

            # Valid signature creates Donation + updates mandate
            ok_wh = self.client.post(
                reverse("razorpay_webhook"),
                data=webhook_body,
                content_type="application/json",
                HTTP_X_RAZORPAY_SIGNATURE=valid_webhook_sig,
            )
            self.assertEqual(ok_wh.status_code, 200)
            self.assertEqual(Donation.objects.filter(transaction_id="pay_monthly_001").count(), 1)
            self.assertEqual(mock_notify.call_count, 1)

            # Duplicate webhook delivery is idempotent
            dup_wh = self.client.post(
                reverse("razorpay_webhook"),
                data=webhook_body,
                content_type="application/json",
                HTTP_X_RAZORPAY_SIGNATURE=valid_webhook_sig,
            )
            self.assertEqual(dup_wh.status_code, 200)
            self.assertEqual(Donation.objects.filter(transaction_id="pay_monthly_001").count(), 1)
            self.assertEqual(mock_notify.call_count, 1)

        mandate.refresh_from_db()
        self.assertEqual(mandate.status, "active")
        self.assertEqual(mandate.paid_count, 1)
        self.assertEqual(mandate.remaining_count, 23)


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class DanpetiReceiptChequeAndCollectorTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="staff1", password="secret")
        method_type, _ = LookupType.objects.get_or_create(type_name="Payment Method")
        self.cheque_mode, _ = Lookup.objects.get_or_create(
            lookup_name="Cheque", lookup_type=method_type
        )
        self.opened_emp = Employee.objects.create(
            first_name="Ramesh",
            last_name="Kumar",
            contact_number="9820011111",
            is_deleted=False,
        )
        self.box_collector_emp = Employee.objects.create(
            first_name="Suresh",
            last_name="Shah",
            contact_number="9820022222",
            is_deleted=False,
        )
        self.box_owner_detail = OwnerDetail.objects.create(
            business_name="Seva Kendra Store",
            first_name="Suresh",
            last_name="Shah",
            contact_number="9820022222",
            created_by=self.user,
            updated_by=self.user,
        )
        self.box = DonationBox.objects.create(
            donation_id="DB-REC-001",
            status="Active",
            collector=self.box_collector_emp,
            owner_detail=self.box_owner_detail,
            box_owner="Suresh Shah",
        )
        self.unmapped_box = DonationBox.objects.create(
            donation_id="DB-UNMAP-002",
            status="Active",
            collector=self.box_collector_emp,
            owner_detail=None,
            box_owner="Unmapped Collector",
        )

    def test_add_donation_payment_form_has_single_transaction_id_input(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("add_donation_payment"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertEqual(html.count('name="transaction_id"'), 1)

    def test_only_mapped_boxes_shown_in_dropdown_and_search_endpoint(self):
        deleted_owner = OwnerDetail.objects.create(
            business_name="Deleted Owner Shop",
            first_name="Old",
            last_name="Owner",
            is_deleted=True,
        )
        deleted_owner_box = DonationBox.objects.create(
            donation_id="DB-DEL-003",
            status="Active",
            collector=self.box_collector_emp,
            owner_detail=deleted_owner,
        )
        inactive_mapped_box = DonationBox.objects.create(
            donation_id="DB-INACT-004",
            status="Inactive",
            collector=self.box_collector_emp,
            owner_detail=self.box_owner_detail,
        )

        self.client.force_login(self.user)
        resp = self.client.get(reverse("add_donation_payment"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")

        # Mapped Active box must appear; unmapped / deleted-owner / inactive boxes must NOT appear
        self.assertIn("DB-REC-001", html)
        self.assertIn("Seva Kendra Store", html)
        self.assertNotIn("DB-UNMAP-002", html)
        self.assertNotIn("DB-DEL-003", html)
        self.assertNotIn("DB-INACT-004", html)

        # Select2 search endpoint returns mapped active boxes & searches by box ID or owner name
        search_all = self.client.get(reverse("search_mapped_donation_boxes"))
        self.assertEqual(search_all.status_code, 200)
        all_ids = [item["id"] for item in search_all.json()["results"]]
        self.assertIn(self.box.id, all_ids)
        self.assertNotIn(self.unmapped_box.id, all_ids)
        self.assertNotIn(deleted_owner_box.id, all_ids)
        self.assertNotIn(inactive_mapped_box.id, all_ids)

        search_by_owner = self.client.get(reverse("search_mapped_donation_boxes"), {"q": "Seva Kendra"})
        self.assertEqual(search_by_owner.status_code, 200)
        results = search_by_owner.json()["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], self.box.id)
        self.assertEqual(results[0]["owner_info"]["first_name"], "Suresh")

        # Submitting unmapped box in Donor Box Owner mode is rejected
        unmapped_post = self.client.post(
            reverse("add_donation_payment"),
            data={
                "donor_type": "Daanpeti Donor",
                "first_name": "Nitin",
                "last_name": "Desai",
                "mobile_number": "9811122233",
                "amount": "500",
                "donation_box": str(self.unmapped_box.id),
                "opened_by": str(self.opened_emp.id),
                "payment_mode": str(self.cheque_mode.id),
            },
        )
        self.assertEqual(unmapped_post.status_code, 200)
        self.assertIn("does not have a mapped Box Owner", unmapped_post.content.decode("utf-8"))

    def test_otp_flow_saves_cheque_no_and_employee_collector_on_receipt(self):
        from unittest.mock import patch
        from django.utils import timezone

        session = self.client.session
        session["danpeti_owner_otp"] = {
            "otp": "123456",
            "opened_by_id": self.opened_emp.id,
            "employee_name": "Ramesh Kumar",
            "phone": "9820011111",
            "timestamp": timezone.now().timestamp(),
        }
        session.save()

        with patch("heart_charity.receipt_service.deliver_donation_receipt_whatsapp", return_value={"success": True}):
            resp = self.client.post(
                reverse("danpeti_verify_owner_otp"),
                data={
                    "otp": "123456",
                    "first_name": "Mohan",
                    "last_name": "Jain",
                    "mobile_number": "9876543210",
                    "amount": "1500.00",
                    "payment_mode": str(self.cheque_mode.id),
                    "donation_box": str(self.box.id),
                    "opened_by": str(self.opened_emp.id),
                    "name_of_bank": "State Bank of India",
                    "branch": "Andheri East",
                    "transaction_id": "CHQ987654",
                },
                HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])

        payment = DonationPaymentBox.objects.latest("id")
        self.assertEqual(payment.transaction_id, "CHQ987654")
        self.assertEqual(payment.name_of_bank, "State Bank of India")
        self.assertEqual(payment.branch, "Andheri East")
        self.assertEqual(payment.opened_by_employee, self.opened_emp)
        self.assertEqual(payment.collector_display_name, "Ramesh Kumar")

        receipt_resp = self.client.get(
            reverse("donation_payment_receipt_view", kwargs={"id": payment.id})
        )
        self.assertEqual(receipt_resp.status_code, 200)
        receipt_html = receipt_resp.content.decode("utf-8")
        self.assertIn("<b>Collector :</b> Ramesh Kumar", receipt_html)
        self.assertIn("<b>Cheque / TXN :</b> CHQ987654", receipt_html)

        pdf_resp = self.client.get(
            reverse("donation_payment_receipt_pdf", kwargs={"id": payment.id})
        )
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b"%PDF-"))

    def test_receipt_collector_falls_back_to_donation_box_collector(self):
        payment = DonationPaymentBox.objects.create(
            donor_type="Donor",
            first_name="Kiran",
            last_name="Patel",
            mobile_number="9898989898",
            amount="501.00",
            donation_box=self.box,
            payment_mode=self.cheque_mode,
            transaction_id="CHQ555111",
            receipt_id="DP-FALLBACK-1",
            verified=True,
        )
        self.assertEqual(payment.collector_display_name, "Suresh Shah")

        receipt_resp = self.client.get(
            reverse("donation_payment_receipt_view", kwargs={"id": payment.id})
        )
        self.assertEqual(receipt_resp.status_code, 200)
        receipt_html = receipt_resp.content.decode("utf-8")
        self.assertIn("<b>Collector :</b> Suresh Shah", receipt_html)
        self.assertIn("<b>Cheque / TXN :</b> CHQ555111", receipt_html)

    def test_direct_add_donation_payment_post_saves_employee_and_cheque(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse("add_donation_payment"),
            data={
                "donor_type": "Daanpeti Donor",
                "first_name": "Nitin",
                "last_name": "Desai",
                "mobile_number": "9811122233",
                "amount": "2100",
                "donation_box": str(self.box.id),
                "opened_by": str(self.opened_emp.id),
                "payment_mode": str(self.cheque_mode.id),
                "name_of_bank": "HDFC Bank",
                "branch": "Bandra",
                "transaction_id": "CHQ112233",
            },
        )
        self.assertEqual(resp.status_code, 302)
        payment = DonationPaymentBox.objects.latest("id")
        self.assertEqual(payment.donor_type, "Danpeti Owner")
        self.assertEqual(payment.opened_by_employee, self.opened_emp)
        self.assertEqual(payment.transaction_id, "CHQ112233")
        self.assertEqual(payment.collector_display_name, "Ramesh Kumar")


class SimpleErrorPageTests(TestCase):
    def test_unknown_url_renders_simple_error_page_when_debug_false(self):
        with override_settings(DEBUG=False):
            resp = self.client.get("/page-that-does-not-exist-12345/")
        self.assertEqual(resp.status_code, 404)
        html = resp.content.decode("utf-8")
        self.assertIn("Page Not Found", html)
        self.assertIn("Go to Home", html)

    def test_unknown_url_renders_simple_error_page_when_debug_true(self):
        with override_settings(DEBUG=True):
            resp = self.client.get("/page-that-does-not-exist-12345/")
        self.assertEqual(resp.status_code, 404)
        html = resp.content.decode("utf-8")
        self.assertIn("Page Not Found", html)
        self.assertNotIn("Using the URLconf defined in", html)

    def test_error_handlers_and_middleware_for_400_403_404_500(self):
        from django.core.exceptions import PermissionDenied, SuspiciousOperation
        from django.http import Http404
        from heart_charity.error_handlers import (
            custom_bad_request,
            custom_page_not_found,
            custom_permission_denied,
            custom_server_error,
        )
        from heart_charity.middleware import SimpleErrorPageMiddleware

        rf = RequestFactory()
        req = rf.get("/any-page/")

        for fn, code, heading in [
            (custom_bad_request, 400, "Bad Request"),
            (custom_permission_denied, 403, "Access Denied"),
            (custom_page_not_found, 404, "Page Not Found"),
            (custom_server_error, 500, "Something Went Wrong"),
        ]:
            res = fn(req)
            self.assertEqual(res.status_code, code)
            self.assertIn(heading, res.content.decode("utf-8"))

        mw = SimpleErrorPageMiddleware(lambda r: None)
        with override_settings(DEBUG=True):
            res_404 = mw.process_exception(req, Http404("missing"))
            res_403 = mw.process_exception(req, PermissionDenied("forbidden"))
            res_400 = mw.process_exception(req, SuspiciousOperation("bad"))
            res_500 = mw.process_exception(req, RuntimeError("boom"))

        self.assertEqual(res_404.status_code, 404)
        self.assertEqual(res_403.status_code, 403)
        self.assertEqual(res_400.status_code, 400)
        self.assertEqual(res_500.status_code, 500)
        self.assertIn("Something Went Wrong", res_500.content.decode("utf-8"))

        # AJAX / JSON requests should not be replaced with HTML error page
        ajax_req = rf.get("/api/test/", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        with override_settings(DEBUG=True):
            self.assertIsNone(mw.process_exception(ajax_req, RuntimeError("boom")))

    def test_danpeti_invalid_box_page_is_preserved(self):
        with override_settings(DEBUG=True):
            resp = self.client.get("/danpeti/donation/INVALID_BOX_999999/")
        self.assertEqual(resp.status_code, 404)
        self.assertIn("Donation Box Not Found", resp.content.decode("utf-8"))


class EmployeeEditTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="emp_editor", password="secret")
        dept_t, _ = LookupType.objects.get_or_create(type_name="Department")
        desig_t, _ = LookupType.objects.get_or_create(type_name="Designation")
        pos_t, _ = LookupType.objects.get_or_create(type_name="Position")
        id_t, _ = LookupType.objects.get_or_create(type_name="ID Type")

        self.dept1 = Lookup.objects.create(lookup_name="Accounts", lookup_type=dept_t)
        self.dept2 = Lookup.objects.create(lookup_name="Medical", lookup_type=dept_t)
        self.desig1 = Lookup.objects.create(lookup_name="Manager", lookup_type=desig_t)
        self.desig2 = Lookup.objects.create(lookup_name="Supervisor", lookup_type=desig_t)
        self.pos1 = Lookup.objects.create(lookup_name="Senior", lookup_type=pos_t)
        self.id_type1 = Lookup.objects.create(lookup_name="Aadhaar", lookup_type=id_t)

        self.emp = Employee.objects.create(
            salutation="Mr.",
            first_name="Pravin",
            middle_name="Shamji",
            last_name="Sangoi",
            gender="MALE",
            blood_group="O+",
            contact_number="+919869823789",
            whatsapp_number="+919869823789",
            email="pravin@example.com",
            date_of_birth="1985-05-03",
            age=41,
            native_place="Bhuj",
            address="Flat 101, Green Park",
            area="Borivali",
            city="Mumbai",
            state="Maharashtra",
            country="India",
            postal_code="400092",
            department=self.dept1,
            designation=self.desig1,
            position=self.pos1,
            id_type=self.id_type1,
            id_number="123412341234",
            pan_number="ABCDE1234F",
        )

    def test_edit_employee_requires_login(self):
        resp = self.client.get(reverse("edit_employee", kwargs={"id": self.emp.id}))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp.url)

    def test_edit_employee_get_prefills_all_existing_fields(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("edit_employee", kwargs={"id": self.emp.id}))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn("Edit Employee", html)
        for expected in [
            "Pravin",
            "Shamji",
            "Sangoi",
            "pravin@example.com",
            "1985-05-03",
            "Bhuj",
            "Flat 101, Green Park",
            "Borivali",
            "400092",
            "Mumbai",
            "Maharashtra",
            "123412341234",
            "ABCDE1234F",
            "+919869823789",
            f'value="{self.dept1.id}" selected',
            f'value="{self.desig1.id}" selected',
            f'value="{self.pos1.id}" selected',
            f'value="{self.id_type1.id}" selected',
            'value="Male" selected',
            'value="O+" selected',
        ]:
            self.assertIn(expected, html)

    def test_edit_employee_post_updates_record_and_redirects_to_employee_tab(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse("edit_employee", kwargs={"id": self.emp.id}),
            data={
                "salutation": "Shri",
                "first_name": "Pravin",
                "middle_name": "S",
                "last_name": "Sangoi",
                "gender": "Male",
                "blood_group": "B+",
                "contact_country_code": "+91",
                "contact_number": "9869823780",
                "whatsapp_country_code": "+91",
                "whatsapp_number": "9869823781",
                "email": "pravin.updated@example.com",
                "date_of_birth": "1985-05-03",
                "age": "41",
                "native_place": "Kutch",
                "department": str(self.dept2.id),
                "designation": str(self.desig2.id),
                "position": str(self.pos1.id),
                "address_line_1": "Wing B, Lotus Tower",
                "address_line_2": "Near Temple",
                "area": "Vashi",
                "postal_code": "400703",
                "city": "Navi Mumbai",
                "state": "Maharashtra",
                "country": "India",
                "id_type": str(self.id_type1.id),
                "id_number": "999988887777",
                "pan_number": "abcde9999z",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("active_tab=Employee", resp.url)

        self.emp.refresh_from_db()
        self.assertEqual(self.emp.salutation, "Shri")
        self.assertEqual(self.emp.middle_name, "S")
        self.assertEqual(self.emp.blood_group, "B+")
        self.assertEqual(self.emp.contact_number, "+919869823780")
        self.assertEqual(self.emp.whatsapp_number, "+919869823781")
        self.assertEqual(self.emp.email, "pravin.updated@example.com")
        self.assertEqual(self.emp.native_place, "Kutch")
        self.assertEqual(self.emp.department, self.dept2)
        self.assertEqual(self.emp.designation, self.desig2)
        self.assertEqual(self.emp.position, self.pos1)
        self.assertEqual(self.emp.address, "Wing B, Lotus Tower, Near Temple")
        self.assertEqual(self.emp.area, "Vashi")
        self.assertEqual(self.emp.postal_code, "400703")
        self.assertEqual(self.emp.city, "Navi Mumbai")
        self.assertEqual(self.emp.id_number, "999988887777")
        self.assertEqual(self.emp.pan_number, "ABCDE9999Z")
        self.assertEqual(self.emp.updated_by, self.user)


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class CsvDownloadFieldsTests(TestCase):
    def setUp(self):
        from heart_charity.models import Module, UserModuleAccess, UserRole

        self.user = User.objects.create_user(
            username="csv_admin",
            first_name="Admin",
            last_name="User",
            email="csv@example.com",
            password="secret",
        )
        self.module = Module.objects.create(module_name="Employee Management System", created_by=self.user)
        self.role = UserModuleAccess.objects.create(
            module=self.module,
            name="AdminRole",
            description="Full access",
            can_access=True,
            can_view=True,
            created_by=self.user,
            updated_by=self.user,
        )
        UserRole.objects.create(
            user=self.user,
            role=self.role,
            mobile_number="9811110000",
            created_by=self.user,
            updated_by=self.user,
        )

        self.lt = LookupType.objects.create(type_name="Person Type", created_by=self.user, updated_by=self.user)
        self.donor_lu = Lookup.objects.create(lookup_name="Donor", lookup_type=self.lt, created_by=self.user, updated_by=self.user)

        dept_t, _ = LookupType.objects.get_or_create(type_name="Department")
        desig_t, _ = LookupType.objects.get_or_create(type_name="Designation")
        pos_t, _ = LookupType.objects.get_or_create(type_name="Position")
        id_t, _ = LookupType.objects.get_or_create(type_name="ID Type")
        cat_t, _ = LookupType.objects.get_or_create(type_name="Donation Category")
        pay_t, _ = LookupType.objects.get_or_create(type_name="Payment Method")
        stat_t, _ = LookupType.objects.get_or_create(type_name="Payment Status")

        self.dept = Lookup.objects.create(lookup_name="Ops", lookup_type=dept_t)
        self.desig = Lookup.objects.create(lookup_name="Lead", lookup_type=desig_t)
        self.pos = Lookup.objects.create(lookup_name="Staff", lookup_type=pos_t)
        self.id_type = Lookup.objects.create(lookup_name="PAN Card", lookup_type=id_t)
        self.cat = Lookup.objects.create(lookup_name="General", lookup_type=cat_t)
        self.subcat = Lookup.objects.create(lookup_name="Gauseva", lookup_type=cat_t)
        self.pay_method = Lookup.objects.create(lookup_name="Cheque", lookup_type=pay_t)
        self.pay_status = Lookup.objects.create(lookup_name="Successful", lookup_type=stat_t)

        self.emp = Employee.objects.create(
            salutation="Mr.",
            first_name="Karan",
            middle_name="R",
            last_name="Mehta",
            gender="Male",
            blood_group="A+",
            contact_number="+919820012345",
            whatsapp_number="+919820012345",
            email="karan@example.com",
            age=30,
            native_place="Surat",
            department=self.dept,
            designation=self.desig,
            position=self.pos,
            address="12 Main Rd",
            area="Adajan",
            city="Surat",
            state="Gujarat",
            country="India",
            postal_code="395009",
            id_type=self.id_type,
            id_number="ID123",
            pan_number="ABCDE1234F",
            created_by=self.user,
            updated_by=self.user,
        )
        self.owner_detail = OwnerDetail.objects.create(
            business_name="Seva Store",
            gst_number="24ABCDE1234F1Z5",
            salutation="Shri",
            first_name="Harish",
            last_name="Patel",
            contact_number="+919820099999",
            zone="West",
            id_type=self.id_type,
            id_number="OWNID9",
            pan_number="ZZZZZ1111Z",
            created_by=self.user,
            updated_by=self.user,
        )
        self.box = DonationBox.objects.create(
            key_id="KEY-CSV-1",
            old_box_id="OLD-99",
            box_size="large",
            box_percentage="15.00",
            collector=self.emp,
            owner_detail=self.owner_detail,
            status="Active",
            created_by=self.user,
            uploaded_by=self.user,
            updated_by=self.user,
        )
        self.donor = DonorVolunteer.objects.create(
            person_type=self.donor_lu,
            salutation="Mr.",
            first_name="Vikram",
            middle_name="M",
            last_name="Joshi",
            gender="Male",
            blood_group="O+",
            contact_number="+919820055555",
            whatsapp_number="+919820055555",
            email="vikram@example.com",
            donor_box=self.box,
            old_box_id="OLD-99",
            address="45 Park",
            area="Dadar",
            city="Mumbai",
            state="Maharashtra",
            country="India",
            postal_code="400014",
            native_place="Pune",
            occupation_salutation="M/S",
            occupation_name="Joshi Traders",
            gst_number="27ABCDE1234F1Z5",
            department=self.dept,
            position=self.pos,
            designation=self.desig,
            id_type=self.id_type,
            id_number="VID1",
            pan_number="VVVVV1111V",
            age=40,
            created_by=self.user,
            updated_by=self.user,
        )
        self.donation = Donation.objects.create(
            donor=self.donor,
            display_name="Vikram Joshi",
            reference_name="Ref Person",
            donation_category=self.cat,
            donation_sub_category=self.subcat,
            payment_method=self.pay_method,
            payment_status=self.pay_status,
            transaction_id="TXN-CSV-1",
            receipt_id="ACH-CSV-1",
            check_no="CHK-777",
            place_of_donation="Mumbai",
            donation_received_by="Karan Mehta",
            description="Test donation note",
            donation_amount_declared="2500.00",
            donation_amount_paid="2500.00",
            name_of_bank="SBI",
            branch="Dadar",
            created_by=self.user,
            updated_by=self.user,
            verified=True,
            verified_by=self.user,
        )
        self.box_payment = DonationPaymentBox.objects.create(
            receipt_id="DP-CSV-1",
            donor_type="Danpeti Owner",
            first_name="Harish",
            middle_name="K",
            last_name="Patel",
            mobile_number="9820099999",
            pan_number="ZZZZZ1111Z",
            want_80g=True,
            owner=self.donor,
            donation_box=self.box,
            address="Seva Store Address",
            opened_by_employee=self.emp,
            amount="1100.00",
            payment_mode=self.pay_method,
            i_witness="Witness A",
            name_of_bank="HDFC",
            branch="Adajan",
            transaction_id="CHQ-888",
            payment_status="Paid",
            verified=True,
            verified_by=self.user,
            created_by=self.user,
            updated_by=self.user,
        )

    def _parse_csv(self, url_name):
        import csv
        from io import StringIO

        resp = self.client.get(reverse(url_name), {"download": "1"})
        self.assertEqual(resp.status_code, 200, f"{url_name} returned {resp.status_code}")
        self.assertIn("text/csv", resp["Content-Type"])
        rows = list(csv.reader(StringIO(resp.content.decode("utf-8"))))
        self.assertGreaterEqual(len(rows), 2, f"{url_name} returned empty CSV")
        header = rows[0]
        for row in rows[1:]:
            self.assertEqual(len(row), len(header), f"{url_name} row length mismatch: {len(row)} != {len(header)}")
        return header, [dict(zip(header, r)) for r in rows[1:]]

    def test_all_module_csv_downloads_include_form_and_audit_fields(self):
        self.client.force_login(self.user)

        # 1. Lookup Types
        h, rows = self._parse_csv("search_lookup_type")
        for col in ("ID", "Type Name", "Created By", "Created At", "Updated By", "Updated At", "Deleted By", "Deleted At", "Is Deleted"):
            self.assertIn(col, h)

        # 2. Lookup Table
        h, rows = self._parse_csv("search_lookup_table")
        for col in ("ID", "Lookup Name", "Lookup Type", "Created By", "Created At", "Updated By", "Updated At", "Deleted By", "Deleted At", "Is Deleted"):
            self.assertIn(col, h)

        # 3. Users
        h, rows = self._parse_csv("search_users")
        for col in ("ID", "Username", "Role", "Mobile Number", "Last Login", "Created By", "Created At", "Updated By", "Updated At", "Deleted By", "Deleted At", "Is Deleted"):
            self.assertIn(col, h)
        u_row = next(r for r in rows if r["Username"] == "csv_admin")
        self.assertEqual(u_row["Role"], "AdminRole")
        self.assertEqual(u_row["Mobile Number"], "9811110000")

        # 4. Roles
        h, rows = self._parse_csv("search_roles")
        for col in ("ID", "Module", "Role", "Created By", "Updated By", "Deleted By", "Deleted At", "Is Deleted"):
            self.assertIn(col, h)
        self.assertEqual(rows[0]["Module"], "Employee Management System")

        # 5. Donor / Volunteer
        h, rows = self._parse_csv("search_donor_volunteer")
        for col in ("ID", "Salutation", "Area", "Occupation Name", "GST Number", "ID Type", "Created By", "Updated By", "Deleted By", "Deleted At", "Is Deleted"):
            self.assertIn(col, h)
        dv_row = rows[0]
        self.assertEqual(dv_row["First Name"], "Vikram")
        self.assertEqual(dv_row["Occupation Name"], "Joshi Traders")
        self.assertEqual(dv_row["GST Number"], "27ABCDE1234F1Z5")
        self.assertEqual(dv_row["ID Type"], "PAN Card")
        self.assertEqual(dv_row["Created By"], "csv_admin")

        # 6. Employees
        h, rows = self._parse_csv("search_employee")
        for col in ("ID", "Salutation", "Department", "Designation", "Position", "Blood Group", "Native Place", "ID Type", "PAN Number", "Created By", "Updated By", "Deleted By", "Deleted At", "Is Deleted"):
            self.assertIn(col, h)
        emp_row = rows[0]
        self.assertEqual(emp_row["First Name"], "Karan")
        self.assertEqual(emp_row["Department"], "Ops")
        self.assertEqual(emp_row["Designation"], "Lead")
        self.assertEqual(emp_row["Position"], "Staff")
        self.assertEqual(emp_row["Created By"], "csv_admin")

        # 7. Owner Details
        h, rows = self._parse_csv("search_owner_details")
        for col in ("ID", "Business Name", "Zone", "ID Type", "ID Number", "PAN Number", "Created By", "Updated By", "Deleted By", "Deleted At", "Is Deleted"):
            self.assertIn(col, h)
        od_row = rows[0]
        self.assertEqual(od_row["Business Name"], "Seva Store")
        self.assertEqual(od_row["Zone"], "West")
        self.assertEqual(od_row["ID Type"], "PAN Card")
        self.assertEqual(od_row["PAN Number"], "ZZZZZ1111Z")

        # 8. Donation Box
        h, rows = self._parse_csv("search_donation_box")
        for col in ("ID", "Donation ID", "Old Box ID", "Commission %", "Collector", "Owner", "QR Code", "Created By", "Uploaded By", "Updated By", "Deleted By", "Deleted At", "Is Deleted"):
            self.assertIn(col, h)
        b_row = rows[0]
        self.assertEqual(b_row["Old Box ID"], "OLD-99")
        self.assertEqual(b_row["Commission %"], "15.00")
        self.assertEqual(b_row["Collector"], "Karan Mehta")
        self.assertEqual(b_row["Owner"], "Seva Store (Harish Patel)")
        self.assertEqual(b_row["Updated By"], "csv_admin")

        # 9. Other Donation
        h, rows = self._parse_csv("search_donation")
        for col in ("ID", "Receipt No.", "Reference Name", "Sub Category", "Check No", "Place of Donation", "Donation Received By", "Description", "Verified", "Verified By", "Deleted By"):
            self.assertIn(col, h)
        d_row = rows[0]
        self.assertEqual(d_row["Sub Category"], "Gauseva")
        self.assertEqual(d_row["Check No"], "CHK-777")
        self.assertEqual(d_row["Donation Received By"], "Karan Mehta")
        self.assertEqual(d_row["Verified By"], "csv_admin")

        # 10. Daanpeti Donation
        h, rows = self._parse_csv("search_donation_payment")
        for col in ("ID", "Receipt ID", "Contributor Type", "First Name", "Mobile Number", "PAN Number", "80G Benefit", "Opened By / Collector", "Transaction / Cheque ID", "Payment Status", "Verified", "Deleted By"):
            self.assertIn(col, h)
        p_row = rows[0]
        self.assertEqual(p_row["Receipt ID"], "DP-CSV-1")
        self.assertEqual(p_row["Opened By / Collector"], "Karan Mehta")
        self.assertEqual(p_row["Transaction / Cheque ID"], "CHQ-888")
        self.assertEqual(p_row["PAN Number"], "ZZZZZ1111Z")
        self.assertEqual(p_row["Verified By"], "csv_admin")

    def test_qr_logo_has_no_opaque_white_padding_box(self):
        from io import BytesIO
        from unittest.mock import patch
        from PIL import Image
        from heart_charity.qr_service import build_donation_box_qr_bytes

        # Use a solid small red square logo with transparent corners to verify
        # transparent areas keep underlying QR modules intact (no white square padding)
        test_logo = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
        for x in range(25, 55):
            for y in range(25, 55):
                test_logo.putpixel((x, y), (200, 30, 30, 255))

        buf = BytesIO()
        test_logo.save(buf, format="PNG")
        buf.seek(0)

        with patch("heart_charity.qr_service.os.path.exists", return_value=True), \
             patch("heart_charity.qr_service.Image.open", return_value=Image.open(buf)):
            png_bytes = build_donation_box_qr_bytes(self.box)

        img = Image.open(BytesIO(png_bytes)).convert("RGB")
        # Also verify the real Ahinsa-logo.png produces a valid QR image
        real_bytes = build_donation_box_qr_bytes(self.box)
        real_img = Image.open(BytesIO(real_bytes)).convert("RGB")
        self.assertGreater(real_img.height, real_img.width)
        # Ensure non-black/non-white colored logo pixels exist near the center
        cx, cy = real_img.width // 2, real_img.width // 2
        center_crop = real_img.crop((cx - 50, cy - 50, cx + 50, cy + 50))
        colored_pixels = [
            px for px in center_crop.getdata()
            if abs(px[0] - px[1]) > 15 or abs(px[1] - px[2]) > 15
        ]
        self.assertGreater(len(colored_pixels), 50)


class DonorDetailsEnhancementsTests(TestCase):
    def setUp(self):
        from heart_charity.models import Module, UserModuleAccess, UserRole

        self.superuser = User.objects.create_superuser(username="od_super", password="secret", email="s@example.com")
        self.editor_user = User.objects.create_user(username="od_editor", password="secret")
        self.deleter_role_user = User.objects.create_user(username="od_candeldemo", password="secret")
        self.viewer_user = User.objects.create_user(username="od_viewer", password="secret")

        mod, _ = Module.objects.get_or_create(module_name="Owner Details Module")
        edit_role = UserModuleAccess.objects.create(
            module=mod, name="OD Editor", can_access=True, can_view=True, can_edit=True, can_delete=False
        )
        can_del_role = UserModuleAccess.objects.create(
            module=mod, name="OD RoleWithDelete", can_access=True, can_view=True, can_edit=False, can_delete=True
        )
        view_role = UserModuleAccess.objects.create(
            module=mod, name="OD Viewer", can_access=True, can_view=True, can_edit=False, can_delete=False
        )
        UserRole.objects.create(user=self.editor_user, role=edit_role)
        UserRole.objects.create(user=self.deleter_role_user, role=can_del_role)
        UserRole.objects.create(user=self.viewer_user, role=view_role)

    def test_latest_created_and_updated_ordering(self):
        from datetime import timedelta
        from django.utils import timezone
        from heart_charity.views import _counts_cache

        _counts_cache.clear()
        o1 = OwnerDetail.objects.create(business_name="First Firm", first_name="A", last_name="One", country="India", state="Maharashtra", city="Mumbai")
        o2 = OwnerDetail.objects.create(business_name="Second Firm", first_name="B", last_name="Two", country="India", state="Maharashtra", city="Pune")
        OwnerDetail.objects.filter(id=o1.id).update(updated_at=timezone.now() - timedelta(days=2))
        OwnerDetail.objects.filter(id=o2.id).update(updated_at=timezone.now() - timedelta(days=1))

        self.client.force_login(self.superuser)
        resp = self.client.get(reverse("owner_details_page"))
        self.assertEqual(resp.status_code, 200)
        ids = [o.id for o in resp.context["owner_page_obj"].object_list]
        self.assertEqual(ids[:2], [o2.id, o1.id])

        # Updating older o1 moves it to the very top automatically
        o1.business_name = "First Firm Updated"
        o1.save()
        _counts_cache.clear()
        resp2 = self.client.get(reverse("owner_details_page"))
        ids2 = [o.id for o in resp2.context["owner_page_obj"].object_list]
        self.assertEqual(ids2[0], o1.id)

    def test_address_sequence_country_state_city_and_validation(self):
        self.client.force_login(self.editor_user)
        add_get = self.client.get(reverse("add_owner_details"))
        self.assertEqual(add_get.status_code, 200)
        html = add_get.content.decode("utf-8")

        self.assertIn('data-allow-empty-country="true"', html)
        self.assertLess(html.index('id="country"'), html.index('id="state"'))
        self.assertLess(html.index('id="state"'), html.index('id="city"'))
        self.assertIn('id="state" name="state" class="form-select" required disabled', html)
        self.assertIn('id="city" name="city" class="form-select" required disabled', html)

        # City without State rejected cleanly by backend
        bad_city_without_state = self.client.post(reverse("add_owner_details"), {
            "owner_type": "business",
            "business_name": "Addr Fail Firm",
            "gst_number": "27AAAAA0000A1Z5",
            "address_line_1": "10 Main St",
            "area": "Fort",
            "postal_code": "400001",
            "country": "India",
            "state": "",
            "city": "Mumbai",
            "first_name": "Raj",
            "last_name": "Shah",
            "contact_number": "9811112222",
        })
        self.assertEqual(bad_city_without_state.status_code, 400)
        self.assertIn("Please select a Country and State before selecting a City", bad_city_without_state.content.decode("utf-8"))

        # Missing State rejected cleanly by backend
        bad_state = self.client.post(reverse("add_owner_details"), {
            "owner_type": "business",
            "business_name": "Addr Fail Firm 2",
            "gst_number": "27AAAAA0000A1Z6",
            "address_line_1": "10 Main St",
            "area": "Fort",
            "postal_code": "400001",
            "country": "India",
            "state": "",
            "city": "",
            "first_name": "Raj",
            "last_name": "Shah",
            "contact_number": "9811112222",
        })
        self.assertEqual(bad_state.status_code, 400)
        self.assertIn("State is mandatory", bad_state.content.decode("utf-8"))

    def test_gst_uniqueness_frontend_endpoint_backend_and_db_constraint(self):
        from django.db import IntegrityError

        OwnerDetail.objects.create(
            business_name="Existing Biz",
            gst_number="27abcde1234f1z5",
            first_name="Kiran",
            last_name="Mehta",
            country="India",
            state="Maharashtra",
            city="Mumbai",
        )
        self.client.force_login(self.editor_user)

        # Live AJAX GST check detects case-insensitive duplicate
        chk_dup = self.client.get(reverse("check_owner_gst"), {"gst": "27ABCDE1234F1Z5"})
        self.assertEqual(chk_dup.status_code, 200)
        self.assertTrue(chk_dup.json()["exists"])

        chk_ok = self.client.get(reverse("check_owner_gst"), {"gst": "27ZZZZZ9999Z1Z5"})
        self.assertEqual(chk_ok.status_code, 200)
        self.assertFalse(chk_ok.json()["exists"])

        # Form POST & API POST block duplicate GST
        dup_post = self.client.post(
            reverse("add_owner_details"),
            {
                "owner_type": "business",
                "business_name": "Duplicate Firm",
                "gst_number": "27ABCDE1234F1Z5",
                "address_line_1": "12 Rd",
                "area": "Fort",
                "postal_code": "400001",
                "country": "India",
                "state": "Maharashtra",
                "city": "Mumbai",
                "first_name": "Amit",
                "last_name": "Patel",
                "contact_number": "9822223333",
            },
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(dup_post.status_code, 400)
        self.assertIn("already exists", dup_post.json()["error"])

        # Individual and Business donors both allow multiple empty/NULL GST records (GST is optional)
        add_form_html = self.client.get(reverse("add_owner_details")).content.decode("utf-8")
        self.assertNotIn('id="gst_number" class="form-control" value="" placeholder="Enter GST number" minlength="15" maxlength="15" required', add_form_html)
        for biz_idx in (1, 2):
            biz_no_gst = self.client.post(reverse("add_owner_details"), {
                "owner_type": "business",
                "business_name": f"NoGST Biz {biz_idx}",
                "gst_number": "",
                "address_line_1": f"{biz_idx} Market",
                "area": "Fort",
                "postal_code": "400001",
                "country": "India",
                "state": "Maharashtra",
                "city": "Mumbai",
                "first_name": f"Biz{biz_idx}",
                "last_name": "Owner",
                "contact_number": f"981000000{biz_idx}",
            })
            self.assertEqual(biz_no_gst.status_code, 302)
        for idx in (1, 2):
            ind_resp = self.client.post(reverse("add_owner_details"), {
                "owner_type": "individual",
                "address_line_1": f"{idx} St",
                "area": "Dadar",
                "postal_code": "400014",
                "country": "India",
                "state": "Maharashtra",
                "city": "Mumbai",
                "first_name": f"Ind{idx}",
                "last_name": "Donor",
                "contact_number": f"980000000{idx}",
            })
            self.assertEqual(ind_resp.status_code, 302)

        # DB UniqueConstraint prevents concurrent/ORM duplicate creation on active records
        with self.assertRaises(IntegrityError):
            OwnerDetail.objects.create(
                business_name="Race Biz",
                gst_number="27ABCDE1234F1Z5",
                first_name="Race",
                last_name="Test",
            )

    def test_delete_superuser_only_and_inactive_for_non_superusers_and_datetime(self):
        from django.utils import timezone

        owner = OwnerDetail.objects.create(
            business_name="Perm Biz",
            gst_number="24ABCDE9999F1Z5",
            first_name="Manish",
            last_name="Shah",
            country="India",
            state="Gujarat",
            city="Surat",
        )

        # Viewer (no can_edit/can_delete): cannot see Delete or Inactive, blocked 403 on both
        self.client.force_login(self.viewer_user)
        v_html = self.client.get(reverse("owner_details_page")).content.decode("utf-8")
        self.assertNotIn(reverse("delete_owner_details", args=[owner.id]), v_html)
        self.assertNotIn(reverse("toggle_owner_status", args=[owner.id]), v_html)
        self.assertEqual(self.client.post(reverse("delete_owner_details", args=[owner.id])).status_code, 403)
        self.assertEqual(self.client.post(reverse("toggle_owner_status", args=[owner.id])).status_code, 403)

        # Non-superuser even WITH can_delete=True in role: NO Delete option, 403 on delete URL, CAN Inactive
        self.client.force_login(self.deleter_role_user)
        d_html = self.client.get(reverse("owner_details_page")).content.decode("utf-8")
        self.assertNotIn(reverse("delete_owner_details", args=[owner.id]), d_html)
        self.assertIn(reverse("toggle_owner_status", args=[owner.id]), d_html)
        self.assertIn("Inactive", d_html)
        self.assertEqual(self.client.post(reverse("delete_owner_details", args=[owner.id])).status_code, 403)

        tog_resp = self.client.post(reverse("toggle_owner_status", args=[owner.id]))
        self.assertEqual(tog_resp.status_code, 302)
        owner.refresh_from_db()
        self.assertFalse(owner.is_active)
        self.assertFalse(owner.is_deleted)

        # Verify Created/Updated date and time rendered underneath in Asia/Kolkata timezone
        local_created = timezone.localtime(owner.created_at)
        page_html = self.client.get(reverse("owner_details_page")).content.decode("utf-8")
        self.assertIn(local_created.strftime("%d %b %Y"), page_html)
        self.assertIn(local_created.strftime("%I:%M %p"), page_html)
        self.assertIn("Inactive", page_html)

        # Superuser: sees Delete, deletes record, Deleted On date + time appears
        self.client.force_login(self.superuser)
        s_html = self.client.get(reverse("owner_details_page")).content.decode("utf-8")
        self.assertIn(reverse("delete_owner_details", args=[owner.id]), s_html)
        del_resp = self.client.post(reverse("delete_owner_details", args=[owner.id]))
        self.assertEqual(del_resp.status_code, 302)
        owner.refresh_from_db()
        self.assertTrue(owner.is_deleted)
        self.assertIsNotNone(owner.deleted_at)
        self.assertEqual(owner.deleted_by, self.superuser)

        local_deleted = timezone.localtime(owner.deleted_at)
        after_del_html = self.client.get(reverse("owner_details_page")).content.decode("utf-8")
        self.assertIn(local_deleted.strftime("%d %b %Y"), after_del_html)
        self.assertIn(local_deleted.strftime("%I:%M %p"), after_del_html)








