"""Utility functions for the API"""

from typing import Any
from urllib.parse import unquote

API_VERSION = "v3"
REPO_URL = "https://github.com/nattadasu/animeApi"
ANIMEAPI_JSON_URL = (
    "https://raw.githubusercontent.com/nattadasu/animeApi/v3/database/animeapi.json"
)
ANIMEAPI_TSV_URL = (
    "https://raw.githubusercontent.com/nattadasu/animeApi/v3/database/animeapi.tsv"
)

# Paths that must always reach the origin: health probes and provider redirects.
NO_CACHE_PATHS = frozenset({"/ping", "/heartbeat", "/rd", "/redirect"})

ROUTE_PATHS = {
    "anidb": "https://anidb.net/anime/",
    "anilist": "https://anilist.co/anime/",
    "animenewsnetwork": "https://www.animenewsnetwork.com/encyclopedia/anime.php?id=",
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

# Platform synonyms mapping
PLATFORM_SYNONYMS = {
    "anidb": ["ad", "adb", "anidb.net"],
    "anilist": ["al", "anilist.co"],
    "animenewsnetwork": ["an", "ann", "animenewsnetwork.com"],
    "animeplanet": ["ap", "anime-planet", "anime-planet.com", "animeplanet.com"],
    "anisearch": [
        "as",
        "anisearch.de",
        "anisearch.es",
        "anisearch.fr",
        "anisearch.it",
        "anisearch.jp",
        "anisearch.com",
    ],
    "annict": ["ac", "act", "anc", "annict.com", "annict.jp", "en.annict.com"],
    "hikka": ["hk", "hka", "hikka.io"],
    "imdb": ["im", "imdb.com"],
    "kaize": ["kz", "kaize.io"],
    "kitsu": ["kt", "kts", "kitsu.app", "kitsu.io"],
    "kurozora": ["kr", "krz", "kurozora.app"],
    "letterboxd": ["lb", "lx", "letterboxd.com"],
    "livechart": ["lc", "livechart.me"],
    "myanili": ["my", "myani.li"],
    "myanimelist": ["ma", "mal", "myanimelist.net"],
    "nautiljon": ["nj", "ntj", "nautiljon.com"],
    "notify": ["nf", "ntf", "ntm", "notifymoe", "notify.moe"],
    "otakotaku": ["oo", "otakotaku.com"],
    "shikimori": [
        "sh",
        "shk",
        "shiki",
        "shiki.one",
        "shikimori.io",
        "shikimori.me",
        "shikimori.one",
        "shikimori.org",
    ],
    "shoboi": ["sb", "shb", "syb", "syoboi", "shobocal", "syobocal", "cal.syoboi.jp"],
    "silveryasha": ["sy", "dbti", "db.silveryasha.id", "db.silveryasha.web.id"],
    "simkl": ["sm", "smk", "simkl.com", "animecountdown", "animecountdown.com"],
    "themoviedb": ["tm", "tmdb", "tmdb.org", "themoviedb.org"],
    "thetvdb": ["tv", "tvdb", "thetvdb.com", "tvtime", "tt", "tvtime.com"],
    "trakt": ["tr", "trk", "trakt.tv"],
}


# Includes both proper names and aliases; built once, not per request.
_PLATFORM_LOOKUP = {
    alias: key
    for key, aliases in PLATFORM_SYNONYMS.items()
    for alias in (key, *aliases)
}


def resolve_platform(platform: str) -> str:
    """
    Resolve platform input to a standard platform name

    :param platform: Platform name
    :type platform: str
    :return: Standard platform name
    :rtype: str
    """
    platform = platform.lower()
    return _PLATFORM_LOOKUP.get(platform, platform)


def is_valid_target(target: str) -> bool:
    """
    Check if target is valid

    :param target: Target
    :type target: str
    :return: True if valid, False otherwise
    :rtype: bool
    """
    return resolve_platform(target) in PLATFORM_SYNONYMS


def alias_get(data: dict[str, Any], known_aliases: list[str]) -> str:
    """
    Get data from alias

    :param data: Data
    :type data: dict[str, Any]
    :param known_aliases: Known aliases
    :type known_aliases: list[str]
    :return: Alias
    :rtype: str
    """
    for alias in known_aliases:
        if data.get(alias):
            return data[alias]
    return ""


def clean_platform_id(platform_id: str) -> str:
    """
    Clean platform ID by removing trailing common extensions

    :param platform_id: Platform ID
    :type platform_id: str
    :return: Cleaned platform ID
    :rtype: str
    """
    platform_id = str(platform_id)
    for extension in (".json", ".html"):
        platform_id = platform_id.removesuffix(extension)
    return unquote(platform_id)


def is_season_zero(platform_id: str) -> bool:
    """Return True if a path contains a season 0 segment (matching r'/seasons?/0\\b')."""
    for marker in ("/season/0", "/seasons/0"):
        start = 0
        while True:
            idx = platform_id.find(marker, start)
            if idx == -1:
                break
            end = idx + len(marker)
            if end == len(platform_id) or not (
                platform_id[end].isalnum() or platform_id[end] == "_"
            ):
                return True
            start = idx + 1
    return False


def deprecated_platform_payload(platform: str) -> dict[str, Any] | None:
    """Return the 410 payload for deprecated platform dumps, or None if invalid."""
    raw_platform = unquote(platform).removesuffix(".json")
    is_array = raw_platform.endswith("()")
    resolved_platform = resolve_platform(raw_platform.rstrip("()"))
    if is_valid_target(resolved_platform) and resolved_platform not in (
        "animeapi",
        "aa",
    ):
        format_type = "array" if is_array else "object"
        return {
            "error": "Endpoint deprecated",
            "code": 410,
            "message": (
                f"Platform-specific {format_type} dumps have been deprecated since "
                "October 22, 2025. Please use /animeapi.json or /animeapi.tsv and "
                "filter locally."
            ),
            "alternatives": {
                "master_json": "/animeapi.json",
                "master_tsv": "/animeapi.tsv",
            },
        }
    return None


def extract_redirect_params(args: dict[str, Any]) -> tuple[str, int | str, str, bool]:
    """Extract normalized redirect query parameters from a mapping."""
    platform = resolve_platform(alias_get(args, ["platform", "from", "f"]).lower())
    platform_id: int | str = alias_get(args, ["platform_id", "mediaid", "id", "i"])
    platform_id = platform_id if platform_id else 0
    target = alias_get(args, ["target", "to", "t"]).lower()
    target = resolve_platform(target) if target else platform
    israw = any(alias in args for alias in ("israw", "raw", "r"))
    return platform, platform_id, target, israw


def invalid_trakt_redirect_id(platform_id: str) -> str | None:
    """Return the offending Trakt prefix if its ID segment is non-numeric."""
    trakt_arr = platform_id.split("/")
    if len(trakt_arr) > 1 and not (trakt_arr[1].isascii() and trakt_arr[1].isdigit()):
        return "/".join(trakt_arr[:2])
    return None


def build_trakt_uri(maps: dict[str, Any], target: str) -> str:
    """Build Trakt URI from a mapping row."""
    tgt_id = maps.get("trakt")
    if tgt_id is None:
        tgt_id = maps.get("trakt_slug")
        if tgt_id is None:
            raise ValueError
    media_type = maps.get("trakt_type")
    season = maps.get("trakt_season")
    if season:
        return f"{ROUTE_PATHS[target]}{media_type}/{tgt_id}/seasons/{season}"
    return f"{ROUTE_PATHS[target]}{media_type}/{tgt_id}"


def build_generic_uri(maps: dict[str, Any], target: str) -> str:
    """Build generic URI from a mapping row."""
    tgt_id = maps.get(target)
    if tgt_id is None:
        raise ValueError
    return f"{ROUTE_PATHS[target]}{tgt_id}"


def resolve_target_uri(
    target: str, maps: dict[str, Any], platform: str, platform_id: str
) -> tuple[str | None, tuple[str, int, str] | None]:
    """Return (uri, None) on success, or (None, (error, code, message)) on error."""
    try:
        if target == "trakt":
            return build_trakt_uri(maps, target), None
        if target in ("kurozora", "myanili"):
            if maps.get("myanimelist"):
                return f"{ROUTE_PATHS[target]}{maps['myanimelist']}", None
            return None, (
                "Not found",
                404,
                f"MyAnimeList ID not found, which is requirement for {target}.",
            )
        if target == "thetvdb":
            thetvdb_id = maps.get("thetvdb")
            trakt_season = maps.get("trakt_season")
            if thetvdb_id:
                base_uri = f"{ROUTE_PATHS[target]}series/{thetvdb_id}"
                if trakt_season and trakt_season > 0:
                    tvdb_sid = maps.get("thetvdb_season_id")
                    if tvdb_sid:
                        return f"{base_uri}/seasons/{tvdb_sid}", None
                    return f"{base_uri}/seasons/{trakt_season}", None
                return base_uri, None
            return None, ("Not found", 404, "TheTVDB ID not found for this entry.")
        if target == "letterboxd":
            letterboxd_slug = maps.get("letterboxd_slug")
            if letterboxd_slug:
                return f"{ROUTE_PATHS[target]}{letterboxd_slug}", None
            raise ValueError
        return build_generic_uri(maps, target), None
    except ValueError:
        title = maps.get("title", "(Unknown title)")
        return None, (
            "Not found",
            404,
            f"{title} does not exist on {target} using {platform} with ID {platform_id}",
        )
    except KeyError:
        return None, (
            "Not found",
            404,
            f"{target} not found on {platform} with ID {platform_id}",
        )
