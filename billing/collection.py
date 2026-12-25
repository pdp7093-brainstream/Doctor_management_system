from base64 import b64encode
from decimal import Decimal

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone

from doctor.hashid import encode_id
from .payment_settings import qr_svg


CHARGES = ('gst_percent', 'consultation_gst_percent', 'consultation_fee', 'discount')
SALT = 'billing.collect'


def review_payment(request, bill, settings):
    """Price the proposed changes without writing them if the cashier cancels."""
    for key in CHARGES:
        field = bill._meta.get_field(key)
        value = field.clean(request.POST.get(key, getattr(bill, key)), bill)
        if value < 0:
            raise ValidationError('Amounts cannot be negative.')
        setattr(bill, key, value)
    if bill.net_subtotal < 0:
        raise ValidationError('Discount cannot exceed the charges.')
    bill.calculate_totals()
    bill._meta.get_field('total').clean(bill.total, bill)
    amount = f'{bill.total:.2f}'
    upi = settings.accept_upi and settings.upi_id and settings.payee_name
    quote = signing.dumps({
        'bill': bill.pk, 'user': request.user.pk, 'version': bill.updated_at.isoformat(),
        'charges': {key: str(getattr(bill, key)) for key in CHARGES},
        'amount': amount, 'payee': [settings.upi_id, settings.payee_name] if upi else None,
    }, salt=SALT)
    qr = ''
    if upi:
        svg = qr_svg(settings.upi_id, settings.payee_name, bill=bill)
        qr = 'data:image/svg+xml;base64,' + b64encode(svg).decode('ascii')
    return JsonResponse({'amount': amount, 'quote': quote, 'qr': qr, 'upi_id': settings.upi_id if upi else ''})


def collect_payment(request, bill, settings):
    """The caller locks the unpaid bill until this transaction commits."""
    try:
        quote = signing.loads(request.POST.get('quote', ''), salt=SALT, max_age=1800)
    except signing.BadSignature:
        raise ValidationError('Reopen Collect Payment to confirm the current total.')
    if (quote['bill'] != bill.pk or quote['user'] != request.user.pk
            or quote['version'] != bill.updated_at.isoformat()):
        raise ValidationError('The bill changed. Reload it before collecting payment.')
    for key, value in quote['charges'].items():
        setattr(bill, key, Decimal(value))
    bill.calculate_totals()
    if bill.total != Decimal(quote['amount']):
        raise ValidationError('The total changed. Review the bill again.')

    method = request.POST.get('payment_method')
    if method not in dict(settings.methods()):
        raise ValidationError('Select an enabled payment method.')
    if method == 'upi':
        if not settings.upi_id or quote['payee'] != [settings.upi_id, settings.payee_name]:
            raise ValidationError('Check the UPI settings and reopen Collect Payment.')
        bill.payment_ref = forms.CharField(required=False, max_length=100).clean(request.POST.get('payment_ref'))
    else:
        received = forms.DecimalField(required=False, min_value=0, max_digits=12, decimal_places=2).clean(
            request.POST.get('amount_received')
        )
        if received is not None and received < bill.total:
            raise ValidationError('Amount received is less than the bill total.')
        bill.payment_ref = ''

    if request.user.innermember.role == 'doctor' and 'notes' in request.POST:
        bill.notes = request.POST['notes'].strip()
    bill.payment_method = method
    bill.payment_status = 'paid'
    bill.paid_at = timezone.now()
    bill.collected_by = request.user
    bill.save()
    url = reverse('billing:bill_detail', args=[encode_id(bill.visit_id)], query={'bill_id': encode_id(bill.pk)})
    return JsonResponse({'url': url})
