"""Collection importer compatible with Hoppscotch (v17+) and Postman (v2.0/v2.1) JSON exports."""

import json
import re
from django.db import transaction

from .models import (
    ApiRequest,
    Collection,
    Environment,
    EnvironmentVariable,
)

HOPP_VAR_RE = re.compile(r"<<\s*([A-Za-z0-9_.-]+)\s*>>")
POSTMAN_VAR_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")

VALID_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


def _convert_vars(text, discovered_vars):
    """Normalize <<var>> to {{var}} and record variable names for workspace env setup."""
    if text is None:
        return ""
    s = str(text)
    s = HOPP_VAR_RE.sub(lambda m: "{{" + m.group(1) + "}}", s)
    for match in POSTMAN_VAR_RE.finditer(s):
        discovered_vars.add(match.group(1))
    return s


def _normalize_kv_list(items, discovered_vars):
    result = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        key = _convert_vars(item.get("key", ""), discovered_vars).strip()
        raw_val = item.get("value", "")
        if isinstance(raw_val, (list, dict)):
            val = ""
        else:
            val = _convert_vars(raw_val, discovered_vars)
        enabled = bool(item.get("active", item.get("enabled", True)))
        if key or val:
            result.append({"key": key, "value": val, "enabled": enabled})
    return result


def _resolve_hopp_auth(auth_obj, parent_auth, discovered_vars):
    if not isinstance(auth_obj, dict):
        auth_obj = parent_auth or {}
    auth_type = (auth_obj.get("authType") or "none").lower()
    if auth_type == "inherit":
        if isinstance(parent_auth, dict) and (parent_auth.get("authType") or "").lower() != "inherit":
            return _resolve_hopp_auth(parent_auth, None, discovered_vars)
        return "none", {}

    if not auth_obj.get("authActive", True):
        return "none", {}

    if auth_type == "bearer":
        token = _convert_vars(auth_obj.get("token", ""), discovered_vars)
        return "bearer", {"token": token}
    if auth_type == "basic":
        return "basic", {
            "username": _convert_vars(auth_obj.get("username", ""), discovered_vars),
            "password": _convert_vars(auth_obj.get("password", ""), discovered_vars),
        }
    return "none", {}


def _resolve_hopp_body(body_obj, discovered_vars):
    if not isinstance(body_obj, dict):
        return "none", "json", "", []

    content_type = (body_obj.get("contentType") or "").lower()
    raw_body = body_obj.get("body")

    if content_type == "multipart/form-data":
        form_rows = _normalize_kv_list(
            raw_body if isinstance(raw_body, list) else [],
            discovered_vars,
        )
        return "formdata", "json", "", form_rows

    if content_type == "application/x-www-form-urlencoded":
        if isinstance(raw_body, list):
            form_rows = _normalize_kv_list(raw_body, discovered_vars)
        elif isinstance(raw_body, str) and raw_body.strip():
            form_rows = []
            for line in raw_body.splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    form_rows.append(
                        {
                            "key": _convert_vars(k.strip(), discovered_vars),
                            "value": _convert_vars(v.strip(), discovered_vars),
                            "enabled": True,
                        }
                    )
        else:
            form_rows = []
        return "urlencoded", "json", "", form_rows

    if raw_body is None or raw_body == "":
        return "none", "json", "", []

    if isinstance(raw_body, (dict, list)):
        body_text = json.dumps(raw_body, indent=2, ensure_ascii=False)
    else:
        body_text = str(raw_body)
    body_text = _convert_vars(body_text, discovered_vars)

    if "html" in content_type:
        raw_fmt = "html"
    elif "xml" in content_type:
        raw_fmt = "xml"
    elif "text/plain" in content_type:
        raw_fmt = "text"
    else:
        raw_fmt = "json"

    return "raw", raw_fmt, body_text, []


def _import_hopp_folder(
    workspace,
    user,
    folder_data,
    parent_collection,
    parent_auth,
    discovered_vars,
    stats,
):
    name = (folder_data.get("name") or "Imported Collection").strip()[:120]
    collection = Collection.objects.create(
        workspace=workspace,
        parent=parent_collection,
        name=name,
        description=(folder_data.get("description") or "").strip(),
        created_by=user,
    )
    stats["collections_created"] += 1

    effective_auth = folder_data.get("auth") or parent_auth

    for req_data in folder_data.get("requests") or []:
        if not isinstance(req_data, dict):
            continue
        method = str(req_data.get("method") or "GET").upper()
        if method not in VALID_METHODS:
            method = "GET"

        url = _convert_vars(req_data.get("endpoint") or "", discovered_vars)
        params = _normalize_kv_list(req_data.get("params"), discovered_vars)
        headers = _normalize_kv_list(req_data.get("headers"), discovered_vars)
        auth_type, auth_config = _resolve_hopp_auth(
            req_data.get("auth"), effective_auth, discovered_vars
        )
        body_type, body_raw_format, body_raw, body_form = _resolve_hopp_body(
            req_data.get("body"), discovered_vars
        )

        ApiRequest.objects.create(
            workspace=workspace,
            collection=collection,
            name=(req_data.get("name") or "Untitled Request").strip()[:150],
            method=method,
            url=url,
            params=params,
            headers=headers,
            auth_type=auth_type,
            auth_config=auth_config,
            body_type=body_type,
            body_raw_format=body_raw_format,
            body_raw=body_raw,
            body_form=body_form,
            pre_request_script=req_data.get("preRequestScript") or "",
            post_response_script=req_data.get("testScript") or "",
            created_by=user,
        )
        stats["requests_created"] += 1

    for sub in folder_data.get("folders") or []:
        if isinstance(sub, dict):
            _import_hopp_folder(
                workspace=workspace,
                user=user,
                folder_data=sub,
                parent_collection=collection,
                parent_auth=effective_auth,
                discovered_vars=discovered_vars,
                stats=stats,
            )


def _extract_postman_url(url_obj, discovered_vars):
    if isinstance(url_obj, str):
        return _convert_vars(url_obj, discovered_vars), []
    if isinstance(url_obj, dict):
        raw = _convert_vars(url_obj.get("raw") or "", discovered_vars)
        query_params = []
        for q in url_obj.get("query") or []:
            if not isinstance(q, dict):
                continue
            query_params.append(
                {
                    "key": _convert_vars(q.get("key") or "", discovered_vars),
                    "value": _convert_vars(q.get("value") or "", discovered_vars),
                    "enabled": not bool(q.get("disabled", False)),
                }
            )
        # Strip query suffix from raw if query array is already parsed separately
        if "?" in raw and query_params:
            raw = raw.split("?", 1)[0]
        return raw, query_params
    return "", []


def _extract_postman_auth(auth_obj, parent_auth, discovered_vars):
    if not isinstance(auth_obj, dict):
        auth_obj = parent_auth
    if not isinstance(auth_obj, dict):
        return "none", {}
    atype = (auth_obj.get("type") or "noauth").lower()
    if atype == "bearer":
        token = ""
        for item in auth_obj.get("bearer") or []:
            if isinstance(item, dict) and item.get("key") == "token":
                token = _convert_vars(item.get("value") or "", discovered_vars)
                break
        return "bearer", {"token": token}
    if atype == "basic":
        user_val = ""
        pass_val = ""
        for item in auth_obj.get("basic") or []:
            if isinstance(item, dict):
                if item.get("key") == "username":
                    user_val = _convert_vars(item.get("value") or "", discovered_vars)
                elif item.get("key") == "password":
                    pass_val = _convert_vars(item.get("value") or "", discovered_vars)
        return "basic", {"username": user_val, "password": pass_val}
    return "none", {}


def _import_postman_items(
    workspace,
    user,
    items,
    collection,
    parent_auth,
    discovered_vars,
    stats,
):
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if "item" in item and "request" not in item:
            sub_col = Collection.objects.create(
                workspace=workspace,
                parent=collection,
                name=(item.get("name") or "Folder").strip()[:120],
                description=(item.get("description") or "")[:500]
                if isinstance(item.get("description"), str)
                else "",
                created_by=user,
            )
            stats["collections_created"] += 1
            _import_postman_items(
                workspace=workspace,
                user=user,
                items=item.get("item") or [],
                collection=sub_col,
                parent_auth=item.get("auth") or parent_auth,
                discovered_vars=discovered_vars,
                stats=stats,
            )
            continue

        req = item.get("request")
        if not isinstance(req, dict):
            continue
        method = str(req.get("method") or "GET").upper()
        if method not in VALID_METHODS:
            method = "GET"

        url, params = _extract_postman_url(req.get("url"), discovered_vars)
        headers = []
        for h in req.get("header") or []:
            if isinstance(h, dict):
                headers.append(
                    {
                        "key": _convert_vars(h.get("key") or "", discovered_vars),
                        "value": _convert_vars(h.get("value") or "", discovered_vars),
                        "enabled": not bool(h.get("disabled", False)),
                    }
                )

        auth_type, auth_config = _extract_postman_auth(
            req.get("auth"), parent_auth, discovered_vars
        )

        body = req.get("body") or {}
        mode = (body.get("mode") or "none").lower() if isinstance(body, dict) else "none"
        body_type = "none"
        body_raw_format = "json"
        body_raw = ""
        body_form = []
        if mode == "raw":
            body_type = "raw"
            body_raw = _convert_vars(body.get("raw") or "", discovered_vars)
            lang = (
                ((body.get("options") or {}).get("raw") or {}).get("language") or "json"
            ).lower()
            if lang in ("json", "html", "xml", "text"):
                body_raw_format = lang
        elif mode in ("urlencoded", "formdata"):
            body_type = mode
            for f in body.get(mode) or []:
                if isinstance(f, dict):
                    body_form.append(
                        {
                            "key": _convert_vars(f.get("key") or "", discovered_vars),
                            "value": _convert_vars(f.get("value") or "", discovered_vars),
                            "enabled": not bool(f.get("disabled", False)),
                        }
                    )

        pre_lines = []
        test_lines = []
        for ev in item.get("event") or []:
            if not isinstance(ev, dict):
                continue
            exec_lines = ((ev.get("script") or {}).get("exec")) or []
            if isinstance(exec_lines, list):
                code = "\n".join(str(x) for x in exec_lines)
            else:
                code = str(exec_lines)
            if ev.get("listen") == "prerequest":
                pre_lines.append(code)
            elif ev.get("listen") == "test":
                test_lines.append(code)

        ApiRequest.objects.create(
            workspace=workspace,
            collection=collection,
            name=(item.get("name") or "Untitled Request").strip()[:150],
            method=method,
            url=url,
            params=params,
            headers=headers,
            auth_type=auth_type,
            auth_config=auth_config,
            body_type=body_type,
            body_raw_format=body_raw_format,
            body_raw=body_raw,
            body_form=body_form,
            pre_request_script="\n".join(pre_lines),
            post_response_script="\n".join(test_lines),
            created_by=user,
        )
        stats["requests_created"] += 1


def _ensure_discovered_workspace_vars(workspace, user, discovered_vars):
    """Ensure variables referenced in imported requests exist in THIS workspace's active env."""
    if not discovered_vars:
        return 0

    env = None
    if workspace.active_environment_id:
        env = Environment.objects.filter(
            id=workspace.active_environment_id, workspace=workspace
        ).first()
    if env is None:
        env = Environment.objects.filter(workspace=workspace).first()
    if env is None:
        env = Environment.objects.create(
            workspace=workspace,
            name="Default Environment",
            created_by=user,
        )
        workspace.active_environment = env
        workspace.save(update_fields=["active_environment", "updated_at"])

    existing_keys = set(env.variables.values_list("key", flat=True))
    added = 0
    for key in sorted(discovered_vars):
        if key not in existing_keys:
            EnvironmentVariable.objects.create(
                environment=env,
                key=key,
                value="",
                is_secret=("token" in key.lower() or "secret" in key.lower()),
                enabled=True,
            )
            added += 1
    return added


def import_collections_into_workspace(workspace, user, payload):
    """Import Hoppscotch or Postman collection JSON strictly into `workspace`."""
    discovered_vars = set()
    stats = {
        "format": "unknown",
        "collections_created": 0,
        "requests_created": 0,
        "variables_added": 0,
    }

    with transaction.atomic():
        # Hoppscotch export: list of collection dicts, or single collection dict with folders/requests
        if isinstance(payload, list):
            stats["format"] = "hoppscotch"
            for col_data in payload:
                if isinstance(col_data, dict):
                    _import_hopp_folder(
                        workspace=workspace,
                        user=user,
                        folder_data=col_data,
                        parent_collection=None,
                        parent_auth=col_data.get("auth"),
                        discovered_vars=discovered_vars,
                        stats=stats,
                    )
        elif isinstance(payload, dict) and ("folders" in payload or "requests" in payload):
            stats["format"] = "hoppscotch"
            _import_hopp_folder(
                workspace=workspace,
                user=user,
                folder_data=payload,
                parent_collection=None,
                parent_auth=payload.get("auth"),
                discovered_vars=discovered_vars,
                stats=stats,
            )
        elif isinstance(payload, dict) and "item" in payload:
            stats["format"] = "postman"
            info = payload.get("info") or {}
            root_col = Collection.objects.create(
                workspace=workspace,
                parent=None,
                name=(info.get("name") or "Imported Postman Collection").strip()[:120],
                description=(info.get("description") or "")[:500]
                if isinstance(info.get("description"), str)
                else "",
                created_by=user,
            )
            stats["collections_created"] += 1
            _import_postman_items(
                workspace=workspace,
                user=user,
                items=payload.get("item") or [],
                collection=root_col,
                parent_auth=payload.get("auth"),
                discovered_vars=discovered_vars,
                stats=stats,
            )
        else:
            raise ValueError(
                "Unsupported JSON format. Expected Hoppscotch collection array/object or Postman v2.1 collection."
            )

        stats["variables_added"] = _ensure_discovered_workspace_vars(
            workspace=workspace,
            user=user,
            discovered_vars=discovered_vars,
        )

    return stats


def _serialize_hopp_request(req):
    auth_cfg = req.auth_config or {}
    if req.auth_type == "bearer":
        auth = {
            "authType": "bearer",
            "authActive": True,
            "token": auth_cfg.get("token", ""),
        }
    elif req.auth_type == "basic":
        auth = {
            "authType": "basic",
            "authActive": True,
            "username": auth_cfg.get("username", ""),
            "password": auth_cfg.get("password", ""),
        }
    else:
        auth = {"authType": "none", "authActive": True}

    if req.body_type == "raw":
        ct_map = {
            "json": "application/json",
            "html": "text/html",
            "xml": "application/xml",
            "text": "text/plain",
        }
        body = {
            "contentType": ct_map.get(req.body_raw_format, "application/json"),
            "body": req.body_raw or "",
        }
    elif req.body_type == "urlencoded":
        body = {
            "contentType": "application/x-www-form-urlencoded",
            "body": [
                {
                    "key": item.get("key", ""),
                    "value": item.get("value", ""),
                    "active": bool(item.get("enabled", True)),
                }
                for item in (req.body_form or [])
            ],
        }
    elif req.body_type == "formdata":
        body = {
            "contentType": "multipart/form-data",
            "body": [
                {
                    "key": item.get("key", ""),
                    "value": item.get("value", ""),
                    "active": bool(item.get("enabled", True)),
                    "isFile": False,
                }
                for item in (req.body_form or [])
            ],
        }
    else:
        body = {"contentType": None, "body": None}

    return {
        "v": "17",
        "id": f"req_{req.id}",
        "name": req.name,
        "method": req.method,
        "endpoint": req.url or "",
        "params": [
            {
                "key": p.get("key", ""),
                "value": p.get("value", ""),
                "active": bool(p.get("enabled", True)),
                "description": "",
            }
            for p in (req.params or [])
        ],
        "headers": [
            {
                "key": h.get("key", ""),
                "value": h.get("value", ""),
                "active": bool(h.get("enabled", True)),
                "description": "",
            }
            for h in (req.headers or [])
        ],
        "auth": auth,
        "body": body,
        "preRequestScript": req.pre_request_script or "",
        "testScript": req.post_response_script or "",
        "responses": {},
        "description": None,
        "requestVariables": [],
    }


def _serialize_postman_request(req):
    auth_cfg = req.auth_config or {}
    auth = {"type": "noauth"}
    if req.auth_type == "bearer":
        auth = {
            "type": "bearer",
            "bearer": [{"key": "token", "value": auth_cfg.get("token", ""), "type": "string"}],
        }
    elif req.auth_type == "basic":
        auth = {
            "type": "basic",
            "basic": [
                {"key": "username", "value": auth_cfg.get("username", ""), "type": "string"},
                {"key": "password", "value": auth_cfg.get("password", ""), "type": "string"},
            ],
        }

    url_obj = {
        "raw": req.url or "",
        "query": [
            {
                "key": p.get("key", ""),
                "value": p.get("value", ""),
                "disabled": not bool(p.get("enabled", True)),
            }
            for p in (req.params or [])
        ],
    }

    body = {"mode": "none"}
    if req.body_type == "raw":
        body = {
            "mode": "raw",
            "raw": req.body_raw or "",
            "options": {"raw": {"language": req.body_raw_format or "json"}},
        }
    elif req.body_type in ("urlencoded", "formdata"):
        body = {
            "mode": req.body_type,
            req.body_type: [
                {
                    "key": item.get("key", ""),
                    "value": item.get("value", ""),
                    "disabled": not bool(item.get("enabled", True)),
                    "type": "text",
                }
                for item in (req.body_form or [])
            ],
        }

    events = []
    if (req.pre_request_script or "").strip():
        events.append(
            {
                "listen": "prerequest",
                "script": {
                    "type": "text/javascript",
                    "exec": (req.pre_request_script or "").splitlines(),
                },
            }
        )
    if (req.post_response_script or "").strip():
        events.append(
            {
                "listen": "test",
                "script": {
                    "type": "text/javascript",
                    "exec": (req.post_response_script or "").splitlines(),
                },
            }
        )

    item = {
        "name": req.name,
        "request": {
            "method": req.method,
            "header": [
                {
                    "key": h.get("key", ""),
                    "value": h.get("value", ""),
                    "disabled": not bool(h.get("enabled", True)),
                }
                for h in (req.headers or [])
            ],
            "auth": auth,
            "body": body,
            "url": url_obj,
        },
        "response": [],
    }
    if events:
        item["event"] = events
    return item


def export_collection_to_json(workspace, collection, fmt="hoppscotch"):
    """Export a collection and all nested subfolders/requests as Hoppscotch or Postman v2.1 JSON."""
    all_cols = list(workspace.collections.all())
    all_reqs = list(workspace.requests.all())

    subfolders_map = {}
    for c in all_cols:
        subfolders_map.setdefault(c.parent_id, []).append(c)

    reqs_map = {}
    for r in all_reqs:
        reqs_map.setdefault(r.collection_id, []).append(r)

    if (fmt or "").lower() == "postman":
        def build_pm_items(col_obj):
            items = [build_pm_folder(sub) for sub in subfolders_map.get(col_obj.id, [])]
            items.extend(
                _serialize_postman_request(r) for r in reqs_map.get(col_obj.id, [])
            )
            return items

        def build_pm_folder(col_obj):
            return {
                "name": col_obj.name,
                "description": col_obj.description or "",
                "item": build_pm_items(col_obj),
            }

        return {
            "info": {
                "name": collection.name,
                "description": collection.description or "",
                "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
            },
            "item": build_pm_items(collection),
        }

    def build_hopp_folder(col_obj):
        return {
            "id": f"col_{col_obj.id}",
            "name": col_obj.name,
            "folders": [build_hopp_folder(sub) for sub in subfolders_map.get(col_obj.id, [])],
            "requests": [
                _serialize_hopp_request(r) for r in reqs_map.get(col_obj.id, [])
            ],
            "data": "null",
        }

    return [build_hopp_folder(collection)]
