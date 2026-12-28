from django.core.exceptions import ValidationError
from django.shortcuts import render, redirect
from django.views import View
from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from billing.models import BillSequence
from billing.payment_settings import can_manage_payments, payment_settings
from .print_preferences import case_file_back_settings, cookie_name, paper_defaults, print_offsets
from django.contrib.auth.models import User
from django.db import transaction
from .models import ClinicSettings
from notifications.emails import staff_invite
from doctor.decorators import owner_required
from doctor.models import InnerMember


INDIAN_STATES = (
    'Andaman and Nicobar Islands', 'Andhra Pradesh', 'Arunachal Pradesh', 'Assam', 'Bihar',
    'Chandigarh', 'Chhattisgarh', 'Dadra and Nagar Haveli and Daman and Diu', 'Delhi', 'Goa',
    'Gujarat', 'Haryana', 'Himachal Pradesh', 'Jammu and Kashmir', 'Jharkhand', 'Karnataka',
    'Kerala', 'Ladakh', 'Lakshadweep', 'Madhya Pradesh', 'Maharashtra', 'Manipur', 'Meghalaya',
    'Mizoram', 'Nagaland', 'Odisha', 'Puducherry', 'Punjab', 'Rajasthan', 'Sikkim', 'Tamil Nadu',
    'Telangana', 'Tripura', 'Uttar Pradesh', 'Uttarakhand', 'West Bengal',
)


def plain_state(value):
    value = (value or '').strip().removesuffix('(IN)').strip()
    return next((state for state in INDIAN_STATES if state.casefold() == value.casefold()), value)


@method_decorator([never_cache, owner_required], name='dispatch')
class ClinicSettingsView(LoginRequiredMixin, View):
    login_url = 'doctor:login'

    def get(self, request):
        clinic = ClinicSettings.get()
        clinic.state = plain_state(clinic.state)
        working_days = clinic.get_working_days_list()
        all_days = ClinicSettings.WORKING_DAYS_CHOICES
        return render(request, 'clinic/settings.html', {
            'clinic': clinic, 'tab': 'clinic',
            'states': INDIAN_STATES,
            'next_bill': BillSequence.preview_number(clinic.bill_prefix),
            'working_days': working_days,
            'all_days': all_days,
            'slot_durations': ClinicSettings.SLOT_DURATION_CHOICES,
        })

    def post(self, request):
        clinic = ClinicSettings.get()

        # ── Clinic Info ──────────────────────────
        clinic.clinic_name  = request.POST.get('clinic_name', '').strip()
        clinic.tagline      = request.POST.get('tagline', '').strip()
        clinic.address      = request.POST.get('address', '').strip()
        clinic.city         = request.POST.get('city', '').strip()
        clinic.state        = plain_state(request.POST.get('state'))
        clinic.pincode      = request.POST.get('pincode', '').strip()
        clinic.phone        = request.POST.get('phone', '').strip()
        clinic.email        = request.POST.get('email', '').strip()
        clinic.website      = request.POST.get('website', '').strip()

        # ── Logo ─────────────────────────────────
        if 'logo' in request.FILES:
            clinic.logo = request.FILES['logo']

        # ── Doctor Info ──────────────────────────
        clinic.doctor_name      = request.POST.get('doctor_name', '').strip()
        clinic.specialization   = request.POST.get('specialization', '').strip()
        clinic.qualification    = request.POST.get('qualification', '').strip()
        clinic.registration_no  = request.POST.get('registration_no', '').strip()

        # ── Schedule ─────────────────────────────
        clinic.start_time    = request.POST.get('start_time')
        clinic.end_time      = request.POST.get('end_time')
        clinic.slot_duration = int(request.POST.get('slot_duration', 30))
        clinic.lunch_start   = request.POST.get('lunch_start')
        clinic.lunch_end     = request.POST.get('lunch_end')

        # Working days — checkbox se aayenge
        working_days = request.POST.getlist('working_days')
        clinic.working_days = ','.join(working_days)

        # ── Billing ──────────────────────────────
        try:
            for field in ('default_gst', 'consultation_gst'):
                value = request.POST.get(field, getattr(clinic, field))
                setattr(clinic, field, clinic._meta.get_field(field).clean(value, clinic))
        except ValidationError:
            messages.error(request, 'Enter GST rates between 0 and 100 with up to two decimal places.')
            return redirect(reverse('panel_settings', query={'tab': 'clinic'}))
        clinic.default_consultation_fee = request.POST.get('default_consultation_fee', 0)
        clinic.bill_prefix              = request.POST.get('bill_prefix', 'BILL').strip()
        clinic.bill_footer_note         = request.POST.get('bill_footer_note', '').strip()

        clinic.save()
        return redirect(reverse('panel_settings', query={'tab': 'clinic'}))


@login_required(login_url='doctor:login')
@never_cache
@require_http_methods(['GET', 'POST'])
def panel_settings(request, legacy_tab=None):
    if not can_manage_payments(request.user):
        return HttpResponseForbidden()
    owner = getattr(getattr(request.user, 'innermember', None), 'is_owner', False)
    default = 'clinic' if owner else 'payment'
    tab = legacy_tab or request.GET.get('tab', default)
    if tab not in ('clinic', 'print', 'payment'):
        tab = default
    if tab == 'clinic' and not owner:
        return HttpResponseForbidden()
    if legacy_tab and request.method == 'GET':
        return redirect(reverse('panel_settings', query={'tab': tab}))
    if tab == 'clinic':
        return ClinicSettingsView.as_view()(request)
    if tab == 'payment':
        return payment_settings(request)
    if request.method == 'POST':
        choices = [name for name in ('prescription', 'case_file') if name in request.POST]
        response = redirect(reverse('panel_settings', query={'tab': 'print'}))
        response.set_cookie(cookie_name(request.user), ','.join(choices), max_age=31536000,
                            secure=request.is_secure(), httponly=True, samesite='Lax')
        for axis in ('x', 'y'):
            try:
                offset = float(request.POST.get(f'offset_{axis}', '0'))
                if not -10 <= offset <= 10:
                    raise ValueError
            except (TypeError, ValueError):
                messages.error(request, 'Print offsets must be between −10 and 10 mm.')
                return redirect(reverse('panel_settings', query={'tab': 'print'}))
            response.set_cookie(f'clinic_print_offset_{axis}_{request.user.pk}', f'{offset:g}', max_age=31536000,
                                secure=request.is_secure(), httponly=True, samesite='Lax')
        for axis in ('x', 'y'):
            try:
                offset = float(request.POST.get(f'back_offset_{axis}', '0'))
                if not -10 <= offset <= 10:
                    raise ValueError
            except (TypeError, ValueError):
                messages.error(request, 'Back-side offsets must be between −10 and 10 mm.')
                return redirect(reverse('panel_settings', query={'tab': 'print'}))
            response.set_cookie(f'clinic_print_back_offset_{axis}_{request.user.pk}', f'{offset:g}', max_age=31536000,
                                secure=request.is_secure(), httponly=True, samesite='Lax')
        try:
            back_top = float(request.POST.get('back_top_mm', '12'))
            back_bottom = float(request.POST.get('back_bottom_mm', '285'))
            back_side = float(request.POST.get('back_side_mm', '11'))
            if not (0 <= back_top <= 100 and 150 <= back_bottom <= 297 and back_bottom > back_top + 20 and 0 <= back_side <= 40):
                raise ValueError
        except (TypeError, ValueError):
            messages.error(request, 'Check back-page limits: top 0–100 mm, bottom 150–297 mm, side 0–40 mm.')
            return redirect(reverse('panel_settings', query={'tab': 'print'}))
        back_footer = '1' if 'back_footer' in request.POST else '0'
        back_flip = request.POST.get('back_flip', 'down-top')
        if back_flip not in {'down-top', 'down-bottom', 'up-top', 'up-bottom'}:
            messages.error(request, 'Choose how the printer takes the sheet for its back side.')
            return redirect(reverse('panel_settings', query={'tab': 'print'}))
        for key, value in (('top', f'{back_top:g}'), ('bottom', f'{back_bottom:g}'), ('side', f'{back_side:g}'), ('footer', back_footer), ('flip', back_flip)):
            response.set_cookie(f'clinic_cf_back_{key}_{request.user.pk}', value, max_age=31536000,
                                secure=request.is_secure(), httponly=True, samesite='Lax')
        messages.success(request, 'Print settings saved for this browser.')
        return response
    return render(request, 'clinic/print_settings.html', {
        'tab': tab,
        'paper': paper_defaults(request),
        'offsets': print_offsets(request),
        'back_settings': case_file_back_settings(request),
    })


# ─────────────────────────────────────────────────────────────────────────────
# FIRST-TIME SETUP WIZARD
# ─────────────────────────────────────────────────────────────────────────────

class SetupClinicView(View):
    """
    Step 1 — Clinic ki basic information leta hai.
    Data session mein save hota hai, Step 2 pe use hoga.
    """

    def _already_setup(self):
        return InnerMember.objects.filter(is_owner=True).exists()

    def get(self, request):
        if self._already_setup():
            return redirect('doctor:login')
        # Pre-fill the form if session already contains the setup data
        prefill = request.session.get('setup_clinic', {})
        return render(request, 'setup/clinic_info.html', {'prefill': prefill})

    def post(self, request):
        if self._already_setup():
            return redirect('doctor:login')

        clinic_name = request.POST.get('clinic_name', '').strip()
        if not clinic_name:
            messages.error(request, 'Clinic name is required.')
            return render(request, 'setup/clinic_info.html', {'prefill': request.POST})

        # Step 1 ka data session mein rakh do
        request.session['setup_clinic'] = {
            'clinic_name':  clinic_name,
            'tagline':      request.POST.get('tagline', '').strip(),
            'address':      request.POST.get('address', '').strip(),
            'city':         request.POST.get('city', '').strip(),
            'state':        request.POST.get('state', '').strip(),
            'pincode':      request.POST.get('pincode', '').strip(),
            'phone':        request.POST.get('phone', '').strip(),
            'email':        request.POST.get('email', '').strip(),
        }
        return redirect('clinic:setup_owner')


class SetupOwnerView(View):
    """
    Step 2 — Clinic owner ka account banata hai.
    Session se Step 1 ka data nikaal ke ClinicSettings + User + InnerMember
    ek atomic transaction mein create karta hai, phir auto-login karta hai.
    """

    def _already_setup(self):
        return InnerMember.objects.filter(is_owner=True).exists()

    def get(self, request):
        if self._already_setup():
            return redirect('doctor:login')
        # If step 1 was skipped, redirect back
        if 'setup_clinic' not in request.session:
            return redirect('clinic:setup_clinic')
        clinic_data = request.session.get('setup_clinic', {})
        return render(request, 'setup/owner_info.html', {
            'prefill': {},
            'clinic_data': clinic_data,
        })

    def post(self, request):
        if self._already_setup():
            return redirect('doctor:login')
        if 'setup_clinic' not in request.session:
            return redirect('clinic:setup_clinic')
        clinic_data = request.session.get('setup_clinic', {})

        # ── Validate ──────────────────────────────────────────────────────
        first_name   = request.POST.get('first_name', '').strip()
        last_name    = request.POST.get('last_name', '').strip()
        username     = request.POST.get('username', '').strip()
        password     = request.POST.get('password', '')
        password2    = request.POST.get('password2', '')
        doctor_name  = request.POST.get('doctor_name', '').strip()
        specialization = request.POST.get('specialization', '').strip()
        qualification  = request.POST.get('qualification', '').strip()
        registration_no = request.POST.get('registration_no', '').strip()

        errors = {}
        if not username:
            errors['username'] = 'Username is required.'
        elif User.objects.filter(username=username).exists():
            errors['username'] = 'This username is already taken.'
        if len(password) < 8:
            errors['password'] = 'Password must be at least 8 characters.'
        elif password != password2:
            errors['password2'] = 'Passwords do not match.'

        if errors:
            return render(request, 'setup/owner_info.html', {
                'prefill': request.POST,
                'errors': errors,
                'clinic_data': clinic_data,
            })

        try:
            with transaction.atomic():
                # 1. ClinicSettings
                clinic = ClinicSettings.get()
                clinic.clinic_name    = clinic_data['clinic_name']
                clinic.tagline        = clinic_data.get('tagline', '')
                clinic.address        = clinic_data.get('address', '')
                clinic.city           = clinic_data.get('city', '')
                clinic.state          = clinic_data.get('state', '')
                clinic.pincode        = clinic_data.get('pincode', '')
                clinic.phone          = clinic_data.get('phone', '')
                clinic.email          = clinic_data.get('email', '')
                clinic.doctor_name    = doctor_name
                clinic.specialization = specialization
                clinic.qualification  = qualification
                clinic.registration_no = registration_no
                clinic.save()

                # 2. User
                user = User.objects.create_user(
                    username=username,
                    password=password,
                    first_name=first_name,
                    last_name=last_name,
                    email=clinic_data.get('email', ''),
                )

                # 3. InnerMember — owner
                InnerMember.objects.create(
                    user=user,
                    role='doctor',
                    is_owner=True,
                )

        except Exception as e:
            messages.error(request, f'Setup error: {e}')
            return render(request, 'setup/owner_info.html', {
                'prefill': request.POST,
                'errors': {},
                'clinic_data': clinic_data,
            })

        # ── Cleanup session & auto-login ───────────────────────────────────
        del request.session['setup_clinic']
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        staff_invite(user)
        messages.success(request, f'Welcome, Dr. {first_name}! Your clinic has been set up. 🎉')
        return redirect('doctor:dashboard')
