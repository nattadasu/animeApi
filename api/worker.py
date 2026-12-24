"""Cloudflare Python Worker entrypoint backed by indexed D1 lookups."""

import json
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from workers import Response, WorkerEntrypoint, wsgi

try:
    from .data_loader import reset_worker_lookup, set_worker_lookup
    from .index import app
    from .utils import clean_platform_id, resolve_platform
except ImportError:
    from data_loader import reset_worker_lookup, set_worker_lookup
    from index import app
    from utils import clean_platform_id, resolve_platform

_SIMPLE_COLUMNS = {
    "anidb",
    "anilist",
    "animenewsnetwork",
    "animeplanet",
    "anisearch",
    "annict",
    "hikka",
    "imdb",
    "kaize",
    "kitsu",
    "livechart",
    "myanimelist",
    "nautiljon",
    "notify",
    "otakotaku",
    "shikimori",
    "shoboi",
    "silveryasha",
    "simkl",
}


def _first_param(params: dict[str, list[str]], names: tuple[str, ...]) -> str:
    for name in names:
        values = params.get(name)
        if values and values[0]:
            return values[0]
    return ""


def _lookup_request(url: str) -> tuple[str, str] | None:
    """Extract the same source platform and ID used by the Flask routes."""
    parsed = urlsplit(url)
    path = unquote(parsed.path)

    if path in {"/heartbeat", "/ping"}:
        return "myanimelist", "1"

    if path in {"/rd", "/redirect"}:
        params = parse_qs(parsed.query, keep_blank_values=True)
        platform = _first_param(params, ("platform", "from", "f")).lower()
        platform_id = _first_param(
            params, ("platform_id", "mediaid", "id", "i")
        )
        if not platform or not platform_id:
            return None
        platform = resolve_platform(platform)
        if platform == "themoviedb" and "/" not in platform_id:
            platform_id = f"movie/{platform_id}"
        return platform, clean_platform_id(platform_id)

    if path.count("/") >= 2:
        raw_platform, platform_id = path.lstrip("/").split("/", 1)
        if raw_platform and platform_id:
            return resolve_platform(raw_platform.lower()), clean_platform_id(platform_id)
    return None


def _season(parts: list[str]) -> int | None:
    if len(parts) >= 4 and parts[2] in {"season", "seasons"}:
        try:
            return int(parts[3])
        except ValueError:
            return None
    return None


def _query_for_lookup(
    platform: str, platform_id: str
) -> tuple[str, tuple[Any, ...]] | None:
    """Build a parameterized D1 query for a supported platform identifier."""
    if platform in _SIMPLE_COLUMNS:
        sql = (
            f"SELECT payload FROM anime_data WHERE {platform} = ? "
            "ORDER BY row_index DESC LIMIT 1"
        )
        return sql, (platform_id,)

    if platform == "letterboxd":
        sql = (
            "SELECT payload FROM anime_data "
            "WHERE letterboxd_slug = ? OR letterboxd_lid = ? OR letterboxd_uid = ? "
            "ORDER BY CASE WHEN letterboxd_slug = ? THEN 0 "
            "WHEN letterboxd_lid = ? THEN 1 ELSE 2 END, row_index DESC LIMIT 1"
        )
        params = (platform_id, platform_id, platform_id, platform_id, platform_id)
        return sql, params

    parts = platform_id.split("/")
    season = _season(parts)

    if platform == "trakt" and len(parts) >= 2:
        media_type, media_id_or_slug = parts[0], parts[1]
        column = "trakt"
        try:
            media_id: int | str = int(media_id_or_slug)
        except ValueError:
            column = "trakt_slug"
            media_id = media_id_or_slug
        sql = (
            f"SELECT payload FROM anime_data WHERE trakt_type = ? AND {column} = ?"
        )
        params: tuple[Any, ...] = (media_type, media_id)
        if season is not None:
            sql += " AND trakt_season = ?"
            params += (season,)
        return f"{sql} ORDER BY row_index ASC LIMIT 1", params

    if platform == "themoviedb" and len(parts) >= 2:
        try:
            media_id = int(parts[1])
        except ValueError:
            return None
        sql = "SELECT payload FROM anime_data WHERE themoviedb_type = ? AND themoviedb = ?"
        params = (parts[0], media_id)
        if season is not None:
            sql += " AND trakt_season = ?"
            params += (season,)
        return f"{sql} ORDER BY row_index ASC LIMIT 1", params

    if platform == "thetvdb" and len(parts) >= 2 and parts[0] == "series":
        try:
            series_id = int(parts[1])
        except ValueError:
            return None
        sql = "SELECT payload FROM anime_data WHERE thetvdb = ?"
        params = (series_id,)
        if season is not None:
            sql += " AND trakt_season = ?"
            params += (season,)
        return f"{sql} ORDER BY row_index ASC LIMIT 1", params

    return None


class Default(WorkerEntrypoint):
    """Cloudflare Worker entrypoint."""

    async def on_fetch(self, request):
        """Resolve API lookups through D1 before invoking the Flask app."""
        lookup = _lookup_request(str(request.url))
        if lookup is None:
            return await wsgi.fetch(app, request, self.env)

        platform, platform_id = lookup
        query = _query_for_lookup(platform, platform_id)
        if query is None:
            # Mark unsupported lookups as misses so Flask does not parse the full TSV.
            token = set_worker_lookup(platform, platform_id, None)
            try:
                return await wsgi.fetch(app, request, self.env)
            finally:
                reset_worker_lookup(token)

        sql, params = query
        try:
            payload = await (
                self.env.ANIMEAPI_DB.prepare(sql).bind(*params).first("payload")
            )
            entry = json.loads(str(payload)) if payload is not None else None
        except Exception:  # noqa: BLE001 - D1 failures cross the JS/Python boundary.
            return Response.json(
                {"error": "Anime data store unavailable", "code": 503},
                status=503,
            )

        token = set_worker_lookup(platform, platform_id, entry)
        try:
            return await wsgi.fetch(app, request, self.env)
        finally:
            reset_worker_lookup(token)
