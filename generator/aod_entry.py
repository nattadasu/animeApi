# SPDX-License-Identifier: MIT

from dataclasses import dataclass, field
from typing import Any, ClassVar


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
        Sanity check: two same-titled entries with no overlapping IDs should
        only be merged if their release dates and title formats are compatible.

        Rules:
        - Title format (type) must match exactly when both are known
          (e.g. TV vs OVA vs MOVIE are different anime).
        - If both entries have a year, the years MUST be equal.
        - If both entries have a season, the months must be within
          DATE_TOLERANCE_MONTHS of each other.
        - Missing date/type info is treated as "unknown" and does not block a merge.

        :param other: Another AodEntry to compare with
        :return: True if dates and type are compatible (or unknown), False otherwise
        """
        # Title format must match exactly when both are known
        if (
            self.anime_type is not None
            and other.anime_type is not None
            and self.anime_type != other.anime_type
        ):
            return False

        # Year must match exactly when both are known
        if (
            self.anime_year is not None
            and other.anime_year is not None
            and self.anime_year != other.anime_year
        ):
            return False

        # Season/month must be within tolerance when both are known
        if self.anime_season is not None and other.anime_season is not None:
            self_month = self.SEASON_TO_MONTH.get(self.anime_season.upper())
            other_month = self.SEASON_TO_MONTH.get(other.anime_season.upper())
            if (
                self_month is not None
                and other_month is not None
                and abs(self_month - other_month) > self.DATE_TOLERANCE_MONTHS
            ):
                return False

        return True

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
        """
        Convert to simplified format used in the rest of the code

        :return: Dictionary with simplified structure
        """
        return {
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


def merge_aod_entries_if_compatible(
    entry1: AodEntry, entry2: AodEntry
) -> AodEntry | None:
    """
    Merge two AOD entries if they represent different anime (no overlapping IDs).

    The function checks if entries have overlapping IDs:
    - If they have overlapping IDs: They are the SAME anime and should NOT be merged.
      Returns None to indicate incompatibility.
    - If they have NO overlapping IDs: They are DIFFERENT anime and CAN be merged.
      Returns a merged entry combining all IDs from both.

    This is used during AOD data parsing to handle duplicate titles that
    represent different anime (e.g., "Everyday Host" with different IDs).

    :param entry1: First AodEntry
    :param entry2: Second AodEntry
    :return: Merged AodEntry if compatible (no overlapping IDs), None otherwise
    """
    if entry1.has_overlapping_ids(entry2):
        # Entries have overlapping IDs, they're the same anime
        # Return None to indicate they should NOT be merged
        return None

    # Sanity check: entries with no overlapping IDs but the same title
    # should only be merged if their release dates are compatible.
    # Prevents merging two different anime that happen to share a title
    # (e.g., "Vampire" 1968 TV vs "Vampire" 2011 OVA).
    if not entry1.is_date_compatible(entry2):
        return None

    # Merge by combining all IDs
    merged = AodEntry(
        title=entry1.title, sources=list(set(entry1.sources + entry2.sources))
    )

    # Manually set IDs from both entries
    merged.anidb = entry1.anidb or entry2.anidb
    merged.anilist = entry1.anilist or entry2.anilist
    merged.animenewsnetwork = entry1.animenewsnetwork or entry2.animenewsnetwork
    merged.animeplanet = entry1.animeplanet or entry2.animeplanet
    merged.anisearch = entry1.anisearch or entry2.anisearch
    merged.kitsu = entry1.kitsu or entry2.kitsu
    merged.livechart = entry1.livechart or entry2.livechart
    merged.myanimelist = entry1.myanimelist or entry2.myanimelist
    merged.notify = entry1.notify or entry2.notify
    merged.simkl = entry1.simkl or entry2.simkl
    merged.annict = entry1.annict or entry2.annict
    merged.shoboi = entry1.shoboi or entry2.shoboi

    # Rebuild id_set with the new IDs
    merged.populate_id_set()

    return merged
