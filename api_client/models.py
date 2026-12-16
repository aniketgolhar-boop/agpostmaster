from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class Workspace(models.Model):
    """Collaborative API workspace with isolated environments and collections."""

    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default="")
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="owned_workspaces",
    )
    active_environment = models.ForeignKey(
        "Environment",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "name"]

    def clean(self):
        super().clean()
        if (
            self.active_environment_id is not None
            and self.active_environment.workspace_id != self.id
        ):
            raise ValidationError(
                "Active environment must belong to the same workspace."
            )

    def __str__(self):
        return f"{self.name} ({self.owner.username})"


class WorkspaceMember(models.Model):
    """Workspace sharing membership with view or edit permission."""

    ROLE_VIEW = "view"
    ROLE_EDIT = "edit"
    ROLE_CHOICES = [
        (ROLE_VIEW, "View"),
        (ROLE_EDIT, "Edit"),
    ]

    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="members",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="workspace_memberships",
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=ROLE_VIEW)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="added_workspace_members",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("workspace", "user")
        ordering = ["user__username"]

    def __str__(self):
        return f"{self.user.username} -> {self.workspace.name} ({self.role})"


class Environment(models.Model):
    """Workspace-scoped environment holding key/value variables like base_url."""

    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="environments",
    )
    name = models.CharField(max_length=120)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_environments",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("workspace", "name")
        ordering = ["name"]

    def __str__(self):
        return f"{self.workspace.name} / {self.name}"


class EnvironmentVariable(models.Model):
    """Individual variable belonging strictly to a workspace environment."""

    environment = models.ForeignKey(
        Environment,
        on_delete=models.CASCADE,
        related_name="variables",
    )
    key = models.CharField(max_length=150)
    value = models.TextField(blank=True, default="")
    is_secret = models.BooleanField(default=False)
    enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("environment", "key")
        ordering = ["key"]

    def __str__(self):
        return f"{self.key} ({self.environment})"


class Collection(models.Model):
    """Group of saved API requests inside a workspace (supports nested folders)."""

    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="collections",
    )
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="subfolders",
    )
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_collections",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.workspace.name} / {self.name}"


class ApiRequest(models.Model):
    """Saved HTTP/HTTPS request definition with pre/post scripts."""

    METHOD_CHOICES = [
        ("GET", "GET"),
        ("POST", "POST"),
        ("PUT", "PUT"),
        ("PATCH", "PATCH"),
        ("DELETE", "DELETE"),
        ("HEAD", "HEAD"),
        ("OPTIONS", "OPTIONS"),
    ]
    AUTH_CHOICES = [
        ("none", "No Auth"),
        ("bearer", "Bearer Token"),
        ("basic", "Basic Auth"),
    ]
    BODY_CHOICES = [
        ("none", "None"),
        ("raw", "Raw"),
        ("urlencoded", "x-www-form-urlencoded"),
        ("formdata", "form-data"),
    ]
    RAW_FORMAT_CHOICES = [
        ("json", "JSON"),
        ("text", "Text"),
        ("html", "HTML"),
        ("xml", "XML"),
    ]

    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="requests",
    )
    collection = models.ForeignKey(
        Collection,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="requests",
    )
    name = models.CharField(max_length=150, default="Untitled Request")
    method = models.CharField(max_length=10, choices=METHOD_CHOICES, default="GET")
    url = models.TextField(blank=True, default="{{base_url}}")
    params = models.JSONField(default=list, blank=True)
    headers = models.JSONField(default=list, blank=True)
    auth_type = models.CharField(max_length=20, choices=AUTH_CHOICES, default="none")
    auth_config = models.JSONField(default=dict, blank=True)
    body_type = models.CharField(max_length=20, choices=BODY_CHOICES, default="none")
    body_raw_format = models.CharField(
        max_length=20, choices=RAW_FORMAT_CHOICES, default="json"
    )
    body_raw = models.TextField(blank=True, default="")
    body_form = models.JSONField(default=list, blank=True)
    pre_request_script = models.TextField(blank=True, default="")
    post_response_script = models.TextField(blank=True, default="")
    last_response = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_requests",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "-updated_at"]

    def __str__(self):
        return f"[{self.method}] {self.name}"


class RequestHistory(models.Model):
    """Execution log for requests sent within a workspace."""

    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="history",
    )
    api_request = models.ForeignKey(
        ApiRequest,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="history",
    )
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="request_history",
    )
    method = models.CharField(max_length=10)
    resolved_url = models.TextField()
    status_code = models.IntegerField(null=True, blank=True)
    response_time_ms = models.IntegerField(null=True, blank=True)
    response_size_bytes = models.IntegerField(null=True, blank=True)
    content_type = models.CharField(max_length=120, blank=True, default="")
    response_headers = models.JSONField(default=dict, blank=True)
    response_body = models.TextField(blank=True, default="")
    script_logs = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.method} {self.resolved_url} ({self.status_code})"


class UserSubscription(models.Model):
    """Per-user subscription state with 1-hour daily free trial, ₹5/day pass, and ₹100/month plan."""

    PLAN_FREE = "free"
    PLAN_DAILY = "daily"
    PLAN_MONTHLY = "monthly"
    PLAN_CHOICES = [
        (PLAN_FREE, "Free (1 Hr/Day)"),
        (PLAN_DAILY, "Daily Pass (5 INR)"),
        (PLAN_MONTHLY, "Monthly Plan (100 INR)"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="subscription",
    )
    plan_type = models.CharField(
        max_length=20, choices=PLAN_CHOICES, default=PLAN_FREE
    )
    plan_expires_at = models.DateTimeField(null=True, blank=True)
    usage_date = models.DateField(null=True, blank=True)
    daily_seconds_used = models.PositiveIntegerField(default=0)
    last_heartbeat_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username} ({self.plan_type})"


class SubscriptionPayment(models.Model):
    """Payment ledger for Daily (5 INR) and Monthly (100 INR) subscription purchases."""

    STATUS_PAID = "paid"
    STATUS_PENDING = "pending"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PAID, "Paid"),
        (STATUS_PENDING, "Pending"),
        (STATUS_FAILED, "Failed"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="subscription_payments",
    )
    plan_type = models.CharField(
        max_length=20, choices=UserSubscription.PLAN_CHOICES
    )
    amount_inr = models.PositiveIntegerField()
    payment_method = models.CharField(max_length=30, default="upi")
    transaction_ref = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_PAID
    )
    valid_from = models.DateTimeField()
    valid_until = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.username} - {self.plan_type} ({self.amount_inr} INR)"
