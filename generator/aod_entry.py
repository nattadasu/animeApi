# SPDX-License-Identifier: MIT

from dataclasses import dataclass, field
from typing import Any, ClassVar


def _known_type(value: str | None) -> str | None:
    """Upper-case a type/season value, treating AOD sentinels as missing."""
    if not value or value.upper() in {"UNKNOWN", "UNDEFINED"}:
        return None
    return value.upper()


def _first_known(*values: Any) -> Any:
    """First value that is not missing/UNKNOWN/UNDEFINED, else the first."""
    for value in values:
        if value is not None and value != "" and _known_type(str(value)) is not None:
            return value
    return values[0] if values else None


@dataclass
class AodEntry:
    """
    Smart dataclass for AOD entries with automatic ID extraction from sources
    """

    title: str
    sources: list[str]
    anidb: int | None = None
    anilist: int | None = None
    animenewsnetwork: int | None = None
    animeplanet: str | None = None
    anisearch: int | None = None
    kitsu: int | None = None
    livechart: int | None = None
    myanimelist: int | None = None
    notify: str | None = None
    simkl: int | None = None
    annict: int | None = None
    shoboi: int | None = None
    anime_season: str | None = None
    anime_year: int | None = None
    anime_type: str | None = None

    # Track all extracted IDs for comparison
    id_set: set[str] = field(default_factory=set, init=False)

    # Season -> month mapping (approximate start month of each season)
    SEASON_TO_MONTH: ClassVar[dict[str, int]] = {
        "WINTER": 1,
        "SPRING": 4,
        "SUMMER": 7,
        "FALL": 10,
    }
    # Maximum allowed month difference between two same-titled entries
    # before we refuse to merge them (tolerable error in months)
    DATE_TOLERANCE_MONTHS: ClassVar[int] = 2

    def __post_init__(self):
        """Extract IDs from sources and populate id_set"""
        self._extract_ids_from_sources()
        self.populate_id_set()

    def is_date_compatible(self, other: "AodEntry") -> bool:
        """
        Whether two same-title entries may be one work.

        Known types must match (except TV+ONA at the exact same
        year/season), known years must be equal, and known seasons must
        be within tolerance. Missing/UNKNOWN metadata never blocks.
        """
        self_type, other_type = (
            _known_type(self.anime_type),
            _known_type(other.anime_type),
        )
        self_month = self.SEASON_TO_MONTH.get(_known_type(self.anime_season) or "")
        other_month = self.SEASON_TO_MONTH.get(_known_type(other.anime_season) or "")

        if self_type is not None and other_type is not None and self_type != other_type:
            return (
                {self_type, other_type} == {"TV", "ONA"}
                and self.anime_year is not None
                and self.anime_year == other.anime_year
                and self_month is not None
                and self_month == other_month
            )
        if (
            self.anime_year is not None
            and other.anime_year is not None
            and self.anime_year != other.anime_year
        ):
            return False
        return (
            self_month is None
            or other_month is None
            or abs(self_month - other_month) <= self.DATE_TOLERANCE_MONTHS
        )

    def _extract_ids_from_sources(self):
        """
        Parse sources array and extract IDs.

        Note: Sources come from anime-offline-database, a trusted curated dataset.
        URL substring matching is used for ID extraction, not security validation.
        """
        for source in self.sources:
            if "anidb.net/anime/" in source:
                self.anidb = int(source.split("/")[-1])
            elif "anilist.co/anime/" in source:
                self.anilist = int(source.split("/")[-1])
            elif "anime-planet.com/anime/" in source:
                self.animeplanet = source.split("/")[-1]
            elif "anisearch.com/anime/" in source:
                self.anisearch = int(source.split("/")[-1])
            elif "kitsu.io/anime/" in source or "kitsu.app/anime/" in source:
                self.kitsu = int(source.split("/")[-1])
            elif "livechart.me/anime/" in source:
                self.livechart = int(source.split("/")[-1])
            elif "myanimelist.net/anime/" in source:
                self.myanimelist = int(source.split("/")[-1])
            elif "notify.moe/anime/" in source:
                self.notify = source.split("/")[-1]
            elif "simkl.com/anime/" in source:
                self.simkl = int(source.split("/")[-1])
            elif "annict.com/works/" in source:
                self.annict = int(source.split("/")[-1])
            elif "cal.syoboi.jp/tid/" in source:
                self.shoboi = int(source.split("/")[-1])
            elif "animenewsnetwork.com/" in source and "id=" in source:
                self.animenewsnetwork = int(source.split("id=")[-1])

    def populate_id_set(self):
        """
        Create a set of all non-null IDs for comparison.

        This method clears and rebuilds the id_set from current ID values.
        It's called during initialization but can also be called after
        manual ID assignment to refresh the id_set.
        """
        self.id_set.clear()
        if self.anidb:
            self.id_set.add(f"anidb:{self.anidb}")
        if self.anilist:
            self.id_set.add(f"anilist:{self.anilist}")
        if self.animenewsnetwork:
            self.id_set.add(f"ann:{self.animenewsnetwork}")
        if self.animeplanet:
            self.id_set.add(f"ap:{self.animeplanet}")
        if self.anisearch:
            self.id_set.add(f"as:{self.anisearch}")
        if self.kitsu:
            self.id_set.add(f"kitsu:{self.kitsu}")
        if self.livechart:
            self.id_set.add(f"lc:{self.livechart}")
        if self.myanimelist:
            self.id_set.add(f"mal:{self.myanimelist}")
        if self.notify:
            self.id_set.add(f"notify:{self.notify}")
        if self.simkl:
            self.id_set.add(f"simkl:{self.simkl}")
        if self.annict:
            self.id_set.add(f"annict:{self.annict}")
        if self.shoboi:
            self.id_set.add(f"shoboi:{self.shoboi}")

    def has_overlapping_ids(self, other: "AodEntry") -> bool:
        """
        Check if two entries have overlapping IDs (indicating they're the same anime)

        :param other: Another AodEntry to compare with
        :return: True if there are overlapping IDs
        """
        return bool(self.id_set & other.id_set)

    def id_count(self) -> int:
        """Return the number of IDs this entry has"""
        return len(self.id_set)

    @classmethod
    def from_aod_dict(cls, aod_dict: dict[str, Any]) -> "AodEntry":
        """
        Create an AodEntry from AOD dictionary format

        :param aod_dict: Dictionary from anime-offline-database
        :return: AodEntry instance
        """
        anime_season = aod_dict.get("animeSeason", {}) or {}
        return cls(
            title=aod_dict["title"],
            sources=aod_dict["sources"],
            anime_season=anime_season.get("season"),
            anime_year=anime_season.get("year"),
            anime_type=aod_dict.get("type"),
        )

    def to_simplified_dict(self) -> dict[str, Any]:
        """Simplified dict; keeps type/animeSeason as internal provenance
        for later merge checks (stripped before public output)."""
        result: dict[str, Any] = {
            "title": self.title,
            "anidb": self.anidb,
            "anilist": self.anilist,
            "animenewsnetwork": self.animenewsnetwork,
            "animeplanet": self.animeplanet,
            "anisearch": self.anisearch,
            "kitsu": self.kitsu,
            "livechart": self.livechart,
            "myanimelist": self.myanimelist,
            "notify": self.notify,
            "shikimori": self.myanimelist,  # Shikimori uses same ID as MAL
            "simkl": self.simkl,
            "annict": self.annict,
            "shoboi": self.shoboi,
        }
        if self.anime_type:
            result["type"] = self.anime_type
        if self.anime_season is not None or self.anime_year is not None:
            season: dict[str, Any] = {}
            if self.anime_season is not None:
                season["season"] = self.anime_season
            if self.anime_year is not None:
                season["year"] = self.anime_year
            result["animeSeason"] = season
        return result


def merge_aod_entries_if_compatible(
    entry1: AodEntry, entry2: AodEntry
) -> AodEntry | None:
    """
    Merge two disjoint same-title AOD fragments into one entry.

    Returns None when IDs overlap or type/date metadata is incompatible.
    The merged entry keeps the first known type/season/year so later
    same-title records are still checked against real provenance.
    """
    if entry1.has_overlapping_ids(entry2):
        return None
    if not entry1.is_date_compatible(entry2):
        return None

    merged = AodEntry(
        title=entry1.title,
        sources=list(set(entry1.sources + entry2.sources)),
        anime_season=_first_known(entry1.anime_season, entry2.anime_season),
        anime_year=(
            entry1.anime_year if entry1.anime_year is not None else entry2.anime_year
        ),
        anime_type=_first_known(entry1.anime_type, entry2.anime_type),
    )
    for attr in (
        "anidb",
        "anilist",
        "animenewsnetwork",
        "animeplanet",
        "anisearch",
        "kitsu",
        "livechart",
        "myanimelist",
        "notify",
        "simkl",
        "annict",
        "shoboi",
    ):
        setattr(merged, attr, getattr(entry1, attr) or getattr(entry2, attr))
    merged.populate_id_set()
    return merged
