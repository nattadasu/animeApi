# SPDX-License-Identifier: MIT

import csv
import io
import json
import os
import subprocess
from typing import Any

import requests
from aod_entry import AodEntry
from const import NO_FETCH, pprint
from downloader import Downloader
from prettyprint import Platform, Status

_GECKYZZ_INT_FIELDS = {
    "myanimelist",
    "anidb",
    "anilist",
    "animenewsnetwork",
    "anisearch",
    "annict",
    "kaize_id",
    "kitsu",
    "letterboxd_uid",
    "livechart",
    "nautiljon_id",
    "otakotaku",
    "shikimori",
    "shoboi",
    "silveryasha",
    "simkl",
    "themoviedb",
    "themoviedb_season_id",
    "thetvdb",
    "thetvdb_season_id",
    "trakt",
    "trakt_season",
    "trakt_season_id",
}


def get_anime_offline_database() -> dict[str, Any]:
    """
    Get info from manami-project/anime-offline-database

    :return: AOD data
    :rtype: dict[str, Any]
    """
    ddump = Downloader(
        url="https://github.com/cedya77/anime-offline-database/releases/download/latest/anime-offline-database-minified.json.zst",
        file_name="aod",
        file_type="zst",
        platform=Platform.ANIMEOFFLINEDATABASE,
    )
    content: dict[str, Any] = ddump.dumper()
    pprint.print(
        Platform.ANIMEOFFLINEDATABASE,
        Status.PASS,
        "anime-offline-database data retrieved successfully",
    )
    return content


def get_anime_offline_database_2025_52() -> dict[str, Any] | None:
    """
    Get info from manami-project/anime-offline-database 2025-52 snapshot
    (last version with notify.moe support)

    Attempts to download; falls back to locally cached version if available.
    Returns None if neither is available (graceful degradation).

    :return: AOD 2025-52 data or None if unavailable
    :rtype: dict[str, Any] | None
    """
    ddump = Downloader(
        url="https://github.com/manami-project/anime-offline-database/releases/download/2025-52/anime-offline-database-minified.json.zst",
        file_name="aod_2025_52",
        file_type="zst",
        platform=Platform.ANIMEOFFLINEDATABASE,
    )
    try:
        content: dict[str, Any] = ddump.dumper()
        pprint.print(
            Platform.ANIMEOFFLINEDATABASE,
            Status.PASS,
            "anime-offline-database 2025-52 snapshot retrieved successfully",
        )
        return content
    except SystemExit:
        pprint.print(
            Platform.ANIMEOFFLINEDATABASE,
            Status.ERR,
            "2025-52 snapshot unavailable, attempting to use cached version",
        )
        try:
            with open("database/raw/aod_2025_52.json", "r", encoding="utf-8") as file:
                content = json.load(file)
                pprint.print(
                    Platform.ANIMEOFFLINEDATABASE,
                    Status.PASS,
                    "Loaded cached 2025-52 snapshot for notify.moe enrichment",
                )
                return content
        except FileNotFoundError:
            pprint.print(
                Platform.ANIMEOFFLINEDATABASE,
                Status.ERR,
                "No cached snapshot available, notify.moe enrichment will be skipped",
            )
            return None


def get_notify_rensetsu() -> list[dict[str, Any]]:
    """
    Get info from rensetsu/db.notify.rensetsu-mirai

    :return: Notify.moe data from Rensetsu
    :rtype: list[dict[str, Any]]
    """
    ddump = Downloader(
        url="https://github.com/rensetsu/db.notify.rensetsu-mirai/raw/refs/heads/main/notify_min.json",
        file_name="db.notify.rensetsu-mirai",
        file_type="json",
        platform=Platform.SYSTEM,
    )
    try:
        data: list[dict[str, Any]] = ddump.dumper()
    except SystemExit:
        pprint.print(
            Platform.NOTIFY,
            Status.ERR,
            "Notify Rensetsu data unavailable, skipping Rensetsu lookup",
        )
        return []
    pprint.print(
        Platform.SYSTEM,
        Status.PASS,
        "Notify.moe data from Rensetsu retrieved successfully",
    )
    return data


def get_arm() -> list[dict[str, Any]]:
    """
    Get info from kawaiioverflow/arm

    :return: ARM data
    :rtype: list[dict[str, Any]]
    """
    ddump = Downloader(
        url="https://raw.githubusercontent.com/kawaiioverflow/arm/master/arm.json",
        file_name="arm",
        file_type="json",
        platform=Platform.ARM,
    )
    try:
        data: list[dict[str, Any]] = ddump.dumper()
    except SystemExit:
        pprint.print(Platform.ARM, Status.ERR, "ARM data unavailable, skipping ARM")
        return []
    pprint.print(
        Platform.ARM,
        Status.PASS,
        "ARM data retrieved successfully",
    )
    return data


def get_anitrakt() -> list[dict[str, Any]]:
    """
    Get info from rensetsu/db.trakt.extended-anitrakt

    :return: Extended AniTrakt data; merged TV and movie data
    :rtype: list[dict[str, Any]]
    """
    base_url = "https://raw.githubusercontent.com/rensetsu/db.trakt.extended-anitrakt/main/json/output/"
    ddump_tv = Downloader(
        url=f"{base_url}tv_ex.json",
        file_name="anitrakt_tv",
        file_type="json",
        platform=Platform.ANITRAKT,
    )
    ddump_movie = Downloader(
        url=f"{base_url}movies_ex.json",
        file_name="anitrakt_movie",
        file_type="json",
        platform=Platform.ANITRAKT,
    )
    try:
        data_tv: list[dict[str, Any]] = ddump_tv.dumper()
        data_movie: list[dict[str, Any]] = ddump_movie.dumper()
    except SystemExit:
        pprint.print(
            Platform.ANITRAKT,
            Status.ERR,
            "AniTrakt data unavailable, skipping AniTrakt",
        )
        return []

    # Merge TV and movie data
    data = data_tv + data_movie
    with open("database/raw/anitrakt.json", "w", encoding="utf-8") as file:
        json.dump(data, file)
    pprint.print(
        Platform.ANITRAKT,
        Status.PASS,
        "Completely compiled Extended AniTrakt data",
    )
    return data


def get_silveryasha() -> list[dict[str, Any]]:
    """
    Get info from Silveryasha. However due to Cloudflare protection, we need to
    manually download the data and save it to database/raw/silveryasha.json
    instead of using Downloader class, until we can find a way to bypass it.

    :return: Silveryasha data
    :rtype: list[dict[str, Any]]
    """
    ddump = Downloader(
        url="https://raw.githubusercontent.com/rensetsu/db.rensetsu.public-dump/main/Silveryasha/silveryasha_raw.json",
        file_name="silveryasha",
        file_type="json",
        platform=Platform.SILVERYASHA,
    )
    try:
        data_: dict[str, Any] = ddump.dumper()
    except SystemExit:
        pprint.print(
            Platform.SILVERYASHA,
            Status.ERR,
            "SilverYasha data unavailable, skipping SilverYasha",
        )
        return []
    data: list[dict[str, Any]] = (
        data_.get("data", []) if isinstance(data_, dict) else []
    )
    pprint.print(
        Platform.SILVERYASHA,
        Status.PASS,
        "Silveryasha data retrieved successfully",
    )
    return data


def get_fribb_animelists() -> list[dict[str, Any]]:
    """
    Get info from Fribb's Animelists for IMDb and TMDB IDs

    :return: Fribb's Animelists data
    :rtype: list[dict[str, Any]]
    """
    ddump = Downloader(
        url="https://raw.githubusercontent.com/Fribb/anime-lists/master/anime-lists-reduced.json",
        file_name="fribb_animelists",
        file_type="json",
        platform=Platform.FRIBB,
    )
    try:
        data: list[dict[str, Any]] = ddump.dumper()
    except SystemExit:
        pprint.print(
            Platform.FRIBB, Status.ERR, "Fribb data unavailable, skipping Fribb"
        )
        return []
    pprint.print(
        Platform.FRIBB,
        Status.PASS,
        "Fribb's Animelists data retrieved successfully",
    )
    return data


def _is_valid_geckyzz_tsv(content: str) -> bool:
    """Header sanity check before a download may overwrite the cache."""
    if not content.strip():
        return False
    header = content.splitlines()[0].split("\t")
    return "title" in header and "myanimelist" in header


def _load_cached_geckyzz(cache_path: str) -> str | None:
    """Load cached geckyzz-map.tsv, or None if missing/unreadable."""
    try:
        with open(cache_path, "r", encoding="utf-8") as cache_file:
            return cache_file.read()
    except OSError:
        return None


def _download_geckyzz_tsv(url: str, cache_path: str) -> str | None:
    """Download and cache Geckyzz mappings; None on failure/invalid payload."""
    headers = {
        # Identify honestly. CI allowlisting uses the token below.
        "User-Agent": "AnimeAPI/3.0 (github.com/nattadasu/animeApi)",
        "Accept": "text/tab-separated-values, text/plain;q=0.9",
    }
    # Optional CI token header for edge allowlisting; inert when unset.
    ci_token = os.environ.get("GECKYZZ_CI_TOKEN")
    if ci_token:
        headers["X-Geckyzz-CI-Token"] = ci_token
    try:
        # Plain requests: cloudscraper gets 403s from geckyzz.my.id in
        # CI; log failures loudly instead of silently using stale cache.
        response = requests.get(url, headers=headers, timeout=30)
        response.raise_for_status()
        content = response.text
    except Exception as err:  # noqa: BLE001
        pprint.print(
            Platform.GECKYZZ,
            Status.ERR,
            f"Geckyzz download failed: {err}",
        )
        return None
    if not _is_valid_geckyzz_tsv(content):
        pprint.print(
            Platform.GECKYZZ,
            Status.ERR,
            "Geckyzz download returned empty/invalid TSV; keeping cached mappings",
        )
        return None
    try:
        with open(cache_path, "w", encoding="utf-8") as cache_file:
            cache_file.write(content)
    except OSError as err:
        pprint.print(
            Platform.GECKYZZ,
            Status.WARN,
            f"Geckyzz mappings downloaded but cache write failed: {err}",
        )
    else:
        pprint.print(
            Platform.GECKYZZ,
            Status.PASS,
            "Geckyzz mappings downloaded successfully",
        )
    return content


def _parse_geckyzz_tsv(tsv_content: str) -> list[dict[str, Any]]:
    """Parse geckyzz-map.tsv content into typed mapping dicts."""
    rows = list(csv.DictReader(io.StringIO(tsv_content), delimiter="\t"))
    data: list[dict[str, Any]] = []
    with pprint.progress_bar(
        len(rows),
        title="Parsing Geckyzz mappings",
        platform=Platform.GECKYZZ,
        spinner=None,
    ) as bar:  # type: ignore
        for row in rows:
            item: dict[str, Any] = {}
            for key, val in row.items():
                if val == "" or val is None:
                    item[key] = None
                elif key in _GECKYZZ_INT_FIELDS:
                    try:
                        item[key] = int(val)
                    except ValueError:
                        item[key] = val
                elif key == "trakt_may_invalid":
                    item[key] = val.lower() == "true" or val == "1"
                else:
                    item[key] = val
            data.append(item)
            bar()
    pprint.print(
        Platform.GECKYZZ,
        Status.PASS,
        "Geckyzz mappings data retrieved and parsed successfully",
    )
    return data


def get_geckyzz_mappings() -> list[dict[str, Any]]:
    """
    Get info from Geckyzz's mapping extension (geckyzz-map.tsv)

    :return: Geckyzz mapping data
    :rtype: list[dict[str, Any]]
    """
    url = "https://geckyzz.my.id/api/mappings/animeapi.tsv"
    cache_path = "database/raw/geckyzz-map.tsv"
    tsv_content: str | None = None

    if NO_FETCH:
        pprint.print(
            Platform.GECKYZZ,
            Status.NOTICE,
            "NO_FETCH is set, loading cached Geckyzz mappings",
        )
    else:
        tsv_content = _download_geckyzz_tsv(url, cache_path)

    if tsv_content is None:
        tsv_content = _load_cached_geckyzz(cache_path)
        if tsv_content is None:
            pprint.print(
                Platform.GECKYZZ,
                Status.ERR,
                "No cached Geckyzz mappings available, skipping Geckyzz",
            )
            return []
        pprint.print(
            Platform.GECKYZZ,
            Status.WARN,
            "Using cached Geckyzz mappings; overrides may be stale",
        )
    return _parse_geckyzz_tsv(tsv_content)


def simplify_aod_data(aod: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Convert AOD data to a format that is easier to work with.

    This function now uses AodEntry dataclass to smartly parse entries and
    handles duplicate titles by merging entries with no overlapping IDs.

    When multiple entries have the same title:
    - If they have NO overlapping IDs: They are the same anime from different
      sources and should be merged to create a complete entry.
    - If they have overlapping IDs: They represent different entries that
      somehow got the same title (shouldn't happen in AOD).

    :param aod: AOD data
    :type aod: dict[str, Any]
    :return: Simplified AOD data
    :rtype: list[dict[str, Any]]
    """
    data: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = aod["data"]

    # Track entries by title to handle duplicates
    title_to_entries: dict[str, list[AodEntry]] = {}

    with pprint.progress_bar(
        len(items),
        title="Parsing AOD data with smart entry detection",
        platform=Platform.ANIMEOFFLINEDATABASE,
        spinner=None,
    ) as bar:  # type: ignore
        for item in items:
            entry = AodEntry.from_aod_dict(item)
            title = entry.title

            if title not in title_to_entries:
                title_to_entries[title] = [entry]
            else:
                # Try to merge with existing entries that have the same title
                merged = False
                for i, existing_entry in enumerate(title_to_entries[title]):
                    if not entry.has_overlapping_ids(existing_entry):
                        # No overlapping IDs - these are different representations
                        # of the same anime. Merge them!
                        from aod_entry import merge_aod_entries_if_compatible

                        merged_entry = merge_aod_entries_if_compatible(
                            existing_entry, entry
                        )
                        if merged_entry:
                            # Replace the existing entry with the merged one
                            title_to_entries[title][i] = merged_entry
                            merged = True
                            break
                    # If has overlapping IDs, skip and check next entry

                if not merged:
                    # Could not merge with any existing entry, add as separate
                    title_to_entries[title].append(entry)
            bar()

    # Convert all entries to simplified dict format
    with pprint.progress_bar(
        sum(len(entries) for entries in title_to_entries.values()),
        title="Converting entries to simplified format",
        platform=Platform.ANIMEOFFLINEDATABASE,
        spinner=None,
    ) as bar:  # type: ignore
        for entries in title_to_entries.values():
            for entry in entries:
                data.append(entry.to_simplified_dict())
                bar()

    pprint.print(
        Platform.ANIMEOFFLINEDATABASE,
        Status.PASS,
        "AOD data simplified successfully, total data:",
        f"{len(data)}",
    )
    return data


def simplify_silveryasha_data() -> list[dict[str, Any]]:
    """
    Simplify data from silveryasha

    :return: Simplified Silveryasha data
    :rtype: list[dict[str, Any]]
    """
    final: list[dict[str, Any]] = []
    data = get_silveryasha()
    with pprint.progress_bar(
        len(data),
        title="Simplifying Silveryasha data",
        platform=Platform.SILVERYASHA,
        spinner=None,
    ) as bar:  # type: ignore
        for item in data:
            final.append(
                {
                    "title": item["title"],
                    "alternative_titles": item["title_alt"],
                    "silveryasha": item["id"],
                    "myanimelist": item["mal_id"],
                }
            )
            bar()
    return final


def merge_notify_with_aod(
    aod_latest: list[dict[str, Any]],
    aod_2025_52: dict[str, Any] | None,
    notify_data: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Merge notify.moe data with latest AOD data.

    Process:
    1. Parse 2025-52 AOD snapshot to extract notify.moe IDs (if available)
    2. Create mapping of (other IDs) -> notify ID from 2025-52
    3. Apply notify IDs to latest AOD entries based on matching IDs
    4. Use notify.moe Rensetsu data to fill any remaining gaps

    :param aod_latest: Latest AOD data (simplified)
    :type aod_latest: list[dict[str, Any]]
    :param aod_2025_52: AOD 2025-52 snapshot (raw) or None if unavailable
    :type aod_2025_52: dict[str, Any] | None
    :param notify_data: Notify.moe data from Rensetsu
    :type notify_data: list[dict[str, Any]]
    :return: AOD data with notify.moe IDs merged
    :rtype: list[dict[str, Any]]
    """
    pprint.print(
        Platform.SYSTEM,
        Status.NOTICE,
        "Starting notify.moe merge process",
    )

    # ID fields used as notify.moe lookup keys (2025-52 snapshot).
    id_fields = [
        "anidb",
        "anilist",
        "animenewsnetwork",
        "animeplanet",
        "anisearch",
        "kitsu",
        "livechart",
        "myanimelist",
        "simkl",
    ]

    # Step 1: Extract notify IDs from 2025-52 snapshot (if available)
    notify_lookup_from_old: dict[tuple[str, Any], str] = {}

    if aod_2025_52:
        pprint.print(
            Platform.SYSTEM,
            Status.NOTICE,
            "Extracting notify.moe IDs from 2025-52 snapshot",
        )

        old_aod_simplified = simplify_aod_data(aod_2025_52)

        # Create lookup maps for 2025-52 data
        # Map structure: {(id_type, id_value): notify_id}

        with pprint.progress_bar(
            len(old_aod_simplified),
            title="Building notify.moe lookup from 2025-52",
            spinner=None,
        ) as bar:  # type: ignore
            for entry in old_aod_simplified:
                notify_id = entry.get("notify")
                if notify_id:
                    # Create lookups for all available IDs
                    for id_type in id_fields:
                        id_value = entry.get(id_type)
                        if id_value:
                            notify_lookup_from_old[(id_type, id_value)] = notify_id
                bar()

        pprint.print(
            Platform.SYSTEM,
            Status.PASS,
            f"Built lookup with {len(notify_lookup_from_old)} ID mappings",
        )
    else:
        pprint.print(
            Platform.SYSTEM,
            Status.NOTICE,
            "2025-52 snapshot unavailable, will use Rensetsu data only",
        )

    # Step 2: Create lookup from notify Rensetsu data
    pprint.print(
        Platform.SYSTEM,
        Status.NOTICE,
        "Building notify.moe lookup from Rensetsu data",
    )

    notify_lookup_from_rensetsu: dict[tuple[str, Any], str] = {}

    with pprint.progress_bar(
        len(notify_data),
        title="Processing Rensetsu notify.moe data",
        spinner=None,
    ) as bar:  # type: ignore
        for entry in notify_data:
            mappings = entry.get("mappings", {})
            notify_id = mappings.get("notify")

            if notify_id:
                # Extract IDs from mappings
                for key in ("anidb", "anilist", "myanimelist"):
                    if key in mappings:
                        notify_lookup_from_rensetsu[(key, mappings[key])] = notify_id
                kitsu = mappings.get("kitsu")
                if isinstance(kitsu, dict) and kitsu.get("id"):
                    notify_lookup_from_rensetsu[("kitsu", kitsu["id"])] = notify_id
            bar()

    pprint.print(
        Platform.SYSTEM,
        Status.PASS,
        f"Built Rensetsu lookup with {len(notify_lookup_from_rensetsu)} ID mappings",
    )

    # Step 3: Apply notify IDs to latest AOD entries
    pprint.print(
        Platform.SYSTEM,
        Status.NOTICE,
        "Merging notify.moe IDs into latest AOD data",
    )

    matches_from_old = 0
    matches_from_rensetsu = 0

    with pprint.progress_bar(
        len(aod_latest),
        title="Applying notify.moe IDs to latest AOD",
        spinner=None,
    ) as bar:  # type: ignore
        for entry in aod_latest:
            # Try to find notify ID from 2025-52 snapshot first
            notify_id = None

            for id_type in id_fields:
                id_value = entry.get(id_type)
                if id_value:
                    lookup_key = (id_type, id_value)
                    if lookup_key in notify_lookup_from_old:
                        notify_id = notify_lookup_from_old[lookup_key]
                        matches_from_old += 1
                        break

            # If not found in old snapshot, try Rensetsu data
            if not notify_id:
                for id_type in ["anidb", "anilist", "kitsu", "myanimelist"]:
                    id_value = entry.get(id_type)
                    if id_value:
                        lookup_key = (id_type, id_value)
                        if lookup_key in notify_lookup_from_rensetsu:
                            notify_id = notify_lookup_from_rensetsu[lookup_key]
                            matches_from_rensetsu += 1
                            break

            # Add notify ID if found
            if notify_id:
                entry["notify"] = notify_id

            bar()

    pprint.print(
        Platform.SYSTEM,
        Status.PASS,
        f"Merge complete: {matches_from_old} from 2025-52, {matches_from_rensetsu} from Rensetsu",
    )

    return aod_latest


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _nautiljon_pair(row: dict[str, Any]) -> tuple[str | None, int | None] | None:
    """Extract the (slug, id) nautiljon pair from a previous-database row."""
    slug = row.get("nautiljon") or None
    entry_id = _int_or_none(row.get("nautiljon_id"))
    if slug is None and entry_id is None:
        return None
    return (str(slug) if slug is not None else None, entry_id)


def _load_previous_nautiljon_source() -> tuple[str, list[dict[str, Any]]] | None:
    """Load previous animeapi rows: worktree first, else newest git commit with a TSV."""
    for candidate in ("database/animeapi.json", "database/animeapi.tsv"):
        try:
            with open(candidate, encoding="utf-8") as file:
                text = file.read()
            rows = (
                json.loads(text)
                if candidate.endswith(".json")
                else list(csv.DictReader(io.StringIO(text), delimiter="\t"))
            )
        except (OSError, json.JSONDecodeError, csv.Error):
            continue
        if isinstance(rows, list) and any(_nautiljon_pair(r) for r in rows):
            return candidate, rows

    try:
        log = subprocess.run(
            [
                "git",
                "log",
                "--format=%H",
                "--",
                "database/animeapi.tsv",
                "api/animeapi.tsv",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for sha in log.stdout.splitlines()[:20]:
        sha = sha.strip()
        if not sha:
            continue
        for path in ("database/animeapi.tsv", "api/animeapi.tsv"):
            show = subprocess.run(
                ["git", "show", f"{sha}:{path}"],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if show.returncode != 0 or not show.stdout:
                continue
            rows = list(csv.DictReader(io.StringIO(show.stdout), delimiter="\t"))
            if any(_nautiljon_pair(r) for r in rows):
                return f"{path}@{sha[:12]}", rows
    return None


def restore_nautiljon_safe(
    new_data: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Restore nautiljon fields from previous animeapi (worktree, else git history)."""
    source = _load_previous_nautiljon_source()
    if source is None:
        pprint.print(
            Platform.SYSTEM,
            Status.WARN,
            "No previous animeapi found, nautiljon fields nullified",
        )
        return new_data
    source_desc, old_rows = source

    by_mal: dict[int, tuple[str | None, int | None]] = {}
    by_anidb: dict[int, tuple[str | None, int | None]] = {}
    for row in old_rows:
        pair = _nautiljon_pair(row)
        if pair is None:
            continue
        for key, lookup in (("myanimelist", by_mal), ("anidb", by_anidb)):
            if (id_value := _int_or_none(row.get(key))) is not None:
                lookup.setdefault(id_value, pair)

    restored = 0
    with pprint.progress_bar(
        len(new_data),
        title="Restoring nautiljon mappings from previous database",
        spinner=None,
    ) as bar:  # type: ignore
        for entry in new_data:
            if entry.get("nautiljon") is None and entry.get("nautiljon_id") is None:
                pair = by_mal.get(entry.get("myanimelist")) or by_anidb.get(
                    entry.get("anidb")
                )
                if pair is not None:
                    entry["nautiljon"], entry["nautiljon_id"] = pair
                    restored += 1
            bar()

    pprint.print(
        Platform.SYSTEM,
        Status.PASS,
        f"Restored {restored} nautiljon mappings from {source_desc}",
    )
    return new_data


def restore_notify_safe(
    new_data: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Restore notify.moe IDs from previous database with confidence scoring.

    For each title in the new data, check if the previous database had a notify.moe ID.
    Use confidence scoring based on overlapping critical IDs (MAL, AniDB, AniList, Kitsu)
    to ensure the entries are truly the same anime before restoring the notify ID.

    :param new_data: Newly generated database entries
    :type new_data: list[dict[str, Any]]
    :return: Database with restored notify.moe mappings
    :rtype: list[dict[str, Any]]
    """
    pprint.print(
        Platform.SYSTEM,
        Status.NOTICE,
        "Restoring notify.moe mappings with ID confidence scoring",
    )

    try:
        with open("database/animeapi.json", "r", encoding="utf-8") as file:
            previous_data = json.load(file)
    except FileNotFoundError:
        pprint.print(
            Platform.SYSTEM,
            Status.NOTICE,
            "No previous database found, skipping notify.moe restoration",
        )
        return new_data

    if not isinstance(previous_data, list):
        pprint.print(
            Platform.SYSTEM,
            Status.ERR,
            "Previous database has invalid format, skipping restoration",
        )
        return new_data

    # Confidence scoring IDs
    confidence_ids = ["myanimelist", "anidb", "anilist", "kitsu"]

    # Create lookup by title for previous database
    prev_by_title: dict[str, dict[str, Any]] = {}

    for entry in previous_data:
        title = entry.get("title")
        if title and title not in prev_by_title:
            prev_by_title[title] = entry

    # Track results
    restored_count = 0
    high_confidence_count = 0
    low_confidence_count = 0

    # Restore notify.moe mappings with confidence checking
    with pprint.progress_bar(
        len(new_data),
        title="Restoring notify.moe with confidence scoring",
        spinner=None,
    ) as bar:  # type: ignore
        for entry in new_data:
            title = entry.get("title")

            # Only restore if new entry doesn't have notify.moe ID
            if title and not entry.get("notify") and title in prev_by_title:
                prev_entry = prev_by_title[title]
                prev_notify = prev_entry.get("notify")

                if prev_notify:
                    # Calculate confidence score based on matching IDs
                    matching_ids = 0
                    total_ids = 0

                    for id_type in confidence_ids:
                        new_id = entry.get(id_type)
                        prev_id = prev_entry.get(id_type)

                        if prev_id is not None:
                            total_ids += 1
                            # Perfect match or both missing is good confidence
                            if new_id == prev_id:
                                matching_ids += 1

                    # Restore if high confidence (majority match) or have any matching ID
                    if total_ids > 0:
                        confidence_ratio = matching_ids / total_ids
                        if matching_ids > 0:  # Optimistic: restore if any ID matches
                            entry["notify"] = prev_notify
                            restored_count += 1
                            if confidence_ratio >= 0.5:
                                high_confidence_count += 1
                            else:
                                low_confidence_count += 1

            bar()

    pprint.print(
        Platform.SYSTEM,
        Status.PASS,
        f"Restored {restored_count} notify.moe mappings ({high_confidence_count} high confidence, {low_confidence_count} low confidence)",
    )

    return new_data
