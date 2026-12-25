"""Main API file"""

# pylint: disable=import-error

import hashlib
import json
import re
from datetime import UTC
from datetime import datetime as dtime
from pathlib import Path
from time import time
from typing import Any, TypedDict
from urllib.parse import unquote

from flask import (
    Flask,
    Response,
    g,
    jsonify,
    redirect,
    request,
    send_from_directory,  # type: ignore
)
from werkzeug.wrappers import Response as wzResponse

try:
    from .data_loader import get_worker_lookup, lookup_by_platform_id
    from .utils import (
        alias_get,
        clean_platform_id,
        is_valid_target,
        resolve_platform,
    )
except ImportError:
    from data_loader import get_worker_lookup, lookup_by_platform_id
    from utils import (
        alias_get,
        clean_platform_id,
        is_valid_target,
        resolve_platform,
    )

app = Flask(__name__)

runtime = time()

_API_DIR = Path(__file__).resolve().parent

# Load status data for headers
with open(_API_DIR / "status.json", "r", encoding="utf-8") as _status_file:
    _status_data = json.loads(_status_file.read())
    API_VERSION = "v3"
    API_UPDATED = str(_status_data["updated"]["timestamp"])


# Load server updated timestamp (for Vercel compatibility)
def _get_server_updated() -> str:
    try:
        with open(_API_DIR / ".server_updated", "r", encoding="utf-8") as _server_file:
            return _server_file.read().strip()
    except FileNotFoundError:
        # Fallback to git if .server_updated doesn't exist (local development)
        import subprocess

        try:
            result = subprocess.run(
                ["git", "log", "-1", "--format=%ct", "--", "api/"],
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            return result.stdout.strip()
        except (
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            OSError,
        ):
            # If git is not available or fails, use current timestamp
            return str(int(time()))


API_SERVER_UPDATED = _get_server_updated()


class CorruptedResp(TypedDict):
    error: str
    code: int
    message: str


def platform_id_content(platform: str, platform_id: int | str) -> dict[str, Any]:
    """Get content of platform ID using TSV data

    :param platform: Platform name
    :type platform: str
    :param platform_id: Platform ID
    :type platform_id: Union[int, str]
    :return: Platform ID content
    :rtype: Dict[str, Any]
    """
    platform_id = clean_platform_id(str(platform_id))

    # Cloudflare Workers inject the indexed D1 result for this request.
    worker_lookup, worker_entry = get_worker_lookup(platform, platform_id)
    if worker_lookup:
        if worker_entry is not None:
            return worker_entry
        raise KeyError(f"Platform {platform} with ID {platform_id} not found")

    # Vercel and local development use the bundled TSV lookup.
    entry = lookup_by_platform_id(platform, platform_id)
    if entry:
        return entry.to_dict()

    # Fallback to JSON for backward compatibility
    try:
        object_path = _API_DIR.parent / "database" / f"{platform}_object.json"
        with open(object_path, "r", encoding="utf-8") as file_:
            data = json.loads(file_.read())
        return data[str(platform_id)]
    except (FileNotFoundError, KeyError):
        raise KeyError(f"Platform {platform} with ID {platform_id} not found")


@app.before_request
def before_request():
    """Before request"""
    g.start = time()


# Paths that must always reach the origin: health probes and provider redirects.
_NO_CACHE_PATHS = frozenset({"/ping", "/heartbeat", "/rd", "/redirect"})


@app.after_request
def after_request(response: Response) -> Response:
    """Add custom headers to all responses"""
    response.headers.update(
        {
            "X-ANIMEAPI-VERSION": API_VERSION,
            "X-ANIMEAPI-UPDATED": API_UPDATED,
            "X-ANIMEAPI-SERVER-UPDATED": API_SERVER_UPDATED,
            "Access-Control-Allow-Origin": "*",
        }
    )
    if request.path in _NO_CACHE_PATHS or response.status_code >= 400:
        return response
    response.headers["Cache-Control"] = "public, max-age=86400, s-maxage=86400"
    if response.status_code == 200 and not response.direct_passthrough:
        response.set_etag(hashlib.sha256(response.get_data()).hexdigest())
        response.make_conditional(request)
    return response


@app.route("/", methods=["GET"])
def index():
    """Index route"""
    # redirect user to GitHub repo
    return redirect("https://github.com/nattadasu/animeApi")


@app.route("/status", methods=["GET"])
def status():
    """Status route"""
    return jsonify(_status_data)


@app.route("/heartbeat", methods=["GET"])
@app.route("/ping", methods=["GET"])
def heartbeat():
    """Heartbeat route"""
    # get request time
    start = time()
    corrupted_msg: CorruptedResp = {
        "error": "Internal server error",
        "code": 500,
        "message": "Data lookup failed (possible TSV corruption)",
    }
    platform = "myanimelist"
    mid = 1
    try:
        # Benchmark using current implementation
        test_mal = platform_id_content(platform, mid)
        if test_mal["myanimelist"] != mid:
            raise KeyError
        end = time()
        return jsonify(
            {
                "status": "OK",
                "code": 200,
                "request_time": f"{round(end - runtime, 3)}s",
                "response_time": f"{round(end - start, 3)}s",
                "request_epoch": g.start,
            }
        )
    except (FileNotFoundError, KeyError, ValueError):
        return jsonify(corrupted_msg), 500


@app.route("/favicon.ico", methods=["GET"])
def favicon():
    """Favicon route, if browser/SEO bot requests it"""
    return send_from_directory(
        _API_DIR.parent / "public",
        "favicon.ico",
        mimetype="image/vnd.microsoft.icon",
    )


@app.route("/schema.json", methods=["GET"])
@app.route("/schema", methods=["GET"])
def schema_json():
    """Schema route"""
    with open(_API_DIR / "schema.json", "r", encoding="utf-8") as file_:
        return jsonify(json.loads(file_.read()))


@app.route("/openapi.yaml", methods=["GET"])
@app.route("/openapi", methods=["GET"])
def openapi_yaml():
    """OpenAPI Specification route"""
    return send_from_directory(_API_DIR, "openapi.yaml", mimetype="text/yaml")


@app.route("/updated", methods=["GET"])
def updated():
    """Updated route"""
    updated_time = _status_data["updated"]["timestamp"]
    formatted_time = dtime.fromtimestamp(updated_time, tz=UTC).strftime(
        "%m/%d/%Y %H:%M:%S UTC"
    )
    return Response(f"Updated on {formatted_time}", mimetype="text/plain")


@app.route("/robots.txt", methods=["GET"])
def robots():
    """Robots route"""
    with open(_API_DIR / "robots.txt", "r", encoding="utf-8") as file_:
        return Response(file_.read(), mimetype="text/plain", status=200)


@app.route("/animeapi.json", methods=["GET"])
@app.route("/aa.json", methods=["GET"])
@app.route("/animeApi.json", methods=["GET"])
@app.route("/animeApi", methods=["GET"])
@app.route("/animeapi", methods=["GET"])
@app.route("/aa", methods=["GET"])
def animeapi_dump():
    """Redirect to AnimeAPI master array JSON file on GitHub"""
    return redirect_to_github("animeapi")


@app.route("/animeapi.tsv", methods=["GET"])
@app.route("/animeApi.tsv", methods=["GET"])
@app.route("/aa.tsv", methods=["GET"])
def animeapi_tsv():
    """Redirect to the master TSV file on GitHub."""
    return redirect(
        "https://raw.githubusercontent.com/nattadasu/animeApi/v3/api/animeapi.tsv"
    )


@app.route("/<platform>", methods=["GET"])
@app.route("/<platform>%28%29", methods=["GET"])
def platform_array(platform: str = "animeapi"):
    """
    Platform array route - DEPRECATED for platform-specific dumps

    :param platform: Platform name, defaults to "animeapi"
    :type platform: str, optional
    :return: Redirect response or error
    :rtype: Response
    """
    # Check if this is a platform-specific request (deprecated)
    raw_platform = unquote(platform)
    raw_platform = raw_platform.removesuffix(".json")

    is_array = raw_platform.endswith("()")
    raw_platform = raw_platform.rstrip("()")
    resolved_platform = resolve_platform(raw_platform)

    # If it's a valid platform (not animeapi/aa), return deprecation error
    if is_valid_target(resolved_platform) and resolved_platform not in [
        "animeapi",
        "aa",
    ]:
        format_type = "array" if is_array else "object"
        return jsonify(
            {
                "error": "Endpoint deprecated",
                "code": 410,
                "message": f"Platform-specific {format_type} dumps have been deprecated since October 22, 2025. "
                f"Please use /animeapi.json or /animeapi.tsv and filter locally.",
                "alternatives": {
                    "master_json": "/animeapi.json",
                    "master_tsv": "/animeapi.tsv",
                },
            }
        ), 410

    return error_response(
        "Invalid platform",
        400,
        f"Platform {platform} not found, please check if it is a valid platform",
    )


def redirect_to_github(goto: str) -> wzResponse:
    """
    Redirect to GitHub

    :param goto: Goto
    :type goto: str
    :return: Redirect response
    :rtype: wzResponse
    """
    github_url = (
        f"https://raw.githubusercontent.com/nattadasu/animeApi/v3/database/{goto}.json"
    )
    return redirect(github_url)


@app.route("/<platform>/<path:platform_id>", methods=["GET"])
def platform_lookup(platform: str, platform_id: int | str) -> tuple[Response, int]:
    """
    Platform lookup route

    :param platform: Platform name
    :type platform: str
    :param platform_id: Platform ID
    :type platform_id: Union[int, str]
    :return: JSON response
    :rtype: Tuple[Response, int]
    """
    platform = platform.lower()
    platform = resolve_platform(platform=platform)

    # Validate season 0 for shows/series
    platform_id_str = str(platform_id)
    if re.search(r"/seasons?/0\b", platform_id_str):
        return jsonify(
            {
                "error": "Invalid season",
                "code": 400,
                "message": "Season 0 is not allowed",
            }
        ), 400

    try:
        data = platform_id_content(platform, platform_id)
        return jsonify(data), 200
    except FileNotFoundError:
        return jsonify(
            {
                "error": "Not found",
                "code": 404,
                "message": f"Platform {platform} not found or not supported",
            }
        ), 404
    except KeyError:
        return jsonify(
            {
                "error": "Not found",
                "code": 404,
                "message": f"Platform {platform} with ID {platform_id} not found",
            }
        ), 404


# redirect route
# example: /rd?platform=anilist&platform_id=1&to=kitsu
@app.route("/rd", methods=["GET"])
@app.route("/redirect", methods=["GET"])
def redirect_route():
    """
    Redirect route

    Returns:
        Response: Redirect response
    """
    args = request.args
    platform, platform_id, target, israw = extract_params(args)

    if not platform:
        return error_response(
            "Invalid platform",
            400,
            "Platform not found, please specify platform by adding `platform` parameter.",
        )

    if not platform_id:
        return error_response(
            "Invalid platform ID",
            400,
            "Platform ID not found, please specify platform ID by adding `platform_id` parameter",
        )

    if platform in ["kurozora", "myanili"]:
        return error_response(
            "Invalid platform source",
            400,
            f"Platform `{platform}` is not supported as redirect source (one-way)",
        )

    if not is_valid_target(target):
        return error_response("Invalid target", 400, f"Target {target} not found")

    if platform == "trakt":
        response = handle_trakt_case(str(platform_id))
        if response:
            return response
    if platform == "themoviedb" and "/" not in str(platform_id):
        # Bare TMDB IDs are treated as movie IDs; preserve explicit tv/movie paths.
        platform_id = f"movie/{platform_id}"

    try:
        maps = platform_id_content(platform=platform, platform_id=platform_id)
    except KeyError:
        return error_response(
            "Not found",
            404,
            f"Platform {platform} with ID {platform_id} not found",
        )

    uri = build_target_uri(target, maps, platform, str(platform_id))
    if isinstance(uri, Response):
        return uri

    if isinstance(uri, tuple):
        return uri
    return generate_response(uri, israw)


def extract_params(args: dict[str, Any]) -> tuple[str, int | str, str, bool]:
    """
    Extract parameters

    :param args: Arguments
    :type args: dict[str, Any]
    :return: Platform, platform ID, target, is raw
    :rtype: tuple[str, Union[int, str], str, bool]
    """
    platform = alias_get(args, ["platform", "from", "f"]).lower()
    platform = resolve_platform(platform)
    platform_id = alias_get(args, ["platform_id", "mediaid", "id", "i"])
    platform_id = platform_id if platform_id else 0
    target = alias_get(args, ["target", "to", "t"]).lower()
    target = resolve_platform(target) if target else platform
    israw = any(alias in args for alias in ("israw", "raw", "r"))
    return platform, platform_id, target, israw


def error_response(error: str, code: int, message: str) -> tuple[Response, int]:
    """
    Error response

    :param error: Error
    :type error: str
    :param code: Code
    :type code: int
    :param message: Message
    :type message: str
    :return: JSON response
    :rtype: Tuple[Response, int]
    """
    return jsonify({"error": error, "code": code, "message": message}), code


route_path = {
    "anidb": "https://anidb.net/anime/",
    "anilist": "https://anilist.co/anime/",
    "animenewsnetwork": "https://animenewsnetwork/encyclopedia/anime?id=",
    "animeplanet": "https://www.anime-planet.com/anime/",
    "anisearch": "https://www.anisearch.com/anime/",
    "annict": "https://annict.com/works/",
    "hikka": "https://hikka.io/anime/",
    "imdb": "https://www.imdb.com/title/",
    "kaize": "https://kaize.io/anime/",
    "kitsu": "https://kitsu.app/anime/",
    "kurozora": "https://kurozora.app/myanimelist.net/anime/",
    "letterboxd": "https://letterboxd.com/film/",
    "livechart": "https://www.livechart.me/anime/",
    "myanili": "https://myani.li/#/anime/details/",
    "myanimelist": "https://myanimelist.net/anime/",
    "nautiljon": "https://www.nautiljon.com/animes/",
    "notify": "https://notify.moe/anime/",
    "otakotaku": "https://otakotaku.com/anime/view/",
    "shikimori": "https://shikimori.io/animes/",
    "shoboi": "https://cal.syoboi.jp/tid/",
    "silveryasha": "https://db.silveryasha.id/anime/",
    "simkl": "https://simkl.com/anime/",
    "themoviedb": "https://www.themoviedb.org/movie/",
    "thetvdb": "https://www.thetvdb.com/",
    "trakt": "https://trakt.tv/",
}


def generate_response(uri: str, israw: bool) -> Response | wzResponse:
    """
    Generate response

    :param uri: URI
    :type uri: str
    :param israw: Return raw response
    :type israw: bool
    :return: Response
    :rtype: Union[Response, wzResponse]
    """
    if israw:
        return Response(uri, mimetype="text/plain", status=200)
    return redirect(uri)


def handle_trakt_case(platform_id: str) -> tuple[Response, int] | None:
    """
    Handle Trakt case

    :param platform_id: Platform ID
    :type platform_id: str
    :return: Response or None
    :rtype: Union[Response, None]
    """
    trakt_arr = platform_id.split("/")
    if len(trakt_arr) > 1 and not trakt_arr[1].isdigit():
        final_id = "/".join(trakt_arr[:2])
        return error_response(
            "Invalid Trakt ID",
            400,
            f"Trakt ID for {final_id} is not an `int`. Please convert the slug to `int` ID using Trakt API to proceed.",
        )


# def build_target_uri(target, maps, platform, platform_id):
def build_target_uri(
    target: str, maps: dict[str, Any], platform: str, platform_id: str
) -> str | tuple[Response, int]:
    """
    Build target URI

    :param target: Target
    :type target: str
    :param maps: Maps
    :type maps: dict[str, Any]
    :param platform: Platform
    :type platform: str
    :param platform_id: Platform ID
    :type platform_id: str
    :return: URI or Response
    :rtype: Union[str, Tuple[Response, int]]
    """
    try:
        if target == "trakt":
            return build_trakt_uri(maps, target)
        if target == "kurozora" or target == "myanili":
            if maps.get("myanimelist"):
                return f"{route_path[target]}{maps['myanimelist']}"
            return error_response(
                "Not found",
                404,
                f"MyAnimeList ID not found, which is requirement for {target}.",
            )
        if target == "thetvdb":
            thetvdb_id = maps.get("thetvdb")
            trakt_season = maps.get("trakt_season")
            if thetvdb_id:
                base_uri = f"{route_path[target]}series/{thetvdb_id}"
                if trakt_season and trakt_season > 0:
                    tvdb_sid = maps.get("thetvdb_season_id")
                    if tvdb_sid:
                        return f"{base_uri}/seasons/{tvdb_sid}"
                    return f"{base_uri}/seasons/{trakt_season}"
                return base_uri
            return error_response(
                "Not found",
                404,
                "TheTVDB ID not found for this entry.",
            )
        if target == "letterboxd":
            letterboxd_slug = maps.get("letterboxd_slug")
            if letterboxd_slug:
                return f"{route_path[target]}{letterboxd_slug}"
            raise ValueError
        return build_generic_uri(maps, target)
    except ValueError:
        title = maps.get("title", "(Unknown title)")
        return error_response(
            "Not found",
            404,
            f"{title} does not exist on {target} using {platform} with ID {platform_id}",
        )
    except KeyError:
        return error_response(
            "Not found", 404, f"{target} not found on {platform} with ID {platform_id}"
        )


def build_trakt_uri(maps: dict[str, Any], target: str) -> str:
    """
    Build Trakt URI

    :param maps: Maps
    :type maps: dict[str, Any]
    :param target: Target
    :type target: str
    :return: URI
    :rtype: str
    """
    # Try trakt numeric ID first, then fall back to trakt_slug
    tgt_id = maps.get("trakt")
    if tgt_id is None:
        tgt_id = maps.get("trakt_slug")
        if tgt_id is None:
            raise ValueError
    media_type = maps.get("trakt_type")
    season = maps.get("trakt_season")
    if season:
        return f"{route_path[target]}{media_type}/{tgt_id}/seasons/{season}"
    return f"{route_path[target]}{media_type}/{tgt_id}"


def build_generic_uri(maps: dict[str, Any], target: str) -> str:
    """
    Build generic URI

    :param maps: Maps
    :type maps: dict[str, Any]
    :param target: Target
    :type target: str
    :return: URI
    :rtype: str
    """
    tgt_id = maps.get(target)
    if tgt_id is None:
        raise ValueError
    return f"{route_path[target]}{tgt_id}"


# general error handler
@app.errorhandler(Exception)
def handle_error(err: Exception):
    """
    Error handler

    Args:
        err (Exception): Exception

    Returns:
        Response: JSON response
    """
    err_split = str(err).split(":")
    get_code = err_split[0].split(" ")

    try:
        code = int(get_code[0])
    except (ValueError, IndexError):
        code = 500

    data: dict[str, str | int] = {
        "error": " ".join(err_split[-1:]).strip(),
        "code": code,
    }
    return jsonify(data), code
