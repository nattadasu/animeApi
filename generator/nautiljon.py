# SPDX-License-Identifier: MIT

import json
import math
import random
import re
from datetime import UTC, datetime
from time import sleep

import cloudscraper  # type: ignore
from alive_progress import alive_bar  # type: ignore
from bs4 import BeautifulSoup, Tag
from const import FORCE_FETCH_NAUTILJON, GITHUB_DISPATCH, NO_FETCH
from prettyprint import Platform, PrettyPrint, Status
from requests import HTTPError, RequestException, Response
from slugify import slugify

pprint = PrettyPrint()


def normalize_nautiljon_slug(raw_slug: str) -> str:
    """Normalize Nautiljon URL slugs to standard slug format.

    Nautiljon uses '+' for spaces and may have different casing/formatting.
    This converts them to match the format produced by python-slugify on
    AOD titles (e.g. '100-byou+de+wakaru' → '100-byou-de-wakaru').
    """
    # Replace URL-encoded '+' with space, then slugify
    return slugify(raw_slug.replace("+", " "))


def nautiljon_extract_table(html_content: str) -> list[dict[str, str | int | None]]:
    """
    Extract the table data from the html content, only for Nautiljon

    :param html_content: The html content
    :type html_content: str
    :return: The table data
    :rtype: list[dict[str, str | int | None]]
    """
    soup = BeautifulSoup(html_content, "html.parser")
    table = soup.find("table", class_="search")
    if not isinstance(table, Tag):
        return []

    data_list: list[dict[str, str | int | None]] = []

    if table:
        # find tbody
        tbody: Tag = table.find("tbody")  # type: ignore
        # find all rows
        rows = tbody.find_all("tr")

        for row in rows:
            columns: list[Tag] = row.find_all("td")

            if len(columns) >= 4:
                title = columns[1].find("a", class_="eTitre").get_text().strip()  # type: ignore
                francais = columns[1].find("span", class_="infos_small")
                try:
                    if francais:
                        francais = francais.get_text().strip()
                        francais = francais.removeprefix("(").removesuffix(")")
                    else:
                        francais = title
                except AttributeError:
                    francais = title
                slug = columns[0].find("a")["href"]  # type: ignore
                # remove animes/ and .html
                slug = slug.split("/")[-1]  # type: ignore
                slug = re.sub(".html$", "", slug)
                slug = normalize_nautiljon_slug(slug)
                # img src="/imagesmin/anime/00/68/offside_tv_12086.webp?1692218537
                # search for anime id in img src, before .webp and after last _
                try:
                    img_src = columns[0].find("img")["src"]  # type: ignore
                    entry_id_match = re.search(r"_(\d+)\.webp", img_src)

                    if entry_id_match:
                        entry_id = int(entry_id_match.group(1))  # type: ignore
                    else:
                        entry_id = None
                except KeyError:
                    entry_id = None
                format_value = columns[2].get_text().strip()
                status = columns[3].get_text().strip()

                data_list.append(
                    {
                        "title": f"{title}",
                        "francais": f"{francais}",
                        "slug": f"{slug}",
                        "entry_id": entry_id,
                        "format": format_value,
                        "status": status,
                    }
                )

    return data_list


class Nautiljon:
    """Nautiljon class"""

    def __init__(self, scraper_: cloudscraper.CloudScraper | None = None) -> None:
        """
        Initialize the Nautiljon class

        :param scraper_: The scraper to use, defaults to None
        :type scraper_: cloudscraper.CloudScraper, optional
        """
        if scraper_ is None:
            self.scraper = cloudscraper.create_scraper()  # type: ignore
        else:
            self.scraper = scraper_
        self.base_url = "https://www.nautiljon.com"
        self.search_url = f"{self.base_url}/animes/"
        pprint.print(
            Platform.NAUTILJON,
            Status.READY,
            "Nautiljon anime data scraper ready to use",
        )

    def _get(self, url: str) -> Response:
        """
        Get the content of the url

        :param url: The url to get
        :type url: str
        :return: The response
        :rtype: Response
        """
        resp = self.scraper.get(url)
        if resp.status_code != 200:
            resp.raise_for_status()
        return resp

    def get_animes(self) -> list[dict[str, str | int | None]]:
        """
        Get anime data from Nautiljon

        :return: List of anime data
        :rtype: list[dict[str, str | int | None]]
        """
        anime_data: list[dict[str, str | int | None]] = []
        file_path = "database/raw/nautiljon.json"
        if NO_FETCH:
            pprint.print(
                Platform.NAUTILJON,
                Status.NOTICE,
                "NO_FETCH is set, loading local Nautiljon cache",
            )
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    anime_data = json.load(f)
            except FileNotFoundError:
                pprint.print(
                    Platform.NAUTILJON,
                    Status.ERR,
                    "Local Nautiljon cache not found, skipping Nautiljon",
                )
                return []
            anime_data.sort(key=lambda x: x["title"])  # type: ignore
            return anime_data
        try:
            if (
                datetime.now(tz=UTC).day not in [2, 16] or GITHUB_DISPATCH
            ) and not FORCE_FETCH_NAUTILJON:
                raise ConnectionError("Scraper is not allowed to run today")
            pprint.print(
                Platform.NAUTILJON, Status.INFO, "Getting animes from Nautiljon"
            )
            page = self._get(self.search_url)
            # get the last page number
            soup = BeautifulSoup(page.content, "html.parser")
            # get dbt= from the last page
            last_page = (
                soup.find("p", class_="menupage")
                .find_all(  # type: ignore
                    "a"
                )[-1]["href"]
                .split("=")[-1]
            )  # type: ignore
            last_page = round(int(f"{last_page}") / 15)
            pprint.print(Platform.NAUTILJON, Status.NOTICE, f"Last page: {last_page}")
            # loop through the other pages, by incrementing the page number * 15
            with alive_bar(
                last_page, title="Getting animes from Nautiljon", spinner=None
            ) as bar:  # type: ignore
                scraped = nautiljon_extract_table(page.text)
                # append the first page
                anime_data.extend(scraped)
                bar()
                for page_number in range(15, last_page * 15, 15):
                    # random sleep between 0.1 and 1.5 seconds
                    sleep(random.uniform(0.1, 1.5))
                    page = self._get(f"{self.search_url}?dbt={page_number}")
                    scrape = nautiljon_extract_table(page.text)
                    # if scrape has less than 15 items and not in the last page
                    if len(scrape) < 15 and page_number < last_page * 15:
                        pg = (page_number // 15) + 1
                        pprint.print(
                            Platform.NAUTILJON,
                            Status.WARN,
                            f"Page {pg} has less than 15 animes,"
                            f"only {len(scrape)} animes scraped",
                        )
                    anime_data.extend(scrape)
                    bar()
            with open(file_path, "w", encoding="utf-8") as file:
                # sort by title
                anime_data.sort(key=lambda x: x["title"])  # type: ignore
                json.dump(anime_data, file)
            pprint.print(
                Platform.NAUTILJON,
                Status.PASS,
                "Done getting animes from Nautiljon,",
                f"total animes: {len(anime_data)},",
                f"or around {math.ceil(len(anime_data) / 15)} pages.",
                f"Expected pages: {last_page}",
            )
        except (ConnectionError, RequestException) as err:
            if isinstance(err, HTTPError):
                message = f"HTTP {err.response.status_code} from Nautiljon"
            else:
                message = f"Connection error: {err}"
            pprint.print(Platform.NAUTILJON, Status.ERR, message)
            if FORCE_FETCH_NAUTILJON:
                pprint.print(
                    Platform.NAUTILJON,
                    Status.ERR,
                    "FORCE_FETCH_NAUTILJON is set — refusing to fall back to local cache",
                )
                raise
            pprint.print(Platform.NAUTILJON, Status.ERR, "Using local file")
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    anime_data = json.load(f)
            except FileNotFoundError:
                pprint.print(
                    Platform.NAUTILJON,
                    Status.ERR,
                    "Local file not found, using partial data",
                )
        anime_data.sort(key=lambda x: x["title"])  # type: ignore
        return anime_data
