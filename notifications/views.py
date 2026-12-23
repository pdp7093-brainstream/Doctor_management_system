from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from appointment.models import Appointment
from doctor.decorators import role_required
from .models import Notification

panel_only = role_required(('doctor', 'biller'))


def visible(request):
    return Notification.objects.visible().filter(recipient=request.user)


@panel_only
@never_cache
@require_GET
def inbox(request):
    items = visible(request)
    tab = request.GET.get('tab', 'all')
    if tab == 'unread':
        items = items.unread()
    elif tab == 'important':
        items = items.filter(is_important=True)
    else:
        tab = 'all'
    return render(request, 'notifications/inbox.html', {
        'tab': tab, 'page_obj': Paginator(items, 10).get_page(request.GET.get('page')),
    })


@panel_only
@never_cache
@require_GET
def feed(request):
    items = visible(request)
    return JsonResponse({
        'unread_count': items.unread().count(),
        'items': [{
            'id': item.pk, 'kind': item.kind, 'title': item.title,
            'body': item.body[:100], 'unread': not item.read_at and not item.resolved_at,
            'handled': item.handled_label,
            'created_at': item.created_at, 'url': item.url,
            'read_url': reverse('notifications:read', args=[item.pk]),
        } for item in items[:5]],
    })


@panel_only
@require_POST
def read(request, pk):
    item = get_object_or_404(visible(request), pk=pk)
    if not item.read_at:
        visible(request).filter(pk=pk, read_at=None).update(read_at=timezone.now())
    appointment = None
    if item.appointment_id:
        appointment = Appointment.visible_to_staff(request.user.innermember).filter(pk=item.appointment_id).first()
    detail = render_to_string('notifications/_detail.html', {
        'item': item, 'appointment': appointment,
        'status': appointment.staff_status if appointment else None,
    }, request=request)
    return JsonResponse({
        'url': item.url, 'detail': detail, 'handled': item.handled_label,
        'unread_count': visible(request).unread().count(),
    })


@panel_only
@require_POST
def mark_all_read(request):
    visible(request).unread().update(read_at=timezone.now())
    return JsonResponse({'ok': True})


@panel_only
@require_POST
def clear_all(request):
    visible(request).filter(is_important=False).update(cleared_at=timezone.now())
    return JsonResponse({'ok': True})
