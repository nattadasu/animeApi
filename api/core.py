"""Shared sans-I/O request handler for both Cloudflare Worker and Flask adapters.

Pure Python stdlib only — no Flask, no Workers SDK, and no top-level file I/O or
JSON parsing so Cloudflare Python Worker startup stays minimal.
"""

import hashlib
import json
from collections.abc import Callable
from os.path import abspath, dirname, join
from time import time
from typing import Any
from urllib.parse import parse_qs, unquote

try:
    from .utils import (
        ANIMEAPI_JSON_URL,
        ANIMEAPI_TSV_URL,
        API_VERSION,
        NO_CACHE_PATHS,
        REPO_URL,
        clean_platform_id,
        deprecated_platform_payload,
        extract_redirect_params,
        invalid_trakt_redirect_id,
        is_season_zero,
        is_valid_target,
        resolve_platform,
        resolve_target_uri,
    )
except ImportError:
    from utils import (
        ANIMEAPI_JSON_URL,
        ANIMEAPI_TSV_URL,
        API_VERSION,
        NO_CACHE_PATHS,
        REPO_URL,
        clean_platform_id,
        deprecated_platform_payload,
        extract_redirect_params,
        invalid_trakt_redirect_id,
        is_season_zero,
        is_valid_target,
        resolve_platform,
        resolve_target_uri,
    )

_API_DIR = dirname(abspath(__file__))
_CACHE_CONTROL = "public, max-age=86400, s-maxage=86400"
_MAX_IF_NONE_MATCH_LEN = 4096
_MAX_IF_NONE_MATCH_TAGS = 32
_MAX_PLATFORM_ID_LEN = 256
# Initialized lazily on the first request: Workers freeze the global clock at 0
# during snapshot/startup (Spectre mitigation).
_runtime_start: float | None = None

_REDIRECT_PATHS = {
    "/": REPO_URL,
    "/animeapi.json": ANIMEAPI_JSON_URL,
    "/aa.json": ANIMEAPI_JSON_URL,
    "/animeApi.json": ANIMEAPI_JSON_URL,
    "/animeApi": ANIMEAPI_JSON_URL,
    "/animeapi": ANIMEAPI_JSON_URL,
    "/aa": ANIMEAPI_JSON_URL,
    "/animeapi.tsv": ANIMEAPI_TSV_URL,
    "/animeApi.tsv": ANIMEAPI_TSV_URL,
    "/aa.tsv": ANIMEAPI_TSV_URL,
}

# Lazy-loaded process/isolate caches (populated on first request, never at startup).
_status_cache: tuple[str, bytes, str, bytes, str] | None = None
_server_updated_cache: str | None = None
_server_updated_fallback: Callable[[], str] | None = None
_static_cache: dict[str, tuple[bytes, str, str]] = {}


class ApiResult:
    """Adapter-agnostic HTTP response produced by the shared handler."""

    __slots__ = ("body", "headers", "status")

    def __init__(self, status: int, body: bytes | None, headers: dict[str, str]):
        self.status = status
        self.body = body
        self.headers = headers


class LookupPlan:
    """Describes the single data lookup an adapter must perform to finish a request."""

    __slots__ = (
        "if_none_match",
        "is_head",
        "israw",
        "kind",
        "path",
        "platform",
        "platform_id",
        "raw_platform_id",
        "req_start",
        "target",
    )

    def __init__(
        self,
        kind: str,
        path: str,
        platform: str,
        platform_id: str,
        raw_platform_id: str,
        *,
        target: str = "",
        israw: bool = False,
        is_head: bool = False,
        if_none_match: str | None = None,
        req_start: float,
    ):
        self.kind = kind
        self.path = path
        self.platform = platform
        self.platform_id = platform_id
        self.raw_platform_id = raw_platform_id
        self.target = target
        self.israw = israw
        self.is_head = is_head
        self.if_none_match = if_none_match
        self.req_start = req_start


def set_server_updated_fallback(fn: Callable[[], str] | None) -> None:
    """Register an optional fallback (e.g. git) when .server_updated is absent."""
    global _server_updated_fallback, _server_updated_cache
    _server_updated_fallback = fn
    _server_updated_cache = None


def _etag(body: bytes) -> str:
    return f'"{hashlib.sha256(body).hexdigest()}"'


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match or len(if_none_match) > _MAX_IF_NONE_MATCH_LEN:
        return False
    target = etag.removeprefix("W/").strip()
    parts = if_none_match.split(",", _MAX_IF_NONE_MATCH_TAGS + 1)
    if len(parts) > _MAX_IF_NONE_MATCH_TAGS:
        return False
    for raw in parts:
        candidate = raw.strip()
        if candidate == "*":
            return True
        if candidate.removeprefix("W/").strip() == target:
            return True
    return False


def _load_status() -> tuple[str, bytes, str, bytes, str]:
    """Return cached (api_updated, status_body, status_etag, updated_body, updated_etag)."""
    global _status_cache
    if _status_cache is not None:
        return _status_cache
    from datetime import UTC
    from datetime import datetime as dtime

    with open(join(_API_DIR, "status.json"), "r", encoding="utf-8") as file_:
        raw_text = file_.read()
    status_data = json.loads(raw_text)
    updated_ts = status_data["updated"]["timestamp"]
    api_updated = str(updated_ts)
    status_body = raw_text.encode("utf-8")
    formatted = dtime.fromtimestamp(updated_ts, tz=UTC).strftime(
        "%m/%d/%Y %H:%M:%S UTC"
    )
    updated_body = f"Updated on {formatted}".encode()
    _status_cache = (
        api_updated,
        status_body,
        _etag(status_body),
        updated_body,
        _etag(updated_body),
    )
    return _status_cache


def get_api_updated() -> str:
    """Return the cached X-ANIMEAPI-UPDATED header value."""
    return _load_status()[0]


def get_server_updated() -> str:
    """Return the cached X-ANIMEAPI-SERVER-UPDATED header value."""
    global _server_updated_cache
    if _server_updated_cache is not None:
        return _server_updated_cache
    try:
        with open(join(_API_DIR, ".server_updated"), "r", encoding="utf-8") as file_:
            _server_updated_cache = file_.read().strip()
            return _server_updated_cache
    except FileNotFoundError:
        pass
    if _server_updated_fallback is not None:
        _server_updated_cache = _server_updated_fallback()
    else:
        _server_updated_cache = str(int(time()))
    return _server_updated_cache


def _load_static(
    filename: str, content_type: str, *, compact_json: bool = False
) -> tuple[bytes, str, str]:
    cached = _static_cache.get(filename)
    if cached is not None:
        return cached
    with open(join(_API_DIR, filename), "r", encoding="utf-8") as file_:
        text = file_.read()
    if compact_json:
        body = json.dumps(json.loads(text), separators=(",", ":")).encode("utf-8")
    else:
        body = text.encode("utf-8")
    entry = (body, content_type, _etag(body))
    _static_cache[filename] = entry
    return entry


def base_headers() -> dict[str, str]:
    """Return standard headers attached to every API response."""
    return {
        "X-ANIMEAPI-VERSION": API_VERSION,
        "X-ANIMEAPI-UPDATED": get_api_updated(),
        "X-ANIMEAPI-SERVER-UPDATED": get_server_updated(),
        "Access-Control-Allow-Origin": "*",
        "X-Content-Type-Options": "nosniff",
    }


def finalize_response(
    path: str,
    body: bytes | None,
    *,
    status: int = 200,
    content_type: str | None = None,
    extra_headers: dict[str, str] | None = None,
    etag: str | None = None,
    if_none_match: str | None = None,
    is_head: bool = False,
) -> ApiResult:
    """Apply standard headers, caching, ETag, 304 conditional check, and HEAD handling."""
    headers = base_headers()
    if extra_headers:
        headers.update(extra_headers)

    cacheable = path not in NO_CACHE_PATHS and status < 400
    if cacheable:
        headers["Cache-Control"] = _CACHE_CONTROL

    if cacheable and status == 200 and body is not None:
        tag = etag if etag is not None else _etag(body)
        headers["ETag"] = tag
        if _etag_matches(if_none_match, tag):
            return ApiResult(304, None, headers)

    if content_type is not None:
        headers["Content-Type"] = content_type

    return ApiResult(status, None if is_head else body, headers)


def json_result(
    path: str,
    data: dict[str, Any],
    *,
    status: int = 200,
    extra_headers: dict[str, str] | None = None,
    if_none_match: str | None = None,
    is_head: bool = False,
) -> ApiResult:
    """Encode a dict as compact UTF-8 JSON and finalize headers."""
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return finalize_response(
        path,
        body,
        status=status,
        content_type="application/json",
        extra_headers=extra_headers,
        if_none_match=if_none_match,
        is_head=is_head,
    )


def error_result(
    path: str,
    error: str,
    code: int,
    message: str,
    *,
    is_head: bool = False,
) -> ApiResult:
    """Build a standard JSON error response."""
    return json_result(
        path,
        {"error": error, "code": code, "message": message},
        status=code,
        is_head=is_head,
    )


def _redirect_result(path: str, location: str, *, is_head: bool = False) -> ApiResult:
    if "\r" in location or "\n" in location:
        return error_result(
            path,
            "Internal server error",
            500,
            "Invalid redirect target",
            is_head=is_head,
        )
    return finalize_response(
        path,
        None,
        status=302,
        extra_headers={"Location": location},
        is_head=is_head,
    )


def _decode_entry(data: str | bytes | dict[str, Any]) -> dict[str, Any] | None:
    if isinstance(data, dict):
        return data
    try:
        parsed = json.loads(data)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def plan_request(
    method: str,
    raw_path: str,
    query: str,
    *,
    if_none_match: str | None = None,
    req_start: float | None = None,
    decode_path: bool = True,
) -> ApiResult | LookupPlan:
    """Handle non-DB routes directly, or return a LookupPlan for the single DB lookup."""
    start = req_start if req_start is not None else time()
    global _runtime_start
    if _runtime_start is None:
        _runtime_start = start
    method_upper = method.upper()
    path = unquote(raw_path) if decode_path else raw_path
    is_head = method_upper == "HEAD"

    if method_upper not in ("GET", "HEAD"):
        return json_result(
            path,
            {"error": "Method Not Allowed", "code": 405},
            status=405,
            extra_headers={"Allow": "GET, HEAD"},
        )

    # 1. Static redirects (/, /animeapi.json, /animeapi.tsv, etc.)
    redirect_url = _REDIRECT_PATHS.get(path)
    if redirect_url is not None:
        return _redirect_result(path, redirect_url, is_head=is_head)

    # 2. Cached metadata routes
    if path == "/status":
        _, status_body, status_etag, _, _ = _load_status()
        return finalize_response(
            path,
            status_body,
            content_type="application/json",
            etag=status_etag,
            if_none_match=if_none_match,
            is_head=is_head,
        )

    if path == "/updated":
        _, _, _, updated_body, updated_etag = _load_status()
        return finalize_response(
            path,
            updated_body,
            content_type="text/plain; charset=utf-8",
            etag=updated_etag,
            if_none_match=if_none_match,
            is_head=is_head,
        )

    if path in ("/schema.json", "/schema"):
        body, content_type, etag = _load_static(
            "schema.json", "application/json", compact_json=True
        )
        return finalize_response(
            path,
            body,
            content_type=content_type,
            etag=etag,
            if_none_match=if_none_match,
            is_head=is_head,
        )

    if path in ("/openapi.yaml", "/openapi"):
        body, content_type, etag = _load_static(
            "openapi.yaml", "text/yaml; charset=utf-8"
        )
        return finalize_response(
            path,
            body,
            content_type=content_type,
            etag=etag,
            if_none_match=if_none_match,
            is_head=is_head,
        )

    if path == "/robots.txt":
        body, content_type, etag = _load_static(
            "robots.txt", "text/plain; charset=utf-8"
        )
        return finalize_response(
            path,
            body,
            content_type=content_type,
            etag=etag,
            if_none_match=if_none_match,
            is_head=is_head,
        )

    # 3. Health probe
    if path in ("/heartbeat", "/ping"):
        return LookupPlan(
            "heartbeat",
            path,
            "myanimelist",
            "1",
            "1",
            is_head=is_head,
            req_start=start,
        )

    # 4. Redirect endpoint (/rd, /redirect)
    if path in ("/rd", "/redirect"):
        params = {
            key: values[0] if values else ""
            for key, values in parse_qs(query, keep_blank_values=True).items()
        }
        platform, platform_id, target, israw = extract_redirect_params(params)

        if not platform:
            return error_result(
                path,
                "Invalid platform",
                400,
                "Platform not found, please specify platform by adding `platform` parameter.",
                is_head=is_head,
            )
        if not platform_id:
            return error_result(
                path,
                "Invalid platform ID",
                400,
                "Platform ID not found, please specify platform ID by adding `platform_id` parameter",
                is_head=is_head,
            )
        raw_id = str(platform_id)
        if len(raw_id) > _MAX_PLATFORM_ID_LEN:
            return error_result(
                path,
                "Invalid platform ID",
                400,
                "Platform ID is too long",
                is_head=is_head,
            )
        if platform in ("kurozora", "myanili"):
            return error_result(
                path,
                "Invalid platform source",
                400,
                f"Platform `{platform}` is not supported as redirect source (one-way)",
                is_head=is_head,
            )
        if not is_valid_target(target):
            return error_result(
                path,
                "Invalid target",
                400,
                f"Target {target} not found",
                is_head=is_head,
            )
        if platform == "trakt":
            bad_id = invalid_trakt_redirect_id(raw_id)
            if bad_id is not None:
                return error_result(
                    path,
                    "Invalid Trakt ID",
                    400,
                    f"Trakt ID for {bad_id} is not an `int`. Please convert the slug to `int` ID using Trakt API to proceed.",
                    is_head=is_head,
                )
        if platform == "themoviedb" and "/" not in raw_id:
            raw_id = f"movie/{raw_id}"

        return LookupPlan(
            "redirect",
            path,
            platform,
            clean_platform_id(raw_id),
            raw_id,
            target=target,
            israw=israw,
            is_head=is_head,
            req_start=start,
        )

    # 5. Platform lookup (/<platform>/<platform_id>)
    if path.count("/") >= 2:
        raw_platform, raw_id = path.lstrip("/").split("/", 1)
        if raw_platform and raw_id:
            platform = resolve_platform(raw_platform.lower())
            if not is_valid_target(platform):
                return error_result(
                    path,
                    "Not found",
                    404,
                    f"Platform {platform} not found or not supported",
                    is_head=is_head,
                )
            if len(raw_id) > _MAX_PLATFORM_ID_LEN:
                return error_result(
                    path,
                    "Invalid platform ID",
                    400,
                    "Platform ID is too long",
                    is_head=is_head,
                )
            if is_season_zero(raw_id):
                return error_result(
                    path,
                    "Invalid season",
                    400,
                    "Season 0 is not allowed",
                    is_head=is_head,
                )
            return LookupPlan(
                "lookup",
                path,
                platform,
                clean_platform_id(raw_id),
                raw_id,
                is_head=is_head,
                if_none_match=if_none_match,
                req_start=start,
            )

    # 6. Deprecated single-segment platform dump (/<platform> or /<platform>())
    stripped = path.lstrip("/")
    if stripped and "/" not in stripped:
        deprecated = deprecated_platform_payload(stripped)
        if deprecated is not None:
            return json_result(path, deprecated, status=410, is_head=is_head)
        return error_result(
            path,
            "Invalid platform",
            400,
            f"Platform {stripped} not found, please check if it is a valid platform",
            is_head=is_head,
        )

    return error_result(path, "Not found", 404, "Endpoint not found", is_head=is_head)


def finish_lookup(
    plan: LookupPlan,
    data: str | bytes | dict[str, Any] | None,
    *,
    ok: bool = True,
    not_found_message: str | None = None,
    lookup_start: float | None = None,
    lookup_end: float | None = None,
) -> ApiResult:
    """Turn the result of a LookupPlan into a finalized ApiResult."""
    if not ok:
        return json_result(
            plan.path,
            {"error": "Anime data store unavailable", "code": 503},
            status=503,
            is_head=plan.is_head,
        )

    if plan.kind == "heartbeat":
        if data is not None:
            entry = _decode_entry(data)
            if entry is not None and entry.get("myanimelist") == 1:
                end = lookup_end if lookup_end is not None else time()
                start = lookup_start if lookup_start is not None else plan.req_start
                return json_result(
                    plan.path,
                    {
                        "status": "OK",
                        "code": 200,
                        "request_time": f"{round(end - (_runtime_start or start), 3)}s",
                        "response_time": f"{round(end - start, 3)}s",
                        "request_epoch": plan.req_start,
                    },
                    is_head=plan.is_head,
                )
        return json_result(
            plan.path,
            {
                "error": "Internal server error",
                "code": 500,
                "message": "Data lookup failed (possible TSV corruption)",
            },
            status=500,
            is_head=plan.is_head,
        )

    if data is None:
        message = (
            not_found_message
            if not_found_message is not None
            else f"Platform {plan.platform} with ID {plan.raw_platform_id} not found"
        )
        return error_result(plan.path, "Not found", 404, message, is_head=plan.is_head)

    if plan.kind == "lookup":
        if isinstance(data, bytes):
            body = data
        elif isinstance(data, str):
            # Pass D1's pre-serialized JSON string straight through (no parse+dump).
            body = data.encode("utf-8")
        else:
            body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        return finalize_response(
            plan.path,
            body,
            content_type="application/json",
            if_none_match=plan.if_none_match,
            is_head=plan.is_head,
        )

    # plan.kind == "redirect"
    entry = _decode_entry(data)
    if entry is None:
        return json_result(
            plan.path,
            {
                "error": "Internal server error",
                "code": 500,
                "message": "Corrupted entry payload",
            },
            status=500,
            is_head=plan.is_head,
        )
    uri, err = resolve_target_uri(
        plan.target, entry, plan.platform, plan.raw_platform_id
    )
    if err is not None:
        return error_result(plan.path, *err, is_head=plan.is_head)
    if plan.israw:
        return finalize_response(
            plan.path,
            (uri or "").encode("utf-8"),
            content_type="text/plain; charset=utf-8",
            is_head=plan.is_head,
        )
    return _redirect_result(plan.path, uri or "", is_head=plan.is_head)
