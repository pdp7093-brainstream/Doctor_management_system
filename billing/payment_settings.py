from io import BytesIO
from urllib.parse import quote, urlencode

import qrcode
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from qrcode.image.svg import SvgPathImage

from .models import PaymentSettings


def can_manage_payments(user):
    return user.is_superuser or getattr(getattr(user, 'innermember', None), 'role', None) == 'doctor'


class PaymentForm(forms.ModelForm):
    class Meta:
        model = PaymentSettings
        fields = ('upi_id', 'payee_name', 'accept_cash', 'accept_upi', 'qr_image')
        widgets = {
            'upi_id': forms.TextInput(attrs={'class': 'form-control', 'autocapitalize': 'off', 'spellcheck': 'false'}),
            'payee_name': forms.TextInput(attrs={'class': 'form-control'}),
            'accept_cash': forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}),
            'accept_upi': forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}),
            'qr_image': forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': 'image/png,image/jpeg,image/webp'}),
        }


def upi_uri(upi_id, payee_name, *, bill=None):
    params = {'pa': upi_id, 'pn': payee_name}
    if bill is not None:
        params['am'] = f'{bill.total:.2f}'
    params['cu'] = 'INR'
    if bill is not None:
        params['tn'] = bill.bill_number
    return 'upi://pay?' + urlencode(params, quote_via=quote)


def qr_svg(upi_id, payee_name, *, bill=None):
    image = qrcode.make(upi_uri(upi_id, payee_name, bill=bill), image_factory=SvgPathImage)
    output = BytesIO()
    image.save(output)
    return output.getvalue()


@login_required(login_url='doctor:login')
@never_cache
@require_http_methods(['GET', 'POST'])
def payment_settings(request):
    if not can_manage_payments(request.user):
        return HttpResponseForbidden()
    settings = PaymentSettings.get()
    if request.method == 'POST':
        form = PaymentForm(request.POST, request.FILES, instance=settings)
        valid = form.is_valid()
        if request.POST.get('preview'):
            if not valid or not settings.upi_id:
                return HttpResponse(status=400)
            return HttpResponse(qr_svg(settings.upi_id, settings.payee_name), content_type='image/svg+xml')
        if valid:
            form.save()
            messages.success(request, 'Payment settings saved.')
            return redirect(reverse('panel_settings', query={'tab': 'payment'}))
    else:
        form = PaymentForm(instance=settings)
    return render(request, 'billing/payment_settings.html', {'form': form, 'tab': 'payment'})
