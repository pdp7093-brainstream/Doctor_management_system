from django import forms

from . import doses


class DoseSettingsForm(forms.Form):
    default_unit = forms.ChoiceField(choices=doses.UNIT_CHOICES)
    allowed_units = forms.MultipleChoiceField(choices=doses.UNIT_CHOICES, required=False)
    quick_steps = forms.CharField(required=False, max_length=100)
    manual_quantity = forms.BooleanField(required=False)

    def clean_quick_steps(self):
        raw = self.cleaned_data['quick_steps']
        if not raw:
            return ''
        try:
            steps = [doses.amount(s) for s in raw.split(',')]
        except ValueError as exc:
            raise forms.ValidationError('Enter comma-separated positive dose steps.') from exc
        result = ','.join(doses.number(s) for s in dict.fromkeys(steps))
        if not all(steps) or len(result) > 100:
            raise forms.ValidationError('Use positive steps within 100 characters.')
        return result

    def clean(self):
        data = super().clean()
        if 'default_unit' in data and 'allowed_units' in data:
            data['allowed_units'] = list(dict.fromkeys([data['default_unit'], *data['allowed_units']]))
        return data


class PackValidationError(ValueError):
    def __init__(self, index, field, message):
        super().__init__(message)
        self.index = index
        self.field = field


def pack_values(post, count):
    sizes = post.getlist('pack_size[]')
    units = post.getlist('pack_unit[]')
    if not sizes and not units:
        return [{} for _ in range(count)]
    if len(sizes) != count or len(units) != count:
        index = min(len(sizes), len(units), max(count - 1, 0))
        field = 'pack_size' if len(sizes) != count else 'pack_unit'
        raise PackValidationError(index, field, 'Complete the pack fields for every variant.')
    values = []
    for index, (size, unit) in enumerate(zip(sizes, units)):
        if not size and not unit:
            values.append({'pack_size': None, 'pack_unit': ''})
            continue
        if not size:
            raise PackValidationError(index, 'pack_size', 'Enter a positive pack size.')
        try:
            value = doses.amount(size)
        except ValueError as exc:
            raise PackValidationError(index, 'pack_size', 'Enter a positive pack size.') from exc
        if not value:
            raise PackValidationError(index, 'pack_size', 'Enter a positive pack size.')
        if unit not in doses.PACK_UNITS:
            raise PackValidationError(index, 'pack_unit', 'Choose a pack unit or leave both pack fields blank.')
        values.append({'pack_size': value, 'pack_unit': unit})
    return values
