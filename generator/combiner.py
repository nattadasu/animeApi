# SPDX-License-Identifier: MIT

from typing import Any

from const import pprint
from prettyprint import Platform, Status


def combine_arm(
    arm: list[dict[str, Any]], aod: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """
    Combine ARM data with AOD data

    :param arm: ARM data
    :type arm: list[dict[str, Any]]
    :param aod: AOD data
    :type aod: list[dict[str, Any]]
    :return: AOD data
    :rtype: list[dict[str, Any]]
    """
    linked = 0

    # Build lookup dictionaries for O(1) lookups instead of O(n) loops
    arm_by_mal: dict[int, dict[str, Any]] = {}
    arm_by_anilist: dict[int, dict[str, Any]] = {}

    for arm_item in arm:
        mal_id = arm_item.get("mal_id")
        anilist_id = arm_item.get("anilist_id")

        if mal_id is not None:
            arm_by_mal[mal_id] = arm_item
        if anilist_id is not None:
            arm_by_anilist[anilist_id] = arm_item

    # IDs already claimed by other entries; ARM must not stamp duplicates.
    existing_mals = {
        item.get("myanimelist") for item in aod if item.get("myanimelist") is not None
    }
    existing_anilists = {
        item.get("anilist") for item in aod if item.get("anilist") is not None
    }

    with pprint.progress_bar(
        len(aod),
        title="Combining ARM data with AOD data",
        platform=Platform.ARM,
        spinner=None,
    ) as bar:  # type: ignore
        for item in aod:
            myanimelist = item["myanimelist"]
            anilist = item["anilist"]

            # Skip if both myanimelist and anilist are null
            if myanimelist is None and anilist is None:
                item.update(
                    {
                        "shoboi": None,
                        "annict": None,
                    }
                )
                bar()
                continue

            arm_item = None
            # Try to find ARM data by MAL ID first
            if myanimelist is not None and myanimelist in arm_by_mal:
                arm_item = arm_by_mal[myanimelist]
            # Otherwise try by AniList ID
            elif anilist is not None and anilist in arm_by_anilist:
                arm_item = arm_by_anilist[anilist]

            if arm_item:
                syoboi = arm_item.get("syobocal_tid")
                annict = arm_item.get("annict_id")
                anilist_id = arm_item.get("anilist_id")
                mal_id = arm_item.get("mal_id")

                # Never claim a MAL/AniList ID another entry already has.
                new_anilist = anilist
                if (
                    new_anilist is None
                    and anilist_id is not None
                    and anilist_id not in existing_anilists
                ):
                    new_anilist = anilist_id
                    existing_anilists.add(new_anilist)
                new_mal = myanimelist
                if (
                    new_mal is None
                    and mal_id is not None
                    and mal_id not in existing_mals
                ):
                    new_mal = mal_id
                    existing_mals.add(new_mal)

                item.update(
                    {
                        "shoboi": syoboi,
                        "annict": annict,
                        "anilist": new_anilist,
                        "myanimelist": new_mal,
                        "shikimori": new_mal,
                    }
                )
                linked += 1
            else:
                item.update(
                    {
                        "shoboi": None,
                        "annict": None,
                    }
                )
            bar()

    pprint.print(
        Platform.ARM,
        Status.PASS,
        "ARM data combined with AOD data.",
        "Total linked data:",
        f"{linked},",
        "AOD data:",
        f"{len(aod)}",
        "ARM data:",
        f"{len(arm)}",
    )
    return aod


def combine_anitrakt(
    anitrakt: list[dict[str, Any]], aod: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """
    Combine Extended AniTrakt data with AOD data

    :param anitrakt: Extended AniTrakt data
    :type anitrakt: list[dict[str, Any]]
    :param aod: AOD data
    :type aod: list[dict[str, Any]]
    :return: AOD data with Trakt and related IDs
    :rtype: list[dict[str, Any]]
    """
    linked = 0

    # Build lookup dictionary for O(1) lookups instead of O(n) loops
    anitrakt_by_mal: dict[int, dict[str, Any]] = {}
    for anitrakt_item in anitrakt:
        mal_id = anitrakt_item.get("myanimelist", {}).get("id", None)
        if mal_id is not None:
            anitrakt_by_mal[mal_id] = anitrakt_item

    with pprint.progress_bar(
        len(aod),
        title="Combining Extended AniTrakt data with AOD data",
        platform=Platform.ANITRAKT,
        spinner=None,
    ) as bar:  # type: ignore
        for item in aod:
            matched = False
            myanimelist = item["myanimelist"]
            # Skip if myanimelist is null
            if myanimelist is None:
                item.update(
                    {
                        "trakt": None,
                        "trakt_type": None,
                        "trakt_season": None,
                        "trakt_slug": None,
                        "trakt_may_invalid": None,
                        "trakt_season_id": None,
                        "thetvdb": None,
                        "thetvdb_season_id": None,
                        "themoviedb_type": None,
                        "themoviedb_season_id": None,
                        "letterboxd_slug": None,
                        "letterboxd_lid": None,
                        "letterboxd_uid": None,
                    }
                )
                bar()
                continue

            # Check if mal_id exists in anitrakt_data
            anitrakt_item = (
                anitrakt_by_mal.get(myanimelist) if myanimelist is not None else None
            )
            if anitrakt_item is not None:
                trakt_info = anitrakt_item.get("trakt", {})
                trakt_type = trakt_info.get("type", None)

                # Extract common fields
                trakt_id = trakt_info.get("id", None)
                trakt_slug = trakt_info.get("slug", None)

                # Initialize fields
                trakt_season = None
                trakt_may_invalid = None
                trakt_season_id = None
                thetvdb = None
                thetvdb_season_id = None
                themoviedb_type = None
                themoviedb_season_id = None
                letterboxd_slug = None
                letterboxd_lid = None
                letterboxd_uid = None

                if trakt_type == "shows":
                    # TV show specific fields
                    is_split_cour = trakt_info.get("is_split_cour", False)
                    trakt_may_invalid = is_split_cour

                    season_info = trakt_info.get("season", None)
                    if season_info is not None and not is_split_cour:
                        trakt_season = season_info.get("number", None)
                        trakt_season_id = season_info.get("id", None)
                        season_externals = season_info.get("externals", {})
                        thetvdb_season_id = season_externals.get("tvdb", None)
                        themoviedb_season_id = season_externals.get("tmdb", None)

                    # Show-level externals
                    show_externals = anitrakt_item.get("externals", {})
                    thetvdb = show_externals.get("tvdb", None)
                    themoviedb = show_externals.get("tmdb", None)
                    imdb = show_externals.get("imdb", None)

                    # Overwrite themoviedb and imdb with Trakt data
                    if themoviedb is not None:
                        item["themoviedb"] = themoviedb
                    if imdb is not None:
                        item["imdb"] = imdb

                    themoviedb_type = "tv"

                elif trakt_type == "movies":
                    # Movie specific fields - set trakt_may_invalid to False for movies
                    trakt_may_invalid = False

                    movie_externals = anitrakt_item.get("externals", {})
                    themoviedb = movie_externals.get("tmdb", None)
                    imdb = movie_externals.get("imdb", None)

                    # Overwrite themoviedb and imdb with Trakt data
                    if themoviedb is not None:
                        item["themoviedb"] = themoviedb
                    if imdb is not None:
                        item["imdb"] = imdb

                    themoviedb_type = "movie"

                    # Letterboxd data
                    letterboxd_info = movie_externals.get("letterboxd", {})
                    if letterboxd_info:
                        letterboxd_slug = letterboxd_info.get("slug", None)
                        letterboxd_lid = letterboxd_info.get("lid", None)
                        letterboxd_uid = letterboxd_info.get("uid", None)

                # Combine the data
                item.update(
                    {
                        "trakt": trakt_id,
                        "trakt_type": trakt_type,
                        "trakt_season": trakt_season,
                        "trakt_slug": trakt_slug,
                        "trakt_may_invalid": trakt_may_invalid,
                        "trakt_season_id": trakt_season_id,
                        "thetvdb": thetvdb,
                        "thetvdb_season_id": thetvdb_season_id,
                        "themoviedb_type": themoviedb_type,
                        "themoviedb_season_id": themoviedb_season_id,
                        "letterboxd_slug": letterboxd_slug,
                        "letterboxd_lid": letterboxd_lid,
                        "letterboxd_uid": letterboxd_uid,
                    }
                )
                linked += 1
                matched = True

            if not matched:
                item.update(
                    {
                        "trakt": None,
                        "trakt_type": None,
                        "trakt_season": None,
                        "trakt_slug": None,
                        "trakt_may_invalid": None,
                        "trakt_season_id": None,
                        "thetvdb": None,
                        "thetvdb_season_id": None,
                        "themoviedb_type": None,
                        "themoviedb_season_id": None,
                        "letterboxd_slug": None,
                        "letterboxd_lid": None,
                        "letterboxd_uid": None,
                    }
                )
            bar()
    pprint.print(
        Platform.ANITRAKT,
        Status.PASS,
        "Extended AniTrakt data combined with AOD data.",
        "Total linked data:",
        f"{linked},",
        "AOD data:",
        f"{len(aod)}",
        "Extended AniTrakt data:",
        f"{len(anitrakt)}",
    )
    return aod


def combine_fribb(
    fribb: list[dict[str, Any]], aod: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """
    Combine Fribb's Animelists data with AOD data to obtain IMDb and TMDB IDs
    via AniDB

    :param fribb: Fribb's Animelists data
    :type fribb: list[dict[str, Any]]
    :param aod: AOD data
    :type aod: list[dict[str, Any]]
    :return: AOD data
    :rtype: list[dict[str, Any]]
    """
    linked = 0

    # Build lookup dictionary for O(1) lookups instead of O(n) loops
    fribb_by_anidb: dict[int, dict[str, Any]] = {}
    for fbi in fribb:
        anidb_id = fbi.get("anidb_id", None)
        if anidb_id is not None:
            fribb_by_anidb[anidb_id] = fbi

    with pprint.progress_bar(
        len(aod),
        title="Combining Fribb's Animelists data with AOD data",
        platform=Platform.FRIBB,
        spinner=None,
    ) as bar:  # type: ignore
        for item in aod:
            matched = False
            anidb = item["anidb"]
            # Skip if anidb is null
            if anidb is None:
                item.update(
                    {
                        "imdb": None,
                        "themoviedb": None,
                    }
                )
                bar()
                continue

            # Check if anidb_id exist in fribb_data
            fbi = fribb_by_anidb.get(anidb) if anidb is not None else None
            if fbi is not None:
                imdb = fbi.get("imdb_id", None)
                if isinstance(imdb, list):
                    imdb = imdb[0] if imdb else None

                tmdb: dict[str, int] | str | int | None = fbi.get("themoviedb_id", None)
                tmdb_type: str | None = None

                # Combine the data from fribb_item with the item in aod_data
                data_fbi: dict[str, Any] = {}
                data_fbi["imdb"] = imdb

                if isinstance(tmdb, dict):
                    # Handle new dict format: {"tv": 123} or {"movie": 456}
                    if not tmdb:
                        tmdb = None
                    else:
                        for t_type, t_id in tmdb.items():
                            tmdb = t_id
                            tmdb_type = t_type
                            break

                if isinstance(tmdb, list):
                    if not tmdb:
                        tmdb = None
                    else:
                        tmdb = tmdb[0]

                if isinstance(tmdb, str):
                    tmdbl = tmdb.split(",")
                    tmdb = int(tmdbl[0])

                data_fbi["themoviedb"] = tmdb
                data_fbi["themoviedb_type"] = tmdb_type
                item.update(data_fbi)
                linked += 1
                matched = True

            if not matched:
                item.update(
                    {
                        "imdb": None,
                        "themoviedb": None,
                        "themoviedb_type": None,
                    }
                )
            bar()
    pprint.print(
        Platform.FRIBB,
        Status.PASS,
        "Fribb's Animelists data combined with AOD data.",
        "Total linked data:",
        f"{linked},",
        "AOD data:",
        f"{len(aod)}",
        "Fribb's Animelists data:",
        f"{len(fribb)}",
    )
    return aod


def combine_hikka(
    hikka: list[dict[str, Any]], aod: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """
    Combine Hikka data with AOD data using MAL ID as primary lookup.
    Hikka has direct MAL ID support and slug for URL reference.

    :param hikka: Hikka anime data
    :type hikka: list[dict[str, Any]]
    :param aod: AOD data
    :type aod: list[dict[str, Any]]
    :return: AOD data with Hikka fields
    :rtype: list[dict[str, Any]]
    """
    linked = 0

    # Build lookup dictionary for O(1) lookups by MAL ID
    hikka_by_mal: dict[int, dict[str, Any]] = {}
    for hikka_item in hikka:
        mal_id = hikka_item.get("mal_id")
        if mal_id is not None:
            hikka_by_mal[mal_id] = hikka_item

    with pprint.progress_bar(
        len(aod),
        title="Combining Hikka data with AOD data",
        platform=Platform.HIKKA,
        spinner=None,
    ) as bar:  # type: ignore
        for item in aod:
            matched = False
            myanimelist = item["myanimelist"]

            # Skip if myanimelist is null
            if myanimelist is None:
                item.update({"hikka": None})
                bar()
                continue

            # Check if mal_id exists in hikka_data
            hikka_item = (
                hikka_by_mal.get(myanimelist) if myanimelist is not None else None
            )
            if hikka_item is not None:
                slug = hikka_item.get("slug")

                item.update({"hikka": slug})
                linked += 1
                matched = True

            if not matched:
                item.update({"hikka": None})
            bar()

    pprint.print(
        Platform.HIKKA,
        Status.PASS,
        "Hikka data combined with AOD data.",
        "Total linked data:",
        f"{linked},",
        "AOD data:",
        f"{len(aod)}",
        "Hikka data:",
        f"{len(hikka)}",
    )
    return aod


def combine_geckyzz(
    geckyzz: list[dict[str, Any]], aod: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """
    Combine Geckyzz data with AOD data, merging missing keys and adding new ones.

    :param geckyzz: Geckyzz mappings data
    :type geckyzz: list[dict[str, Any]]
    :param aod: AOD data
    :type aod: list[dict[str, Any]]
    :return: Combined AOD/Geckyzz data
    :rtype: list[dict[str, Any]]
    """
    linked = 0
    added = 0

    # Build lookup dictionaries for existing entries
    aod_by_mal = {}
    aod_by_anilist = {}
    aod_by_anidb = {}
    aod_by_kitsu = {}
    aod_by_title = {}

    for item in aod:
        if item.get("myanimelist"):
            aod_by_mal[item["myanimelist"]] = item
        if item.get("anilist"):
            aod_by_anilist[item["anilist"]] = item
        if item.get("anidb"):
            aod_by_anidb[item["anidb"]] = item
        if item.get("kitsu"):
            aod_by_kitsu[item["kitsu"]] = item
        if item.get("title"):
            aod_by_title[item["title"].lower().strip()] = item

    with pprint.progress_bar(
        len(geckyzz),
        title="Combining Geckyzz data with AOD data",
        platform=Platform.GECKYZZ,
        spinner=None,
    ) as bar:  # type: ignore
        for g_item in geckyzz:
            matched_item = None

            # Try matching by ID first
            if g_item.get("myanimelist") and g_item["myanimelist"] in aod_by_mal:
                matched_item = aod_by_mal[g_item["myanimelist"]]
            elif g_item.get("anilist") and g_item["anilist"] in aod_by_anilist:
                matched_item = aod_by_anilist[g_item["anilist"]]
            elif g_item.get("anidb") and g_item["anidb"] in aod_by_anidb:
                matched_item = aod_by_anidb[g_item["anidb"]]
            elif g_item.get("kitsu") and g_item["kitsu"] in aod_by_kitsu:
                matched_item = aod_by_kitsu[g_item["kitsu"]]
            elif g_item.get("title") and not any(
                g_item.get(key) for key in ("myanimelist", "anilist", "anidb", "kitsu")
            ):
                # Title-only match only when the row has no IDs.
                title_key = g_item["title"].lower().strip()
                if title_key in aod_by_title:
                    matched_item = aod_by_title[title_key]

            if matched_item:
                # Merge missing keys; never fill anidb (stale own-output TSV).
                for key, val in g_item.items():
                    if (
                        key != "anidb"
                        and val is not None
                        and matched_item.get(key) is None
                    ):
                        matched_item[key] = val
                linked += 1
            else:
                # Add as a new entry
                new_entry = {}
                for key in g_item:
                    new_entry[key] = g_item.get(key)
                aod.append(new_entry)

                # Index the new entry
                if new_entry.get("myanimelist"):
                    aod_by_mal[new_entry["myanimelist"]] = new_entry
                if new_entry.get("anilist"):
                    aod_by_anilist[new_entry["anilist"]] = new_entry
                if new_entry.get("anidb"):
                    aod_by_anidb[new_entry["anidb"]] = new_entry
                if new_entry.get("kitsu"):
                    aod_by_kitsu[new_entry["kitsu"]] = new_entry
                if new_entry.get("title"):
                    aod_by_title[new_entry["title"].lower().strip()] = new_entry
                added += 1
            bar()

    pprint.print(
        Platform.GECKYZZ,
        Status.PASS,
        "Geckyzz data combined with AOD data.",
        "Total linked data:",
        f"{linked},",
        "Total added data:",
        f"{added}",
    )
    return aod
