from django.urls import path
from django.views.generic import RedirectView
from django.urls import include
from . import views
from clinic.views import panel_settings
from .views import *
from medicine.views import *

app_name = 'doctor'

urlpatterns = [
    path('', RedirectView.as_view(pattern_name='doctor:dashboard', permanent=False), name='doctor_root'),
    path('login/', views.login_view, name='login'),
    path('register/', views.register_view, name='register'),
    path('staff/approve/<int:member_id>/', views.approve_doctor, name='approve_doctor'),
    path('staff/reject/<int:member_id>/', views.reject_doctor, name='reject_doctor'),
    path('forgot-password/', views.forgot_password, name='forgot_password'),
    path('logout/', views.logout_view, name='logout'),
    path('profile/', views.my_profile, name='my_profile'),
    path('dashboard/',DashboardView.as_view(),name='dashboard'),
    path('manage-patients/',views.manage_patients,name='manage_patients'),

    path('add-patient/', views.add_patient, name='add_patient'),
    path('patients/import/', views.import_patients, name='import_patients'),
    path('patients/import/sample/', views.import_patients_sample, name='import_patients_sample'),
    path('patients/import/skipped/', views.import_patients_skipped, name='import_patients_skipped'),
    path('patient/<str:type>/<str:hid>/', views.view_patient_dynamic, name='view_patient'),
    path('patients/<str:hid>/edit/', views.edit_patient, name='edit_patient'),
    path('patients/<str:person_type>/<str:hid>/case-no/', views.update_case_no, name='update_case_no'),
    path('patients/<str:hid>/send-login-invite/', views.send_patient_invite, name='send_patient_invite'),
    path('patients/<str:hid>/delete/', views.delete_patient, name='delete_patient'),
    path('family/edit/<str:hid>/', views.edit_family, name='edit_family'),
    path('family/delete/<str:hid>/', views.delete_family, name='delete_family'),
    
    path('billing/',views.billing,name='billing'),
    path('appointment/cancel/<str:hid>/', views.cancel_appointment, name='cancel_appointment'),

    path('staff/',views.staff_view,name='staff'), 
    path('staff/add/',views.add_staff,name='add_staff'),
    path('staff/edit/<int:member_id>/',views.edit_staff,name='edit_staff'),
    path('staff/delete/<int:member_id>/',views.delete_staff,name='delete_staff'),
    path('staff/reset-password/<int:member_id>/', views.reset_staff_password, name='reset_staff_password'),

    path("leaves/", views.manage_leaves, name="manage_leaves"),
    path("leaves/appointment-preview/", views.leave_appointment_preview, name="leave_appointment_preview"),
    path("leaves/<int:pk>/delete/", views.delete_leave, name="delete_leave"),

    path('settings/', panel_settings, {'legacy_tab': 'clinic'}, name='settings'),
    path('old-data/', views.old_data_upload, name='old_data_upload'),
    path('old-data/delete/<str:hid>/', views.delete_old_document, name='delete_old_document'),

    path('feedback/', views.feedback_list, name='feedback_list'),
    path('feedback/bulk-delete/', views.bulk_delete_feedback, name='bulk_delete_feedback'),
    path('feedback/<int:pk>/delete/', views.delete_feedback, name='delete_feedback'),
    path('therapies/', include(('therapy.urls', 'therapy'), namespace='therapy')),
    path('help/', views.help_center, name='help_center'),
    path('help/drawer/', views.help_drawer, name='help_drawer'),
    path('help/<slug:key>/', views.help_article, name='help_article'),

]
