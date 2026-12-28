# SPDX-License-Identifier: MIT

import csv
import json
import pickle
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from const import pprint
from manual_rules import (
    ManualRules,
    keep_split_blocks,
    load_manual_rules,
    matches_any,
    normalize_title_key,
    selector_matches,
)
from prettyprint import Platform, Status

TSV_DTYPES: dict[str, str | type[str]] = {
    "title": str,
    "anidb": "Int64",
    "anilist": "Int64",
    "animenewsnetwork": "Int64",
    "animeplanet": str,
    "anisearch": "Int64",
    "annict": "Int64",
    "hikka": str,
    "imdb": str,
    "kaize": str,
    "kaize_id": "Int64",
    "kitsu": "Int64",
    "letterboxd_lid": str,
    "letterboxd_slug": str,
    "letterboxd_uid": "Int64",
    "livechart": "Int64",
    "myanimelist": "Int64",
    "nautiljon": str,
    "nautiljon_id": "Int64",
    "notify": str,
    "otakotaku": "Int64",
    "shikimori": "Int64",
    "shoboi": "Int64",
    "silveryasha": "Int64",
    "simkl": "Int64",
    "themoviedb": "Int64",
    "themoviedb_season_id": "Int64",
    "themoviedb_type": str,
    "thetvdb": "Int64",
    "thetvdb_season_id": "Int64",
    "trakt": "Int64",
    "trakt_may_invalid": "boolean",
    "trakt_season": "Int64",
    "trakt_season_id": "Int64",
    "trakt_slug": str,
    "trakt_type": str,
}

ZERO_INT_WHITELIST: set[str] = {
    "trakt_season",
    # keep future naming variants for season fields
    "themoviedb_season",
    "thetvdb_season",
}

PLATFORM_COLUMNS: list[str] = [k for k in TSV_DTYPES if k != "title"]

# These platforms use series-based entries rather than season-based,
# so they are excluded from dedup comparison and never stripped.
DEDUP_EXCLUDED_PLATFORMS: set[str] = {
    "imdb",
    "themoviedb",
    "themoviedb_season_id",
    "themoviedb_type",
    "thetvdb",
    "thetvdb_season_id",
    "trakt",
    "trakt_may_invalid",
    "trakt_season",
    "trakt_season_id",
    "trakt_slug",
    "trakt_type",
}


def _effective_value(key: str, value: Any) -> Any:
    """Dedupe view of a value: placeholders (numeric 0, "") count as missing."""
    normalized = _normalize_typed_value(key, value)
    return None if normalized == "" else normalized


def _normalize_typed_value(key: str, value: Any) -> Any:
    """
    Normalize values based on expected schema/TSV types.
    - Numeric IDs treat 0 as missing value (None)
    - Boolean fields coerce 0/1 and "0"/"1" to False/True
    """
    if value is None:
        return None

    dtype = TSV_DTYPES.get(key)

    if dtype == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return bool(value)
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"true", "1"}:
                return True
            if lowered in {"false", "0", ""}:
                return False if lowered != "" else None
        return value

    if dtype == "Int64":
        if key in ZERO_INT_WHITELIST and (value == 0 or value == "0"):
            return 0
        if value == 0 or value == "0":
            return None

    return value


def normalize_data_for_output(data: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Public output rows: TSV columns only (internal provenance stripped)."""
    normalized: list[dict[str, Any]] = []
    for item in data:
        normalized.append(
            {key: _normalize_typed_value(key, item.get(key)) for key in TSV_DTYPES}
        )
    normalized.sort(key=lambda item: str(item.get("title") or "").casefold())
    return normalized


SEASON_START_MONTH: dict[str, int] = {
    "WINTER": 1,
    "SPRING": 4,
    "SUMMER": 7,
    "FALL": 10,
}


def _known_metadata_text(value: Any) -> str | None:
    """Return an upper-case metadata value, treating AOD sentinels as missing."""
    if value is None or value == "":
        return None
    text = str(value).upper()
    if text in {"UNKNOWN", "UNDEFINED"}:
        return None
    return text


def _entry_type(entry: dict[str, Any]) -> str | None:
    return _known_metadata_text(entry.get("type"))


def _entry_season_year(entry: dict[str, Any]) -> tuple[int | None, int | None]:
    """Return (year, season-start-month) from internal AOD provenance fields."""
    season_data = entry.get("animeSeason")
    if not isinstance(season_data, dict):
        season_data = {}
    try:
        year_int = (
            int(season_data["year"]) if season_data.get("year") is not None else None
        )
    except (TypeError, ValueError):
        year_int = None
    month = SEASON_START_MONTH.get(
        _known_metadata_text(season_data.get("season")) or ""
    )
    return year_int, month


def _has_shared_id(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Return True when both entries carry the exact same eligible provider ID."""
    for col in PLATFORM_COLUMNS:
        if col in DEDUP_EXCLUDED_PLATFORMS:
            continue
        va = _effective_value(col, a.get(col))
        vb = _effective_value(col, b.get(col))
        if va is None or vb is None:
            continue
        if str(va) == str(vb):
            return True
    return False


# Title grouping key lives with the manual-rules selectors so both stages
# agree on what "same title" means. Grouping alone never merges.
_title_key = normalize_title_key


def _has_strong_metadata_match(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """
    Positive provenance evidence that two same-title entries are one work.

    Same/unknown type with matching dates (same year, ±1 year at the same
    season, adjacent season, or both undated), or TV+ONA at the exact
    same year and season. Anything else is treated as a different work.
    """
    type_a, type_b = _entry_type(a), _entry_type(b)
    year_a, month_a = _entry_season_year(a)
    year_b, month_b = _entry_season_year(b)

    if type_a is not None and type_b is not None and type_a != type_b:
        return (
            {type_a, type_b} == {"TV", "ONA"}
            and year_a is not None
            and year_a == year_b
            and month_a is not None
            and month_a == month_b
        )

    if year_a is not None and year_b is not None:
        if abs(year_a - year_b) > 1:
            return False
        if year_a != year_b:
            return month_a is not None and month_a == month_b
        return month_a is None or month_b is None or abs(month_a - month_b) <= 3

    # At least one year missing: equal known seasons suffice; otherwise
    # only fully undated same-type fragments match.
    if month_a is not None and month_b is not None:
        return month_a == month_b
    return (
        type_a is not None
        and type_a == type_b
        and year_a is None
        and year_b is None
        and month_a is None
        and month_b is None
    )


def _fill_metadata(target: dict[str, Any], source: dict[str, Any]) -> None:
    """Fill missing type/season/year provenance on *target* from *source*."""
    if _entry_type(target) is None and _entry_type(source) is not None:
        target["type"] = source["type"]

    target_season = dict(target.get("animeSeason") or {})
    source_season = source.get("animeSeason") or {}
    if target_season.get("year") is None and source_season.get("year") is not None:
        target_season["year"] = source_season["year"]
    if (
        _known_metadata_text(target_season.get("season")) is None
        and _known_metadata_text(source_season.get("season")) is not None
    ):
        target_season["season"] = source_season["season"]
    if target_season:
        target["animeSeason"] = target_season


def _eligible_id_count(entry: dict[str, Any]) -> int:
    return sum(
        1
        for col in PLATFORM_COLUMNS
        if col not in DEDUP_EXCLUDED_PLATFORMS
        and _effective_value(col, entry.get(col)) is not None
    )


def _metadata_incomplete(entry: dict[str, Any]) -> bool:
    year, month = _entry_season_year(entry)
    return _entry_type(entry) is None or year is None or month is None


_CORE_SHARED_FIELDS = {
    "myanimelist",
    "anilist",
    "anidb",
    "kitsu",
    "animenewsnetwork",
    "animeplanet",
    "anisearch",
    "livechart",
    "simkl",
}


def _metadata_conflicts(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """True when both sides carry known but incompatible type/date metadata."""
    type_a, type_b = _entry_type(a), _entry_type(b)
    if (
        type_a is not None
        and type_b is not None
        and type_a != type_b
        and {type_a, type_b} != {"TV", "ONA"}
    ):
        return True
    year_a, month_a = _entry_season_year(a)
    year_b, month_b = _entry_season_year(b)
    # Date conflicts are only hard evidence when both sides carry complete
    # metadata; an undated/unknown-type fragment may simply have bad data.
    complete = (
        type_a is not None
        and type_b is not None
        and month_a is not None
        and month_b is not None
    )
    if complete and year_a is not None and year_b is not None:
        if abs(year_a - year_b) > 1:
            return True
        if year_a == year_b:
            return abs(month_a - month_b) > 3
    return False


def _has_shared_core_id(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """True when both entries share an exact core-provider ID."""
    return any(
        _effective_value(col, a.get(col)) is not None
        and str(_effective_value(col, a.get(col)))
        == str(_effective_value(col, b.get(col)))
        for col in _CORE_SHARED_FIELDS
    )


def _can_merge(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """
    Merge only with positive identity evidence and no ID conflicts.

    Disjoint IDs alone never suffice: different works can share a title
    (1968 TV vs 2011 OVA ``Vampire``). A hard metadata conflict (known
    type mismatch or year gap over one) blocks merging unless a core
    provider ID is shared exactly; fuzzy-derived slugs do not override
    provenance. Otherwise require a shared ID, the metadata evidence in
    `_has_strong_metadata_match`, or a tiny fragment (at most two IDs)
    with incomplete metadata.
    """
    for col in PLATFORM_COLUMNS:
        if col in DEDUP_EXCLUDED_PLATFORMS:
            continue
        va = _effective_value(col, a.get(col))
        vb = _effective_value(col, b.get(col))
        if va is None or vb is None:
            continue
        if str(va) != str(vb):
            return False

    if _metadata_conflicts(a, b) and not _has_shared_core_id(a, b):
        return False
    if _has_shared_id(a, b):
        return True
    if _has_strong_metadata_match(a, b):
        return True
    # Stub absorption: a <=2-ID fragment with incomplete metadata should
    # not stand alone when a compatible same-title entry exists.
    return (_eligible_id_count(a) <= 2 and _metadata_incomplete(a)) or (
        _eligible_id_count(b) <= 2 and _metadata_incomplete(b)
    )


def _merge_entries(target: dict[str, Any], source: dict[str, Any]) -> list[str]:
    """Fill None/empty values in *target* from *source* (in-place).

    Returns list of column names that were filled from *source*.
    """
    filled: list[str] = []
    for col in PLATFORM_COLUMNS:
        if _effective_value(col, target.get(col)) is None:
            val = _effective_value(col, source.get(col))
            if val is not None:
                target[col] = val
                filled.append(col)
    return filled


def _apply_manual_maps_and_drops(
    data: list[dict[str, Any]], rules: ManualRules
) -> list[dict[str, Any]]:
    """Apply manual maps, then remove manual drop selectors."""
    applied = 0
    for rule in rules.maps:
        for entry in data:
            if isinstance(entry, dict) and selector_matches(rule["match"], entry):
                for key, value in rule["set"].items():
                    entry[key] = value
                applied += 1
                break  # one entry per map rule, like the legacy manuals
    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        f"Manual maps applied to {applied} entries",
    )
    kept: list[dict[str, Any]] = []
    for entry in data:
        dropped_by = next(
            (r for r in rules.drop if selector_matches(r["match"], entry)), None
        )
        if dropped_by is None:
            kept.append(entry)
        else:
            pprint.print(
                Platform.SYSTEM,
                Status.WARN,
                f"Manual drop: {entry.get('title', '<unknown>')} "
                f"({dropped_by.get('reason', 'no reason given')})",
            )
    return kept


def _apply_merge_groups(
    data: list[dict[str, Any]], rules: ManualRules, merge_log: list[str]
) -> list[dict[str, Any]]:
    """Merge each manual merge group's entries into its first entry (in place)."""
    remaining = list(data)
    for rule in rules.merge_groups:
        matched = [e for e in remaining if matches_any(rule["entries"], e)]
        if len(matched) < 2:
            continue
        seed = matched[0]
        for other in matched[1:]:
            filled = _merge_entries(seed, other)
            _fill_metadata(seed, other)
            suffix = f" (+{', '.join(filled)})" if filled else " (no new fields)"
            merge_log.append(
                f"{seed.get('title', '<unknown>')}: merged (manual) ← "
                f"{other.get('title', '<unknown>')}{suffix}"
            )
            remaining.remove(other)
    return remaining


def deduplicate_entries(data: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply manual rules, then merge compatible stubs and dedupe IDs."""

    # Manual rules first: maps may change IDs, drops remove entries.
    rules = load_manual_rules()
    if not rules.is_empty:
        pprint.print(
            Platform.SYSTEM,
            Status.INFO,
            "Applying manual maps and drops",
        )
        data = _apply_manual_maps_and_drops(data, rules)

    # --- Pre-merge sorting ---
    # Sort by MyAnimeList ID (ascending, nulls at the end) then title (case-insensitive)
    def pre_sort_key(entry: dict[str, Any]) -> tuple[float | int, str]:
        mal_id = entry.get("myanimelist")
        if mal_id is None or mal_id == "":
            mal_sort = float("inf")
        else:
            try:
                mal_sort = int(mal_id)
            except ValueError:
                mal_sort = float("inf")
        return (mal_sort, str(entry.get("title") or "").casefold())

    data.sort(key=pre_sort_key)

    # --- Phase 1: manual merges, then merge partial stubs by normalized title ---
    merge_log: list[str] = []
    if rules.merge_groups:
        data = _apply_merge_groups(data, rules, merge_log)

    # Grouping is title-agreement only; _can_merge still gates every pair.
    by_title: dict[str, list[dict[str, Any]]] = {}
    for entry in data:
        by_title.setdefault(_title_key(entry.get("title")), []).append(entry)

    merged_data: list[dict[str, Any]] = []
    for group in by_title.values():
        if len(group) == 1:
            merged_data.append(group[0])
            continue

        # Cluster greedily: each entry may absorb into the first compatible
        # cluster, otherwise it starts a new cluster. This keeps distinct
        # same-title works separate instead of gluing every follower onto
        # whichever entry happened to sort first.
        clusters: list[dict[str, Any]] = []
        for entry in group:
            absorbed = False
            for seed in clusters:
                if not keep_split_blocks(rules, seed, entry) and _can_merge(
                    seed, entry
                ):
                    filled = _merge_entries(seed, entry)
                    _fill_metadata(seed, entry)
                    src_title = entry.get("title", "<unknown>")
                    if filled:
                        merge_log.append(
                            f"{seed.get('title', '<unknown>')}: merged ← {src_title}"
                            f" (+{', '.join(filled)})"
                        )
                    else:
                        merge_log.append(
                            f"{seed.get('title', '<unknown>')}: merged ← {src_title}"
                            f" (no new fields)"
                        )
                    absorbed = True
                    break
            if not absorbed:
                clusters.append(entry)

        merged_data.extend(clusters)

    if merge_log:
        pprint.print(
            Platform.SYSTEM,
            Status.INFO,
            f"Merged {len(merge_log)} partial stubs:",
        )
        if len(merge_log) > 250:
            pprint.print(
                Platform.SYSTEM,
                Status.WARN,
                f"  ... ({len(merge_log)} entries merged; first 10 shown)",
            )
            for line in merge_log[:10]:
                pprint.print(Platform.SYSTEM, Status.WARN, f"  - {line}")
        else:
            for line in merge_log:
                pprint.print(Platform.SYSTEM, Status.WARN, f"  - {line}")

    # --- Phase 2: per-value dedup ---
    result: list[dict[str, Any]] = []
    seen_values: dict[str, set[Any]] = {}
    dropped: list[str] = []
    cleaned: list[str] = []

    with pprint.progress_bar(  # type: ignore
        len(merged_data), title="Deduplicating entries", spinner=None
    ) as bar:
        for entry in merged_data:
            title = entry.get("title", "<unknown>")
            remaining: dict[str, Any] = {}
            nulled: list[str] = []

            for col in PLATFORM_COLUMNS:
                if col in DEDUP_EXCLUDED_PLATFORMS:
                    continue
                val = _effective_value(col, entry.get(col))
                if val is None:
                    # Placeholder (e.g. kaize_id=0) counts as missing:
                    # normalize it away silently, never as a duplicate.
                    if entry.get(col) not in (None, ""):
                        entry[col] = None
                    continue
                if col in seen_values and val in seen_values[col]:
                    entry[col] = None
                    nulled.append(f"{col}={val}")
                else:
                    remaining[col] = val

            if not remaining:
                reason = "no eligible mappings left" + (
                    f" (nulled: {', '.join(nulled)})" if nulled else ""
                )
                dropped.append(f"{title}: {reason}")
                bar()
                continue

            if nulled:
                cleaned.append(f"{title}: nulled {', '.join(nulled)}")

            for col, val in remaining.items():
                s = seen_values.get(col)
                if s is None:
                    seen_values[col] = {val}
                else:
                    s.add(val)

            result.append(entry)
            bar()

    if cleaned:
        pprint.print(
            Platform.SYSTEM,
            Status.INFO,
            f"Dedup nulled duplicate IDs on {len(cleaned)} entries:",
        )
        if len(cleaned) > 250:
            pprint.print(
                Platform.SYSTEM,
                Status.WARN,
                f"  ... ({len(cleaned)} entries cleaned; first 10 shown)",
            )
            for line in cleaned[:10]:
                pprint.print(Platform.SYSTEM, Status.WARN, f"  - {line}")
        else:
            for line in cleaned:
                pprint.print(Platform.SYSTEM, Status.WARN, f"  - {line}")

    if dropped:
        pprint.print(
            Platform.SYSTEM,
            Status.INFO,
            f"Dedup dropped {len(dropped)} entries:",
        )
        if len(dropped) > 250:
            pprint.print(
                Platform.SYSTEM,
                Status.WARN,
                f"  ... ({len(dropped)} entries dropped; first 10 shown)",
            )
            for line in dropped[:10]:
                pprint.print(Platform.SYSTEM, Status.WARN, f"  - {line}")
        else:
            for line in dropped:
                pprint.print(Platform.SYSTEM, Status.WARN, f"  - {line}")

    # --- Post-merge sorting ---
    # Sort by title (case-insensitive, ascending)
    result.sort(key=lambda entry: str(entry.get("title") or "").casefold())

    return result


def populate_contributors(attr: dict[str, Any]) -> dict[str, Any]:
    """
    Read total contributors from GitHub API

    :param attr: attribution dict
    :type attr: dict[str, Any]
    :return: attribution dict that has been updated
    :rtype: dict[str, Any]
    """
    response = requests.get(
        "https://api.github.com/repos/nattadasu/animeApi/contributors?per_page=100",
        headers={
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": "nattadasu/animeApi",
        },
    )
    if response.status_code == 200:
        # clear the list first
        attr["contributors"] = []
        attr["contributors"] = [contributor["login"] for contributor in response.json()]
    return attr


def save_list_to_tsv(data: list[dict[str, Any]], file_path: str) -> None:
    """
    Save list to TSV

    :param data: data to save
    :type data: list[dict[str, Any]]
    :param file_path: file path
    :type file_path: str
    :return: None
    :rtype: None
    """
    if not data:
        return

    header = list(data[0].keys())
    with open(f"{file_path}.tsv", "w", encoding="utf-8", newline="") as file_:
        writer = csv.writer(file_, delimiter="\t", lineterminator="\n")
        writer.writerow(header)
        with pprint.progress_bar(
            len(data), title="Saving data to TSV", spinner=None
        ) as bar:  # type: ignore
            for item in data:
                # Ensure values are written in the same order as header and format consistently
                row = []
                for key in header:
                    val = _normalize_typed_value(key, item.get(key))
                    if val is True:
                        row.append("True")
                    elif val is False:
                        row.append("False")
                    elif val is None:
                        row.append("")
                    else:
                        row.append(val)
                writer.writerow(row)
                bar()
    return


def save_dataframe_to_pickle(df: pd.DataFrame, file_path: str) -> None:
    """
    Save DataFrame to pickle for fast loading

    :param df: DataFrame to save
    :type df: pd.DataFrame
    :param file_path: file path (without extension)
    :type file_path: str
    :return: None
    :rtype: None
    """
    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Save data to pickle for fast API loading",
    )
    try:
        with open(f"{file_path}.pkl", "wb") as file_:
            pickle.dump(df, file_, protocol=pickle.HIGHEST_PROTOCOL)
        file_size = Path(f"{file_path}.pkl").stat().st_size / 1024 / 1024
        pprint.print(
            Platform.SYSTEM,
            Status.PASS,
            f"Pickle saved: {file_size:.1f}MB",
        )
    except (OSError, pickle.PicklingError) as e:
        pprint.print(
            Platform.SYSTEM,
            Status.FAIL,
            f"Failed to save pickle: {e}",
        )


def _prune_manual_unlinked(rules: ManualRules) -> None:
    """
    Drop manual-map-covered entries from per-platform unlinked lists.

    The global overrider (maps) runs at dedupe, after DataMatcher has
    already written its *_unlinked.json bookkeeping. Entries a map rule
    covers for a platform were stamped by the overrider, so they are not
    truly unlinked and must not linger in those files.
    """
    for platform in ("kaize", "otakotaku", "silveryasha"):
        path = Path(f"database/raw/{platform}_unlinked.json")
        if not path.exists():
            continue
        relevant = [
            r
            for r in rules.maps
            if platform in r["set"] or f"{platform}_id" in r["set"]
        ]
        if not relevant:
            continue
        try:
            entries = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(entries, list):
            continue
        kept = [
            e
            for e in entries
            if not any(selector_matches(r["match"], e) for r in relevant)
        ]
        removed = len(entries) - len(kept)
        if removed:
            path.write_text(json.dumps(kept), encoding="utf-8")
            pprint.print(
                Platform.SYSTEM,
                Status.INFO,
                f"Pruned {removed} manual-covered entries from {path.name}",
            )


def update_attribution(
    data: list[dict[str, Any]], attr: dict[str, Any]
) -> dict[str, Any]:
    """
    Update attr

    :param data: data to save
    :type data: list[dict[str, Any]]
    :param attr: attribution dict
    :type attr: dict[str, Any]
    :return: attribution dict that has been updated
    :rtype: dict[str, Any]
    """
    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Deduplicating entries",
    )
    deduped = deduplicate_entries(data)
    # Maps were just applied by dedupe; prune their entries from unlinked lists.
    _prune_manual_unlinked(load_manual_rules())
    pprint.print(
        Platform.SYSTEM,
        Status.PASS,
        f"Dedup: {len(data)} → {len(deduped)} entries ({len(data) - len(deduped)} removed)",
    )
    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Save data to JSON",
    )
    normalized_data = normalize_data_for_output(deduped)
    with open("database/animeapi.json", "w", encoding="utf-8") as file_:
        json.dump(normalized_data, file_)
    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Save data to TSV",
    )
    save_list_to_tsv(normalized_data, "database/animeapi")

    # Load TSV and convert to DataFrame for pickle
    df = load_tsv_for_counting()
    save_dataframe_to_pickle(df, "database/animeapi")

    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Updating attr",
    )
    now = datetime.now(tz=UTC)
    attr["updated"]["iso"] = now.isoformat()  # type: ignore
    attr["updated"]["timestamp"] = int(now.timestamp())  # type: ignore
    attr = populate_contributors(attr)

    total_data = len(normalized_data)
    # NOTE: Platform-specific dumper removed (deprecated since Oct 22, 2025)
    # Users should use /animeapi.json or /animeapi.tsv instead

    attr["counts"]["total"] = total_data  # type: ignore
    with open("api/status.json", "w", encoding="utf-8") as file:
        json.dump(attr, file)
    pprint.print(
        Platform.SYSTEM,
        Status.PASS,
        "Attribution updated",
    )
    return attr


def add_spaces(data: int, spaces_max: int = 9) -> str:
    """
    Add spaces to data

    :param data: data to add spaces
    :type data: int
    :param spaces_max: maximum spaces, defaults to 9
    :type spaces_max: int, optional
    :return: data with spaces
    :rtype: str
    """
    spaces = spaces_max - len(f"{data}")
    return f"{' ' * spaces}{data}"


def count_unique_entries(df: pd.DataFrame, column: str) -> int:
    """
    Count unique non-empty entries in a DataFrame column.
    Uses the column value itself as the immutable key.

    :param df: DataFrame to count from
    :type df: pd.DataFrame
    :param column: Column name to count
    :type column: str
    :return: Count of unique non-empty entries
    :rtype: int
    """
    mask = df[column].notna() & (df[column] != "")
    return int(df.loc[mask, column].nunique())


def _is_present(value: Any) -> bool:
    """Check if a value is present (not NA, None, or empty string)."""
    if value is None:
        return False
    if pd.isna(value):
        return False
    return str(value) != ""


def _build_trakt_key(row: pd.Series) -> str | None:
    """Build composite key for Trakt: type:id{:season:season_int}"""
    trakt_id = row.get("trakt", None)
    trakt_type = row.get("trakt_type", None)
    if not _is_present(trakt_id) or not _is_present(trakt_type):
        return None
    key = f"{trakt_type}:{trakt_id}"
    if trakt_type == "shows":
        trakt_season = row.get("trakt_season", None)
        if _is_present(trakt_season):
            key += f":season:{trakt_season}"
    return key


def _build_tvdb_key(row: pd.Series) -> str | None:
    """Build composite key for TVDB: series:id{:season_id}"""
    tvdb_id = row.get("thetvdb", None)
    if not _is_present(tvdb_id):
        return None
    key = f"series:{tvdb_id}"
    tvdb_season_id = row.get("thetvdb_season_id", None)
    if _is_present(tvdb_season_id):
        key += f":season:{tvdb_season_id}"
    return key


def _build_tmdb_key(row: pd.Series) -> str | None:
    """Build composite key for TMDB: type:id{:season_id}"""
    tmdb_id = row.get("themoviedb", None)
    if not _is_present(tmdb_id):
        return None
    tmdb_type = row.get("themoviedb_type", None)
    if not _is_present(tmdb_type):
        tmdb_type = "unknown"
    key = f"{tmdb_type}:{tmdb_id}"
    tmdb_season_id = row.get("themoviedb_season_id", None)
    if _is_present(tmdb_season_id):
        key += f":season:{tmdb_season_id}"
    return key


def count_unique_composite_keys(df: pd.DataFrame) -> dict[str, int]:
    """
    Count unique entries for trakt, tvdb, and tmdb using composite keys
    to avoid inflated counts from multiple seasons sharing the same ID.

    :param df: DataFrame to count from
    :type df: pd.DataFrame
    :return: Dict with keys 'trakt', 'thetvdb', 'themoviedb' and unique counts
    :rtype: dict[str, int]
    """
    trakt_keys: set[str] = set()
    tvdb_keys: set[str] = set()
    tmdb_keys: set[str] = set()

    for _, row in df.iterrows():
        trakt_key = _build_trakt_key(row)
        if trakt_key is not None:
            trakt_keys.add(trakt_key)

        tvdb_key = _build_tvdb_key(row)
        if tvdb_key is not None:
            tvdb_keys.add(tvdb_key)

        tmdb_key = _build_tmdb_key(row)
        if tmdb_key is not None:
            tmdb_keys.add(tmdb_key)

    return {
        "trakt": len(trakt_keys),
        "thetvdb": len(tvdb_keys),
        "themoviedb": len(tmdb_keys),
    }


def load_tsv_for_counting() -> pd.DataFrame:
    """
    Load TSV data for counting platform entries

    :return: DataFrame with TSV data
    :rtype: pd.DataFrame
    """
    try:
        # Read TSV with specific data types
        df = pd.read_csv(  # type: ignore
            "database/animeapi.tsv",
            sep="\t",
            dtype=TSV_DTYPES,
            keep_default_na=True,
        )
    except ValueError as e:
        pprint.print(Platform.SYSTEM, Status.ERR, f"TSV Load Error: {e}")
        pprint.print(Platform.SYSTEM, Status.INFO, "Diagnosing invalid values...")

        # Diagnostic: Read as string to find the culprit
        try:
            debug_df = pd.read_csv(  # type: ignore
                "database/animeapi.tsv",
                sep="\t",
                dtype=str,
                keep_default_na=False,
            )

            for col, dtype in TSV_DTYPES.items():
                if dtype == "Int64":
                    # Try converting to numeric
                    numeric_series = pd.to_numeric(debug_df[col], errors="coerce")
                    # Find where original was not empty but numeric is NaN
                    mask = (debug_df[col] != "") & (numeric_series.isna())
                    if mask.any():
                        bad_rows = debug_df[mask]
                        for idx, row in bad_rows.iterrows():
                            pprint.print(
                                Platform.SYSTEM,
                                Status.FAIL,
                                f"Type Mismatch in Row {idx} (Line ~{idx + 2}):",
                                f"Column '{col}' expected Int64 but got '{row[col]}'",
                            )
                            pprint.print(
                                Platform.SYSTEM,
                                Status.FAIL,
                                f"Entry Context (Title): {row.get('title', 'Unknown')}",
                            )
                            # Print full row for debug
                            print(f"Full Row Data: {row.to_dict()}")
                            raise
        except Exception as diag_err:  # noqa: BLE001
            print(f"Diagnostic failed: {diag_err}")

        # Re-raise original error
        raise

    return df


def get_sample_data_from_tsv(
    df: pd.DataFrame, platform: str, platform_id: Any
) -> dict[str, Any]:
    """
    Get sample data from TSV for a specific platform and ID

    :param df: DataFrame with TSV data
    :type df: pd.DataFrame
    :param platform: Platform name
    :type platform: str
    :param platform_id: Platform ID to lookup
    :type platform_id: Any
    :return: Dictionary representation of the row
    :rtype: dict[str, Any]
    """
    # Support both numeric types (since some columns are Int64) and string values
    try:
        val_as_int = int(platform_id)
        mask = (df[platform] == val_as_int) | (df[platform] == str(platform_id))
    except ValueError:
        mask = df[platform] == str(platform_id)

    if not mask.any():
        return {}

    row = df[mask].iloc[0]  # type: ignore
    # Convert row to dict and handle type conversions
    result: dict[str, Any] = row.to_dict()  # type: ignore
    # Convert string values to appropriate types
    for key, value in result.items():  # type: ignore
        if pd.isna(value) or value == "":  # type: ignore
            result[key] = None
        elif value == "True":
            result[key] = True
        elif value == "False":
            result[key] = False
        elif isinstance(value, bool):
            # Keep booleans as-is
            result[key] = value
        elif isinstance(value, str) and value.isdigit():
            # Convert numeric strings to integers
            result[key] = int(value)
        elif isinstance(value, str) and value.lstrip("-").isdigit():
            # Handle negative numbers
            result[key] = int(value)

    return result  # type: ignore


def get_trakt_sample_from_tsv(
    df: pd.DataFrame, trakt_id: int, season: int
) -> dict[str, Any]:
    """
    Get sample data from TSV for a specific Trakt show and season

    :param df: DataFrame with TSV data
    :type df: pd.DataFrame
    :param trakt_id: Trakt ID
    :type trakt_id: int
    :param season: Season number
    :type season: int
    :return: Dictionary representation of the row
    :rtype: dict[str, Any]
    """
    # Support both numeric types (since some columns are Int64) and string values
    mask = ((df["trakt"] == int(trakt_id)) | (df["trakt"] == str(trakt_id))) & (
        (df["trakt_season"] == int(season)) | (df["trakt_season"] == str(season))
    )
    if not mask.any():
        return {}

    row = df[mask].iloc[0]  # type: ignore
    result: dict[str, Any] = row.to_dict()  # type: ignore
    # Convert string values to appropriate types
    for key, value in result.items():
        if pd.isna(value) or value == "":  # type: ignore
            result[key] = None
        elif value == "True":
            result[key] = True
        elif value == "False":
            result[key] = False
        elif isinstance(value, bool):
            # Keep booleans as-is
            result[key] = value
        elif isinstance(value, str) and value.isdigit():
            # Convert numeric strings to integers
            result[key] = int(value)
        elif isinstance(value, str) and value.lstrip("-").isdigit():
            # Handle negative numbers
            result[key] = int(value)

    return result


def update_markdown(
    attr: dict[str, dict[str, int | str] | str | int | list[str]],
) -> dict[str, Any]:
    """
    Update counters in README.md by looking <!-- counters --><!-- /counters -->
    Uses TSV data instead of JSON objects for counting and samples.

    :param attr: attribution
    :type attr: dict[str, dict[str, int | str] | str | int | list[str]]
    :return: attribution
    :rtype: dict[str, Any]
    """
    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Updating counters in README.md",
    )

    # Load TSV data
    df = load_tsv_for_counting()

    # Platform mapping: key = column name, value = (display name, count key)
    # This allows us to dynamically build the counts and table
    platform_mapping = [
        ("anidb", "aniDB"),
        ("anilist", "AniList"),
        ("animenewsnetwork", "Anime News Network"),
        ("animeplanet", "Anime-Planet"),
        ("anisearch", "aniSearch"),
        ("annict", "Annict"),
        ("hikka", "Hikka"),
        ("imdb", "IMDb"),
        ("kaize", "Kaize"),
        ("kitsu", "Kitsu"),
        ("letterboxd_slug", "Letterboxd"),  # Use letterboxd_slug as the column
        ("livechart", "LiveChart"),
        ("myanimelist", "MyAnimeList"),
        ("nautiljon", "Nautiljon"),
        ("notify", "Notify.moe"),
        ("otakotaku", "Otak Otaku"),
        ("shikimori", "Shikimori"),
        ("shoboi", "Shoboi/Syobocal"),
        ("silveryasha", "Silver Yasha"),
        ("simkl", "SIMKL"),
        ("themoviedb", "The Movie Database"),
        ("thetvdb", "The TVDB"),
        ("trakt", "Trakt"),
    ]

    # Build counts dictionary dynamically
    # Use unique composite keys for trakt, tvdb, and tmdb to avoid
    # inflated counts from multiple seasons sharing the same ID
    unique_platform_counts = count_unique_composite_keys(df)
    counts: dict[str, int] = {}
    for column, display_name in platform_mapping:
        # Convert display name to count key format
        # Remove special chars and convert to lowercase for key
        if column == "letterboxd_slug":
            count_key = "letterboxd"
        else:
            count_key = column
        if count_key in unique_platform_counts:
            counts[count_key] = unique_platform_counts[count_key]
        else:
            counts[count_key] = count_unique_entries(df, column)

    counts["total"] = len(df)

    # Update attr with counts
    attr["counts"] = counts  # type: ignore

    with open("README.md", "r", encoding="utf-8") as file:
        readme = file.read()

    # Build table dynamically
    table_header = """| Platform           |     Count |
| :----------------- | --------: |
"""
    table_rows: list[str] = []
    for column, display_name in platform_mapping:
        # Get the count key
        if column == "letterboxd_slug":
            count_key = "letterboxd"
        else:
            count_key = column

        count_value = counts[count_key]
        formatted_count = add_spaces(count_value)
        table_rows.append(f"| {display_name:<18} | {formatted_count} |")

    # Add separator and total
    table_rows.append("|                    |           |")
    table_rows.append(f"| **Total**          | **{counts['total']}** |")

    table = table_header + "\n".join(table_rows) + "\n"

    readme = re.sub(
        r"<!-- counters -->(.|\n)*<!-- \/counters -->",
        f"<!-- counters -->\n{table}<!-- /counters -->",
        readme,
    )

    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Updating status example in README.md",
    )
    status = json.dumps(attr, indent=2, ensure_ascii=False).replace("\\", "\\\\")
    readme = re.sub(
        r"<!-- status -->(.|\n)*<!-- \/status -->",
        f"<!-- status -->\n```json\n{status}\n```\n<!-- /status -->",
        readme,
    )

    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Updating updated timestamp in README.md",
    )
    now: datetime = datetime.fromtimestamp(attr["updated"]["timestamp"], UTC)  # type: ignore
    readme = re.sub(
        r"<!-- updated -->(.|\n)*<!-- \/updated -->",
        f"<!-- updated -->\nLast updated: {now.strftime('%d %B %Y %H:%M:%S UTC')}\n<!-- /updated -->",
        readme,
    )
    readme = re.sub(
        r"<!-- updated-txt -->(.|\n)*<!-- \/updated-txt -->",
        f"<!-- updated-txt -->\n```txt\nUpdated on {now.strftime('%m/%d/%Y %H:%M:%S UTC')}\n```\n<!-- /updated-txt -->",
        readme,
    )

    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Updating JSON Schema in README.md",
    )
    with open("api/schema.json", "r", encoding="utf-8") as file:
        jschema = json.dumps(json.load(file), indent=2, ensure_ascii=False)
        jschema = jschema.replace("\\", "\\\\")
    readme = re.sub(
        r"<!-- jsonschema -->(.|\n)*<!-- \/jsonschema -->",
        f"<!-- jsonschema -->\n```json\n{jschema}\n```\n<!-- /jsonschema -->",
        readme,
    )

    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Updating sample data in README.md, using MyAnimeList ID 1",
    )
    # Get sample from TSV instead of JSON file
    sample = get_sample_data_from_tsv(df, "myanimelist", 1)
    readme = re.sub(
        r"<!-- sample -->(.|\n)*<!-- \/sample -->",
        f"<!-- sample -->\n```json\n{json.dumps(sample, indent=2)}\n```\n<!-- /sample -->",
        readme,
    )

    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Updating sample data in README.md, using Trakt ID 152334, season 3",
    )
    # Get Trakt sample from TSV instead of JSON file
    trakt_sample = get_trakt_sample_from_tsv(df, 152334, 3)
    readme = re.sub(
        r"<!-- trakt152334 -->(.|\n)*<!-- \/trakt152334 -->",
        f"<!-- trakt152334 -->\n```json\n{json.dumps(trakt_sample, indent=2)}\n```\n<!-- /trakt152334 -->",
        readme,
    )

    with open("README.md", "w", encoding="utf-8") as file:
        file.write(readme)

    # Update status.json with correct counts
    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Updating status.json with platform counts",
    )
    with open("api/status.json", "w", encoding="utf-8") as file:
        json.dump(attr, file)

    pprint.print(
        Platform.SYSTEM,
        Status.PASS,
        "Counters updated in README.md",
    )
    return attr
