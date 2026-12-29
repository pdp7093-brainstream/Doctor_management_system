from django import forms

from . import doses
from .models import Medicine, MedicineType, MedicineVariant, Vendor


class VendorForm(forms.ModelForm):
    class Meta:
        model = Vendor
        fields = ("name", "phone", "email", "gstin", "drug_license_no", "address")
        error_messages = {"gstin": {"unique": "Another vendor already uses this GSTIN."}}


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


class MedicineForm(forms.ModelForm):
    class Meta:
        model = Medicine
        fields = ("name", "medicine_type")
        labels = {"medicine_type": "Type"}
        widgets = {"name": forms.TextInput(attrs={"class": "form-control patient-input"}),
                   "medicine_type": forms.Select(attrs={"class": "form-select patient-input"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        types = MedicineType.objects.filter(is_active=True)
        if self.instance.medicine_type_id:
            types |= MedicineType.objects.filter(pk=self.instance.medicine_type_id)
        self.fields["medicine_type"].queryset = types
        self.fields["medicine_type"].required = True
        self.fields["medicine_type"].empty_label = "Choose a type"
        self.fields["medicine_type"].error_messages["required"] = "Choose the medicine type."
        self.fields["name"].widget.attrs["placeholder"] = "e.g. Ashwagandha"
        self.fields["name"].error_messages["required"] = "Enter the medicine name."


class InventoryForm(forms.ModelForm):
    class Meta:
        model = MedicineVariant
        fields = ("power", "unit", "cost_price", "selling_price", "free_sample", "pack_size",
                  "pack_unit", "stock", "low_stock_alert", "mfg_date", "exp_date")
        labels = {"power": "Strength (optional)", "free_sample": "Free / sample",
                  "stock": "Stock (packs)", "mfg_date": "Mfg date", "exp_date": "Exp date"}
        widgets = {
            "power": forms.TextInput(attrs={"placeholder": "e.g. 650mg"}),
            "pack_size": forms.NumberInput(attrs={"aria-label": "Pack size", "placeholder": "e.g. 10"}),
            "pack_unit": forms.Select(attrs={"aria-label": "Pack unit"}),
            "mfg_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "exp_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.widget.attrs["class"] = {
                "free_sample": "form-check-input", "pack_unit": "form-select patient-input",
                "unit": "form-select patient-input",
            }.get(name, "form-control patient-input")
        containers = [(name, name.title()) for name in MedicineVariant.PACK_NAMES]
        units = [(key, key) for key in ("ml", "tab", "cap", "g")]
        if self.instance.pk and self.instance.unit not in MedicineVariant.PACK_NAMES:
            containers.append((self.instance.unit, "Pack"))
        if self.instance.pack_unit == "drop":
            units.append(("drop", "drop"))
        self.fields["unit"].choices = containers
        self.fields["unit"].required = False
        self.fields["pack_unit"].choices = [("", "Unit"), *units]
        if self.instance.pk:
            for name in ("pack_size", "stock", "low_stock_alert", "cost_price", "selling_price"):
                value = getattr(self.instance, name)
                if value is not None:
                    self.initial[name] = doses.number(value)
        if not self.instance.pk:
            self.initial.update(unit="bottle", selling_price=None)
        for field, example in {"stock": "20", "low_stock_alert": "10", "pack_size": "200",
                               "cost_price": "80.00", "selling_price": "100.00"}.items():
            self.fields[field].widget.attrs["placeholder"] = "e.g. " + example
        for field, hint in {"cost_price": "Enter the buying price.", "selling_price": "Enter the selling price.",
                            "stock": "Enter the stock, or 0 if none.", "low_stock_alert": "Enter an alert level."}.items():
            self.fields[field].error_messages["required"] = hint
        if self.instance.pk and self.instance.selling_price < self.instance.cost_price:
            self.initial["free_sample"] = True

    def clean(self):
        data = super().clean()
        if "unit" in data and not data["unit"]:
            data["unit"] = self.initial["unit"]
        cost, price = data.get("cost_price"), data.get("selling_price")
        if cost is not None and cost < 0:
            self.add_error("cost_price", "Buying price cannot be below ₹0.")
        if price is not None and (price <= 0 or (cost and price < cost and not data.get("free_sample"))):
            self.add_error("selling_price", "Enter a positive price. For a price below buying cost, turn on Free / sample.")
        if bool(data.get("pack_size")) != bool(data.get("pack_unit")):
            if data.get("pack_size"):
                self.add_error("pack_unit", "Choose a unit, such as ml.")
            elif "pack_size" not in self.errors:
                self.add_error("pack_size", "Enter how much one pack contains.")
        if data.get("exp_date") and data.get("mfg_date") and data["exp_date"] < data["mfg_date"]:
            self.add_error("exp_date", "Expiry cannot precede manufacture.")
        return data


class RestockForm(forms.Form):
    quantity = forms.IntegerField(label='Quantity received', min_value=1, max_value=2147483647)
    cost_price = forms.DecimalField(label='Cost price', min_value=0, max_digits=8, decimal_places=2, required=False)
    batch_no = forms.CharField(label='Batch no.', max_length=100, required=False)
    expiry_date = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    vendor = forms.ModelChoiceField(queryset=None, required=False, empty_label='No vendor selected')
    expected_stock = forms.DecimalField(required=False, widget=forms.HiddenInput)

    def __init__(self, variant, *args, **kwargs):
        self.variant = variant
        super().__init__(*args, initial={'cost_price': variant.cost_price, 'expected_stock': variant.stock}, **kwargs)
        self.fields['vendor'].queryset = Vendor.objects.order_by('name')
        self.fields['quantity'].widget.attrs['placeholder'] = 'e.g. 5'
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
