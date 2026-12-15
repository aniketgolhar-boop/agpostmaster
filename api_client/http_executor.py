"""HTTP/HTTPS request execution with workspace-scoped environment interpolation."""

import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus

from django.db import transaction

from .models import Environment, EnvironmentVariable, RequestHistory
from .permissions import can_edit_workspace, can_view_workspace
from .script_engine import RequestProxy, ResponseProxy, run_script

try:
    import requests as requests_lib
except ImportError:
    requests_lib = None


VAR_PATTERN = re.compile(r"(?:\{\{|<<)\s*([A-Za-z0-9_.-]+)\s*(?:\}\}|>>)")


def interpolate_variables(text, env_dict):
    """Replace {{var_name}} or <<var_name>> placeholders using only the active workspace environment."""
    if text is None:
        return ""
    text_str = str(text)

    def _replace(match):
        key = match.group(1)
        if key in env_dict:
            return str(env_dict[key])
        return match.group(0)

    return VAR_PATTERN.sub(_replace, text_str)


def _strip_json_comments(text):
    """Remove // and /* */ comments outside JSON string literals."""
    out = []
    i = 0
    n = len(text)
    in_string = False

    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            end = text.find("\n", i + 2)
            if end == -1:
                break
            i = end
            continue

        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                break
            i = end + 2
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def _strip_json_trailing_commas(text):
    """Remove trailing commas before } or ] outside JSON string literals."""
    out = []
    i = 0
    n = len(text)
    in_string = False

    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == ",":
            j = i + 1
            while j < n and text[j] in (" ", "\t", "\r", "\n"):
                j += 1
            if j < n and text[j] in ("}", "]"):
                i += 1
                continue

        out.append(ch)
        i += 1

    return "".join(out)


def _sanitize_json_payload(text):
    """Convert JSONC (with // comments or trailing commas) to strict RFC 8259 JSON."""
    if not text:
        return text
    no_comments = _strip_json_comments(text)
    return _strip_json_trailing_commas(no_comments)


def _normalize_url(url, params, env_dict):
    resolved = interpolate_variables(url or "", env_dict).strip()
    if not resolved:
        raise ValueError("Request URL cannot be empty.")

    if "://" not in resolved:
        lowered = resolved.lower()
        if lowered.startswith("localhost") or lowered.startswith("127.0.0.1"):
            resolved = "http://" + resolved
        else:
            resolved = "https://" + resolved

    query_pairs = []
    for item in params or []:
        if not isinstance(item, dict):
            continue
        if not item.get("enabled", True):
            continue
        key = interpolate_variables(item.get("key", ""), env_dict).strip()
        if not key:
            continue
        val = interpolate_variables(item.get("value", ""), env_dict)
        query_pairs.append((key, val))

    if query_pairs:
        parsed = urllib.parse.urlsplit(resolved)
        existing_qs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        merged_qs = existing_qs + query_pairs
        encoded_qs = urllib.parse.urlencode(merged_qs)
        resolved = urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, encoded_qs, parsed.fragment)
        )

    return resolved


def _detect_response_format(content_type, body_text):
    ct = (content_type or "").lower()
    stripped = (body_text or "").lstrip("\ufeff \t\r\n")

    if "json" in ct:
        return "json"
    if "html" in ct:
        return "html"
    if "xml" in ct:
        return "xml"

    if stripped.startswith("{") or stripped.startswith("["):
        try:
            json.loads(stripped)
            return "json"
        except Exception:
            pass
    if stripped.lower().startswith("<!doctype html") or stripped.lower().startswith("<html"):
        return "html"
    return "text"


def _pretty_markup(text):
    """Add readable indentation to single-line HTML/XML responses."""
    s = (text or "").lstrip("\ufeff").strip()
    if not s or "\n" in s:
        return s
    tokens = re.split(r"(?=<)|(?<=>)", s)
    lines = []
    indent = 0
    void_tags = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }
    for tok in tokens:
        part = tok.strip()
        if not part:
            continue
        if part.startswith("</"):
            indent = max(0, indent - 1)
            lines.append(("  " * indent) + part)
        elif part.startswith("<!") or part.startswith("<?"):
            lines.append(("  " * indent) + part)
        elif part.startswith("<") and part.endswith(">"):
            tag_match = re.match(r"<\s*([A-Za-z0-9:-]+)", part)
            tag_name = tag_match.group(1).lower() if tag_match else ""
            lines.append(("  " * indent) + part)
            if not part.endswith("/>") and tag_name not in void_tags:
                indent += 1
        else:
            lines.append(("  " * indent) + part)
    return "\n".join(lines)


def _format_pretty_body(body_text, detected_format):
    cleaned = (body_text or "").lstrip("\ufeff")
    if detected_format == "json" and cleaned:
        try:
            parsed = json.loads(cleaned)
            return json.dumps(parsed, indent=2, ensure_ascii=False)
        except Exception:
            return cleaned
    if detected_format in ("html", "xml") and cleaned:
        return _pretty_markup(cleaned)
    return cleaned


def _status_reason(status_code):
    if status_code is None:
        return ""
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return ""


def _send_http_via_requests(method, url, headers, data, json_data=None, files=None, timeout=30):
    resp = requests_lib.request(
        method=method,
        url=url,
        headers=headers,
        data=data,
        json=json_data,
        files=files,
        timeout=timeout,
    )
    return (
        resp.status_code,
        dict(resp.headers),
        resp.content,
        resp.text,
    )


def _send_http_via_urllib(method, url, headers, body_bytes, timeout=30):
    req = urllib.request.Request(
        url=url,
        data=body_bytes,
        headers=headers,
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            resp_headers = dict(resp.headers.items())
            charset = resp.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="replace")
            return resp.status, resp_headers, raw, text
    except urllib.error.HTTPError as err:
        raw = err.read() if err.fp else b""
        resp_headers = dict(err.headers.items()) if err.headers else {}
        text = raw.decode("utf-8", errors="replace")
        return err.code, resp_headers, raw, text


def _get_workspace_environment(workspace, environment_id=None):
    """Strictly load an environment belonging to `workspace` only."""
    if environment_id:
        env = Environment.objects.filter(id=environment_id, workspace=workspace).first()
        if env is None:
            raise ValueError(
                "Selected environment does not belong to this workspace."
            )
        return env

    if workspace.active_environment_id:
        env = Environment.objects.filter(
            id=workspace.active_environment_id, workspace=workspace
        ).first()
        if env is not None:
            return env

    return Environment.objects.filter(workspace=workspace).first()


def _persist_env_changes(environment, changes):
    """Apply pre/post script variable mutations strictly inside `environment`."""
    if environment is None or not changes:
        return
    with transaction.atomic():
        for change in changes:
            key = change["key"]
            action = change["action"]
            if action == "set":
                var_obj, created = EnvironmentVariable.objects.get_or_create(
                    environment=environment,
                    key=key,
                    defaults={"value": change["value"], "enabled": True},
                )
                if not created:
                    var_obj.value = change["value"]
                    var_obj.enabled = True
                    var_obj.save(update_fields=["value", "enabled", "updated_at"])
            elif action == "unset":
                EnvironmentVariable.objects.filter(
                    environment=environment, key=key
                ).delete()


def _prepare_request_context(workspace, user, payload):
    """Validate access, run pre-request script, and resolve URL/headers/body."""
    if not can_view_workspace(user, workspace):
        raise PermissionError("You do not have access to this workspace.")

    can_persist = can_edit_workspace(user, workspace)
    environment_id = payload.get("environment_id")
    environment = _get_workspace_environment(workspace, environment_id=environment_id)

    env_dict = {}
    if environment is not None:
        for var in environment.variables.filter(enabled=True):
            env_dict[var.key] = var.value

    method = (payload.get("method") or "GET").upper()
    raw_url = payload.get("url") or ""
    params = payload.get("params") or []
    raw_headers = payload.get("headers") or []
    auth_type = payload.get("auth_type") or "none"
    auth_config = payload.get("auth_config") or {}
    body_type = payload.get("body_type") or "none"
    body_raw_format = payload.get("body_raw_format") or "json"
    body_raw = payload.get("body_raw") or ""
    body_form = payload.get("body_form") or []
    pre_script = payload.get("pre_request_script") or ""

    headers_dict = {}
    for item in raw_headers:
        if isinstance(item, dict) and item.get("enabled", True):
            k = str(item.get("key", "")).strip()
            if k:
                headers_dict[k] = str(item.get("value", ""))

    script_logs = []
    all_env_changes = []

    pre_req_proxy = RequestProxy(
        method=method,
        url=raw_url,
        headers_dict=headers_dict,
        body=body_raw,
    )
    pre_result = run_script(
        code=pre_script,
        phase="pre-request",
        env_dict=env_dict,
        workspace_id=workspace.id,
        workspace_name=workspace.name,
        can_persist=can_persist,
        request_proxy=pre_req_proxy,
        response_proxy=None,
    )
    script_logs.extend(pre_result["logs"])
    all_env_changes.extend(pre_result["changes"])

    resolved_headers = {}
    for k, v in headers_dict.items():
        rk = interpolate_variables(k, env_dict).strip()
        if rk:
            resolved_headers[rk] = interpolate_variables(v, env_dict)

    has_auth_header = any(k.lower() == "authorization" for k in resolved_headers)
    if not has_auth_header:
        if auth_type == "bearer":
            token = interpolate_variables(auth_config.get("token", ""), env_dict).strip()
            if token:
                resolved_headers["Authorization"] = f"Bearer {token}"
        elif auth_type == "basic":
            username = interpolate_variables(auth_config.get("username", ""), env_dict)
            password = interpolate_variables(auth_config.get("password", ""), env_dict)
            encoded = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
            resolved_headers["Authorization"] = f"Basic {encoded}"

    resolved_url = _normalize_url(pre_req_proxy.url, params, env_dict)

    body_bytes = None
    body_text_out = ""
    form_fields = []
    data_payload = None
    files_payload = None
    has_ct = any(k.lower() == "content-type" for k in resolved_headers)

    if method not in ("GET", "HEAD") or body_type != "none":
        if body_type == "raw":
            interpolated_body = interpolate_variables(body_raw, env_dict)
            if body_raw_format == "json":
                interpolated_body = _sanitize_json_payload(interpolated_body)
            body_text_out = interpolated_body
            body_bytes = interpolated_body.encode("utf-8")
            data_payload = body_bytes
            if not has_ct:
                ct_map = {
                    "json": "application/json",
                    "html": "text/html",
                    "xml": "application/xml",
                    "text": "text/plain",
                }
                resolved_headers["Content-Type"] = ct_map.get(body_raw_format, "text/plain")
        elif body_type == "urlencoded":
            pairs = []
            for item in body_form:
                if isinstance(item, dict) and item.get("enabled", True):
                    fk = interpolate_variables(item.get("key", ""), env_dict).strip()
                    if fk:
                        fv = interpolate_variables(item.get("value", ""), env_dict)
                        pairs.append((fk, fv))
                        form_fields.append([fk, fv])
            encoded_form = urllib.parse.urlencode(pairs)
            body_text_out = encoded_form
            body_bytes = encoded_form.encode("utf-8")
            data_payload = pairs
            if not has_ct:
                resolved_headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif body_type == "formdata":
            form_dict = {}
            for item in body_form:
                if isinstance(item, dict) and item.get("enabled", True):
                    fk = interpolate_variables(item.get("key", ""), env_dict).strip()
                    if fk:
                        fv = interpolate_variables(item.get("value", ""), env_dict)
                        form_dict[fk] = fv
                        form_fields.append([fk, fv])
            if requests_lib is not None:
                files_payload = [(fk, (None, fv)) for fk, fv in form_dict.items()]
            else:
                boundary = f"----AGPostMasterBoundary{int(time.time() * 1000)}"
                parts = []
                for fk, fv in form_dict.items():
                    parts.append(
                        f"--{boundary}\r\n"
                        f'Content-Disposition: form-data; name="{fk}"\r\n\r\n'
                        f"{fv}\r\n"
                    )
                parts.append(f"--{boundary}--\r\n")
                body_bytes = "".join(parts).encode("utf-8")
                resolved_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"

    return {
        "environment": environment,
        "env_dict": env_dict,
        "can_persist": can_persist,
        "method": method,
        "resolved_url": resolved_url,
        "resolved_headers": resolved_headers,
        "body_type": body_type,
        "body_bytes": body_bytes,
        "body_text": body_text_out,
        "form_fields": form_fields,
        "data_payload": data_payload,
        "files_payload": files_payload,
        "pre_req_proxy": pre_req_proxy,
        "script_logs": script_logs,
        "all_env_changes": all_env_changes,
    }


def _finalize_request_context(
    workspace,
    user,
    ctx,
    status_code,
    resp_headers,
    resp_text,
    size_bytes,
    elapsed_ms,
    error_message,
    post_script,
    api_request_obj=None,
):
    """Run post-response script, persist env changes, record history, and format output."""
    environment = ctx["environment"]
    env_dict = ctx["env_dict"]
    can_persist = ctx["can_persist"]
    script_logs = list(ctx["script_logs"])
    all_env_changes = list(ctx["all_env_changes"])

    content_type = ""
    for hk, hv in (resp_headers or {}).items():
        if hk.lower() == "content-type":
            content_type = hv
            break

    detected_format = _detect_response_format(content_type, resp_text)
    pretty_body = _format_pretty_body(resp_text, detected_format)

    if not error_message and (post_script or "").strip():
        post_resp_proxy = ResponseProxy(
            status_code=status_code,
            headers_dict=resp_headers,
            body_text=resp_text,
            response_time_ms=elapsed_ms,
        )
        post_result = run_script(
            code=post_script,
            phase="post-response",
            env_dict=env_dict,
            workspace_id=workspace.id,
            workspace_name=workspace.name,
            can_persist=can_persist,
            request_proxy=ctx["pre_req_proxy"],
            response_proxy=post_resp_proxy,
        )
        script_logs.extend(post_result["logs"])
        all_env_changes.extend(post_result["changes"])

    if can_persist and environment is not None and all_env_changes:
        _persist_env_changes(environment, all_env_changes)

    RequestHistory.objects.create(
        workspace=workspace,
        api_request=api_request_obj,
        executed_by=user,
        method=ctx["method"],
        resolved_url=ctx["resolved_url"],
        status_code=status_code,
        response_time_ms=elapsed_ms,
        response_size_bytes=size_bytes,
        content_type=content_type[:120],
        response_headers=resp_headers or {},
        response_body=(resp_text or "")[:200000],
        script_logs=script_logs,
        error_message=error_message or "",
    )

    updated_env_vars = []
    if environment is not None:
        updated_env_vars = [
            {
                "id": v.id,
                "key": v.key,
                "value": v.value,
                "is_secret": v.is_secret,
                "enabled": v.enabled,
            }
            for v in environment.variables.all()
        ]

    return {
        "ok": not bool(error_message),
        "error": error_message or "",
        "status_code": status_code,
        "status_text": _status_reason(status_code),
        "response_time_ms": elapsed_ms,
        "response_size_bytes": size_bytes,
        "content_type": content_type,
        "detected_format": detected_format,
        "response_headers": resp_headers or {},
        "response_body": resp_text or "",
        "pretty_body": pretty_body,
        "resolved_url": ctx["resolved_url"],
        "request_headers_sent": ctx["resolved_headers"],
        "script_logs": script_logs,
        "env_updates": all_env_changes,
        "active_environment": {
            "id": environment.id,
            "name": environment.name,
            "workspace_id": workspace.id,
            "variables": updated_env_vars,
        }
        if environment
        else None,
    }


def execute_api_request(workspace, user, payload, api_request_obj=None):
    """Run pre-request script, send HTTP/HTTPS request, run post-response script, and persist env."""
    ctx = _prepare_request_context(workspace, user, payload)

    start_ts = time.perf_counter()
    status_code = None
    resp_headers = {}
    resp_raw = b""
    resp_text = ""
    error_message = ""

    try:
        if requests_lib is not None:
            status_code, resp_headers, resp_raw, resp_text = _send_http_via_requests(
                method=ctx["method"],
                url=ctx["resolved_url"],
                headers=ctx["resolved_headers"],
                data=ctx["data_payload"] if ctx["body_type"] != "raw" else ctx["body_bytes"],
                files=ctx["files_payload"],
            )
        else:
            status_code, resp_headers, resp_raw, resp_text = _send_http_via_urllib(
                method=ctx["method"],
                url=ctx["resolved_url"],
                headers=ctx["resolved_headers"],
                body_bytes=ctx["body_bytes"],
            )
    except Exception as exc:
        error_message = str(exc)

    elapsed_ms = int((time.perf_counter() - start_ts) * 1000)
    return _finalize_request_context(
        workspace=workspace,
        user=user,
        ctx=ctx,
        status_code=status_code,
        resp_headers=resp_headers,
        resp_text=resp_text,
        size_bytes=len(resp_raw),
        elapsed_ms=elapsed_ms,
        error_message=error_message,
        post_script=payload.get("post_response_script") or "",
        api_request_obj=api_request_obj,
    )


def prepare_browser_execution(workspace, user, payload):
    """Prepare a request (including pre-script & env interpolation) for browser-side fetch."""
    ctx = _prepare_request_context(workspace, user, payload)
    if ctx["can_persist"] and ctx["environment"] is not None and ctx["all_env_changes"]:
        _persist_env_changes(ctx["environment"], ctx["all_env_changes"])

    return {
        "method": ctx["method"],
        "url": ctx["resolved_url"],
        "headers": ctx["resolved_headers"],
        "body_type": ctx["body_type"],
        "body_text": ctx["body_text"],
        "form_fields": ctx["form_fields"],
        "environment_id": ctx["environment"].id if ctx["environment"] else None,
        "script_logs": ctx["script_logs"],
        "env_updates": ctx["all_env_changes"],
    }


def finalize_browser_execution(workspace, user, payload, api_request_obj=None):
    """Run post-response script, persist env changes, and log history for browser-side fetch."""
    if not can_view_workspace(user, workspace):
        raise PermissionError("You do not have access to this workspace.")

    can_persist = can_edit_workspace(user, workspace)
    environment = _get_workspace_environment(
        workspace, environment_id=payload.get("environment_id")
    )
    env_dict = {}
    if environment is not None:
        for var in environment.variables.filter(enabled=True):
            env_dict[var.key] = var.value

    method = (payload.get("method") or "GET").upper()
    resolved_url = payload.get("resolved_url") or ""
    request_headers = payload.get("request_headers") or {}
    resp_text = payload.get("response_body") or ""
    size_bytes = len(resp_text.encode("utf-8"))

    ctx = {
        "environment": environment,
        "env_dict": env_dict,
        "can_persist": can_persist,
        "method": method,
        "resolved_url": resolved_url,
        "resolved_headers": request_headers,
        "pre_req_proxy": RequestProxy(
            method=method,
            url=resolved_url,
            headers_dict=dict(request_headers),
            body="",
        ),
        "script_logs": list(payload.get("pre_logs") or []),
        "all_env_changes": [],
    }

    result = _finalize_request_context(
        workspace=workspace,
        user=user,
        ctx=ctx,
        status_code=payload.get("status_code"),
        resp_headers=payload.get("response_headers") or {},
        resp_text=resp_text,
        size_bytes=size_bytes,
        elapsed_ms=int(payload.get("response_time_ms") or 0),
        error_message=payload.get("error") or "",
        post_script=payload.get("post_response_script") or "",
        api_request_obj=api_request_obj,
    )
    # Include pre-request env updates in summary if any occurred
    pre_updates = payload.get("pre_env_updates") or []
    if pre_updates:
        result["env_updates"] = list(pre_updates) + result["env_updates"]
    return result
