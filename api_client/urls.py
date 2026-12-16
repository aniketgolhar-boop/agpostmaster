from django.urls import path

from . import pwa, views

urlpatterns = [
    # PWA Manifest, Icons & Versioned Service Worker
    path("manifest.webmanifest", pwa.pwa_manifest_view, name="pwa_manifest"),
    path("sw.js", pwa.pwa_service_worker_view, name="pwa_service_worker"),
    path("pwa-icon-<int:size>.png", pwa.pwa_icon_view, name="pwa_icon"),
    # Pages & Auth
    path("", views.home_view, name="home"),
    path("login/", views.login_view, name="login"),
    path("register/", views.register_view, name="register"),
    path("logout/", views.logout_view, name="logout"),
    path("api/logout/", views.api_logout, name="api_logout"),
    path(
        "workspaces/<int:workspace_id>/",
        views.workspace_detail_view,
        name="workspace_detail",
    ),
    # Workspaces API
    path("api/workspaces/", views.api_workspace_list, name="api_workspace_list"),
    path(
        "api/workspaces/create/",
        views.api_workspace_create,
        name="api_workspace_create",
    ),
    path(
        "api/workspaces/<int:workspace_id>/update/",
        views.api_workspace_update,
        name="api_workspace_update",
    ),
    path(
        "api/workspaces/<int:workspace_id>/delete/",
        views.api_workspace_delete,
        name="api_workspace_delete",
    ),
    path(
        "api/workspaces/<int:workspace_id>/state/",
        views.api_workspace_state,
        name="api_workspace_state",
    ),
    # Sharing / Members API
    path(
        "api/workspaces/<int:workspace_id>/members/",
        views.api_member_list,
        name="api_member_list",
    ),
    path(
        "api/workspaces/<int:workspace_id>/members/add/",
        views.api_member_add,
        name="api_member_add",
    ),
    path(
        "api/workspaces/<int:workspace_id>/members/<int:member_id>/update/",
        views.api_member_update,
        name="api_member_update",
    ),
    path(
        "api/workspaces/<int:workspace_id>/members/<int:member_id>/remove/",
        views.api_member_remove,
        name="api_member_remove",
    ),
    # Collections & Requests API
    path(
        "api/workspaces/<int:workspace_id>/collections/create/",
        views.api_collection_create,
        name="api_collection_create",
    ),
    path(
        "api/workspaces/<int:workspace_id>/import/",
        views.api_import_collection,
        name="api_import_collection",
    ),
    path(
        "api/workspaces/<int:workspace_id>/collections/<int:collection_id>/export/",
        views.api_collection_export,
        name="api_collection_export",
    ),
    path(
        "api/workspaces/<int:workspace_id>/collections/<int:collection_id>/delete/",
        views.api_collection_delete,
        name="api_collection_delete",
    ),
    path(
        "api/workspaces/<int:workspace_id>/requests/save/",
        views.api_request_save,
        name="api_request_save",
    ),
    path(
        "api/workspaces/<int:workspace_id>/requests/<int:request_id>/delete/",
        views.api_request_delete,
        name="api_request_delete",
    ),
    # Workspace-Scoped Environments API
    path(
        "api/workspaces/<int:workspace_id>/environments/create/",
        views.api_environment_create,
        name="api_environment_create",
    ),
    path(
        "api/workspaces/<int:workspace_id>/environments/<int:env_id>/activate/",
        views.api_environment_activate,
        name="api_environment_activate",
    ),
    path(
        "api/workspaces/<int:workspace_id>/environments/<int:env_id>/variables/save/",
        views.api_environment_variables_save,
        name="api_environment_variables_save",
    ),
    path(
        "api/workspaces/<int:workspace_id>/environments/<int:env_id>/delete/",
        views.api_environment_delete,
        name="api_environment_delete",
    ),
    # Execution & History API
    path(
        "api/workspaces/<int:workspace_id>/execute/",
        views.api_execute_request,
        name="api_execute_request",
    ),
    path(
        "api/workspaces/<int:workspace_id>/execute/prepare/",
        views.api_execute_prepare,
        name="api_execute_prepare",
    ),
    path(
        "api/workspaces/<int:workspace_id>/execute/finalize/",
        views.api_execute_finalize,
        name="api_execute_finalize",
    ),
    path(
        "api/workspaces/<int:workspace_id>/history/clear/",
        views.api_history_clear,
        name="api_history_clear",
    ),
    path(
        "api/workspaces/<int:workspace_id>/history/<int:history_id>/",
        views.api_history_detail,
        name="api_history_detail",
    ),
    # Subscription & Billing API
    path(
        "api/subscription/status/",
        views.api_subscription_status,
        name="api_subscription_status",
    ),
    path(
        "api/subscription/heartbeat/",
        views.api_subscription_heartbeat,
        name="api_subscription_heartbeat",
    ),
    path(
        "api/subscription/checkout/",
        views.api_subscription_checkout,
        name="api_subscription_checkout",
    ),
    path(
        "api/subscription/verify/",
        views.api_subscription_verify,
        name="api_subscription_verify",
    ),
]
