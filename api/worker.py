"""Cloudflare Python Worker adapter: D1 lookup + shared sans-I/O core handler."""

from time import time
from typing import Any
from urllib.parse import urlsplit

from workers import Response, WorkerEntrypoint

try:
    from .core import ApiResult, finish_lookup, plan_request
except ImportError:
    from core import ApiResult, finish_lookup, plan_request

_SIMPLE_COLUMNS = frozenset(
    {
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
)


def _season(parts: list[str]) -> int | None:
    if len(parts) >= 4 and parts[2] in ("season", "seasons"):
        try:
            return int(parts[3])
        except ValueError:
            return None
    return None


def _with_season(
    sql: str, params: tuple[Any, ...], season: int | None
) -> tuple[str, tuple[Any, ...]]:
    """Append the optional season filter and the shared ordering/limit."""
    if season is not None:
        sql += " AND trakt_season = ?"
        params += (season,)
    return f"{sql} ORDER BY row_index ASC LIMIT 1", params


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
        return sql, (platform_id, platform_id, platform_id, platform_id, platform_id)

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
        sql = f"SELECT payload FROM anime_data WHERE trakt_type = ? AND {column} = ?"
        return _with_season(sql, (media_type, media_id), season)

    if platform == "themoviedb" and len(parts) >= 2:
        try:
            media_id = int(parts[1])
        except ValueError:
            return None
        sql = "SELECT payload FROM anime_data WHERE themoviedb_type = ? AND themoviedb = ?"
        return _with_season(sql, (parts[0], media_id), season)

    if platform == "thetvdb" and len(parts) >= 2 and parts[0] == "series":
        try:
            series_id = int(parts[1])
        except ValueError:
            return None
        sql = "SELECT payload FROM anime_data WHERE thetvdb = ?"
        return _with_season(sql, (series_id,), season)

    return None


async def _fetch_payload(
    db: Any, platform: str, platform_id: str
) -> tuple[str | None, bool]:
    """Query D1 and return (raw_json_payload, ok). ok=False indicates D1 error."""
    query = _query_for_lookup(platform, platform_id)
    if query is None:
        return None, True
    sql, params = query
    try:
        payload = await db.prepare(sql).bind(*params).first("payload")
    except Exception:  # noqa: BLE001 - D1 failures cross the JS/Python boundary.
        return None, False
    return (str(payload) if payload is not None else None), True


class Default(WorkerEntrypoint):
    """Cloudflare Worker entrypoint."""

    async def on_fetch(self, request):
        """Delegate routing/response logic to api.core and resolve lookups via D1."""
        req_start = time()
        parsed = urlsplit(str(request.url))
        outcome = plan_request(
            str(request.method),
            parsed.path,
            parsed.query,
            if_none_match=request.headers.get("if-none-match"),
            req_start=req_start,
        )
        if isinstance(outcome, ApiResult):
            return Response(
                outcome.body, status=outcome.status, headers=outcome.headers
            )

        lookup_start = time()
        payload, ok = await _fetch_payload(
            self.env.ANIMEAPI_DB, outcome.platform, outcome.platform_id
        )
        lookup_end = time()
        result = finish_lookup(
            outcome,
            payload,
            ok=ok,
            lookup_start=lookup_start,
            lookup_end=lookup_end,
        )
        return Response(result.body, status=result.status, headers=result.headers)
