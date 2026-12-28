# SPDX-License-Identifier: MIT

import json
from datetime import UTC, datetime
from time import sleep
from typing import Any

import requests
from const import FORCE_FETCH_HIKKA, GITHUB_DISPATCH, NO_FETCH
from prettyprint import Platform, PrettyPrint, Status
from requests import HTTPError, RequestException, Response

pprint = PrettyPrint()


class Hikka:
    """Hikka.io anime data fetcher"""

    def __init__(self) -> None:
        """Initialize the Hikka fetcher"""
        self.base_url = "https://api.hikka.io"
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:147.0) Gecko/20100101 Firefox/147.0",
                "Accept": "*/*",
                "Accept-Language": "en",
                "Content-Type": "application/json",
                "Origin": "https://hikka.io",
                "Sec-Fetch-Dest": "empty",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-site",
            }
        )
        pprint.print(
            Platform.HIKKA,
            Status.READY,
            "Hikka anime data fetcher ready to use",
        )

    def _post(self, url: str, data: dict[str, Any]) -> Response:
        """
        POST request to the URL

        :param url: The url to post to
        :type url: str
        :param data: The JSON data to post
        :type data: dict
        :return: The response
        :rtype: Response
        """
        resp = self.session.post(url, json=data)
        resp.raise_for_status()
        return resp

    @staticmethod
    def _load_cache(file_path: str) -> list[dict[str, Any]] | None:
        """Load cached hikka.json, or None if missing/unreadable/not a list."""
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, list) else None

    @staticmethod
    def _sort_data(anime_data: list[dict[str, Any]]) -> None:
        anime_data.sort(key=lambda x: x.get("title_en", "") or "")

    def get_animes(self) -> list[dict[str, Any]]:
        """
        Get anime data from Hikka API using POST requests.
        First queries with size=1 to get total count, then iterates with size=100.

        :return: List of anime data
        :rtype: list[dict[str, Any]]
        """
        anime_data: list[dict[str, Any]] = []
        file_path = "database/raw/hikka.json"
        cached_data = self._load_cache(file_path)

        if NO_FETCH:
            pprint.print(
                Platform.HIKKA,
                Status.NOTICE,
                "NO_FETCH is set, loading local Hikka cache",
            )
            if cached_data is None:
                pprint.print(
                    Platform.HIKKA, Status.ERR, "Local file not found, skipping Hikka"
                )
                return []
            self._sort_data(cached_data)
            return cached_data

        try:
            if (
                datetime.now(tz=UTC).day not in [3, 17] or GITHUB_DISPATCH
            ) and not FORCE_FETCH_HIKKA:
                raise ConnectionError("Fetcher is not allowed to run today")

            pprint.print(
                Platform.HIKKA, Status.INFO, "Getting total anime count from Hikka API"
            )

            # First request: get total count with size=1
            payload: dict[str, Any] = {
                "media_type": [],
                "status": [],
                "season": [],
                "rating": [
                    "g",
                    "pg",
                    "pg_13",
                    "r",
                    "r_plus",
                    "rx",
                ],
                "years": [],
                "genres": [],
                "studios": [],
                "only_translated": False,
                "sort": ["created:desc"],
            }

            page_size = 100  # Maximum allowed by Hikka API
            response = self._post(f"{self.base_url}/anime?page=1&size=1", payload)
            pagination = response.json().get("pagination") or {}
            try:
                total_anime = int(pagination.get("total") or 0)
            except (TypeError, ValueError):
                total_anime = 0
            if total_anime <= 0:
                raise ConnectionError(
                    "Hikka API returned no total count; refusing to overwrite cache"
                )
            # pagination["pages"] used size=1; re-derive from page_size.
            total_pages = (total_anime + page_size - 1) // page_size

            pprint.print(
                Platform.HIKKA,
                Status.INFO,
                f"Found {total_anime} anime across {total_pages} pages (page size: {page_size})",
            )

            incomplete_page: int | None = None
            with pprint.progress_bar(
                total_anime,
                title="Getting anime from Hikka API",
                platform=Platform.HIKKA,
                spinner=None,
            ) as bar:  # type: ignore
                for page in range(1, total_pages + 1):
                    sleep(0.5)  # Rate limiting between requests
                    try:
                        data = self._post(
                            f"{self.base_url}/anime?page={page}&size={page_size}",
                            payload,
                        ).json()
                    except HTTPError as e:
                        if e.response is not None and e.response.status_code == 404:
                            incomplete_page = page
                            break
                        raise
                    items = data.get("list") or []
                    if not items:
                        incomplete_page = page
                        break
                    for item in items:
                        # Only include if we have both slug and mal_id for matching
                        slug = item.get("slug")
                        mal_id = item.get("mal_id")
                        if slug and mal_id:
                            anime_data.append(
                                {
                                    "slug": slug,
                                    "mal_id": mal_id,
                                    "title_ja": item.get("title_ja"),
                                    "title_en": item.get("title_en"),
                                    "title_ua": item.get("title_ua"),
                                }
                            )
                    bar(len(items))

            if incomplete_page is not None:
                raise ConnectionError(
                    f"Hikka pagination incomplete at page {incomplete_page}"
                    f"/{total_pages}; refusing to overwrite cache"
                )

            self._sort_data(anime_data)

            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(anime_data, f)

            pprint.print(
                Platform.HIKKA,
                Status.PASS,
                "Done getting anime from Hikka API,",
                f"total linked: {len(anime_data)},",
                f"API total: {total_anime}",
            )

        except (ConnectionError, RequestException) as err:
            if isinstance(err, HTTPError):
                status = err.response.status_code if err.response is not None else "?"
                message = f"HTTP {status} from Hikka API"
            else:
                message = f"Connection error: {err}"
            pprint.print(Platform.HIKKA, Status.ERR, message)
            if FORCE_FETCH_HIKKA:
                pprint.print(
                    Platform.HIKKA,
                    Status.ERR,
                    "FORCE_FETCH_HIKKA is set — refusing to fall back to local cache",
                )
                raise
            pprint.print(Platform.HIKKA, Status.ERR, "Using local file")
            if cached_data is not None:
                anime_data = cached_data
            else:
                pprint.print(
                    Platform.HIKKA, Status.ERR, "Local file not found, skipping Hikka"
                )
                anime_data = []

        self._sort_data(anime_data)
        return anime_data
