"""Browser-local paper defaults, isolated by signed-in staff account."""


def cookie_name(user):
    return f'clinic_paper_{user.pk}'


def paper_defaults(request):
    return set(request.COOKIES.get(cookie_name(request.user), '').split(','))
