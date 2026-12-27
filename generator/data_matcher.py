# SPDX-License-Identifier: MIT

"""
DataMatcher class for linking external platform data to MyAnimeList IDs.
Encapsulates common linking patterns (slug matching, fuzzy matching, manual mappings).
Reduces code duplication across Kaize, SilverYasha, OtakOtaku platforms.
"""

import json
import math
import re
from collections.abc import Callable
from multiprocessing import Pool, cpu_count
from typing import Any

from const import pprint
from prettyprint import Platform, Status
from slugify import slugify
from text_unidecode import unidecode
from thefuzz import fuzz  # type: ignore

# Constants for fuzzy matching logic
# When ID count is this many times higher, prefer it even if score is lower
ID_COUNT_MULTIPLIER_THRESHOLD = 2
# When scores are within this many points, prefer the one with more IDs
SCORE_DIFFERENCE_THRESHOLD = 5

# Month tolerance (inclusive) when comparing release dates of two entries.
DATE_TOLERANCE_MONTHS = 1

# Start month of each anime season, used to convert season+year into a
# comparable (year, month) stub date. Winter == 1.
SEASON_START_MONTH = {"WINTER": 1, "SPRING": 4, "SUMMER": 7, "FALL": 10}


def _parse_stub_date(value: str | int | None) -> tuple[int, int] | None:
    """Parse a stub date into a comparable (year, month) tuple.

    Accepts YYYY, YYYY-MM, or YYYY-MM-DD (as str or int). Missing month
    defaults to January. Returns None if the value cannot be parsed.
    """
    if value is None or value == "":
        return None
    s = str(value).strip()
    if not s:
        return None
    # YYYY-MM-DD or YYYY-MM or YYYY
    m = re.match(r"^(\d{4})(?:-(\d{1,2}))?(?:-\d{1,2})?$", s)
    if m:
        year = int(m.group(1))
        month = int(m.group(2)) if m.group(2) else 1
        return year, month
    # "04 Apr 2002" style (SilverYasha start_air)
    m = re.match(
        r"^(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{4})$",
        s,
        re.IGNORECASE,
    )
    if m:
        month_map = {
            "jan": 1,
            "feb": 2,
            "mar": 3,
            "apr": 4,
            "may": 5,
            "jun": 6,
            "jul": 7,
            "aug": 8,
            "sep": 9,
            "oct": 10,
            "nov": 11,
            "dec": 12,
        }
        year = int(m.group(3))
        month = month_map[m.group(2).lower()[:3]]
        return year, month
    # "2002 Spring" style (SilverYasha season_id)
    m = re.match(
        r"^(\d{4})\s+(Winter|Spring|Summer|Fall)[a-z]*$",
        s,
        re.IGNORECASE,
    )
    if m:
        year = int(m.group(1))
        month = SEASON_START_MONTH[m.group(2).upper()]
        return year, month
    return None


def _date_within_tolerance(
    a: tuple[int, int] | None,
    b: tuple[int, int] | None,
    months: int,
) -> bool:
    """Return True if two (year, month) dates are within `months` of each other.

    Missing date info on either side cannot disprove a match (returns True).
    """
    if a is None or b is None:
        return True
    a_months = a[0] * 12 + a[1]
    b_months = b[0] * 12 + b[1]
    return abs(a_months - b_months) <= months


def _extract_date(item: dict[str, Any]) -> tuple[int, int] | None:
    """Extract a (year, month) date stub from an item using any available field."""
    season = item.get("animeSeason") or {}
    if season.get("year") is not None:
        mon = SEASON_START_MONTH.get(str(season.get("season") or "").upper())
        return (season["year"], mon or 1)
    for key in ("start_air", "date", "year", "premiere_year", "season_id"):
        val = item.get(key)
        if val is not None:
            parsed = _parse_stub_date(val)
            if parsed is not None:
                return parsed
    return None


def _extract_type(item: dict[str, Any]) -> str | None:
    """Extract a normalized media type string from an item."""
    raw = item.get("type") or item.get("animeType") or item.get("nm_tipe_anime")
    if not raw:
        return None
    s = str(raw).upper()
    m = re.search(r"/(TV|MOVIE|OVA|ONA|SPECIAL|MUSIC)\.", s)
    if m:
        return m.group(1)
    first = s.split()[0] if s.split() else ""
    if first in ("TV", "MOVIE", "OVA", "ONA", "SPECIAL", "MUSIC"):
        return first
    return None


def _kv_ok(
    exp_date: tuple[int, int] | None,
    exp_type: str | None,
    cand_date: tuple[int, int] | None,
    cand_type: str | None,
) -> bool:
    """Check release date (±1 month) and media type equality.

    Missing date info on either side cannot disprove a match.
    """
    if (
        exp_date is not None
        and cand_date is not None
        and not _date_within_tolerance(exp_date, cand_date, DATE_TOLERANCE_MONTHS)
    ):
        return False
    return not (
        exp_type is not None and cand_type is not None and exp_type != cand_type
    )


def normalize_title(title: str) -> str:
    """Normalize title for fuzzy matching (ASCII, lowercase, alnum only)."""
    result = unidecode(title).lower()
    result = "".join(result.split())
    return "".join(c for c in result if c.isalnum())


def expected_date(item: dict[str, Any]) -> tuple[int, int] | None:
    """Extract expected (year, month) date stub from an external item."""
    return _extract_date(item)


def expected_type(item: dict[str, Any]) -> str | None:
    """Extract expected media type from an external item."""
    return _extract_type(item)


def build_slug_index(
    items: list[dict[str, Any]], key_field: str = "title"
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """
    Build a slug-based index for fast pre-filtering before fuzzy matching.
    Slugified exact matches are O(1) and eliminate most items before expensive fuzzy logic.

    :param items: List of items to index
    :param key_field: Field name to use for slug generation (default: title)
    :return: Tuple of (slug_lookup dict, original items dict by index)
    """
    slug_lookup: dict[str, dict[str, Any]] = {}
    items_by_index = {}

    for idx, item in enumerate(items):
        items_by_index[idx] = item
        if key_field in item:
            slug = slugify(item[key_field]).replace("-", "")
            if slug:  # Only index non-empty slugs
                # Keep track of duplicates - store in list if collision
                if slug not in slug_lookup:
                    slug_lookup[slug] = item
                else:
                    # Handle slug collisions by storing first match
                    # (rare but possible with different titles)
                    pass

    return slug_lookup, items_by_index


def prefilter_by_slug(
    unlinked: list[dict[str, Any]],
    aod_slug_lookup: dict[str, dict[str, Any]],
    title_field: str = "title",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Split unlinked items into matched (slug matches) and unmatched (need fuzzy).

    :param unlinked: Items to pre-filter
    :param aod_slug_lookup: AOD slug index from build_slug_index()
    :param title_field: Field name for slug generation
    :return: Tuple of (matched_items, remaining_unlinked)
    """
    matched = []
    remaining = []

    for item in unlinked:
        item_slug = slugify(item[title_field]).replace("-", "")
        if item_slug in aod_slug_lookup:
            matched.append((item, aod_slug_lookup[item_slug]))
        else:
            remaining.append(item)

    return matched, remaining


def fuzzy_match_batch_parallel(
    unlinked: list[dict[str, Any]],
    aod_list: list[dict[str, Any]],
    aod_normalized_cache: dict[int, str],
    threshold: int = 85,
    workers: int = 0,
    title: str = "Fuzzy match title from both databases",
    platform: Platform = Platform.SYSTEM,
) -> list[tuple[dict[str, Any], dict[str, Any], int]]:
    """
    Perform parallel fuzzy matching on batch of unlinked items.
    Uses multiprocessing to parallelize across multiple CPUs (avoids GIL).

    :param unlinked: Items to fuzzy match
    :param aod_list: AOD list to match against
    :param aod_normalized_cache: Pre-normalized titles
    :param threshold: Minimum fuzzy score
    :param workers: Number of workers (0 = auto-detect)
    :param title: Progress bar title
    :param platform: Platform for the progress-bar prefix
    :return: List of (unlinked_item, matched_aod_item, id_count) tuples for matches
    """
    if not unlinked:
        return []

    # Auto-detect workers if not specified
    if workers <= 0:
        workers = max(1, cpu_count() - 1)  # Leave one core free

    results = []

    # Pre-compute AOD metadata once (O(M)) so KV checks are O(1) tuple lookups
    # instead of per-candidate dict allocation (O(N×M)).
    aod_meta = [(_extract_date(item), _extract_type(item)) for item in aod_list]

    # Bucket candidate indices by normalized-title length. A query can only
    # reach the threshold against lengths within a provable band, so most
    # of the O(N×M) scan is never visited.
    length_buckets: dict[int, list[int]] = {}
    for idx, item in enumerate(aod_list):
        normalized = aod_normalized_cache.get(idx) or normalize_title(item["title"])
        length_buckets.setdefault(len(normalized), []).append(idx)

    # For small datasets, sequential is faster than multiprocessing overhead
    if len(unlinked) < 10:
        with pprint.progress_bar(
            len(unlinked), title=title, platform=platform, spinner=None
        ) as bar:  # type: ignore
            for item in unlinked:
                aod_item, id_count = fuzzy_match_with_id_check(
                    item["title"],
                    aod_list,
                    aod_normalized_cache,
                    threshold,
                    exp_date=expected_date(item),
                    exp_type=expected_type(item),
                    aod_meta=aod_meta,
                    length_buckets=length_buckets,
                )
                if aod_item:
                    results.append((item, aod_item, id_count))
                bar()
    else:
        # Use multiprocessing for larger batches. The AOD list/cache/meta
        # go to each worker once via the initializer; passing them through
        # `partial` would re-pickle tens of MB for every chunk.
        # imap_unordered yields results as they complete
        with (
            Pool(
                processes=workers,
                initializer=_init_worker,
                initargs=(
                    aod_list,
                    aod_normalized_cache,
                    aod_meta,
                    length_buckets,
                    threshold,
                ),
            ) as pool,
            pprint.progress_bar(
                len(unlinked), title=title, platform=platform, spinner=None
            ) as bar,  # type: ignore
        ):
            matches = pool.imap_unordered(_score_single_match, unlinked, chunksize=10)
            for item, (aod_item, id_count) in zip(unlinked, matches):
                if aod_item:
                    results.append((item, aod_item, id_count))
                bar()

    return results


_WORKER_STATE: dict[str, Any] = {}


def _init_worker(
    aod_list: list[dict[str, Any]],
    aod_normalized_cache: dict[int, str],
    aod_meta: list[tuple[tuple[int, int] | None, str | None]],
    length_buckets: dict[int, list[int]],
    threshold: int,
) -> None:
    """Store shared AOD data in each worker process exactly once."""
    _WORKER_STATE.update(
        aod_list=aod_list,
        aod_normalized_cache=aod_normalized_cache,
        aod_meta=aod_meta,
        length_buckets=length_buckets,
        threshold=threshold,
    )


def _score_single_match(
    unlinked_item: dict[str, Any],
) -> tuple[dict[str, Any] | None, int]:
    """Worker: score one unlinked item against all AOD entries."""
    return fuzzy_match_with_id_check(
        unlinked_item["title"],
        _WORKER_STATE["aod_list"],
        _WORKER_STATE["aod_normalized_cache"],
        _WORKER_STATE["threshold"],
        exp_date=expected_date(unlinked_item),
        exp_type=expected_type(unlinked_item),
        aod_meta=_WORKER_STATE["aod_meta"],
        length_buckets=_WORKER_STATE["length_buckets"],
    )


def fuzzy_match_with_id_check(
    unlinked_title: str,
    aod_list: list[dict[str, Any]],
    aod_normalized_cache: dict[int, str] | None = None,
    threshold: int = 85,
    exp_date: tuple[int, int] | None = None,
    exp_type: str | None = None,
    aod_meta: list[tuple[tuple[int, int] | None, str | None]] | None = None,
    length_buckets: dict[int, list[int]] | None = None,
) -> tuple[dict[str, Any] | None, int]:
    """
    Perform fuzzy matching but prefer entries with more IDs mapped.
    Uses cached normalized titles for O(n) performance.
    Returns the best match that has the most IDs.

    When multiple matches are above the threshold, prefer the one with
    the most IDs mapped, as it's more likely to be correct and complete.

    This function handles duplicate titles correctly by evaluating all
    entries with the same title and choosing the one with the most IDs.

    Key-value validation: release date stub must be within
    ``DATE_TOLERANCE_MONTHS`` (±1 month), and media type must match exactly
    (when both sides provide it). Missing date info cannot disprove a match.
    This prevents entries from being wrongly mapped to entries with a
    different release window or media type.

    AOD metadata is pre-computed once (O(M)) in ``aod_meta`` so KV checks
    are O(1) tuple lookups instead of per-candidate dict allocation.

    :param unlinked_title: Title to match
    :param aod_list: List of AOD entries to match against
    :param aod_normalized_cache: Pre-computed normalized titles indexed by list position
    :param threshold: Minimum fuzzy match score
    :param exp_date: Expected (year, month) date stub from the external item
    :param exp_type: Expected media type from the external item
    :param aod_meta: Pre-computed (date, type) per AOD entry
    :param length_buckets: Candidate indices grouped by normalized length
    :return: Tuple of (matched entry or None, number of IDs in matched entry)
    """
    normalized_unlinked = normalize_title(unlinked_title)
    query_len = len(normalized_unlinked)
    # Levenshtein distance is at least the length difference, and reaching
    # `threshold` needs distance <= (100-threshold)% of the total length.
    max_len_diff = (100 - threshold) / 100
    # Only pay for the KV tuple check when the query actually carries
    # date/type expectations; otherwise it can never reject a candidate.
    check_kv = aod_meta is not None and (exp_date is not None or exp_type is not None)
    best_match = None
    best_id_count = 0
    best_score = 0

    if length_buckets is not None:
        # Candidate lengths in [ceil(q*(1-r)/(1+r)), floor(q*(1+r)/(1-r))]
        # are the only ones that can reach the threshold. Widen by one on
        # each side; the exact bound is still enforced in the loop.
        lo = max(0, math.floor(query_len * (1 - max_len_diff) / (1 + max_len_diff)) - 1)
        hi = math.ceil(query_len * (1 + max_len_diff) / max(1 - max_len_diff, 1e-9)) + 1
        candidate_indices: Any = (
            i for length in range(lo, hi + 1) for i in length_buckets.get(length, [])
        )
    else:
        candidate_indices = range(len(aod_list))

    for idx in candidate_indices:
        aod_item = aod_list[idx]
        if check_kv:
            cand_date, cand_type = aod_meta[idx]  # type: ignore[index]
            if not _kv_ok(exp_date, exp_type, cand_date, cand_type):
                continue

        # Use cached normalized title if available, otherwise normalize on-the-fly
        if aod_normalized_cache is not None:
            normalized_title = aod_normalized_cache.get(
                idx, normalize_title(aod_item["title"])
            )
        else:
            normalized_title = normalize_title(aod_item["title"])

        cand_len = len(normalized_title)
        if abs(query_len - cand_len) > max_len_diff * (query_len + cand_len):
            continue

        score = fuzz.ratio(normalized_unlinked, normalized_title)  # type: ignore

        if score < threshold:
            continue

        # Count non-null IDs
        id_count = sum(
            1
            for key in [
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
            ]
            if aod_item.get(key) is not None
        )

        # Prefer: first match, then 2x IDs, then more IDs on close scores,
        # else higher score. (Close-score branch must not fall through to
        # the higher-score branch, hence the explicit diff>threshold term.)
        take = (
            best_match is None
            or (
                best_id_count > 0
                and id_count >= best_id_count * ID_COUNT_MULTIPLIER_THRESHOLD
            )
            or (
                abs(score - best_score) <= SCORE_DIFFERENCE_THRESHOLD
                and id_count > best_id_count
            )
            or (
                abs(score - best_score) > SCORE_DIFFERENCE_THRESHOLD
                and score > best_score
            )
        )
        if take:
            best_match = aod_item
            best_id_count = id_count
            best_score = score

    return best_match, best_id_count


class DataMatcher:
    """
    Matches external platform data (Kaize, SilverYasha, OtakOtaku)
    to MyAnimeList IDs using slug matching, fuzzy matching, and manual mappings.
    """

    def __init__(
        self,
        platform_name: str,
        platform: Platform,
        external_data: list[dict[str, Any]],
        aod_data: list[dict[str, Any]],
        id_field: str,
        slug_or_title_field: str = "title",
        has_slug: bool = False,
        update_func: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
    ):
        """
        Initialize matcher for a platform.

        :param platform_name: Name for logging (kaize, silveryasha, etc)
        :param platform: Platform enum for logging
        :param external_data: Data from external platform
        :param aod_data: Anime-offline-database reference data
        :param id_field: Field name storing platform ID (e.g., "kaize_id", "entry_id")
        :param slug_or_title_field: Field to use for slug generation
        :param has_slug: Whether this platform has a slug field (True for kaize)
        :param update_func: Custom function to update AOD item with external data
        """
        self.platform_name = platform_name
        self.platform = platform
        self.external_data = external_data
        self.aod_data = aod_data
        self.id_field = id_field
        self.slug_or_title_field = slug_or_title_field
        self.has_slug = has_slug
        self.update_func = update_func
        self.matched_items: list[dict[str, Any]] = []
        self.unmatched_items: list[dict[str, Any]] = []

    def _update_aod_item(
        self, aod_item: dict[str, Any], external_item: dict[str, Any]
    ) -> None:
        """
        Update AOD item with platform ID and optionally slug/title.
        Only sets {platform}_id field if has_slug is True.

        :param aod_item: AOD item to update
        :param external_item: External platform item with data
        """
        if self.update_func:
            self.update_func(aod_item, external_item)
            return

        update_dict = {self.platform_name: external_item.get(self.id_field)}
        if self.has_slug:
            update_dict[f"{self.platform_name}_id"] = external_item.get(
                self.slug_or_title_field
            )
        aod_item.update(update_dict)

    def link_by_mal_id(self, mal_id_field: str = "mal_id") -> "DataMatcher":
        """
        Link external data to AOD by direct MyAnimeList ID match.
        Only processes entries with non-null mal_id field; others remain unmatched.
        This is the fastest linking method (O(1) direct lookup).

        :param mal_id_field: Field name in external data containing MAL ID
        :return: self for chaining
        """
        if not self.unmatched_items:
            return self

        # Build MAL ID lookup in AOD for fast O(1) matching
        aod_by_mal_id = {
            item.get("myanimelist"): item
            for item in self.aod_data
            if item.get("myanimelist") is not None
        }

        matched = []
        remaining = []

        with pprint.progress_bar(
            len(self.unmatched_items),
            title=f"Linking {self.platform_name} by direct MAL ID",
            platform=self.platform,
            spinner=None,
        ) as bar:  # type: ignore
            for external_item in self.unmatched_items:
                mal_id = external_item.get(mal_id_field)

                if mal_id is not None and mal_id in aod_by_mal_id:
                    # Direct MAL ID match found
                    aod_item = aod_by_mal_id[mal_id]
                    external_item.update(
                        {
                            "anidb": aod_item["anidb"],
                            "anilist": aod_item["anilist"],
                            "myanimelist": aod_item["myanimelist"],
                        }
                    )
                    self._update_aod_item(aod_item, external_item)
                    matched.append(external_item)
                else:
                    # No MAL ID or not in AOD, try other methods
                    remaining.append(external_item)

                bar()

        self.matched_items.extend(matched)
        self.unmatched_items = remaining
        return self

    def link_by_title(self, title_field: str = "title") -> "DataMatcher":
        """
        Link external data to AOD by exact title match.
        Updates matched_items and unmatched_items.

        :param title_field: Field name in external data containing title
        :return: self for chaining
        """
        external_dict = {}
        aod_dict = {}

        with pprint.progress_bar(
            len(self.aod_data),
            title=f"Translating AOD list to a dict with {self.platform_name} title",
            platform=self.platform,
            spinner=None,
        ) as bar:  # type: ignore
            for item in self.aod_data:
                if item.get("title") not in aod_dict:
                    aod_dict[item["title"]] = item
                bar()

        with pprint.progress_bar(
            len(self.external_data),
            title=f"Translating {self.platform_name} list to a dict with title",
            platform=self.platform,
            spinner=None,
        ) as bar:  # type: ignore
            for item in self.external_data:
                external_dict[item.get(title_field, "")] = item
                bar()

        with pprint.progress_bar(
            len(external_dict),
            title=f"Linking {self.platform_name} to MyAnimeList ID",
            platform=self.platform,
            spinner=None,
        ) as bar:  # type: ignore
            for title, external_item in external_dict.items():
                if title in aod_dict:
                    aod_item = aod_dict[title]
                    self._update_aod_item(aod_item, external_item)
                    external_item.update(
                        {
                            "anidb": aod_item["anidb"],
                            "anilist": aod_item["anilist"],
                            "myanimelist": aod_item["myanimelist"],
                        }
                    )
                    self.matched_items.append(external_item)
                else:
                    self.unmatched_items.append(external_item)
                bar()

        return self

    def link_by_slug(self) -> "DataMatcher":
        """
        Link remaining unmatched items by slug matching (fast pre-filtering).
        Updates matched_items and unmatched_items.

        :return: self for chaining
        """
        if not self.unmatched_items:
            return self

        aod_slug_lookup, _ = build_slug_index(self.aod_data, "title")
        slug_matched, remaining = prefilter_by_slug(
            self.unmatched_items, aod_slug_lookup, self.slug_or_title_field
        )

        with pprint.progress_bar(
            len(slug_matched),
            title=f"Linking slug-matched {self.platform_name} entries",
            platform=self.platform,
            spinner=None,
        ) as bar:  # type: ignore
            for external_item, aod_item in slug_matched:
                external_item.update(
                    {
                        "anidb": aod_item["anidb"],
                        "anilist": aod_item["anilist"],
                        "myanimelist": aod_item["myanimelist"],
                    }
                )
                self.matched_items.append(external_item)
                self._update_aod_item(aod_item, external_item)
                bar()

        self.unmatched_items = remaining
        return self

    def link_by_fuzzy(self, threshold: int = 85) -> "DataMatcher":
        """
        Link remaining unmatched items by fuzzy title matching.
        Uses parallel workers for speed.

        :param threshold: Minimum fuzzy matching score
        :return: self for chaining
        """
        if not self.unmatched_items:
            return self

        aod_normalized_cache = {
            idx: normalize_title(item["title"])
            for idx, item in enumerate(self.aod_data)
        }

        fuzzy_matches = fuzzy_match_batch_parallel(
            self.unmatched_items,
            self.aod_data,
            aod_normalized_cache,
            threshold=threshold,
            title="Fuzzy match title from both databases",
            platform=self.platform,
        )

        with pprint.progress_bar(
            len(fuzzy_matches),
            title=f"Linking fuzzy-matched {self.platform_name} entries",
            platform=self.platform,
            spinner=None,
        ) as bar:  # type: ignore
            for external_item, aod_item, id_count in fuzzy_matches:
                external_item.update(
                    {
                        "anidb": aod_item["anidb"],
                        "anilist": aod_item["anilist"],
                        "myanimelist": aod_item["myanimelist"],
                    }
                )
                self.matched_items.append(external_item)
                self._update_aod_item(aod_item, external_item)
                bar()

        # Update unmatched (those that failed fuzzy matching)
        fuzzy_matched_titles = {item[0].get("title") for item in fuzzy_matches}
        self.unmatched_items = [
            item
            for item in self.unmatched_items
            if item.get("title") not in fuzzy_matched_titles
        ]

        return self

    def finalize(self) -> list[dict[str, Any]]:
        """
        Finalize linking and return updated AOD data.
        Adds platform fields to records, removes duplicates.

        :return: Updated AOD data with platform IDs added
        """
        # Add platform fields to all AOD items if not present
        for item in self.aod_data:
            if self.platform_name not in item:
                item[self.platform_name] = None
            if self.has_slug and f"{self.platform_name}_id" not in item:
                item[f"{self.platform_name}_id"] = None

        # Log results
        pprint.print(
            self.platform,
            Status.PASS,
            f"{self.platform_name.capitalize()} linked to MyAnimeList ID.",
            f"Total linked data: {len(self.matched_items)},",
            f"total unlinked data: {len(self.unmatched_items)}",
        )

        # Save unlinked items
        try:
            with open(
                f"database/raw/{self.platform_name}_unlinked.json",
                "w",
                encoding="utf-8",
            ) as f:
                json.dump(self.unmatched_items, f)
        except OSError as e:
            pprint.print(
                self.platform,
                Status.WARN,
                f"Failed to save unlinked items: {e}",
            )

        return self.aod_data

    def reintroduce_old_items(
        self, old_aod_data: list[dict[str, Any]]
    ) -> "DataMatcher":
        """
        GENERIC: Merge with old AOD data to preserve historical mappings.
        Adds items from old AOD if they have MAL ID not in current AOD.
        This prevents data loss when anime entries are removed/renamed.
        Applies to all platforms: Kaize, SilverYasha, OtakOtaku.

        :param old_aod_data: AOD data from previous generation
        :return: self for chaining
        """
        # Build set of existing MAL IDs in current AOD
        existing_mal_ids = {
            item.get("myanimelist") for item in self.aod_data if item.get("myanimelist")
        }

        # Track how many we're adding
        added_count = 0

        with pprint.progress_bar(
            len(old_aod_data),
            title="Reintroduce old list items",
            platform=self.platform,
            spinner=None,
        ) as bar:  # type: ignore
            for item in old_aod_data:
                mal_id = item.get("myanimelist")
                # Only add if has MAL ID and it's not already in current AOD
                if mal_id and mal_id not in existing_mal_ids:
                    self.aod_data.append(item)
                    existing_mal_ids.add(mal_id)
                    added_count += 1
                bar()

        if added_count > 0:
            pprint.print(
                self.platform,
                Status.INFO,
                f"Reintroduced {added_count} old items to preserve mappings",
            )

        return self

    def apply_title_transformation(
        self, transform_func, title_field: str = "title"
    ) -> "DataMatcher":
        """
        OTAKOTAKU-SPECIFIC: Apply custom title transformation before fuzzy matching.
        Example: Normalize season names (Season 2 → 2nd Season)

        :param transform_func: Function that takes title and returns normalized title
        :param title_field: Field name to transform
        :return: self for chaining
        """
        for item in self.unmatched_items:
            if title_field in item:
                item[title_field] = transform_func(item[title_field])

        return self

    def get_stats(self) -> dict[str, int]:
        """Get matching statistics."""
        return {
            "platform": self.platform_name,
            "matched": len(self.matched_items),
            "unmatched": len(self.unmatched_items),
            "total": len(self.matched_items) + len(self.unmatched_items),
        }
