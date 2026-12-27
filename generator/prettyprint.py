"""
SPDX-License-Identifier: MIT

Pretty print for the proccess
"""

import os
import sys
from datetime import UTC, datetime
from enum import Enum
from typing import Self

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    TextColumn,
    TimeElapsedColumn,
)
from rich.text import Text

# One shared console for every PrettyPrint instance: log lines and live
# progress bars must go through the same Live renderer, otherwise prints
# from a second Console corrupt the bar pinned at the terminal bottom.
# force_terminal/no_color: keep log colors even when piped or on CI,
# where Rich would otherwise strip styles for non-TTY output.
_SHARED_CONSOLE = Console(
    force_terminal=True, no_color=False, legacy_windows=False, color_system="truecolor"
)


class Platform(Enum):
    """Platform color to be used for pretty printing."""

    ALLCINEMA = 0xEC0A0A
    ANIDB = 0x2A2F46
    ANILIST = 0x2F80ED
    ANIMEPLANET = 0xE75448
    ANISEARCH = 0xFDA37C
    ANIMENEWSNETWORK = 0x2D50A7
    ANNICT = 0xF65B73
    FRIBB = 0x212121
    HIKKA = 0xA284E3
    IMDB = 0xF5C518
    KAIZE = 0x692FC2
    KITSU = 0xF85235
    LETTERBOXD = 0x00D735
    LIVECHART = 0x67A427
    MYANIMELIST = 0x2F51A3
    NAUTILJON = 0x3C5891
    NOTIFY = 0xDEA99E
    OTAKOTAKU = 0xBE2222
    SHIKIMORI = 0x2E2E2E
    SILVERYASHA = 0x0172BB
    SIMKL = 0x0B0F10
    SYOBOI = 0xE3F0FD
    TMDB = 0x09B4E2
    TVDB = 0x6CD491
    TVTIME = 0xFBD737
    SYSTEM = 0x000000
    ARM = 0x222222
    ANIMEOFFLINEDATABASE = 0x101010
    ANITRAKT = 0xED1C24
    GECKYZZ = 0x4CAF50


class Status(Enum):
    """Status color to be used for pretty printing."""

    # Use Hex color codes instead of ANSI color codes
    PASS = 0x2ECC71
    FAIL = 0xE74C3C
    ERR = 0xFF0000
    WARN = 0xFFA500
    INFO = 0x3498DB
    DEBUG = 0xBFBFBF
    LOG = 0x1A1A1A
    READY = 0x228B22
    NOTICE = 0x1E90FF
    ASSERT = 0x808080
    BUILD = 0x4B0082


def translate_hex_to_rgb(hex_: int) -> tuple[int, int, int]:
    """Translate hex to rgb"""
    return ((hex_ >> 16) & 0xFF, (hex_ >> 8) & 0xFF, hex_ & 0xFF)


def calculate_contrast_ratio(r: int, g: int, b: int) -> float:
    """
    Calculate WCAG contrast ratio between RGB color and white text.
    Uses relative luminance formula.

    :param r: Red component (0-255)
    :param g: Green component (0-255)
    :param b: Blue component (0-255)
    :return: Contrast ratio (higher = more contrast)
    """
    # Normalize to 0-1
    r_norm = r / 255.0
    g_norm = g / 255.0
    b_norm = b / 255.0

    # Calculate relative luminance
    def adjust_channel(c: float) -> float:
        if c <= 0.03928:
            return c / 12.92
        return ((c + 0.055) / 1.055) ** 2.4

    r_lum = adjust_channel(r_norm)
    g_lum = adjust_channel(g_norm)
    b_lum = adjust_channel(b_norm)

    luminance = 0.2126 * r_lum + 0.7152 * g_lum + 0.0722 * b_lum

    # White has luminance of 1.0, black has 0.0
    white_luminance = 1.0
    black_luminance = 0.0

    # Contrast ratio = (L1 + 0.05) / (L2 + 0.05), where L1 > L2
    contrast_white = (white_luminance + 0.05) / (luminance + 0.05)
    contrast_black = (luminance + 0.05) / (black_luminance + 0.05)

    return max(contrast_black, contrast_white)


class PrettyPrint:
    """Pretty print for the process"""

    def __init__(self, show_date: bool = True, show_time: bool = True) -> None:
        """
        Initialize the pretty print class

        :param show_date: Deprecated, ignored (logs show time only)
        :type show_date: bool, optional
        :param show_time: Show the time, defaults to True (suppressed on GitHub Actions)
        :type show_time: bool, optional
        """
        self.show_date = show_date
        # GitHub Actions logs already carry timestamps; ours would just
        # repeat them on every line.
        self.show_time = show_time and os.environ.get("GITHUB_ACTIONS") != "true"
        self.previously_clear = False
        self.console = _SHARED_CONSOLE

    @staticmethod
    def _get_date() -> str:
        """
        Get the date

        :return: The date
        :rtype: str
        """
        # example: Jun 31
        return datetime.now(tz=UTC).strftime("%b %d")

    @staticmethod
    def _get_time() -> str:
        """
        Get the time

        :return: The time
        :rtype: str
        """
        # example: 12:00:00 AM
        return datetime.now(tz=UTC).strftime("%H:%M:%S")

    def _block(self, text: str, enums: Platform | Status) -> Text:
        """One styled prefix block (colored background, readable foreground)."""
        col = translate_hex_to_rgb(enums.value)
        contrast = calculate_contrast_ratio(col[0], col[1], col[2])
        fg = "#ffffff" if contrast > 4.5 else "#000000"
        bg = f"#{col[0]:02x}{col[1]:02x}{col[2]:02x}"
        padding = " " if isinstance(enums, Platform) else "  "
        return Text(f"{padding}{text}{padding}", style=f"{fg} on {bg}")

    def _prefix_text(
        self,
        platform: Platform,
        status: Status,
        message: str = "",
        *,
        show_datetime: bool = True,
    ) -> Text:
        """Date/time/platform/status blocks followed by *message*."""
        result = Text()
        if show_datetime and self.show_time:
            result.append(f" {self._get_time()} ", style="white on #3498db")
        result.append_text(self._block(platform.name, platform))
        result.append(" ")
        result.append_text(self._block(status.name, status))
        result.append(" ")
        result.append(message)
        return result

    def print(
        self,
        platform: Platform,
        status: Status,
        *args: str,
        clean_line: bool = False,
        end: str = "\n",
        sep: str = " ",
    ) -> None:
        """
        Print the data

        :param platform: The platform to be used
        :type platform: Platform
        :param status: The status to be used
        :type status: Status
        :param args: The arguments to be printed
        :type args: str
        :param clean_line: Clean the line, defaults to False
        :type clean_line: bool, optional
        :param end: The end character, defaults to "\\n"
        :type end: str, optional
        :param sep: The separator, defaults to " "
        :type sep: str, optional
        :raises ValueError: clean_line and end cannot be used together
        """
        if clean_line and end == "\n":
            raise ValueError("clean_line and end cannot be used together")
        if clean_line:
            self.console.clear_live()
        message = sep.join(args)
        self.console.print(self._prefix_text(platform, status, message), end=end)

    def progress_bar(
        self,
        total: int,
        title: str,
        platform: Platform = Platform.SYSTEM,
        status: Status = Status.BUILD,
        **kwargs: object,
    ) -> "_RichProgressBar":
        """
        Rich progress bar prefixed like a log line.

        Returns a callable context manager: call it to advance by one.
        Extra keyword arguments (e.g. legacy ``spinner``/``bar``) are
        accepted and ignored.
        """
        description = self._prefix_text(platform, status, title, show_datetime=False)
        progress = Progress(
            TextColumn("{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=self.console,
            transient=False,
            # Live animation only on a real terminal; piped/CI output
            # keeps colored log lines without bar-update spam.
            disable=not sys.stdout.isatty(),
        )
        task_id = progress.add_task(description, total=total)
        return _RichProgressBar(progress, task_id)


class _RichProgressBar:
    """Callable context-manager wrapper around a Rich Progress task."""

    def __init__(self, progress: Progress, task_id: int) -> None:
        self._progress = progress
        self._task_id = task_id

    def __enter__(self) -> Self:
        self._progress.__enter__()
        return self

    def __exit__(self, *exc: object) -> bool | None:
        return self._progress.__exit__(*exc)  # type: ignore[arg-type]

    def __call__(self, advance: int = 1) -> None:
        self._progress.advance(self._task_id, advance)


__all__ = ["Platform", "PrettyPrint", "Status"]
