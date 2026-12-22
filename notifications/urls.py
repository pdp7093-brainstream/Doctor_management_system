from django.urls import path

from . import views

app_name = 'notifications'
urlpatterns = [
    path('', views.inbox, name='inbox'),
    path('feed/', views.feed, name='feed'),
    path('<int:pk>/read/', views.read, name='read'),
    path('mark-all-read/', views.mark_all_read, name='mark_all_read'),
    path('clear-all/', views.clear_all, name='clear_all'),
]
