"""Browser-local paper defaults, isolated by signed-in staff account."""


def cookie_name(user):
    return f'clinic_paper_{user.pk}'


def paper_defaults(request):
    return set(request.COOKIES.get(cookie_name(request.user), '').split(','))


def print_offsets(request):
    result = {}
    for axis in ('x', 'y'):
        try:
            value = float(request.COOKIES.get(f'clinic_print_offset_{axis}_{request.user.pk}', '0'))
            if not -10 <= value <= 10:
                value = 0
        except (TypeError, ValueError):
            value = 0
        result[axis] = f'{value:g}'
    for axis in ('x', 'y'):
        try:
            value = float(request.COOKIES.get(f'clinic_print_back_offset_{axis}_{request.user.pk}', '0'))
            if not -10 <= value <= 10:
                value = 0
        except (TypeError, ValueError):
            value = 0
        result[f'back_{axis}'] = f'{value:g}'
    return result


DEFAULT_BACK_TOP_MM = 12.0
DEFAULT_BACK_BOTTOM_MM = 285.0
DEFAULT_BACK_SIDE_MM = 11.0


def case_file_back_settings(request):
    def _read_mm(key, default, lo, hi):
        try:
            value = float(request.COOKIES.get(f'clinic_cf_back_{key}_{request.user.pk}', str(default)))
            if not lo <= value <= hi:
                return default
            return value
        except (TypeError, ValueError):
            return default

    top_mm = _read_mm('top', DEFAULT_BACK_TOP_MM, 0, 100)
    bottom_mm = _read_mm('bottom', DEFAULT_BACK_BOTTOM_MM, 150, 297)
    if bottom_mm <= top_mm + 20:
        top_mm, bottom_mm = DEFAULT_BACK_TOP_MM, DEFAULT_BACK_BOTTOM_MM
    side_mm = _read_mm('side', DEFAULT_BACK_SIDE_MM, 0, 40)
    footer = request.COOKIES.get(f'clinic_cf_back_footer_{request.user.pk}', '0') == '1'
    flip = request.COOKIES.get(f'clinic_cf_back_flip_{request.user.pk}', 'down-top')
    if flip not in {'down-top', 'down-bottom', 'up-top', 'up-bottom'}:
        flip = 'down-top'
    return {
        'top_mm': top_mm,
        'bottom_mm': bottom_mm,
        'side_mm': side_mm,
        'footer': footer,
        'flip': flip,
    }
