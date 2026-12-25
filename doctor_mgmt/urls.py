"""
URL configuration for doctor_mgmt project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.views.static import serve
from .views import protected_media
from clinic.views import panel_settings

def service_worker(request):
    response = serve(request, 'service-worker.js', document_root=settings.STATICFILES_DIRS[0])
    response['Service-Worker-Allowed'] = '/'
    return response

urlpatterns = [
    path('admin/', admin.site.urls),
    path('service-worker.js', service_worker),
    re_path(r'^static/(?:.*/)?service-worker\.js$', service_worker),
    path('settings/', panel_settings, name='panel_settings'),
    path('',include('accounts.urls')),
    path('notifications/', include('notifications.urls')),
    path('doctor/', include(('doctor.urls', 'doctor'), namespace='doctor')),
    path('appointment/', include(('appointment.urls', 'appointment'), namespace='appointment')),
    path('medicine/', include(('medicine.urls', 'medicine'), namespace='medicine')),
    path('billing/', include(('billing.urls', 'billing'), namespace='billing')),
    path('clinic/', include(('clinic.urls', 'clinic'), namespace='clinic')),
    path('expenses/', include(('expenses.urls', 'expenses'), namespace='expenses')),
    path('reports/', include('reports_archive.urls', namespace='reports_archive')),
    path('case-files/', include(('doctor.case_file_urls', 'case_files'), namespace='case_files')),

    # Serve static & media files (works with both DEBUG=True and DEBUG=False)
    re_path(r'^static/(?P<path>.*)$', serve, {'document_root': settings.STATICFILES_DIRS[0]}),
    re_path(r'^media/(?P<path>.*)$', protected_media),
]

# Custom error handlers — prevents Django from exposing URL patterns
handler404 = 'doctor_mgmt.views.custom_404'
handler500 = 'doctor_mgmt.views.custom_500'
handler403 = 'doctor_mgmt.views.custom_403'
