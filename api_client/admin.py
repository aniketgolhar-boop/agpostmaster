from django.contrib import admin

from .models import (
    ApiRequest,
    Collection,
    Environment,
    EnvironmentVariable,
    RequestHistory,
    Workspace,
    WorkspaceMember,
)


@admin.register(Workspace)
class WorkspaceAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "owner", "active_environment", "created_at")
    search_fields = ("name", "owner__username")


@admin.register(WorkspaceMember)
class WorkspaceMemberAdmin(admin.ModelAdmin):
    list_display = ("id", "workspace", "user", "role", "added_by", "created_at")
    list_filter = ("role",)
    search_fields = ("workspace__name", "user__username")


@admin.register(Environment)
class EnvironmentAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "workspace", "created_by", "created_at")
    search_fields = ("name", "workspace__name")


@admin.register(EnvironmentVariable)
class EnvironmentVariableAdmin(admin.ModelAdmin):
    list_display = ("id", "key", "environment", "enabled", "is_secret", "updated_at")
    list_filter = ("enabled", "is_secret")
    search_fields = ("key", "environment__name")


@admin.register(Collection)
class CollectionAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "workspace", "created_by", "created_at")
    search_fields = ("name", "workspace__name")


@admin.register(ApiRequest)
class ApiRequestAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "method", "url", "workspace", "collection", "updated_at")
    list_filter = ("method", "auth_type", "body_type")
    search_fields = ("name", "url", "workspace__name")


@admin.register(RequestHistory)
class RequestHistoryAdmin(admin.ModelAdmin):
    list_display = ("id", "method", "resolved_url", "status_code", "workspace", "executed_by", "created_at")
    list_filter = ("method", "status_code")
    search_fields = ("resolved_url", "workspace__name")
