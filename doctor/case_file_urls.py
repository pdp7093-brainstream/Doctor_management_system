from django.urls import path
from . import case_file_views

app_name = 'case_files'

urlpatterns = [
    path('', case_file_views.case_file_list, name='list'),
    path('<str:hid>/', case_file_views.case_file_builder, name='builder'),
    path('<str:hid>/page/<int:page_number>/print/', case_file_views.case_file_print, name='print_page'),
    path('<str:hid>/print-all/', case_file_views.case_file_print, name='print_all'),
    path('<str:hid>/visits/', case_file_views.case_file_visits, name='visits'),
    path('<str:hid>/boxes/', case_file_views.case_file_boxes, name='boxes'),
    path('<str:hid>/save/', case_file_views.case_file_save, name='save'),
    path('<str:hid>/page/<int:page_number>/unlock/', case_file_views.case_file_unlock, name='unlock'),
]
