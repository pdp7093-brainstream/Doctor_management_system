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


class RestockForm(forms.Form):
    quantity = forms.IntegerField(label='Quantity received', min_value=1, max_value=2147483647)
    cost_price = forms.DecimalField(label='Cost price', min_value=0, max_digits=8, decimal_places=2, required=False)
    batch_no = forms.CharField(label='Batch no.', max_length=100, required=False)
    expiry_date = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    vendor = forms.ModelChoiceField(queryset=None, required=False, empty_label='No vendor selected')
    expected_stock = forms.IntegerField(required=False, widget=forms.HiddenInput)

    def __init__(self, variant, *args, **kwargs):
        from .models import Vendor

        self.variant = variant
        super().__init__(*args, initial={'cost_price': variant.cost_price, 'expected_stock': variant.stock}, **kwargs)
        self.fields['vendor'].queryset = Vendor.objects.order_by('name')
        self.fields['cost_price'].widget.attrs['step'] = '0.01'
        for key, field in self.fields.items():
            field.widget.attrs['class'] = 'form-select' if key == 'vendor' else 'form-control'

    def clean(self):
        data = super().clean()
        if data.get('expected_stock') not in (None, self.variant.stock):
            raise forms.ValidationError('Stock changed. Close and reopen Restock before saving.')
        quantity = data.get('quantity')
        if data.get('cost_price') is None:
            data['cost_price'] = self.variant.cost_price
        if quantity and (quantity + self.variant.stock > 2147483647 or quantity * data['cost_price'] >= 10**10):
            self.add_error('quantity', 'The receipt exceeds the stock or purchase limit.')
        return data
