"""Data loading and caching module for TSV data"""

import csv
import pickle
from contextvars import ContextVar, Token
from functools import lru_cache
from pathlib import Path
from typing import Any

try:
    import pandas as pd
except ImportError:
    pd = None

try:
    from .models import AnimeEntry, row_to_entry
except ImportError:
    from models import AnimeEntry, row_to_entry

_INT_COLS = {
    "anidb",
    "anilist",
    "animenewsnetwork",
    "anisearch",
    "annict",
    "kaize_id",
    "kitsu",
    "letterboxd_uid",
    "livechart",
    "myanimelist",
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
_BOOL_COLS = {"trakt_may_invalid"}

# Rows are tuples rather than per-row dictionaries to reduce memory use in
# constrained runtimes. Column names are resolved through _column_indices.
_tsv_cache: Any | None = None
_column_indices: dict[str, int] = {}
_tsv_indices: dict[str, dict[Any, int]] = {}
_composite_indices: dict[str, dict[tuple[Any, ...], int]] = {
    "trakt": {},
    "themoviedb": {},
    "thetvdb": {},
}
_worker_lookup: ContextVar[tuple[str, str, dict[str, Any] | None] | None] = (
    ContextVar("animeapi_worker_lookup", default=None)
)


def set_worker_lookup(
    platform: str, platform_id: str, entry: dict[str, Any] | None
) -> Token[tuple[str, str, dict[str, Any] | None] | None]:
    """Set per-request D1 data for the Flask app invoked by the Worker."""
    return _worker_lookup.set((platform, platform_id, entry))


def reset_worker_lookup(
    token: Token[tuple[str, str, dict[str, Any] | None] | None],
) -> None:
    """Restore per-request D1 context after the WSGI request completes."""
    _worker_lookup.reset(token)


def get_worker_lookup(
    platform: str, platform_id: str
) -> tuple[bool, dict[str, Any] | None]:
    """Return a matching Worker lookup, distinguishing misses from no context."""
    current = _worker_lookup.get()
    if current is not None and current[:2] == (platform, platform_id):
        return True, current[2]
    return False, None


def _parse_cell(col: str, val: str | None) -> Any:
    if val is None or val == "":
        return None
    if col in _INT_COLS:
        try:
            return int(val)
        except ValueError:
            return None
    if col in _BOOL_COLS:
        lowered = val.strip().lower()
        if lowered in {"true", "1"}:
            return True
        if lowered in {"false", "0"}:
            return False
        return None
    return val


def _value(row: Any, column: str) -> Any:
    column_index = _column_indices.get(column)
    if column_index is None:
        return None
    if isinstance(row, tuple):
        value = row[column_index]
    else:
        value = row.get(column)
    if value is None or (pd is not None and pd.isna(value)):
        return None
    return value


def _index_composite_rows(rows: Any) -> None:
    """Build direct composite-key indices, preserving first-match semantics."""
    source_rows = (
        rows.itertuples(index=False, name=None) if hasattr(rows, "itertuples") else rows
    )
    for idx, row in enumerate(source_rows):
        trakt_id = _value(row, "trakt")
        trakt_type = _value(row, "trakt_type")
        season = _value(row, "trakt_season")
        if trakt_id is not None and trakt_type is not None:
            trakt_index = _composite_indices["trakt"]
            trakt_index.setdefault((trakt_type, trakt_id, None), idx)
            if season is not None:
                trakt_index.setdefault((trakt_type, trakt_id, season), idx)

        tmdb_id = _value(row, "themoviedb")
        tmdb_type = _value(row, "themoviedb_type")
        if tmdb_id is not None and tmdb_type is not None:
            tmdb_index = _composite_indices["themoviedb"]
            tmdb_index.setdefault((tmdb_type, tmdb_id, None), idx)
            if season is not None:
                tmdb_index.setdefault((tmdb_type, tmdb_id, season), idx)

        tvdb_id = _value(row, "thetvdb")
        if tvdb_id is not None:
            tvdb_index = _composite_indices["thetvdb"]
            tvdb_index.setdefault((tvdb_id, None), idx)
            if season is not None:
                tvdb_index.setdefault((tvdb_id, season), idx)


@lru_cache(maxsize=1)
def load_tsv_data() -> Any:
    """Load and cache TSV rows and their platform-ID indices."""
    global _tsv_cache, _column_indices

    if _tsv_cache is not None:
        return _tsv_cache

    pickle_path = Path(__file__).resolve().parent.parent / "database" / "animeapi.pkl"
    if pd is not None and pickle_path.exists():
        try:
            with open(pickle_path, "rb") as f:
                frame = pickle.load(f)
            _column_indices = {column: idx for idx, column in enumerate(frame.columns)}
            _tsv_indices.clear()
            for column in frame.columns:
                if column == "title":
                    continue
                _tsv_indices[column] = {
                    value: idx
                    for idx, value in enumerate(frame[column])
                    if not pd.isna(value)
                }
            for index in _composite_indices.values():
                index.clear()
            _index_composite_rows(frame)
            _tsv_cache = frame
            return frame
        except (pickle.UnpicklingError, EOFError, OSError, ValueError, TypeError):
            # A stale or unreadable cache must not prevent loading the TSV.
            pass

    api_tsv = Path(__file__).resolve().parent / "animeapi.tsv"
    tsv_path = (
        api_tsv
        if api_tsv.exists()
        else Path(__file__).resolve().parent.parent / "database" / "animeapi.tsv"
    )
    rows: list[tuple[Any, ...]] = []
    with open(tsv_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f, delimiter="\t")
        fieldnames = next(reader, None)
        if not fieldnames:
            raise ValueError(f"TSV file has no header: {tsv_path}")

        _column_indices = {column: idx for idx, column in enumerate(fieldnames)}
        _tsv_indices.clear()
        for column in fieldnames:
            if column != "title":
                _tsv_indices[column] = {}

        for row_idx, raw_row in enumerate(reader):
            if len(raw_row) > len(fieldnames):
                raise ValueError(
                    f"TSV row {row_idx + 2} has more cells than the header"
                )
            parsed_row = tuple(
                _parse_cell(column, raw_row[idx] if idx < len(raw_row) else None)
                for idx, column in enumerate(fieldnames)
            )
            rows.append(parsed_row)
            for column, column_idx in _column_indices.items():
                if column == "title":
                    continue
                value = parsed_row[column_idx]
                if value is not None:
                    _tsv_indices[column][value] = row_idx

    for index in _composite_indices.values():
        index.clear()
    _index_composite_rows(rows)
    _tsv_cache = rows
    return rows


def _get_row(rows: Any, idx: int) -> dict[str, Any]:
    if hasattr(rows, "iloc"):
        return rows.iloc[idx].to_dict()
    return {
        column: rows[idx][column_idx] for column, column_idx in _column_indices.items()
    }


def lookup_by_platform_id(platform: str, platform_id: int | str) -> AnimeEntry | None:
    """Look up an anime entry by platform and ID."""
    rows = load_tsv_data()

    if platform in {"trakt", "themoviedb", "thetvdb"}:
        return lookup_composite_platform(platform, platform_id, rows)
    if platform == "letterboxd":
        return lookup_letterboxd(platform_id, rows)

    index = _tsv_indices.get(platform)
    if not index:
        return None

    sample_key = next(iter(index))
    try:
        lookup_id: int | str = (
            int(platform_id) if not isinstance(sample_key, str) else str(platform_id)
        )
    except (ValueError, TypeError):
        return None

    row_idx = index.get(lookup_id)
    return row_to_entry(_get_row(rows, row_idx)) if row_idx is not None else None


def lookup_letterboxd(platform_id: int | str, rows: Any) -> AnimeEntry | None:
    """Look up Letterboxd IDs in slug, LID, then UID priority order."""
    lookup_id = str(platform_id)
    for field in ("letterboxd_slug", "letterboxd_lid", "letterboxd_uid"):
        index = _tsv_indices.get(field, {})
        row_idx = index.get(lookup_id)
        if row_idx is None:
            try:
                row_idx = index.get(int(lookup_id))
            except ValueError:
                pass
        if row_idx is not None:
            return row_to_entry(_get_row(rows, row_idx))
    return None


def lookup_composite_platform(
    platform: str, platform_id: int | str, rows: Any
) -> AnimeEntry | None:
    """Look up composite platform IDs (Trakt, TMDB, and TVDB)."""
    parts = str(platform_id).split("/")
    row_idx: int | None = None

    if platform == "trakt" and len(parts) >= 2:
        media_type, media_id_or_slug = parts[0], parts[1]
        season_num = _parse_season(parts)
        try:
            media_id = int(media_id_or_slug)
            row_idx = _composite_indices["trakt"].get(
                (media_type, media_id, season_num)
            )
        except ValueError:
            row_idx = _tsv_indices.get("trakt_slug", {}).get(media_id_or_slug)
            if row_idx is not None:
                row = _get_row(rows, row_idx)
                if row.get("trakt_type") != media_type or (
                    season_num is not None and row.get("trakt_season") != season_num
                ):
                    row_idx = None

    elif platform == "themoviedb" and len(parts) >= 2:
        media_type = parts[0]
        try:
            media_id = int(parts[1])
            season_num = _parse_season(parts)
            row_idx = _composite_indices["themoviedb"].get(
                (media_type, media_id, season_num)
            )
        except ValueError:
            pass

    elif platform == "thetvdb" and len(parts) >= 2 and parts[0] == "series":
        try:
            series_id = int(parts[1])
            season_num = _parse_season(parts)
            row_idx = _composite_indices["thetvdb"].get((series_id, season_num))
        except ValueError:
            pass

    return row_to_entry(_get_row(rows, row_idx)) if row_idx is not None else None


def _parse_season(parts: list[str]) -> int | None:
    """Parse the optional season number from a composite ID."""
    if len(parts) >= 4 and parts[2] in {"season", "seasons"}:
        try:
            return int(parts[3])
        except ValueError:
            return None
    return None
