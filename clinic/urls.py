from django.urls import path
from .views import panel_settings, SetupClinicView, SetupOwnerView

app_name = 'clinic'

urlpatterns = [
    path('settings/', panel_settings, {'legacy_tab': 'clinic'}, name='settings'),
    path('setup/clinic-info/', SetupClinicView.as_view(), name='setup_clinic'),
    path('setup/owner-info/', SetupOwnerView.as_view(), name='setup_owner'),
]