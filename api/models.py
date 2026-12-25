"""Data models for anime entries"""

from dataclasses import asdict, dataclass, fields
from typing import Any, get_args

try:
    import pandas as pd
except ImportError:
    pd = None


@dataclass
class AnimeEntry:
    """Dataclass for anime entry from TSV"""

    title: str | None = None
    anidb: int | None = None
    anilist: int | None = None
    animenewsnetwork: int | None = None
    animeplanet: str | None = None
    anisearch: int | None = None
    annict: int | None = None
    hikka: str | None = None
    imdb: str | None = None
    kaize: str | None = None
    kaize_id: int | None = None
    kitsu: int | None = None
    letterboxd_lid: str | None = None
    letterboxd_slug: str | None = None
    letterboxd_uid: int | None = None
    livechart: int | None = None
    myanimelist: int | None = None
    nautiljon: str | None = None
    nautiljon_id: int | None = None
    notify: str | None = None
    otakotaku: int | None = None
    shikimori: int | None = None
    shoboi: int | None = None
    silveryasha: int | None = None
    simkl: int | None = None
    themoviedb: int | None = None
    themoviedb_season_id: int | None = None
    themoviedb_type: str | None = None
    thetvdb: int | None = None
    thetvdb_season_id: int | None = None
    trakt: int | None = None
    trakt_may_invalid: bool | None = None
    trakt_season: int | None = None
    trakt_season_id: int | None = None
    trakt_slug: str | None = None
    trakt_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary"""
        return asdict(self)


def _safe_convert(val: Any, target_type: type) -> Any:
    """Safely convert value, returning None for NaN/empty"""
    if val is None or val == "" or (pd is not None and pd.isna(val)):
        return None
    if target_type is bool:
        if isinstance(val, bool):
            return val
        if isinstance(val, int):
            return bool(val)
        if isinstance(val, str):
            lowered = val.strip().lower()
            if lowered in {"true", "1"}:
                return True
            if lowered in {"false", "0"}:
                return False
        return None
    if target_type is int:
        try:
            int_val = int(val)
        except (ValueError, TypeError):
            return None
        return None if int_val == 0 else int_val
    return val


# Non-None type per field (fields are declared `X | None`), derived once so
# row_to_entry stays in sync with the dataclass automatically.
_FIELD_TYPES = {
    field.name: next(t for t in get_args(field.type) if t is not type(None))
    for field in fields(AnimeEntry)
}


def row_to_entry(row: dict[str, Any]) -> AnimeEntry:
    """
    Convert a row mapping to AnimeEntry dataclass

    :param row: Mapping representing a row
    :return: AnimeEntry instance
    """
    return AnimeEntry(
        **{
            name: _safe_convert(row.get(name), target_type)
            for name, target_type in _FIELD_TYPES.items()
        }
    )
