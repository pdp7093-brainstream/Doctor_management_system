from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from doctor.decorators import role_required
from .models import Notification

panel_only = role_required(('doctor', 'biller'))


def active(request):
    return Notification.objects.active().filter(recipient=request.user)


@panel_only
@never_cache
@require_GET
def inbox(request):
    items = active(request)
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
    items = active(request)
    return JsonResponse({
        'unread_count': items.unread().count(),
        'items': [{
            'id': item.pk, 'kind': item.kind, 'title': item.title,
            'body': item.body[:100], 'unread': item.read_at is None,
            'created_at': item.created_at, 'url': item.url,
            'read_url': reverse('notifications:read', args=[item.pk]),
        } for item in items[:5]],
    })


@panel_only
@require_POST
def read(request, pk):
    item = get_object_or_404(active(request), pk=pk)
    if not item.read_at:
        active(request).filter(pk=pk, read_at=None).update(read_at=timezone.now())
    return JsonResponse({'url': item.url})


@panel_only
@require_POST
def mark_all_read(request):
    active(request).unread().update(read_at=timezone.now())
    return JsonResponse({'ok': True})


@panel_only
@require_POST
def clear_all(request):
    active(request).filter(is_important=False).update(cleared_at=timezone.now())
    return JsonResponse({'ok': True})
