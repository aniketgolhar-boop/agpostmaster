import json

from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from .forms import RegisterForm, StyledAuthenticationForm
from .http_executor import (
    execute_api_request,
    finalize_browser_execution,
    prepare_browser_execution,
)
from .importer import export_collection_to_json, import_collections_into_workspace
from .models import (
    ApiRequest,
    Collection,
    Environment,
    EnvironmentVariable,
    RequestHistory,
    Workspace,
    WorkspaceMember,
)
from .permissions import (
    can_edit_workspace,
    can_view_workspace,
    create_workspace_with_defaults,
    ensure_default_workspace,
    get_accessible_workspaces,
    get_user_workspace_role,
    is_workspace_owner,
)
from .subscriptions import (
    activate_subscription_plan,
    create_razorpay_order,
    get_subscription_status,
    verify_razorpay_signature,
)


def _subscription_gate_response(user):
    status = get_subscription_status(user, record_heartbeat=False)
    if not status["has_access"]:
        return JsonResponse(
            {
                "error": (
                    "Free 1-hour daily limit reached. Upgrade to ₹5/day "
                    "(until 23:59:59) or ₹100/month unlimited access."
                ),
                "subscription_required": True,
                "subscription": status,
            },
            status=402,
        )
    return None

User = get_user_model()


def _parse_json_body(request):
    if not request.body:
        return {}
    try:
        return json.loads(request.body.decode("utf-8"))
    except Exception:
        return None


def _serialize_environment(env):
    return {
        "id": env.id,
        "workspace_id": env.workspace_id,
        "name": env.name,
        "variables": [
            {
                "id": v.id,
                "key": v.key,
                "value": v.value,
                "is_secret": v.is_secret,
                "enabled": v.enabled,
            }
            for v in env.variables.all()
        ],
    }


def _serialize_request(req):
    return {
        "id": req.id,
        "workspace_id": req.workspace_id,
        "collection_id": req.collection_id,
        "name": req.name,
        "method": req.method,
        "url": req.url,
        "params": req.params or [],
        "headers": req.headers or [],
        "auth_type": req.auth_type,
        "auth_config": req.auth_config or {},
        "body_type": req.body_type,
        "body_raw_format": req.body_raw_format,
        "body_raw": req.body_raw or "",
        "body_form": req.body_form or [],
        "pre_request_script": req.pre_request_script or "",
        "post_response_script": req.post_response_script or "",
        "last_response": req.last_response or {},
        "updated_at": req.updated_at.isoformat(),
    }


def _serialize_workspace_summary(ws, user):
    return {
        "id": ws.id,
        "name": ws.name,
        "description": ws.description,
        "owner_username": ws.owner.username,
        "role": get_user_workspace_role(user, ws),
        "active_environment_id": ws.active_environment_id,
    }


def _serialize_members(workspace):
    members = [
        {
            "id": None,
            "user_id": workspace.owner_id,
            "username": workspace.owner.username,
            "email": workspace.owner.email,
            "role": "owner",
            "is_owner": True,
        }
    ]
    for m in workspace.members.select_related("user").all():
        members.append(
            {
                "id": m.id,
                "user_id": m.user_id,
                "username": m.user.username,
                "email": m.user.email,
                "role": m.role,
                "is_owner": False,
            }
        )
    return members


# -------------------- Auth & Page Views --------------------


def login_view(request):
    if request.user.is_authenticated:
        return redirect("home")
    if request.method == "POST":
        form = StyledAuthenticationForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            ensure_default_workspace(user)
            return redirect("home")
    else:
        form = StyledAuthenticationForm(request)
    return render(request, "api_client/login.html", {"form": form})


def register_view(request):
    if request.user.is_authenticated:
        return redirect("home")
    if request.method == "POST":
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            ensure_default_workspace(user)
            return redirect("home")
    else:
        form = RegisterForm()
    return render(request, "api_client/register.html", {"form": form})


@require_POST
def logout_view(request):
    logout(request)
    return redirect("login")


@require_POST
def api_logout(request):
    """JSON API endpoint to log out the current authenticated session."""
    was_authenticated = request.user.is_authenticated
    logout(request)
    return JsonResponse(
        {
            "ok": True,
            "was_authenticated": was_authenticated,
            "message": "Logged out successfully.",
        }
    )


@login_required
def home_view(request):
    ws = ensure_default_workspace(request.user)
    return redirect("workspace_detail", workspace_id=ws.id)


@login_required
def workspace_detail_view(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_view_workspace(request.user, workspace):
        fallback = ensure_default_workspace(request.user)
        return redirect("workspace_detail", workspace_id=fallback.id)

    workspaces = get_accessible_workspaces(request.user)
    role = get_user_workspace_role(request.user, workspace)
    return render(
        request,
        "api_client/workspace.html",
        {
            "workspace": workspace,
            "role": role,
            "can_edit": role in ("owner", "edit"),
            "is_owner": role == "owner",
            "workspaces": [
                _serialize_workspace_summary(w, request.user) for w in workspaces
            ],
        },
    )


# -------------------- Workspace API --------------------


@login_required
@require_GET
def api_workspace_list(request):
    workspaces = get_accessible_workspaces(request.user)
    return JsonResponse(
        {
            "workspaces": [
                _serialize_workspace_summary(w, request.user) for w in workspaces
            ]
        }
    )


@login_required
@require_POST
def api_workspace_create(request):
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    name = (data.get("name") or "").strip()
    if not name:
        return JsonResponse({"error": "Workspace name is required."}, status=400)
    description = (data.get("description") or "").strip()
    ws = create_workspace_with_defaults(request.user, name=name, description=description)
    return JsonResponse({"workspace": _serialize_workspace_summary(ws, request.user)})


@login_required
@require_POST
def api_workspace_update(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    name = (data.get("name") or "").strip()
    if name:
        workspace.name = name
    if "description" in data:
        workspace.description = (data.get("description") or "").strip()
    workspace.save()
    return JsonResponse(
        {"workspace": _serialize_workspace_summary(workspace, request.user)}
    )


@login_required
@require_POST
def api_workspace_delete(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not is_workspace_owner(request.user, workspace):
        return JsonResponse({"error": "Only the workspace owner can delete it."}, status=403)
    workspace.delete()
    next_ws = ensure_default_workspace(request.user)
    return JsonResponse({"ok": True, "next_workspace_id": next_ws.id})


@login_required
@require_GET
def api_workspace_state(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_view_workspace(request.user, workspace):
        return JsonResponse({"error": "Access denied."}, status=403)

    role = get_user_workspace_role(request.user, workspace)

    all_cols = list(workspace.collections.all())
    all_reqs = list(workspace.requests.all())
    reqs_by_col = {}
    loose_requests = []
    for r in all_reqs:
        serialized = _serialize_request(r)
        if r.collection_id is None:
            loose_requests.append(serialized)
        else:
            reqs_by_col.setdefault(r.collection_id, []).append(serialized)

    col_nodes = {}
    for col in all_cols:
        col_nodes[col.id] = {
            "id": col.id,
            "parent_id": col.parent_id,
            "name": col.name,
            "description": col.description,
            "requests": reqs_by_col.get(col.id, []),
            "subfolders": [],
        }

    collections_data = []
    for col in all_cols:
        node = col_nodes[col.id]
        if col.parent_id and col.parent_id in col_nodes:
            col_nodes[col.parent_id]["subfolders"].append(node)
        else:
            collections_data.append(node)

    # Strictly workspace-scoped environments
    envs = [
        _serialize_environment(env)
        for env in workspace.environments.prefetch_related("variables").all()
    ]

    active_env_id = workspace.active_environment_id
    if active_env_id and not any(e["id"] == active_env_id for e in envs):
        active_env_id = envs[0]["id"] if envs else None

    history_items = [
        {
            "id": h.id,
            "api_request_id": h.api_request_id,
            "method": h.method,
            "resolved_url": h.resolved_url,
            "status_code": h.status_code,
            "response_time_ms": h.response_time_ms,
            "response_size_bytes": h.response_size_bytes,
            "content_type": h.content_type,
            "executed_by": h.executed_by.username if h.executed_by else "unknown",
            "created_at": h.created_at.isoformat(),
        }
        for h in workspace.history.select_related("executed_by")[:30]
    ]

    return JsonResponse(
        {
            "workspace": _serialize_workspace_summary(workspace, request.user),
            "role": role,
            "can_edit": role in ("owner", "edit"),
            "is_owner": role == "owner",
            "active_environment_id": active_env_id,
            "environments": envs,
            "collections": collections_data,
            "loose_requests": loose_requests,
            "members": _serialize_members(workspace),
            "history": history_items,
            "subscription": get_subscription_status(request.user, record_heartbeat=False),
        }
    )


# -------------------- Sharing / Members API --------------------


@login_required
@require_GET
def api_member_list(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_view_workspace(request.user, workspace):
        return JsonResponse({"error": "Access denied."}, status=403)
    return JsonResponse({"members": _serialize_members(workspace)})


@login_required
@require_POST
def api_member_add(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not is_workspace_owner(request.user, workspace):
        return JsonResponse(
            {"error": "Only the workspace owner can share this workspace."}, status=403
        )
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    identifier = (data.get("identifier") or "").strip()
    role = (data.get("role") or "view").strip().lower()
    if role not in (WorkspaceMember.ROLE_VIEW, WorkspaceMember.ROLE_EDIT):
        return JsonResponse({"error": "Role must be 'edit' or 'view'."}, status=400)
    if not identifier:
        return JsonResponse({"error": "Username or email is required."}, status=400)

    target_user = User.objects.filter(
        Q(username__iexact=identifier) | Q(email__iexact=identifier)
    ).first()
    if target_user is None:
        return JsonResponse(
            {"error": f"No user found matching '{identifier}'."}, status=404
        )
    if target_user.id == workspace.owner_id:
        return JsonResponse(
            {"error": "The workspace owner already has full access."}, status=400
        )

    member, created = WorkspaceMember.objects.update_or_create(
        workspace=workspace,
        user=target_user,
        defaults={"role": role, "added_by": request.user},
    )
    return JsonResponse(
        {
            "ok": True,
            "created": created,
            "members": _serialize_members(workspace),
        }
    )


@login_required
@require_POST
def api_member_update(request, workspace_id, member_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not is_workspace_owner(request.user, workspace):
        return JsonResponse(
            {"error": "Only the workspace owner can update member permissions."},
            status=403,
        )
    member = get_object_or_404(WorkspaceMember, id=member_id, workspace=workspace)
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    role = (data.get("role") or "").strip().lower()
    if role not in (WorkspaceMember.ROLE_VIEW, WorkspaceMember.ROLE_EDIT):
        return JsonResponse({"error": "Role must be 'edit' or 'view'."}, status=400)
    member.role = role
    member.save(update_fields=["role", "updated_at"])
    return JsonResponse({"ok": True, "members": _serialize_members(workspace)})


@login_required
@require_POST
def api_member_remove(request, workspace_id, member_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not is_workspace_owner(request.user, workspace):
        return JsonResponse(
            {"error": "Only the workspace owner can remove members."}, status=403
        )
    member = get_object_or_404(WorkspaceMember, id=member_id, workspace=workspace)
    member.delete()
    return JsonResponse({"ok": True, "members": _serialize_members(workspace)})


# -------------------- Collections & Requests API --------------------


@login_required
@require_POST
def api_collection_create(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    gate = _subscription_gate_response(request.user)
    if gate is not None:
        return gate
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    name = (data.get("name") or "").strip()
    if not name:
        return JsonResponse({"error": "Collection name is required."}, status=400)
    parent = None
    parent_id = data.get("parent_id")
    if parent_id:
        parent = get_object_or_404(Collection, id=parent_id, workspace=workspace)
    col = Collection.objects.create(
        workspace=workspace,
        parent=parent,
        name=name,
        description=(data.get("description") or "").strip(),
        created_by=request.user,
    )
    return JsonResponse(
        {
            "collection": {
                "id": col.id,
                "parent_id": col.parent_id,
                "name": col.name,
                "description": col.description,
                "requests": [],
                "subfolders": [],
            }
        }
    )


@login_required
@require_POST
def api_import_collection(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required to import."}, status=403)
    gate = _subscription_gate_response(request.user)
    if gate is not None:
        return gate

    payload = None
    uploaded = request.FILES.get("file")
    if uploaded is not None:
        try:
            raw_text = uploaded.read().decode("utf-8-sig")
            payload = json.loads(raw_text)
        except Exception as exc:
            return JsonResponse({"error": f"Invalid JSON file: {exc}"}, status=400)
    else:
        body = _parse_json_body(request)
        if body is None:
            return JsonResponse({"error": "Invalid JSON body."}, status=400)
        if isinstance(body, dict) and "raw_json" in body:
            try:
                payload = json.loads(body["raw_json"])
            except Exception as exc:
                return JsonResponse({"error": f"Invalid raw JSON: {exc}"}, status=400)
        elif isinstance(body, dict) and "data" in body:
            payload = body["data"]
        else:
            payload = body

    try:
        stats = import_collections_into_workspace(workspace, request.user, payload)
        return JsonResponse({"ok": True, **stats})
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)


@login_required
@require_GET
def api_collection_export(request, workspace_id, collection_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_view_workspace(request.user, workspace):
        return JsonResponse({"error": "Access denied."}, status=403)
    col = get_object_or_404(Collection, id=collection_id, workspace=workspace)
    fmt = request.GET.get("format", "hoppscotch")
    exported = export_collection_to_json(workspace, col, fmt=fmt)
    safe_name = "".join(
        ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in col.name.strip()
    ).strip("_") or "collection"
    resp = HttpResponse(
        json.dumps(exported, indent=2, ensure_ascii=False),
        content_type="application/json; charset=utf-8",
    )
    resp["Content-Disposition"] = f'attachment; filename="{safe_name}.json"'
    return resp


@login_required
@require_POST
def api_collection_delete(request, workspace_id, collection_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    col = get_object_or_404(Collection, id=collection_id, workspace=workspace)
    col.delete()
    return JsonResponse({"ok": True})


@login_required
@require_POST
def api_request_save(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    gate = _subscription_gate_response(request.user)
    if gate is not None:
        return gate
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    req_id = data.get("id")
    collection_id = data.get("collection_id")
    collection = None
    if collection_id:
        collection = get_object_or_404(Collection, id=collection_id, workspace=workspace)

    fields = {
        "collection": collection,
        "name": (data.get("name") or "Untitled Request").strip()[:150],
        "method": (data.get("method") or "GET").upper()[:10],
        "url": data.get("url") or "",
        "params": data.get("params") or [],
        "headers": data.get("headers") or [],
        "auth_type": data.get("auth_type") or "none",
        "auth_config": data.get("auth_config") or {},
        "body_type": data.get("body_type") or "none",
        "body_raw_format": data.get("body_raw_format") or "json",
        "body_raw": data.get("body_raw") or "",
        "body_form": data.get("body_form") or [],
        "pre_request_script": data.get("pre_request_script") or "",
        "post_response_script": data.get("post_response_script") or "",
    }

    raw_last_resp = data.get("last_response")
    if isinstance(raw_last_resp, dict):
        fields["last_response"] = {
            "ok": bool(raw_last_resp.get("ok", True)),
            "error": str(raw_last_resp.get("error") or ""),
            "status_code": raw_last_resp.get("status_code"),
            "status_text": str(raw_last_resp.get("status_text") or ""),
            "response_time_ms": raw_last_resp.get("response_time_ms"),
            "response_size_bytes": raw_last_resp.get("response_size_bytes"),
            "content_type": str(raw_last_resp.get("content_type") or "")[:120],
            "detected_format": str(raw_last_resp.get("detected_format") or "text")[:20],
            "response_headers": raw_last_resp.get("response_headers")
            if isinstance(raw_last_resp.get("response_headers"), dict)
            else {},
            "response_body": str(raw_last_resp.get("response_body") or "")[:200000],
            "pretty_body": str(raw_last_resp.get("pretty_body") or "")[:200000],
            "script_logs": raw_last_resp.get("script_logs")
            if isinstance(raw_last_resp.get("script_logs"), list)
            else [],
        }

    if req_id:
        api_req = get_object_or_404(ApiRequest, id=req_id, workspace=workspace)
        for k, v in fields.items():
            setattr(api_req, k, v)
        api_req.save()
    else:
        api_req = ApiRequest.objects.create(
            workspace=workspace,
            created_by=request.user,
            **fields,
        )

    return JsonResponse({"request": _serialize_request(api_req)})


@login_required
@require_POST
def api_request_delete(request, workspace_id, request_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    api_req = get_object_or_404(ApiRequest, id=request_id, workspace=workspace)
    api_req.delete()
    return JsonResponse({"ok": True})


# -------------------- Workspace-Scoped Environments API --------------------


@login_required
@require_POST
def api_environment_create(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    gate = _subscription_gate_response(request.user)
    if gate is not None:
        return gate
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    name = (data.get("name") or "").strip()
    if not name:
        return JsonResponse({"error": "Environment name is required."}, status=400)

    try:
        with transaction.atomic():
            env = Environment.objects.create(
                workspace=workspace, name=name, created_by=request.user
            )
            EnvironmentVariable.objects.create(
                environment=env,
                key="base_url",
                value=data.get("base_url", "https://jsonplaceholder.typicode.com"),
                enabled=True,
            )
            EnvironmentVariable.objects.create(
                environment=env,
                key="auth_token",
                value="",
                is_secret=True,
                enabled=True,
            )
            if workspace.active_environment_id is None:
                workspace.active_environment = env
                workspace.save(update_fields=["active_environment", "updated_at"])
    except IntegrityError:
        return JsonResponse(
            {"error": f"Environment '{name}' already exists in this workspace."},
            status=400,
        )

    return JsonResponse(
        {
            "environment": _serialize_environment(env),
            "active_environment_id": workspace.active_environment_id,
        }
    )


@login_required
@require_POST
def api_environment_activate(request, workspace_id, env_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    # Strict workspace check: env must belong to this workspace
    env = get_object_or_404(Environment, id=env_id, workspace=workspace)
    workspace.active_environment = env
    workspace.save(update_fields=["active_environment", "updated_at"])
    return JsonResponse({"ok": True, "active_environment_id": env.id})


@login_required
@require_POST
def api_environment_variables_save(request, workspace_id, env_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    gate = _subscription_gate_response(request.user)
    if gate is not None:
        return gate
    # Strict workspace check: env must belong to this workspace
    env = get_object_or_404(Environment, id=env_id, workspace=workspace)
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    variables = data.get("variables")
    if not isinstance(variables, list):
        return JsonResponse({"error": "Variables must be a list."}, status=400)

    new_name = (data.get("name") or "").strip()
    if new_name and new_name != env.name:
        env.name = new_name
        try:
            env.save(update_fields=["name", "updated_at"])
        except IntegrityError:
            return JsonResponse(
                {"error": f"Environment '{new_name}' already exists in this workspace."},
                status=400,
            )

    with transaction.atomic():
        env.variables.all().delete()
        seen_keys = set()
        for item in variables:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key", "")).strip()
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            EnvironmentVariable.objects.create(
                environment=env,
                key=key,
                value=str(item.get("value", "")),
                is_secret=bool(item.get("is_secret", False)),
                enabled=bool(item.get("enabled", True)),
            )

    return JsonResponse({"environment": _serialize_environment(env)})


@login_required
@require_POST
def api_environment_delete(request, workspace_id, env_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    env = get_object_or_404(Environment, id=env_id, workspace=workspace)
    was_active = workspace.active_environment_id == env.id
    env.delete()
    if was_active:
        next_env = workspace.environments.first()
        workspace.active_environment = next_env
        workspace.save(update_fields=["active_environment", "updated_at"])
    return JsonResponse(
        {
            "ok": True,
            "active_environment_id": workspace.active_environment_id,
        }
    )


# -------------------- Execution & History API --------------------


@login_required
@require_POST
def api_execute_request(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_view_workspace(request.user, workspace):
        return JsonResponse({"error": "Access denied."}, status=403)
    gate = _subscription_gate_response(request.user)
    if gate is not None:
        return gate
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    api_request_obj = None
    req_id = data.get("request_id")
    if req_id:
        api_request_obj = ApiRequest.objects.filter(
            id=req_id, workspace=workspace
        ).first()

    try:
        result = execute_api_request(
            workspace=workspace,
            user=request.user,
            payload=data,
            api_request_obj=api_request_obj,
        )
        return JsonResponse(result)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except PermissionError as exc:
        return JsonResponse({"error": str(exc)}, status=403)


@login_required
@require_POST
def api_execute_prepare(request, workspace_id):
    """Prepare interpolated URL, headers, and body for browser-side localhost execution."""
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_view_workspace(request.user, workspace):
        return JsonResponse({"error": "Access denied."}, status=403)
    gate = _subscription_gate_response(request.user)
    if gate is not None:
        return gate
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    try:
        prepared = prepare_browser_execution(
            workspace=workspace,
            user=request.user,
            payload=data,
        )
        return JsonResponse(prepared)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except PermissionError as exc:
        return JsonResponse({"error": str(exc)}, status=403)


@login_required
@require_POST
def api_execute_finalize(request, workspace_id):
    """Run post-response script, persist env changes, and log history for browser fetch."""
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_view_workspace(request.user, workspace):
        return JsonResponse({"error": "Access denied."}, status=403)
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    api_request_obj = None
    req_id = data.get("request_id")
    if req_id:
        api_request_obj = ApiRequest.objects.filter(
            id=req_id, workspace=workspace
        ).first()

    try:
        result = finalize_browser_execution(
            workspace=workspace,
            user=request.user,
            payload=data,
            api_request_obj=api_request_obj,
        )
        return JsonResponse(result)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except PermissionError as exc:
        return JsonResponse({"error": str(exc)}, status=403)


@login_required
@require_POST
def api_history_clear(request, workspace_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_edit_workspace(request.user, workspace):
        return JsonResponse({"error": "Edit permission required."}, status=403)
    RequestHistory.objects.filter(workspace=workspace).delete()
    return JsonResponse({"ok": True})


@login_required
@require_GET
def api_history_detail(request, workspace_id, history_id):
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not can_view_workspace(request.user, workspace):
        return JsonResponse({"error": "Access denied."}, status=403)
    h = get_object_or_404(RequestHistory, id=history_id, workspace=workspace)
    return JsonResponse(
        {
            "id": h.id,
            "method": h.method,
            "resolved_url": h.resolved_url,
            "status_code": h.status_code,
            "response_time_ms": h.response_time_ms,
            "response_size_bytes": h.response_size_bytes,
            "content_type": h.content_type,
            "response_headers": h.response_headers,
            "response_body": h.response_body,
            "script_logs": h.script_logs,
            "error": h.error_message,
            "created_at": h.created_at.isoformat(),
        }
    )


# -------------------- Subscription API --------------------


@login_required
@require_GET
def api_subscription_status(request):
    status = get_subscription_status(request.user, record_heartbeat=False)
    return JsonResponse({"subscription": status})


@login_required
@require_POST
def api_subscription_heartbeat(request):
    status = get_subscription_status(request.user, record_heartbeat=True)
    return JsonResponse({"subscription": status})


@login_required
@require_POST
def api_subscription_checkout(request):
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    plan_type = (data.get("plan_type") or "").strip().lower()
    payment_method = (data.get("payment_method") or "upi").strip().lower()
    transaction_ref = (data.get("transaction_ref") or "").strip()

    try:
        sub_status = get_subscription_status(request.user, record_heartbeat=False)
        if sub_status["razorpay_enabled"]:
            order = create_razorpay_order(request.user, plan_type)
            return JsonResponse(order)

        updated = activate_subscription_plan(
            user=request.user,
            plan_type=plan_type,
            payment_method=payment_method,
            transaction_ref=transaction_ref,
        )
        return JsonResponse({"mode": "instant", "ok": True, "subscription": updated})
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse({"error": f"Payment error: {exc}"}, status=400)


@login_required
@require_POST
def api_subscription_verify(request):
    data = _parse_json_body(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    plan_type = (data.get("plan_type") or "").strip().lower()
    order_id = data.get("razorpay_order_id") or ""
    payment_id = data.get("razorpay_payment_id") or ""
    signature = data.get("razorpay_signature") or ""

    if not verify_razorpay_signature(order_id, payment_id, signature):
        return JsonResponse({"error": "Payment signature verification failed."}, status=400)

    try:
        updated = activate_subscription_plan(
            user=request.user,
            plan_type=plan_type,
            payment_method="razorpay",
            transaction_ref=payment_id,
        )
        return JsonResponse({"ok": True, "subscription": updated})
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
