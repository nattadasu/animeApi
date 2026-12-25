"""Flask adapter (Vercel & local dev) backed by the shared sans-I/O core handler."""

# pylint: disable=import-error

import json
from pathlib import Path
from time import time
from typing import Any

from flask import (
    Flask,
    Response,
    jsonify,
    request,
    send_from_directory,  # type: ignore
)
from werkzeug.exceptions import HTTPException

try:
    from .core import (
        ApiResult,
        base_headers,
        finish_lookup,
        get_api_updated,
        plan_request,
        set_server_updated_fallback,
    )
    from .data_loader import get_worker_lookup, lookup_by_platform_id
    from .utils import clean_platform_id, is_valid_target
except ImportError:
    from core import (
        ApiResult,
        base_headers,
        finish_lookup,
        get_api_updated,
        plan_request,
        set_server_updated_fallback,
    )
    from data_loader import get_worker_lookup, lookup_by_platform_id
    from utils import clean_platform_id, is_valid_target

_API_DIR = Path(__file__).resolve().parent


def _git_server_updated() -> str:
    """Fallback for local dev when api/.server_updated does not exist."""
    import subprocess

    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%ct", "--", "api/"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return str(int(time()))
    return result.stdout.strip()


set_server_updated_fallback(_git_server_updated)

app = Flask(__name__)


def __getattr__(name: str) -> Any:
    if name == "API_UPDATED":
        return get_api_updated()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def platform_id_content(platform: str, platform_id: int | str) -> dict[str, Any]:
    """Get content of platform ID using TSV data (or per-request Worker lookup context)."""
    if not is_valid_target(platform):
        raise FileNotFoundError(f"Platform {platform} not found or not supported")
    platform_id = clean_platform_id(str(platform_id))

    worker_lookup, worker_entry = get_worker_lookup(platform, platform_id)
    if worker_lookup:
        if worker_entry is not None:
            return worker_entry
        raise KeyError(f"Platform {platform} with ID {platform_id} not found")

    entry = lookup_by_platform_id(platform, platform_id)
    if entry:
        return entry.to_dict()

    try:
        object_path = _API_DIR.parent / "database" / f"{platform}_object.json"
        with open(object_path, "r", encoding="utf-8") as file_:
            data = json.loads(file_.read())
        return data[str(platform_id)]
    except (FileNotFoundError, KeyError):
        raise KeyError(f"Platform {platform} with ID {platform_id} not found")


def _to_flask_response(result: ApiResult) -> Response:
    return Response(
        b"" if result.body is None else result.body,
        status=result.status,
        headers=result.headers,
    )


@app.route("/favicon.ico", methods=["GET", "HEAD"])
def favicon() -> Response:
    """Favicon route, if browser/SEO bot requests it."""
    response = send_from_directory(
        _API_DIR.parent / "public",
        "favicon.ico",
        mimetype="image/vnd.microsoft.icon",
    )
    response.headers.update(base_headers())
    response.headers["Cache-Control"] = "public, max-age=86400, s-maxage=86400"
    return response


@app.route(
    "/",
    defaults={"raw_path": ""},
    methods=["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
)
@app.route(
    "/<path:raw_path>",
    methods=["GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
)
def dispatch(raw_path: str) -> Response:
    """Delegate all API routes to api.core and resolve lookups synchronously."""
    req_start = time()
    path = f"/{raw_path}" if raw_path else "/"
    query = request.query_string.decode("utf-8", "replace")
    outcome = plan_request(
        request.method,
        path,
        query,
        if_none_match=request.headers.get("If-None-Match"),
        req_start=req_start,
        decode_path=False,
    )
    if isinstance(outcome, ApiResult):
        return _to_flask_response(outcome)

    lookup_start = time()
    data: dict[str, Any] | None = None
    not_found_message: str | None = None
    try:
        data = platform_id_content(outcome.platform, outcome.platform_id)
    except FileNotFoundError:
        not_found_message = f"Platform {outcome.platform} not found or not supported"
    except KeyError:
        pass
    lookup_end = time()

    return _to_flask_response(
        finish_lookup(
            outcome,
            data,
            not_found_message=not_found_message,
            lookup_start=lookup_start,
            lookup_end=lookup_end,
        )
    )


@app.errorhandler(Exception)
def handle_error(err: Exception):
    """Fallback JSON error handler that never leaks internal 500 exception text."""
    if isinstance(err, HTTPException):
        code = err.code or 500
        message = (
            (err.description or err.name)
            if 400 <= code < 500
            else "Internal server error"
        )
    else:
        code = 500
        message = "Internal server error"
    response = jsonify({"error": message, "code": code})
    response.status_code = code
    response.headers.update(base_headers())
    return response
