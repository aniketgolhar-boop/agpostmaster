"""Workspace-scoped pre-request and post-response script execution engine.

Supports Python syntax natively as well as common Postman JavaScript patterns
(const/let/var, // comments, ===, true/false/null, if (...) { ... }, pm.* API).
All environment reads/writes are strictly isolated to the current workspace's
active environment.
"""

import base64
import datetime
import hashlib
import json
import re
import time
import uuid


class AttrDict(dict):
    """Dict subclass allowing both dot-access (obj.token) and key-access (obj['token'])."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            return None

    def __setattr__(self, name, value):
        self[name] = _wrap_attr(value)

    def __delattr__(self, name):
        if name in self:
            del self[name]


def _wrap_attr(value):
    if isinstance(value, dict) and not isinstance(value, AttrDict):
        return AttrDict({k: _wrap_attr(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_wrap_attr(item) for item in value]
    return value


class WorkspaceEnvironmentProxy:
    """Exposes pm.environment.* bound strictly to one workspace's active environment."""

    def __init__(self, env_dict, workspace_id, workspace_name, can_persist, logs):
        self._env = env_dict
        self._workspace_id = workspace_id
        self._workspace_name = workspace_name
        self._can_persist = can_persist
        self._logs = logs
        self.changes = []  # [{"key": ..., "value": ..., "action": "set"|"unset"}]

    def get(self, key, default=""):
        return self._env.get(str(key), default)

    def set(self, key, value):
        key_str = str(key)
        val_str = "" if value is None else str(value)
        self._env[key_str] = val_str
        self.changes.append(
            {
                "key": key_str,
                "value": val_str,
                "action": "set",
                "persisted": self._can_persist,
                "workspace_id": self._workspace_id,
            }
        )
        if self._can_persist:
            self._logs.append(
                f"[env:{self._workspace_name}] Set '{key_str}'"
            )
        else:
            self._logs.append(
                f"[env:{self._workspace_name}] View-only mode: '{key_str}' updated for preview only (not saved)."
            )
        return val_str

    def unset(self, key):
        key_str = str(key)
        self._env.pop(key_str, None)
        self.changes.append(
            {
                "key": key_str,
                "value": "",
                "action": "unset",
                "persisted": self._can_persist,
                "workspace_id": self._workspace_id,
            }
        )
        if self._can_persist:
            self._logs.append(
                f"[env:{self._workspace_name}] Unset '{key_str}'"
            )

    def has(self, key):
        return str(key) in self._env

    def clear(self):
        for k in list(self._env.keys()):
            self.unset(k)

    def toObject(self):
        return AttrDict(self._env)


class RequestHeadersProxy:
    """Allows pre-request scripts to read or mutate outgoing request headers."""

    def __init__(self, headers_dict):
        self._headers = headers_dict

    def add(self, item):
        if isinstance(item, dict) and item.get("key"):
            self._headers[str(item["key"])] = str(item.get("value", ""))

    def upsert(self, item):
        self.add(item)

    def remove(self, key):
        target = str(key).lower()
        for existing in list(self._headers.keys()):
            if existing.lower() == target:
                del self._headers[existing]

    def get(self, key, default=None):
        target = str(key).lower()
        for existing, val in self._headers.items():
            if existing.lower() == target:
                return val
        return default

    def __getitem__(self, key):
        val = self.get(key)
        if val is None:
            raise KeyError(key)
        return val

    def __setitem__(self, key, value):
        self._headers[str(key)] = str(value)


class RequestProxy:
    """Exposes pm.request inside pre/post scripts."""

    def __init__(self, method, url, headers_dict, body=""):
        self.method = method
        self.url = url
        self.headers = RequestHeadersProxy(headers_dict)
        self.body = body


class ResponseHeadersProxy(AttrDict):
    """Case-insensitive header lookup for pm.response.headers."""

    def get(self, key, default=None):
        target = str(key).lower()
        for k, v in self.items():
            if str(k).lower() == target:
                return v
        return default


class ResponseProxy:
    """Exposes pm.response inside post-response scripts."""

    def __init__(self, status_code, headers_dict, body_text, response_time_ms):
        self.code = status_code
        self.status = status_code
        self.headers = ResponseHeadersProxy(headers_dict or {})
        self._body = body_text or ""
        self.responseTime = response_time_ms
        self._json_cache = None

    def text(self):
        return self._body

    def json(self):
        if self._json_cache is None:
            cleaned = (self._body or "").lstrip("\ufeff")
            parsed = json.loads(cleaned)
            self._json_cache = _wrap_attr(parsed)
        return self._json_cache


class ConsoleProxy:
    """Captures console.log / print outputs into script logs."""

    def __init__(self, logs, phase):
        self._logs = logs
        self._phase = phase

    def _emit(self, level, *args):
        rendered = []
        for a in args:
            if isinstance(a, (dict, list)):
                try:
                    rendered.append(json.dumps(a))
                except Exception:
                    rendered.append(str(a))
            else:
                rendered.append(str(a))
        self._logs.append(f"[{self._phase}] {level}{' '.join(rendered)}")

    def log(self, *args):
        self._emit("", *args)

    def info(self, *args):
        self._emit("INFO: ", *args)

    def warn(self, *args):
        self._emit("WARN: ", *args)

    def error(self, *args):
        self._emit("ERROR: ", *args)


class ExpectAssertion:
    """Minimal pm.expect(val).to.eql(...) helper for Postman-style tests."""

    def __init__(self, actual):
        self.actual = actual
        self._negated = False

    @property
    def to(self):
        return self

    @property
    def be(self):
        return self

    @property
    def have(self):
        return self

    @property
    def not_(self):
        self._negated = not self._negated
        return self

    def _check(self, cond, message):
        if self._negated:
            cond = not cond
        if not cond:
            raise AssertionError(message)

    def eql(self, expected):
        self._check(self.actual == expected, f"Expected {self.actual!r} == {expected!r}")

    def equal(self, expected):
        self.eql(expected)

    def include(self, item):
        self._check(
            item in (self.actual or ""),
            f"Expected {self.actual!r} to include {item!r}",
        )

    def status(self, code):
        self.eql(code)


class PMContext:
    """Main `pm` object exposed to pre-request and post-response scripts."""

    def __init__(self, env_proxy, request_proxy, response_proxy, logs):
        self.environment = env_proxy
        self.variables = env_proxy
        self.collectionVariables = env_proxy
        self.globals = env_proxy
        self.request = request_proxy
        self.response = response_proxy
        self._logs = logs

    def test(self, name, fn):
        try:
            fn()
            self._logs.append(f"[PASS] {name}")
        except Exception as exc:
            self._logs.append(f"[FAIL] {name}: {exc}")

    def expect(self, actual):
        return ExpectAssertion(actual)


_JS_HINTS_RE = re.compile(
    r"(^|\s)(const|let|var)\s+|export\s*\{|//|/\*|===|!==|\b(true|false|null)\b|\b(if|else\s+if|while)\s*\([^)]*\)\s*\{|(else|try|finally)\s*\{"
)


def _tokenize_js_segments(code):
    """Split source into ('code', text) and ('lit', text) segments so strings are untouched."""
    segments = []
    i = 0
    n = len(code)
    buf = []

    def flush_code():
        if buf:
            segments.append(("code", "".join(buf)))
            buf.clear()

    while i < n:
        ch = code[i]
        # Line comment //
        if ch == "/" and i + 1 < n and code[i + 1] == "/":
            flush_code()
            end = code.find("\n", i)
            if end == -1:
                end = n
            segments.append(("comment", "#" + code[i + 2 : end]))
            i = end
            continue
        # Block comment /* ... */
        if ch == "/" and i + 1 < n and code[i + 1] == "*":
            flush_code()
            end = code.find("*/", i + 2)
            if end == -1:
                end = n
            else:
                end += 2
            comment_lines = code[i + 2 : end - 2 if code[end - 2 : end] == "*/" else end].splitlines()
            segments.append(("comment", "\n".join("# " + line for line in comment_lines)))
            i = end
            continue
        # String literals: ', ", `
        if ch in ("'", '"', "`"):
            flush_code()
            quote = ch
            j = i + 1
            while j < n:
                if code[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if code[j] == quote:
                    j += 1
                    break
                j += 1
            lit = code[i:j]
            if quote == "`":
                lit = _convert_template_literal(lit)
            segments.append(("lit", lit))
            i = j
            continue
        buf.append(ch)
        i += 1

    flush_code()
    return segments


def _convert_template_literal(lit):
    """Convert JS template literal `hello ${x}` to Python f-string or regular string."""
    inner = lit[1:-1] if len(lit) >= 2 and lit[-1] == "`" else lit[1:]
    escaped = inner.replace('"', '\\"')
    if "${" in escaped:
        converted = re.sub(r"\$\{([^}]+)\}", r"{\1}", escaped)
        return f'f"{converted}"'
    return f'"{escaped}"'


def _replace_js_operators_in_chunk(chunk):
    chunk = re.sub(r"\bexport\s*\{\s*\}\s*;?", "", chunk)
    chunk = re.sub(r"\b(?:const|let|var)\s+", "", chunk)
    chunk = chunk.replace("===", "==").replace("!==", "!=")
    chunk = chunk.replace("&&", " and ").replace("||", " or ")
    chunk = re.sub(r"(?<![=!<>])!(?!=)", " not ", chunk)
    chunk = re.sub(r"\btrue\b", "True", chunk)
    chunk = re.sub(r"\bfalse\b", "False", chunk)
    chunk = re.sub(r"\bnull\b", "None", chunk)
    chunk = re.sub(r"\bundefined\b", "None", chunk)
    chunk = re.sub(r";\s*(?=\n|$)", "", chunk)
    chunk = chunk.replace(";", "\n")
    return chunk


def _convert_js_blocks_to_python(source):
    """Convert JS brace-delimited if/else blocks to Python indentation while preserving dict literals."""
    lines_out = []
    indent = 0
    block_stack = []  # 'BLOCK' or 'DICT'
    i = 0
    n = len(source)

    def current_indent():
        return "    " * indent

    # Simple token-aware scanner on already-normalized chunks (strings preserved by placeholder)
    placeholders = []

    def mask_strings(text):
        segs = _tokenize_js_segments(text)
        parts = []
        for kind, val in segs:
            if kind == "lit":
                token = f"__STR_LIT_{len(placeholders)}__"
                placeholders.append(val)
                parts.append(token)
            elif kind == "comment":
                parts.append(val)
            else:
                parts.append(_replace_js_operators_in_chunk(val))
        return "".join(parts)

    masked = mask_strings(source)

    # Convert `else if (...) {` -> `elif ...:`, `if (...) {` -> `if ...:`,
    # single-line `if (...) stmt`, `else {`, `try {`, `catch (e) {`, and `finally {`.
    out = []

    def mark_block_non_empty():
        for entry in reversed(block_stack):
            if entry["type"] == "BLOCK":
                entry["has_code"] = True
                break

    def open_block(header_line, next_pos):
        nonlocal indent, i
        mark_block_non_empty()
        out.append(header_line + "\n")
        indent += 1
        block_stack.append({"type": "BLOCK", "has_code": False})
        out.append(current_indent())
        i = next_pos
        while i < len(masked) and masked[i] in (" ", "\t", "\r", "\n"):
            i += 1

    while i < len(masked):
        ch = masked[i]

        # Skip comments to end of line
        if ch == "#":
            end = masked.find("\n", i)
            if end == -1:
                end = len(masked)
            out.append(masked[i:end])
            i = end
            continue

        m_elseif = re.match(r"\belse\s+if\s*\(", masked[i:])
        m_if = re.match(r"\bif\s*\(", masked[i:]) if not m_elseif else None
        m_else = re.match(r"\belse\s*\{", masked[i:]) if not m_elseif else None
        m_try = re.match(r"\btry\s*\{", masked[i:])
        m_catch = re.match(r"\bcatch(?:\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\))?\s*\{", masked[i:])
        m_finally = re.match(r"\bfinally\s*\{", masked[i:])

        if m_elseif or m_if:
            kw = "elif" if m_elseif else "if"
            start_paren = i + (m_elseif.end() - 1 if m_elseif else m_if.end() - 1)
            depth = 1
            j = start_paren + 1
            while j < len(masked) and depth > 0:
                if masked[j] == "(":
                    depth += 1
                elif masked[j] == ")":
                    depth -= 1
                j += 1
            cond = masked[start_paren + 1 : j - 1].strip()
            rest = masked[j:].lstrip(" \t")
            if rest.startswith("{"):
                brace_pos = masked.find("{", j)
                open_block(f"{kw} {cond}:", brace_pos + 1)
                continue
            # Single-line braceless `if (cond) stmt`
            eol = masked.find("\n", j)
            if eol == -1:
                eol = len(masked)
            inline_stmt = masked[j:eol].strip()
            if inline_stmt and not inline_stmt.startswith(":"):
                mark_block_non_empty()
                out.append(f"{kw} {cond}: {inline_stmt}")
                i = eol
                continue

        if m_else:
            brace_pos = i + m_else.end() - 1
            open_block("else:", brace_pos + 1)
            continue

        if m_try:
            brace_pos = i + m_try.end() - 1
            open_block("try:", brace_pos + 1)
            continue

        if m_catch:
            err_var = m_catch.group(1)
            header = f"except Exception as {err_var}:" if err_var else "except Exception:"
            brace_pos = i + m_catch.end() - 1
            open_block(header, brace_pos + 1)
            continue

        if m_finally:
            brace_pos = i + m_finally.end() - 1
            open_block("finally:", brace_pos + 1)
            continue

        if ch == "{":
            mark_block_non_empty()
            block_stack.append({"type": "DICT", "has_code": True})
            out.append("{")
            i += 1
            continue

        if ch == "}":
            if block_stack and block_stack[-1]["type"] == "BLOCK":
                blk = block_stack.pop()
                if not blk["has_code"]:
                    out.append("pass")
                indent = max(0, indent - 1)
                out.append("\n" + current_indent())
                i += 1
                while i < len(masked) and masked[i] in (" ", "\t", "\r", "\n"):
                    i += 1
                continue
            elif block_stack:
                block_stack.pop()
            out.append("}")
            i += 1
            continue

        if ch == "\n":
            out.append("\n" + current_indent())
            i += 1
            while i < len(masked) and masked[i] in (" ", "\t"):
                i += 1
            continue

        if ch not in (" ", "\t", "\r"):
            mark_block_non_empty()
        out.append(ch)
        i += 1

    result = "".join(out)
    for idx, lit in enumerate(placeholders):
        result = result.replace(f"__STR_LIT_{idx}__", lit)
    return result


def prepare_script(code):
    """Prepare Python or Postman-JS-like script for Python execution."""
    stripped = (code or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not stripped:
        return ""
    if _JS_HINTS_RE.search(stripped):
        return _convert_js_blocks_to_python(stripped)
    return stripped


def run_script(
    code,
    phase,
    env_dict,
    workspace_id,
    workspace_name,
    can_persist,
    request_proxy,
    response_proxy=None,
):
    """Execute a pre-request or post-response script inside a restricted sandbox."""
    logs = []
    env_proxy = WorkspaceEnvironmentProxy(
        env_dict=env_dict,
        workspace_id=workspace_id,
        workspace_name=workspace_name,
        can_persist=can_persist,
        logs=logs,
    )
    if not code or not code.strip():
        return {"logs": logs, "changes": [], "error": None}

    console = ConsoleProxy(logs, phase)
    pm = PMContext(
        env_proxy=env_proxy,
        request_proxy=request_proxy,
        response_proxy=response_proxy,
        logs=logs,
    )

    safe_builtins = {
        "True": True,
        "False": False,
        "None": None,
        "len": len,
        "str": str,
        "int": int,
        "float": float,
        "bool": bool,
        "dict": dict,
        "list": list,
        "tuple": tuple,
        "set": set,
        "enumerate": enumerate,
        "range": range,
        "zip": zip,
        "sorted": sorted,
        "isinstance": isinstance,
        "min": min,
        "max": max,
        "sum": sum,
        "abs": abs,
        "round": round,
        "any": any,
        "all": all,
        "String": str,
        "Number": float,
        "Boolean": bool,
        "Exception": Exception,
        "print": lambda *a, **kw: console.log(*a),
    }

    exec_globals = {
        "__builtins__": safe_builtins,
        "pm": pm,
        "console": console,
        "json": json,
        "re": re,
        "base64": base64,
        "hashlib": hashlib,
        "time": time,
        "datetime": datetime,
        "uuid": uuid,
    }

    try:
        compiled_source = prepare_script(code)
        compiled = compile(compiled_source, f"<{phase}-script>", "exec")
        exec(compiled, exec_globals, exec_globals)
        return {"logs": logs, "changes": env_proxy.changes, "error": None}
    except Exception as exc:
        err_msg = f"[{phase}] Script error ({type(exc).__name__}): {exc}"
        logs.append(err_msg)
        return {"logs": logs, "changes": env_proxy.changes, "error": err_msg}
