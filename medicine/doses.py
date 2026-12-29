"""Dose quantities and conversions in the clinic's specified units."""
import re
from decimal import Decimal, ROUND_CEILING
from django.urls import reverse
from doctor.hashid import encode_id

PACK_UNITS = ('tab', 'cap', 'ml', 'g', 'drop')
UNITS = ('tab', 'cap', 'tsp', 'ml', 'g', 'mg', 'ratti', 'masha', 'drop', 'apply')
UNIT_CHOICES = [(u, u) for u in UNITS]
PACK_CHOICES = [(u, u) for u in PACK_UNITS]
BASE = {unit: (unit, Decimal(1)) for unit in PACK_UNITS}
BASE.update({
    'tsp': ('ml', Decimal('5')),
    'ratti': ('g', Decimal('0.1215')),
    'masha': ('g', Decimal('0.972')),
    'mg': ('g', Decimal('0.001')),
})
FRACTIONS = {'¼': Decimal('.25'), '½': Decimal('.5'), '¾': Decimal('.75')}


def amount(raw):
    value = str(raw).strip()
    if re.fullmatch(r'[0-9]{0,6}[¼½¾]', value):
        return Decimal(value[:-1] or '0') + FRACTIONS[value[-1]]
    if not re.fullmatch(r'(?:[0-9]{1,6}(?:\.[0-9]{0,6})?|\.[0-9]{1,6})', value):
        raise ValueError('Enter a non-negative dose with up to six decimal places.')
    return Decimal(value)


def number(value):
    text = format(Decimal(value), 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def fraction(value):
    whole = int(value)
    for symbol, part in FRACTIONS.items():
        if value - whole == part:
            return (str(whole) if whole else '') + symbol
    return number(value)


def convert(value, unit, pack_unit):
    base, factor = BASE.get(unit, (None, None))
    if base is None or base != pack_unit:
        return None
    return Decimal(str(value)) * factor


def pack_quantity(slots, days, unit, pack_size, pack_unit, manual=False):
    if manual or not pack_size or unit == 'apply':
        return None
    total = convert(sum(slots) * days, unit, pack_unit)
    if total is None:
        return None
    return int((total / Decimal(str(pack_size))).to_integral_value(rounding=ROUND_CEILING))


# One layout for server-rendered doses and unsaved rows in the editor.
DOSE_FORMAT = '{0} – {1} – {2} – {3} {4}'
DOSE_TIMES = 'M – A – E – N (Morning – Afternoon – Evening – Night)'
ML_FORMAT = '{0} · {1} · {2} · {3} ml · {4} ml/day'


def dose_label(slots, unit):
    if unit == 'apply':
        return 'Apply externally'
    return DOSE_FORMAT.format(*map(fraction, slots), unit or '').rstrip()


def dose_title(slots, unit):
    if unit == 'apply':
        return ''
    if unit not in ('tsp', 'ml'):
        return DOSE_TIMES
    volumes = [convert(value, unit, 'ml') for value in slots]
    return DOSE_TIMES + '\n' + ML_FORMAT.format(*map(number, volumes), number(sum(volumes)))


def editor_dose_format():
    """Pass the same patterns and conversions to the editor without a round trip."""
    return {
        'label': DOSE_FORMAT,
        'external': dose_label((), 'apply'),
        'times': DOSE_TIMES,
        'volumes': ML_FORMAT,
        'mlFactors': {unit: number(factor) for unit, (base, factor) in BASE.items() if base == 'ml'},
        'fractions': {number(part): symbol for symbol, part in FRACTIONS.items()},
    }


def quantity_label(qty, size, unit):
    if qty is None:
        return '—'
    if not size or not unit:
        return str(qty)
    if size == 1:
        return f'{qty} {unit}'
    return f'{qty} × {number(size)} {unit}'


def dose_config(variant):
    kind = variant.medicine.medicine_type
    allowed = kind.allowed_units if kind else []
    return {
        'default': kind.default_unit if kind else '',
        'units': allowed or list(UNITS),
        'steps': [number(amount(s)) for s in kind.quick_steps.split(',') if s] if kind else [],
        'size': number(variant.pack_size) if variant.pack_size else '',
        'pack': variant.pack_unit,
        'pack_name': variant.pack_name,
        'pack_plural': variant.pack_plural,
        'edit_url': reverse('medicine:edit_medicine', args=[encode_id(variant.medicine_id)]),
        'manual': bool(kind and kind.manual_quantity),
        'factors': {u: number(f) for u, (base, f) in BASE.items() if base == variant.pack_unit},
    }
