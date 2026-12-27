# SPDX-License-Identifier: MIT

import json
import math
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Literal

import requests as req
from bs4 import BeautifulSoup, Tag
from const import (
    FORCE_FETCH_KAIZE,
    GITHUB_DISPATCH,
    KAIZE_CACHE_MAX_AGE_HOURS,
    NO_FETCH,
)
from fake_useragent import FakeUserAgent  # type: ignore
from prettyprint import Platform, PrettyPrint, Status

pprint = PrettyPrint()
fua = FakeUserAgent(browsers=["firefox", "chrome", "edge", "safari"])
rand_fua: str = f"{fua.random}"  # type: ignore


@dataclass
class Step:
    """Step configuration for page finding"""

    name: str
    factor: int
    iterations: int = 10


class Kaize:
    """Kaize anime data scraper"""

    def __init__(
        self,
        user_agent: str | None = None,
        email: str | None = None,
        password: str | None = None,
    ) -> None:
        """
        Initialize the Kaize class

        :param session: The session, defaults to None
        :type session: Optional[str], optional
        :param xsrf_token: The XSRF token, defaults to None
        :type xsrf_token: Optional[str], optional
        :param user_agent: The user agent, defaults to None
        :type user_agent: Optional[str], optional
        :param email: The email, defaults to None
        :type email: Optional[str], optional
        :param password: The password, defaults to None
        :type password: Optional[str], optional
        """
        self.base_url = "https://kaize.io"
        self.session = req.Session()
        self.xsrf_token: str | None = None
        self.csrf_token: str | None = None
        self.user_agent = user_agent or rand_fua
        self.email = email
        self.password = password
        self.cookie_jar: dict[str, str] = {}
        self.total_anime_count: int | None = None
        self.max_pages: int | None = None
        self.session.headers.update(
            {
                "User-Agent": self.user_agent,
            }
        )
        pprint.print(
            Platform.KAIZE,
            Status.READY,
            "Kaize anime data scraper ready to use",
        )

    def get_csrf_tokens(self) -> None:
        """
        Get the CSRF tokens from the login page
        """
        login_url: str = f"{self.base_url}/login"
        response: req.Response = self.session.get(login_url)
        if "XSRF-TOKEN" in response.cookies:
            self.xsrf_token = response.cookies["XSRF-TOKEN"]
            self.cookie_jar["XSRF-TOKEN"] = self.xsrf_token
        soup: BeautifulSoup = BeautifulSoup(response.text, "html.parser")
        csrf_meta: Tag | None = soup.find("meta", {"name": "csrf-token"})
        if csrf_meta:
            self.csrf_token = csrf_meta.get("content")

    def update_cookies(self, response: req.Response) -> None:
        """
        Update cookies from response

        :param response: The response object
        :type response: req.Response
        """
        for cookie_name in ["XSRF-TOKEN", "kaize_session", "remember_web"]:
            if cookie_name in response.cookies:
                self.cookie_jar[cookie_name] = response.cookies[cookie_name]

    def get_logged_in_username(self) -> str | None:
        """
        Extract the logged-in username from the page

        :return: Username if found, None otherwise
        :rtype: Optional[str]
        """
        try:
            response = self._get(f"{self.base_url}/anime/top")
            if not response:
                return None
            soup = BeautifulSoup(response.text, "html.parser")
            account_div = soup.find("div", {"class": "account"})
            if account_div:
                main_div = account_div.find("div", {"class": "main"})
                if main_div:
                    # Extract text and clean it (username is between the image div and the caret icon)
                    text_content = main_div.get_text(strip=True)
                    # Remove the caret icon text
                    username = text_content.replace("", "").strip()
                    return username if username else None
            return None
        except (AttributeError, TypeError):
            return None

    def login(self, email: str, password: str) -> bool:
        """
        Login to Kaize

        :param email: Email address
        :type email: str
        :param password: Password
        :type password: str
        :return: True if login successful, False otherwise
        :rtype: bool
        """
        login_url: str = f"{self.base_url}/login"
        login_data: dict[str, str] = {
            "_token": str(self.csrf_token),
            "email": email,
            "password": password,
            "remember": "on",
        }
        response: req.Response = self.session.post(
            login_url, data=login_data, allow_redirects=False
        )
        if response.status_code == 302:
            self.update_cookies(response)
            # Get username from the page
            username = self.get_logged_in_username()
            if username:
                pprint.print(
                    Platform.KAIZE, Status.PASS, f"Login successful as {username}"
                )
            else:
                pprint.print(Platform.KAIZE, Status.PASS, "Login successful")
            return True
        else:
            pprint.print(
                Platform.KAIZE,
                Status.ERR,
                f"Login failed with status code: {response.status_code}",
            )
            return False

    def _session_set(self) -> None:
        """
        Set the session and XSRF token

        :raises ValueError: Email or password not provided
        :raises ValueError: XSRF token not found
        :raises ConnectionError: Unable to connect to kaize.io
        """
        if not self.email or not self.password:
            raise ValueError("Email or password not provided")

        # Get CSRF tokens
        self.get_csrf_tokens()

        # Login
        if not self.login(self.email, self.password):
            raise ConnectionError("Unable to login to kaize.io")

    def _get(self, url: str) -> req.Response | None:
        """
        Get the response from the url

        :param url: The url to get the response
        :type url: str
        :return: The response
        :rtype: Union[req.Response, None]
        """
        try:
            response = self.session.get(url, timeout=15)
            if response.status_code == 200:
                self.update_cookies(response)
                return response
            return None
        except req.exceptions.RequestException as err:
            pprint.print(Platform.KAIZE, Status.ERR, f"Error: {err}")
            return None

    def _post(
        self,
        url: str,
        data: dict[str, Any] | str,
        header: dict[str, Any] | None = None,
    ) -> req.Response | None:
        """
        Do POST request to the url

        :param url: The url to do the POST request
        :type url: str
        :param data: The data to POST
        :type data: Union[dict[str, Any], str]
        :param header: The header, defaults to None
        :type header: Union[dict[str, Any], None], optional
        :return: The response
        :rtype: Union[req.Response, None]
        """
        headers = header if header else {}
        try:
            response = self.session.post(url, headers=headers, data=data, timeout=15)
            if response.status_code == 200 or response.status_code == 302:
                self.update_cookies(response)
                return response
            return None
        except req.exceptions.RequestException as err:
            pprint.print(Platform.KAIZE, Status.ERR, f"Error: {err}")
            return None

    def is_valid_page(self, response: req.Response) -> bool:
        """
        Check if a page is valid (contains anime entries)

        :param response: The response object
        :type response: req.Response
        :return: True if page is valid, False otherwise
        :rtype: bool
        """
        if response.status_code != 200:
            return False
        soup = BeautifulSoup(response.text, "html.parser")
        anime_elements = soup.find_all("div", {"class": "anime-list-element"})
        return len(anime_elements) > 0

    def get_total_entries(self, response: req.Response) -> int | None:
        """
        Extract total anime count from the last item on a page.

        :param response: HTTP response from an anime list page
        :type response: req.Response
        :return: Total anime count or None if not found
        :rtype: Optional[int]
        """
        if response.status_code != 200:
            return None

        soup: BeautifulSoup = BeautifulSoup(response.text, "html.parser")
        anime_elements: list[Tag] = soup.find_all("div", class_="anime-list-element")

        if anime_elements:
            # Get the last element's rank
            last_element: Tag = anime_elements[-1]
            rank_elem: Tag | None = last_element.find("div", class_="rank")
            if rank_elem:
                try:
                    return int(rank_elem.text.strip().replace("#", ""))
                except ValueError:
                    return None
        return None

    def find_max_page(self) -> int:
        """
        Find the maximum page number using a step-wise search approach

        :return: Maximum valid page number
        :rtype: int
        """
        top_url: str = f"{self.base_url}/anime/top"
        pprint.print(Platform.KAIZE, Status.INFO, "Finding maximum page...")
        max_valid_page: int = 1  # Page 1 always exists
        steps: list[Step] = [
            Step("thousands", 1000),
            Step("hundreds", 100),
            Step("tens", 10),
            Step("ones", 1),
        ]
        for step in steps:
            base: int = (max_valid_page // step.factor) * step.factor
            with pprint.progress_bar(
                step.iterations,
                title=f"Testing {step.name}",
                platform=Platform.KAIZE,
                bar="smooth",
                spinner="dots_waves",
            ) as bar:  # type: ignore
                for i in range(step.iterations):
                    test_page: int = base + (i * step.factor)
                    if test_page == 0:
                        test_page = 1
                    response: req.Response = self.session.get(
                        f"{top_url}?page={test_page}"
                    )
                    self.update_cookies(response)
                    if self.is_valid_page(response):
                        if test_page > max_valid_page:
                            max_valid_page = test_page
                            total_anime: int | None = self.get_total_entries(response)
                            if total_anime:
                                self.total_anime_count = total_anime
                        bar.text(f"Page {test_page} valid")  # type: ignore
                    else:
                        break
                    bar()  # type: ignore
                    time.sleep(0.1)
        self.max_pages = max_valid_page
        pprint.print(
            Platform.KAIZE,
            Status.PASS,
            f"Maximum page found: {self.max_pages}",
        )
        return self.max_pages

    def pages(self, media: Literal["anime", "manga"] = "anime") -> int:
        """
        Get the total pages

        :param media: The media, defaults to 'anime'
        :type media: Literal['anime', 'manga'], optional
        :raises ConnectionError: Unable to connect to kaize.io
        :return: The total pages
        :rtype: int
        """
        # Use the new find_max_page method
        return self.find_max_page()

    def _get_data_index(
        self, page: int, media: Literal["anime", "manga"] = "anime"
    ) -> list[dict[str, Any]]:
        """
        Get the data from the index

        :param page: The page
        :type page: int
        :param media: The media, defaults to 'anime'
        :type media: Literal['anime', 'manga'], optional
        :raises ConnectionError: Unable to connect to kaize.io
        :return: The data
        :rtype: list[dict[str, Any]]
        """
        response = self._get(f"{self.base_url}/{media}/top?page={page}")
        if not response:
            raise ConnectionError("Unable to connect to kaize.io")
        soup = BeautifulSoup(response.text, "html.parser")
        kz_dat = soup.find_all("div", {"class": "anime-list-element"})
        result: list[dict[str, Any]] = []
        for kz in kz_dat:
            title: str = kz.find("a", {"class": "name"}).text
            link = kz.find("a", {"class": "name"}).get("href")
            slug: str = link.split("/")[-1]
            # background-image: url(https://kaize.io/images/animes_images/2022/anime_image_6289_14_22_44.jpg)
            media_id = kz.find("div", {"class": "cover"}).get("style")
            media_id = re.search(r"/anime_image_(\d+)", media_id)
            if media_id:
                media_id = media_id.group(1)
            else:
                media_id = 0
            result.append(
                {
                    "title": title,
                    "slug": slug,
                    "kaize": int(media_id),
                }
            )
        return result

    def get_anime(self) -> list[dict[str, Any]]:
        """
        Get complete anime data

        :raises ConnectionError: Unable to connect to kaize.io
        :return: The anime data
        :rtype: list[dict[str, Any]]
        """
        anime_data: list[dict[str, Any]] = []
        file_path = "database/raw/kaize.json"
        if NO_FETCH:
            pprint.print(
                Platform.KAIZE,
                Status.NOTICE,
                "NO_FETCH is set, loading local Kaize cache",
            )
            try:
                with open(file_path, "r", encoding="utf-8") as file:
                    anime_data = json.load(file)
            except FileNotFoundError:
                pprint.print(
                    Platform.KAIZE,
                    Status.ERR,
                    "Local Kaize cache not found, skipping Kaize",
                )
                return []
            anime_data.sort(key=lambda x: x["title"])  # type: ignore
            return anime_data
        # Freshness comes from a committed fetch timestamp, not file mtime
        # (git checkout resets mtime, which would always look "fresh").
        fetched_at_path = f"{file_path}.fetched_at"
        age_hours: float | None = None
        if os.path.exists(file_path) and os.path.exists(fetched_at_path):
            try:
                with open(fetched_at_path) as ts_file:
                    age_hours = (time.time() - float(ts_file.read().strip())) / 3600
            except (OSError, ValueError):
                age_hours = None
        if (
            not FORCE_FETCH_KAIZE
            and age_hours is not None
            and age_hours < KAIZE_CACHE_MAX_AGE_HOURS
        ):
            pprint.print(
                Platform.KAIZE,
                Status.NOTICE,
                f"Kaize cache is {age_hours:.1f}h old "
                f"(<{KAIZE_CACHE_MAX_AGE_HOURS}h), loading local file",
            )
            with open(file_path, "r", encoding="utf-8") as file:
                anime_data = json.load(file)
            anime_data.sort(key=lambda x: x["title"])  # type: ignore
            return anime_data
        try:
            if GITHUB_DISPATCH and not FORCE_FETCH_KAIZE:
                raise ConnectionError(
                    "Manual workflow dispatch is configured to use local cache"
                )
            self._session_set()
            pages = self.pages()
            with pprint.progress_bar(
                pages, title="Getting data", platform=Platform.KAIZE, spinner=None
            ) as bar:  # type: ignore
                for page in range(1, pages + 1):
                    anime_data.extend(self._get_data_index(page))
                    bar()
            with open(file_path, "w", encoding="utf-8") as file:
                anime_data.sort(key=lambda x: x["title"])  # type: ignore
                json.dump(anime_data, file)
            with open(fetched_at_path, "w", encoding="utf-8") as ts_file:
                ts_file.write(str(time.time()))
            pprint.print(
                Platform.KAIZE,
                Status.PASS,
                f"Done getting data, total data: {len(anime_data)},",
                f"or around {math.ceil(len(anime_data) / 50)!s} pages,",
                "expected pages:",
                str(pages),
            )
        except (ConnectionError, req.exceptions.RequestException, ValueError):
            if FORCE_FETCH_KAIZE:
                pprint.print(
                    Platform.KAIZE,
                    Status.ERR,
                    "FORCE_FETCH_KAIZE is set — refusing to fall back to local cache",
                )
                raise
            pprint.print(
                Platform.KAIZE,
                Status.WARN,
                "Unable to get data, loading from local file",
            )
            try:
                with open(file_path, "r", encoding="utf-8") as file:
                    anime_data = json.load(file)
            except FileNotFoundError:
                pprint.print(
                    Platform.KAIZE,
                    Status.ERR,
                    "Local Kaize cache not found, using partial data",
                )
        anime_data.sort(key=lambda x: x["title"])  # type: ignore
        return anime_data

    @staticmethod
    def convert_list_to_dict(data: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """
        Convert list of dict to dict

        :param data: The data
        :type data: list[dict[str, Any]]
        :return: The dict
        :rtype: dict[str, dict[str, Any]]
        """
        result: dict[str, dict[str, Any]] = {}
        for item in data:
            result[item["slug"]] = item
        return result
