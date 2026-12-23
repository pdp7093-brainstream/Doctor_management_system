from django.conf import settings

from doctor.models import InnerMember
from .models import ClinicSettings


def clinic_settings(request):
    context = {
        'clinic': ClinicSettings.get(),
        'patient_cancel_hours': settings.PATIENT_CANCEL_CUTOFF_HOURS,
    }
    context.update(staff_identity(request))
    return context


def staff_identity(request):
    """Expose the signed-in staff member's own name, role label and photo."""
    if not request.user.is_authenticated:
        return {}

    member = InnerMember.objects.filter(user=request.user).first()
    if not member:
        return {}

    role_label = 'Front Desk' if member.role == 'biller' else 'Doctor'
    return {
        'staff_display_name': request.user.get_full_name() or request.user.username,
        'staff_role_label': role_label,
        'staff_profile_picture': member.profile_picture,
    }
