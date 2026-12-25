from django.core.exceptions import ValidationError
from django.db.models.functions import Trim

from accounts.models import FamilyMember, Patient
from clinic.models import ClinicSettings


def validate_case_number(value, person=None, *, required=False):
    """Call inside the transaction that writes the number."""
    number = (value or '').strip()
    if not number:
        if required:
            raise ValidationError('Case No. is required.')
        return None
    if len(number) > 50:
        raise ValidationError('Case No. must be at most 50 characters.')

    # A unique column protects one table only. Serialize manual assignments
    # across both tables on the clinic singleton until the write commits.
    ClinicSettings.objects.select_for_update().get_or_create(pk=1)
    for model in (Patient, FamilyMember):
        matches = model.objects.alias(trimmed=Trim('case_no')).filter(trimmed__iexact=number)
        if isinstance(person, model):
            matches = matches.exclude(pk=person.pk)
        if model is Patient:
            matches = matches.select_related('user')
        owner = matches.first()
        if owner:
            name = owner.name if model is FamilyMember else owner.user.get_full_name() or owner.user.username
            raise ValidationError(f'Case No. {number} is already used by {name}')
    return number
