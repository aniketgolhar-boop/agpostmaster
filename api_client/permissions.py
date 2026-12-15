import json
from django.db.models import Q
from django.db import transaction

from .models import (
    ApiRequest,
    Collection,
    Environment,
    EnvironmentVariable,
    Workspace,
    WorkspaceMember,
)


def get_user_workspace_role(user, workspace):
    """Return 'owner', 'edit', 'view', or None for the given user and workspace."""
    if not user or not user.is_authenticated or workspace is None:
        return None
    if workspace.owner_id == user.id:
        return "owner"
    membership = (
        WorkspaceMember.objects.filter(workspace=workspace, user=user)
        .only("role")
        .first()
    )
    return membership.role if membership else None


def can_view_workspace(user, workspace):
    return get_user_workspace_role(user, workspace) in ("owner", "edit", "view")


def can_edit_workspace(user, workspace):
    return get_user_workspace_role(user, workspace) in ("owner", "edit")


def is_workspace_owner(user, workspace):
    return get_user_workspace_role(user, workspace) == "owner"


def get_accessible_workspaces(user):
    """Return all workspaces owned by or shared with the user."""
    if not user or not user.is_authenticated:
        return Workspace.objects.none()
    return (
        Workspace.objects.filter(Q(owner=user) | Q(members__user=user))
        .select_related("owner", "active_environment")
        .distinct()
    )


@transaction.atomic
def create_workspace_with_defaults(user, name="My Workspace", description=""):
    """Create a workspace with an isolated default environment and sample requests."""
    workspace = Workspace.objects.create(
        name=name,
        description=description,
        owner=user,
    )
    env = Environment.objects.create(
        workspace=workspace,
        name="Default Environment",
        created_by=user,
    )
    EnvironmentVariable.objects.create(
        environment=env,
        key="base_url",
        value="https://jsonplaceholder.typicode.com",
        enabled=True,
    )
    EnvironmentVariable.objects.create(
        environment=env,
        key="auth_token",
        value="",
        is_secret=True,
        enabled=True,
    )
    workspace.active_environment = env
    workspace.save(update_fields=["active_environment", "updated_at"])

    collection = Collection.objects.create(
        workspace=workspace,
        name="Starter Collection",
        description="Example requests demonstrating {{base_url}}, Bearer tokens, and Pre/Post scripts.",
        created_by=user,
    )

    ApiRequest.objects.create(
        workspace=workspace,
        collection=collection,
        name="1. Login & Save auth_token (Post-Script)",
        method="POST",
        url="{{base_url}}/posts",
        headers=[{"key": "Content-Type", "value": "application/json", "enabled": True}],
        auth_type="none",
        body_type="raw",
        body_raw_format="json",
        body_raw=json.dumps(
            {
                "username": "demo_user",
                "role": "admin",
                "token": "demo-bearer-jwt-token-98765",
            },
            indent=2,
        ),
        pre_request_script=(
            "// Runs before the request using ONLY this workspace's environment\n"
            'console.log("Preparing login request to: " + pm.environment.get("base_url"));'
        ),
        post_response_script=(
            "// Dynamically save auth_token into THIS workspace's active environment\n"
            "const data = pm.response.json();\n"
            "if (data && data.token) {\n"
            '    pm.environment.set("auth_token", data.token);\n'
            '    console.log("Saved auth_token to workspace env!");\n'
            "}"
        ),
        created_by=user,
    )

    ApiRequest.objects.create(
        workspace=workspace,
        collection=collection,
        name="2. Fetch Resource with Bearer {{auth_token}}",
        method="GET",
        url="{{base_url}}/posts/1",
        headers=[{"key": "Accept", "value": "application/json", "enabled": True}],
        auth_type="bearer",
        auth_config={"token": "{{auth_token}}"},
        body_type="none",
        created_by=user,
    )

    ApiRequest.objects.create(
        workspace=workspace,
        collection=collection,
        name="3. HTML Response Preview Example",
        method="GET",
        url="https://example.com",
        headers=[],
        auth_type="none",
        body_type="none",
        created_by=user,
    )

    return workspace


def ensure_default_workspace(user):
    """Ensure the authenticated user has at least one accessible workspace."""
    accessible = get_accessible_workspaces(user)
    first = accessible.first()
    if first is not None:
        return first
    return create_workspace_with_defaults(user, name="My Workspace")
