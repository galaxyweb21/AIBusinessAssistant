from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, reverse_lazy, include
from accounts import views as views
from . import views
from . import activity_views, backup_views, idle, permissions_views, summary_views, twofactor_views

# from user.forms import UserPasswordChangeForm

# from user import UsersViews

urlpatterns = [
    path('index/', views.index, name="accounts_index"),
    path('register_business/', views.register_business, name="register_business"),
    path('business_profile/', views.business_profile, name="business_profile"),
    path('register_staff/', views.register_staff, name="register_staff"),
    path("staff/list/", views.staff_list_view, name="staff_list"),
    path('staff/update/<int:staff_id>/', views.update_staff, name='update_staff'),
    path('staff/delete/<int:staff_id>/', views.delete_staff, name='delete_staff'),
    path('staff/deactivate/<int:staff_id>/', views.deactivate_staff, name='deactivate_staff'),
    path("staff/reactivate/<int:staff_id>/", views.reactivate_staff, name="reactivate_staff"),
    path('staff_profile/', views.staff_profile, name="staff_profile"),
    path('activity/', activity_views.activity_log, name="activity_log"),
    path('activity/export/', activity_views.activity_log_csv, name="activity_log_csv"),
    path('keepalive/', idle.keepalive, name="keepalive"),
    path('sessions/end-all/', idle.end_all, name="end_all_sessions"),
    path('two-factor/', twofactor_views.manage, name="two_factor"),
    path('two-factor/verify/', twofactor_views.verify, name="two_factor_verify"),
    path('two-factor/disable/', twofactor_views.disable, name="two_factor_disable"),
    path('two-factor/recovery-codes/', twofactor_views.new_recovery_codes, name="two_factor_recovery"),
    path('email-summaries/', summary_views.email_summaries, name="email_summaries"),
    path('permissions/', permissions_views.permissions_check, name="permissions_check"),
    path('email-summaries/test/', summary_views.email_summary_test, name="email_summary_test"),
    path('email-summaries/jobs/<int:pk>/retry/', summary_views.job_retry, name="job_retry"),
    path('backups/', backup_views.backup_status, name="backup_status"),
    path('backups/run/', backup_views.backup_run, name="backup_run"),
    path('backups/retry-email/', backup_views.backup_retry_email, name="backup_retry_email"),
    path('backups/download/<str:name>/', backup_views.backup_download, name="backup_download"),

]