# SPDX-License-Identifier: MIT

import datetime
import json
from time import time
from typing import Any

from alive_progress import alive_bar  # type: ignore
from combiner import (
    combine_anitrakt,
    combine_arm,
    combine_fribb,
    combine_geckyzz,
    combine_hikka,
)
from const import (
    KAIZE_EMAIL,
    KAIZE_PASSWORD,
    attribution,
    pprint,
)
from converter import (
    link_kaize_to_mal,
    link_otakotaku_to_mal,
    link_silveryasha_to_mal,
)
from dumper import normalize_data_for_output, update_attribution, update_markdown
from fetcher import (
    get_anime_offline_database,
    get_anime_offline_database_2025_52,
    get_anitrakt,
    get_arm,
    get_fribb_animelists,
    get_geckyzz_mappings,
    get_notify_rensetsu,
    merge_notify_with_aod,
    restore_nautiljon_safe,
    restore_notify_safe,
    simplify_aod_data,
    simplify_silveryasha_data,
)
from hikka import Hikka
from kaize import Kaize
from otakotaku import OtakOtaku
from prettyprint import Platform, Status
from utils import check_git_any_changes, proc_stop, validate_json_files


class PipelineMetrics:
    """Tracks timing and status for pipeline stages."""

    def __init__(self) -> None:
        self.start_time = time()
        self.stages: dict[str, float] = {}
        self.status: str = "failed"
        self.error: str | None = None

    @property
    def duration(self) -> float:
        return time() - self.start_time

    def stage(self, name: str) -> None:
        """Record elapsed time for a completed stage."""
        self.stages[name] = self.duration

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": datetime.datetime.now(tz=datetime.UTC).isoformat(),
            "status": self.status,
            "duration_seconds": self.duration,
            "stages": dict(self.stages),
            "error": self.error,
        }


def _fetch_aod() -> dict[str, Any]:
    """Fetch AOD and merge sideload future seasonal data."""
    aod = get_anime_offline_database()

    sideload_path = "database/raw/sideload_future.json"
    try:
        with open(sideload_path, "r", encoding="utf-8") as sf:
            sideload_data = json.load(sf)

        if "data" not in aod:
            return aod

        from aod_entry import AodEntry

        id_to_aod_entry: dict[str, dict[str, Any]] = {}
        for item in aod["data"]:
            entry = AodEntry.from_aod_dict(item)
            for id_str in entry.id_set:
                id_to_aod_entry[id_str] = item

        merged_count = 0
        added_count = 0

        for sideloaded_item in sideload_data:
            sideload_entry = AodEntry.from_aod_dict(sideloaded_item)

            matched_item: dict[str, Any] | None = None
            for id_str in sideload_entry.id_set:
                if id_str in id_to_aod_entry:
                    matched_item = id_to_aod_entry[id_str]
                    break

            mergeable = False
            if matched_item is not None:
                matched_entry = AodEntry.from_aod_dict(matched_item)
                core_conflict = any(
                    getattr(matched_entry, attr)
                    and getattr(sideload_entry, attr)
                    and getattr(matched_entry, attr) != getattr(sideload_entry, attr)
                    for attr in ("anidb", "myanimelist", "anilist")
                )
                mergeable = not core_conflict and matched_entry.is_date_compatible(
                    sideload_entry
                )

            if mergeable:
                merged_sources = list(matched_item.get("sources", []))
                for source in sideloaded_item.get("sources", []):
                    if source not in merged_sources:
                        merged_sources.append(source)
                matched_item["sources"] = merged_sources

                merged_synonyms = list(matched_item.get("synonyms", []))
                for synonym in sideloaded_item.get("synonyms", []):
                    if synonym not in merged_synonyms:
                        merged_synonyms.append(synonym)
                matched_item["synonyms"] = merged_synonyms
                merged_count += 1
            else:
                aod["data"].append(sideloaded_item)
                for id_str in sideload_entry.id_set:
                    id_to_aod_entry[id_str] = sideloaded_item
                added_count += 1

        pprint.print(
            Platform.SYSTEM,
            Status.PASS,
            f"Processed {len(sideload_data)} future season entries: "
            f"added {added_count}, merged {merged_count} with existing entries",
        )
    except FileNotFoundError:
        pprint.print(
            Platform.SYSTEM,
            Status.WARN,
            f"Sideload file {sideload_path} not found, skipping future seasons",
        )
    except (
        json.JSONDecodeError,
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
    ) as err:
        pprint.print(
            Platform.SYSTEM,
            Status.WARN,
            f"Sideload file {sideload_path} malformed ({err}), skipping future seasons",
        )

    return aod


def _fetch_external_data() -> dict[str, Any]:
    """Fetch all external platform data up front."""
    return {
        "silveryasha": simplify_silveryasha_data(),
        "arm": get_arm(),
        "anitrakt": get_anitrakt(),
        "fribb": get_fribb_animelists(),
        "otakotaku": OtakOtaku().get_anime(),
        "kaize": Kaize(email=KAIZE_EMAIL, password=KAIZE_PASSWORD).get_anime(),
        "hikka": Hikka().get_animes(),
        "geckyzz": get_geckyzz_mappings(),
    }


def _combine_direct_mergers(
    aod_arr: list[dict[str, Any]], data: dict[str, Any]
) -> list[dict[str, Any]]:
    """Merge certain, O(1) direct-ID platforms before fuzzy linkers."""
    pprint.print(Platform.HIKKA, Status.BUILD, "Combining Hikka data with AOD data")
    aod_arr = combine_hikka(data["hikka"], aod_arr)

    pprint.print(Platform.ARM, Status.BUILD, "Combining ARM data with AOD data")
    aod_arr = combine_arm(data["arm"], aod_arr)

    pprint.print(
        Platform.FRIBB, Status.BUILD, "Combining Fribb's Animelists data with AOD data"
    )
    aod_arr = combine_fribb(data["fribb"], aod_arr)

    pprint.print(
        Platform.ANITRAKT, Status.BUILD, "Combining AniTrakt data with AOD data"
    )
    aod_arr = combine_anitrakt(data["anitrakt"], aod_arr)

    pprint.print(Platform.GECKYZZ, Status.BUILD, "Combining Geckyzz data with AOD data")
    aod_arr = combine_geckyzz(data["geckyzz"], aod_arr)

    return aod_arr


def _merge_notify(
    aod_arr: list[dict[str, Any]], metrics: PipelineMetrics
) -> list[dict[str, Any]]:
    """Merge notify.moe data (snapshot + Rensetsu fallback)."""
    pprint.print(
        Platform.SYSTEM,
        Status.INFO,
        "Fetching 2025-52 snapshot and notify.moe data for merging",
    )
    aod_2025_52 = get_anime_offline_database_2025_52()
    notify_rensetsu = get_notify_rensetsu()
    metrics.stage("fetch_notify")

    aod_arr = merge_notify_with_aod(aod_arr, aod_2025_52, notify_rensetsu)
    metrics.stage("merge_notify")
    return aod_arr


def _link_fuzzy_platforms(
    aod_arr: list[dict[str, Any]], data: dict[str, Any]
) -> list[dict[str, Any]]:
    """Link uncertain fuzzy-matching platforms after direct-ID mergers."""
    pprint.print(
        Platform.KAIZE,
        Status.BUILD,
        "Linking Kaize slug to MyAnimeList ID by fuzzy matching",
    )
    aod_arr = link_kaize_to_mal(data["kaize"], aod_arr)

    pprint.print(
        Platform.OTAKOTAKU, Status.BUILD, "Linking Otak Otaku ID to MyAnimeList ID"
    )
    aod_arr = link_otakotaku_to_mal(data["otakotaku"], aod_arr)

    pprint.print(
        Platform.SILVERYASHA,
        Status.BUILD,
        "Linking SilverYasha ID to MyAnimeList ID",
    )
    aod_arr = link_silveryasha_to_mal(data["silveryasha"], aod_arr)

    return aod_arr


def _finalize_output(aod_arr: list[dict[str, Any]], metrics: PipelineMetrics) -> None:
    """Fix keys, restore mappings, write JSON, and print stats."""
    final_arr = _fix_missing_keys(aod_arr)
    metrics.stage("finalize")

    final_arr = restore_notify_safe(final_arr)
    final_arr = restore_nautiljon_safe(final_arr)

    # Strip internal provenance (type/animeSeason) before writing public JSON;
    # update_attribution() below still receives it in memory for dedupe checks
    # and rewrites the file from normalize_data_for_output().
    with open("database/animeapi.json", "w", encoding="utf-8") as file:
        json.dump(normalize_data_for_output(final_arr), file)
    metrics.stage("write_output")

    attr = update_attribution(final_arr, attribution)
    attr = update_markdown(attr=attr)
    counts: dict[str, int] = attr["counts"]

    print("Data parsed:")
    for key, value in counts.items():
        if key == "total":
            continue
        print(f"* {key}: {value}")


def _fix_missing_keys(aod_arr: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize every entry to the canonical output key set."""
    final_arr: list[dict[str, Any]] = []
    with alive_bar(len(aod_arr), title="Fixing missing keys", spinner=None) as bar:
        for item in aod_arr:
            data = {
                "title": item.get("title", None),
                "anidb": item.get("anidb", None),
                "anilist": item.get("anilist", None),
                "animenewsnetwork": item.get("animenewsnetwork", None),
                "animeplanet": item.get("animeplanet", None),
                "anisearch": item.get("anisearch", None),
                "annict": item.get("annict", None),
                "hikka": item.get("hikka", None),
                "imdb": item.get("imdb", None),
                "kaize": item.get("kaize", None),
                "kaize_id": item.get("kaize_id", None),
                "kitsu": item.get("kitsu", None),
                "letterboxd_lid": item.get("letterboxd_lid", None),
                "letterboxd_slug": item.get("letterboxd_slug", None),
                "letterboxd_uid": item.get("letterboxd_uid", None),
                "livechart": item.get("livechart", None),
                "myanimelist": item.get("myanimelist", None),
                "nautiljon": item.get("nautiljon", None),
                "nautiljon_id": item.get("nautiljon_id", None),
                "notify": item.get("notify", None),
                "otakotaku": item.get("otakotaku", None),
                "shikimori": item.get("shikimori", None),
                "shoboi": item.get("shoboi", None),
                "silveryasha": item.get("silveryasha", None),
                "simkl": item.get("simkl", None),
                "themoviedb": item.get("themoviedb", None),
                "themoviedb_season_id": item.get("themoviedb_season_id", None),
                "themoviedb_type": item.get("themoviedb_type", None),
                "thetvdb": item.get("thetvdb", None),
                "thetvdb_season_id": item.get("thetvdb_season_id", None),
                "trakt": item.get("trakt", None),
                "trakt_may_invalid": item.get("trakt_may_invalid", None),
                "trakt_season": item.get("trakt_season", None),
                "trakt_season_id": item.get("trakt_season_id", None),
                "trakt_slug": item.get("trakt_slug", None),
                "trakt_type": item.get("trakt_type", None),
            }
            # Preserve AOD provenance in memory for dedupe checks. These
            # internal fields are stripped by normalize_data_for_output()
            # before any public JSON/TSV is written.
            if item.get("type"):
                data["type"] = item["type"]
            anime_season = item.get("animeSeason")
            if isinstance(anime_season, dict) and anime_season:
                data["animeSeason"] = dict(anime_season)
            final_arr.append(data)
            bar()
    return final_arr


def _handle_completion(metrics: PipelineMetrics, start_time: float) -> None:
    """Log success metrics and stop."""
    metrics.status = "success"
    _log_run_metrics(metrics.to_dict())
    proc_stop(start_time, Status.INFO)


def _handle_failure(
    metrics: PipelineMetrics, start_time: float, err: Exception, is_interrupt: bool
) -> None:
    """Log failure metrics and stop with error."""
    if is_interrupt:
        metrics.status = "interrupted"
        msg = "Stopped by user"
        code = 1
    else:
        metrics.status = "error"
        metrics.error = str(err)
        msg = f"Error: {err}"
        code = 1

    _log_run_metrics(metrics.to_dict())
    proc_stop(start_time, Status.ERR, msg, code, not is_interrupt)


def main() -> None:
    """Main entry point for the animeApi generator pipeline."""
    metrics = PipelineMetrics()

    try:
        pprint.print(Platform.SYSTEM, Status.READY, "Generator ready to use")

        # Stage 1: Fetch AOD (+ sideload future seasons)
        aod = _fetch_aod()
        metrics.stage("fetch_aod")

        # Stage 2: Simplify AOD
        aod_arr = simplify_aod_data(aod)
        metrics.stage("simplify_aod")

        # Stage 3: Fetch all external data up front
        data = _fetch_external_data()
        validate_json_files()
        git_changes = check_git_any_changes()
        if git_changes is False:
            proc_stop(metrics.start_time, Status.INFO, "No changes in git, exiting")
        pprint.print(Platform.SYSTEM, Status.INFO, "Build database")

        # Stage 4: Direct-ID mergers (certain, O(1)) — before fuzzy linkers
        aod_arr = _combine_direct_mergers(aod_arr, data)
        metrics.stage("combine_external_direct")

        # Stage 5: Merge notify.moe
        aod_arr = _merge_notify(aod_arr, metrics)

        # Stage 6: Fuzzy-matching linkers (uncertain) — after direct mergers
        aod_arr = _link_fuzzy_platforms(aod_arr, data)
        metrics.stage("link_platforms")

        # Stage 7: Finalize output
        _finalize_output(aod_arr, metrics)

        # Done
        _handle_completion(metrics, metrics.start_time)

    except KeyboardInterrupt:
        _handle_failure(metrics, metrics.start_time, KeyboardInterrupt(), True)
    except Exception as err:  # noqa: BLE001
        _handle_failure(metrics, metrics.start_time, err, False)


def _log_run_metrics(metrics: dict[str, Any]) -> None:
    """Append run metrics to runs.json for historical tracking."""
    try:
        runs_file = "database/runs.json"
        runs: list[dict[str, Any]] = []

        try:
            with open(runs_file, "r", encoding="utf-8") as f:
                runs = json.load(f)
        except FileNotFoundError:
            runs = []

        runs.append(metrics)

        with open(runs_file, "w", encoding="utf-8") as f:
            json.dump(runs[-10:], f)
    except Exception as e:  # noqa: BLE001
        pprint.print(Platform.SYSTEM, Status.WARN, f"Failed to log metrics: {e}")
