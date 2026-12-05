"""
URL configuration for project project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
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
from django.contrib.auth import views as auth_views
from django.urls import path

from app import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', views.dashboard, name='dashboard'),
    path('login/', views.sign_in, name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('queue/', views.live_queue, name='live_queue'),
    path('queue/<int:queue_id>/call-next/', views.call_next, name='call_next'),
    path('tokens/<int:token_id>/<str:action>/', views.token_action, name='token_action'),
    path('join/', views.patient_portal, name='join_queue'),
    path('join/token/', views.join_token, name='join_token'),
    path('appointments/', views.staff_appointments, name='staff_appointments'),
    path('appointments/book/', views.book_appointment, name='book_appointment'),
    path('appointments/<uuid:public_id>/', views.manage_appointment, name='manage_appointment'),
    path('track/<uuid:public_id>/', views.track_token, name='track_token'),
    path('track/<uuid:public_id>/cancel/', views.cancel_token, name='cancel_token'),
    path('services/', views.service_management, name='services'),
    path('branches/', views.branch_management, name='branches'),
    path('organizations/', views.organization_management, name='organizations'),
    path('team/', views.team_management, name='team'),
    path('display/<int:branch_id>/', views.live_display, name='live_display'),
    path('display/<int:branch_id>/data/', views.live_display_data, name='live_display_data'),
]
