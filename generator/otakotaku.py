# SPDX-License-Identifier: MIT

import json
from typing import Any

import requests as req
from bs4 import BeautifulSoup, Tag
from const import FORCE_FETCH_OTAKOTAKU, GITHUB_DISPATCH, NO_FETCH
from fake_useragent import FakeUserAgent  # type: ignore
from prettyprint import Platform, PrettyPrint, Status

pprint = PrettyPrint()
fua = FakeUserAgent(browsers=["chrome"])
rand_fua: str = f"{fua.random}"  # type: ignore


class OtakOtaku:
    """OtakOtaku anime data scraper"""

    def __init__(self) -> None:
        """Initiate the class"""
        self.headers = {
            "authority": "otakotaku.com",
            "accept": "*/*",
            "accept-language": "en-US,en;q=0.9",
            "cookie": "lang=id",
            "dnt": "1",
            "referer": "https://otakotaku.com/anime/view/1/yahari-ore-no-seishun-love-comedy-wa-machigatteiru",
            "sec-ch-ua": '"Chromium";v="116", " Not)A;Brand";v="24", "Microsoft Edge";v="116"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "sec-gpc": "1",
            "user-agent": rand_fua,
            "x-requested-with": "XMLHttpRequest",
            "Content-Encoding": "gzip",
        }
        pprint.print(
            Platform.OTAKOTAKU,
            Status.READY,
            "OtakOtaku anime data scraper ready to use",
        )

    def _get(self, url: str) -> req.Response | None:
        """
        Get the response from the url

        :param url: The url to get the response
        :type url: str
        :return: The response from the url
        :rtype: Union[req.Response, None]
        """
        try:
            response = req.get(url, headers=self.headers, timeout=15)
            response.raise_for_status()
            return response
        except req.exceptions.RequestException as err:
            pprint.print(Platform.OTAKOTAKU, Status.ERR, f"Error: {err}")
            return None

    def get_latest_anime(self) -> int:
        """
        Get latest anime from the website

        :return: The latest anime id
        :rtype: int
        """
        url = "https://otakotaku.com/anime/feed"
        response = self._get(url)
        if not response:
            raise ConnectionError("Failed to connect to otakotaku.com")
        soup = BeautifulSoup(response.text, "html.parser")
        div = soup.find("div", class_="anime-img")
        anchor = div.find("a") if isinstance(div, Tag) else None
        href = anchor.get("href") if isinstance(anchor, Tag) else None
        if isinstance(href, list):
            href = href[0] if href else None
        try:
            anime_id = int(href.rstrip("/").split("/")[-2]) if href else 0
        except (ValueError, IndexError):
            anime_id = 0
        if not anime_id:
            pprint.print(Platform.OTAKOTAKU, Status.ERR, "Failed to get latest anime")
            return 0
        pprint.print(Platform.OTAKOTAKU, Status.PASS, f"Latest anime id: {anime_id}")
        return anime_id

    @staticmethod
    def _int_or_none(value: Any) -> int | None:
        """Best-effort int conversion; None for missing/non-numeric values."""
        if value is None or value == "":
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _load_cache(file_path: str) -> list[dict[str, Any]] | None:
        """Load cached otakotaku.json, or None if missing/unreadable/not a list."""
        try:
            with open(file_path, "r", encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, list) else None

    @staticmethod
    def _stored_latest(cache: list[dict[str, Any]]) -> int:
        """Watermark: highest OtakOtaku id present in the cache (0 if none).

        Cache ids are ints written by _get_data; missing/None count as 0.
        """
        return max(((entry.get("otakotaku") or 0) for entry in cache), default=0)

    def _get_data(self, anime_id: int) -> dict[str, Any] | None:
        """
        Get anime data

        :param anime_id: The anime id
        :type anime_id: int
        :return: The anime data
        :rtype: Union[dict[str, Any], None]
        """
        response = self._get(
            f"https://otakotaku.com/api/anime/view/{anime_id}/yahari-ore-no-seishun-love-comedy-wa-machigatteiru"
        )
        if not response:
            raise ConnectionError("Failed to connect to otakotaku.com")
        json_: dict[str, Any] = response.json()
        data = json_.get("data") if isinstance(json_, dict) else None
        if not data:
            return None
        otakotaku_id = self._int_or_none(data.get("id_anime"))
        title = data.get("judul_anime")
        if otakotaku_id is None or not title:
            return None
        title = str(title).replace("&quot;", '"')
        result: dict[str, str | int | None] = {
            "otakotaku": otakotaku_id,
            "title": title,
            # The plain key is correct; the backtick variant is kept for
            # payloads that still carry the historical typo.
            "myanimelist": self._int_or_none(
                data.get("mal_id_anime") or data.get("`mal_id_anime")
            ),
            "animeplanet": self._int_or_none(data.get("ap_id_anime")),
            "anidb": self._int_or_none(data.get("anidb_id_anime")),
            "animenewsnetwork": self._int_or_none(data.get("ann_id_anime")),
            # Preserve release metadata (English keys) for sequel-aware matching
            "start_air": data.get("mulai_tayang"),
            "premiere_year": data.get("tahun_perdana"),
            "season": data.get("nm_musim"),
            "type": data.get("nm_tipe_anime"),
        }
        return result

    def get_anime(self) -> list[dict[str, Any]]:
        """
        Get complete anime data

        :return: The anime data
        :rtype: list[dict[str, Any]]
        """
        file_path = "database/raw/otakotaku.json"
        cached_data = self._load_cache(file_path)
        if NO_FETCH:
            pprint.print(
                Platform.OTAKOTAKU,
                Status.NOTICE,
                "NO_FETCH is set, loading local OtakOtaku cache",
            )
            if cached_data is None:
                pprint.print(
                    Platform.OTAKOTAKU,
                    Status.ERR,
                    "Local file not found, skipping OtakOtaku",
                )
                return []
            cached_data.sort(key=lambda x: x["title"])  # type: ignore
            return cached_data
        anime_list: list[dict[str, Any]] = []
        try:
            if GITHUB_DISPATCH and not FORCE_FETCH_OTAKOTAKU:
                raise ConnectionError(
                    "Manual workflow dispatch is configured to use local cache"
                )
            latest_id = self.get_latest_anime()
            if not latest_id:
                raise ConnectionError("Failed to connect to otakotaku.com")
            # Stored watermark: highest id already in cache (no sidecar).
            stored = self._stored_latest(cached_data) if cached_data else 0
            if not FORCE_FETCH_OTAKOTAKU and cached_data and latest_id <= stored:
                pprint.print(
                    Platform.OTAKOTAKU,
                    Status.PASS,
                    f"Data is up to date (latest {latest_id}, stored {stored}), "
                    "loading local file",
                )
                cached_data.sort(key=lambda x: x["title"])  # type: ignore
                return cached_data
            start = (
                1
                if FORCE_FETCH_OTAKOTAKU or not cached_data or stored == 0
                else stored + 1
            )
            anime_list = [] if start == 1 else list(cached_data or [])
            before = len(anime_list)
            with pprint.progress_bar(
                latest_id - start + 1,
                title="Getting data",
                platform=Platform.OTAKOTAKU,
                spinner=None,
            ) as bar:  # type: ignore
                for anime_id in range(start, latest_id + 1):
                    data_index = self._get_data(anime_id)
                    if not data_index:
                        pprint.print(
                            Platform.OTAKOTAKU,
                            Status.ERR,
                            f"Failed to get data index for anime id: {anime_id},"
                            " data may be empty or invalid",
                        )
                    else:
                        anime_list.append(data_index)
                    bar()
            if len(anime_list) == before:
                raise ConnectionError(
                    f"Failed to fetch any OtakOtaku entries in range "
                    f"{start}..{latest_id}; refusing to overwrite cache"
                )
            anime_list.sort(key=lambda x: x["title"])  # type: ignore
            with open(file_path, "w", encoding="utf-8") as file:
                json.dump(anime_list, file)
            pprint.print(
                Platform.OTAKOTAKU, Status.PASS, f"Total anime data: {len(anime_list)}"
            )
        except ConnectionError as err:
            pprint.print(
                Platform.OTAKOTAKU,
                Status.ERR,
                f"Connection error: {err}",
            )
            if FORCE_FETCH_OTAKOTAKU:
                pprint.print(
                    Platform.OTAKOTAKU,
                    Status.ERR,
                    "FORCE_FETCH_OTAKOTAKU is set — refusing to fall back to local cache",
                )
                raise
            pprint.print(
                Platform.OTAKOTAKU,
                Status.WARN,
                "Using local file",
            )
            if cached_data is not None:
                anime_list = cached_data
            else:
                pprint.print(
                    Platform.OTAKOTAKU,
                    Status.ERR,
                    "Local file not found, skipping OtakOtaku",
                )
                anime_list = []
        anime_list.sort(key=lambda x: x["title"])  # type: ignore
        return anime_list

    @staticmethod
    def convert_list_to_dict(data: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """
        Convert list to dict

        :param data: The list to convert
        :type data: list[dict[str, Any]]
        :return: The converted list
        :rtype: dict[str, dict[str, Any]]
        """
        result: dict[str, dict[str, Any]] = {}
        for item in data:
            result[str(item["otakotaku"])] = item
        return result
