# SPDX-License-Identifier: MIT

"""
Manual dedupe rules (`database/raw/manual_rules.txt`): one tab-separated
rule per line — `action`, `match`, `set`, `reason`. Actions: `map` (set
fields), `drop` (delete entry), `merge` (force entries together), `keep`
(never merge a pair). Full format guide: `database/raw/README.md`.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_RULES_PATH = "database/raw/manual_rules.txt"
_HEADER = ["action", "match", "set", "reason"]
_PROVIDER_HINT = (
    "expected selector keys: title, type, season, year, or a provider field "
    "such as anidb/anilist/myanimelist/kitsu/animenewsnetwork/animeplanet/"
    "anisearch/livechart/simkl/annict/shoboi/notify/kaize/hikka/otakotaku/"
    "silveryasha/imdb (API synonyms like mal/ann/ap also accepted)"
)

# Platform synonyms mirroring api/utils.PLATFORM_SYNONYMS so rules accept
# the same aliases as API lookups (mal, ann, ap, animecountdown, ...).
PLATFORM_SYNONYMS: dict[str, list[str]] = {
    "anidb": ["ad", "adb", "anidb.net"],
    "anilist": ["al", "anilist.co"],
    "animenewsnetwork": ["an", "ann", "animenewsnetwork.com"],
    "animeplanet": ["ap", "anime-planet", "anime-planet.com", "animeplanet.com"],
    "anisearch": ["as", "anisearch.de", "anisearch.com"],
    "annict": ["ac", "act", "anc", "annict.com"],
    "hikka": ["hk", "hka", "hikka.io"],
    "imdb": ["im", "imdb.com"],
    "kaize": ["kz", "kaize.io"],
    "kitsu": ["kt", "kts", "kitsu.app", "kitsu.io"],
    "livechart": ["lc", "livechart.me"],
    "myanimelist": ["ma", "mal", "myanimelist.net"],
    "nautiljon": ["nj", "ntj", "nautiljon.com"],
    "notify": ["nf", "ntf", "ntm", "notifymoe", "notify.moe"],
    "otakotaku": ["oo", "otakotaku.com"],
    "shikimori": ["sh", "shk", "shiki", "shiki.one", "shikimori.io"],
    "shoboi": ["sb", "shb", "syb", "syoboi", "shobocal", "syobocal"],
    "silveryasha": ["sy", "dbti", "db.silveryasha.id"],
    "simkl": ["sm", "smk", "simkl.com", "animecountdown", "animecountdown.com"],
    "themoviedb": ["tm", "tmdb", "tmdb.org", "themoviedb.org"],
    "thetvdb": ["tv", "tvdb", "thetvdb.com", "tvtime"],
    "trakt": ["tr", "trk", "trakt.tv"],
}

_PLATFORM_LOOKUP = {
    alias: key
    for key, aliases in PLATFORM_SYNONYMS.items()
    for alias in (key, *aliases)
}

# Canonical entry fields a synonym may resolve to (mirrors the public
# animeApi columns; sub-fields like kaize_id pass through unchanged).
_ENTRY_FIELDS = {
    "title",
    "anidb",
    "anilist",
    "animenewsnetwork",
    "animeplanet",
    "anisearch",
    "annict",
    "hikka",
    "imdb",
    "kaize",
    "kaize_id",
    "kitsu",
    "letterboxd_lid",
    "letterboxd_slug",
    "letterboxd_uid",
    "livechart",
    "myanimelist",
    "nautiljon",
    "nautiljon_id",
    "notify",
    "otakotaku",
    "shikimori",
    "shoboi",
    "silveryasha",
    "simkl",
    "themoviedb",
    "themoviedb_season_id",
    "themoviedb_type",
    "thetvdb",
    "thetvdb_season_id",
    "trakt",
    "trakt_may_invalid",
    "trakt_season",
    "trakt_season_id",
    "trakt_slug",
    "trakt_type",
}


def resolve_platform_key(key: str) -> str:
    """Resolve a selector/set key through API platform synonyms.

    ``mal`` → ``myanimelist``, ``ann`` → ``animenewsnetwork``,
    ``animecountdown`` → ``simkl``; canonical and sub-field names pass
    through, as do ``title``/``type``/``season``/``year``.
    """
    lowered = key.strip().lower()
    if lowered in {"title", "type", "season", "year"}:
        return lowered
    canonical = _PLATFORM_LOOKUP.get(lowered, lowered)
    return canonical if canonical in _ENTRY_FIELDS else lowered


def normalize_title_key(title: Any) -> str:
    """Case/diacritic/punctuation-insensitive title key; folds ō→ou, ū→uu."""
    text = unicodedata.normalize("NFKD", str(title or ""))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = text.replace("ou", "o").replace("uu", "u")
    key = re.sub(r"[^a-z0-9]+", "", text)
    return key or str(title or "").casefold()


@dataclass
class ManualRules:
    maps: list[dict[str, Any]] = field(default_factory=list)
    drop: list[dict[str, Any]] = field(default_factory=list)
    merge_groups: list[dict[str, Any]] = field(default_factory=list)
    keep_split: list[dict[str, Any]] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.maps or self.drop or self.merge_groups or self.keep_split)


def _split_unquoted(text: str, seps: set[str], where: str) -> list[str]:
    """
    Split *text* on any separator in *seps* occurring outside quotes.

    Quotes and backslashes are preserved verbatim in the pieces (see
    `_unquote`); this pass only tracks quoting so separators inside
    quotes never split. Unterminated quotes are errors.
    """
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote is not None:
            buf.append(ch)
            if ch == "\\" and _backslash_escapes_next(text, i, quote):
                if i + 1 < len(text):
                    buf.append(text[i + 1])
                    i += 1
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch == "\\":
            if i + 1 >= len(text):
                raise ValueError(f"manual rules: {where}: trailing backslash")
            buf.append(ch)
            buf.append(text[i + 1])
            i += 1
        elif ch in seps:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    if quote is not None:
        raise ValueError(f"manual rules: {where}: unterminated {quote} quote")
    parts.append("".join(buf))
    return parts


def _backslash_escapes_next(text: str, i: int, quote: str) -> bool:
    """Whether a backslash at *i* escapes the next char inside *quote*."""
    if i + 1 >= len(text):
        return False
    nxt = text[i + 1]
    return nxt == quote or nxt == "\\"


def _unquote(text: str, where: str) -> str:
    """
    Remove shell-style quoting from a single value.

    Single quotes are literal (only \\' and \\\\ escape); double quotes
    support \\n \\t \\r \\\\ \\" \\' escapes; outside quotes a backslash
    escapes the next character. Unknown escapes are errors.
    """
    escapes = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'"}
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote == "'":
            if ch == "\\" and _backslash_escapes_next(text, i, quote):
                out.append(text[i + 1])
                i += 2
                continue
            if ch == "'":
                quote = None
            else:
                out.append(ch)
            i += 1
            continue
        if quote == '"':
            if ch == "\\":
                if i + 1 >= len(text):
                    raise ValueError(f"manual rules: {where}: trailing backslash")
                nxt = text[i + 1]
                if nxt not in escapes:
                    raise ValueError(f"manual rules: {where}: unknown escape \\{nxt}")
                out.append(escapes[nxt])
                i += 2
                continue
            if ch == '"':
                quote = None
            else:
                out.append(ch)
            i += 1
            continue
        if ch in "'\"":
            quote = ch
        elif ch == "\\":
            if i + 1 >= len(text):
                raise ValueError(f"manual rules: {where}: trailing backslash")
            out.append(text[i + 1])
            i += 1
        else:
            out.append(ch)
        i += 1
    if quote is not None:
        raise ValueError(f"manual rules: {where}: unterminated {quote} quote")
    return "".join(out)


def _clean_value(value: str, where: str) -> str:
    """Trim surrounding whitespace; reject control characters."""
    cleaned = value.strip()
    if any(unicodedata.category(ch).startswith("C") for ch in cleaned):
        raise ValueError(
            f"manual rules: {where}: control characters in value {value!r}"
        )
    return cleaned


def _validated_key(key: str, where: str) -> str:
    resolved = resolve_platform_key(key)
    if resolved not in _ENTRY_FIELDS and resolved not in {
        "title",
        "type",
        "season",
        "year",
    }:
        raise ValueError(
            f"manual rules: {where}: unknown key {key!r} ({_PROVIDER_HINT})"
        )
    return resolved


def _has_unquoted_space(raw: str) -> bool:
    """True when *raw* contains a space outside quotes / not escaped."""
    quote: str | None = None
    i = 0
    while i < len(raw):
        ch = raw[i]
        if quote is not None:
            if ch == "\\" and _backslash_escapes_next(raw, i, quote):
                i += 1
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
        elif ch == "\\":
            i += 1  # skip the escaped character
        elif ch == " ":
            return True
        i += 1
    return False


def _split_key_value(part: str, where: str) -> tuple[str, str]:
    pieces = _split_unquoted(part, {"="}, where)
    if len(pieces) != 2:
        raise ValueError(f"manual rules: {where}: expected key=value, got {part!r}")
    raw_value = pieces[1].strip()
    if _has_unquoted_space(raw_value):
        raise ValueError(
            f"manual rules: {where}: values containing spaces must be quoted, got {part!r}"
        )
    return _unquote(pieces[0], where), _unquote(pieces[1], where)


def _parse_selector(text: str, where: str) -> dict[str, Any]:
    selector: dict[str, Any] = {}
    for part in _split_unquoted(text, {";"}, where):
        if not part.strip():
            continue
        key, value = _split_key_value(part, where)
        if not key.strip():
            raise ValueError(f"manual rules: {where}: empty selector key in {part!r}")
        resolved = _validated_key(key, where)
        if resolved in selector:
            raise ValueError(f"manual rules: {where}: duplicate selector key {key!r}")
        cleaned = _clean_value(value, where)
        if resolved == "year" and not re.fullmatch(r"-?\d+", cleaned):
            raise ValueError(
                f"manual rules: {where}: year must be numeric, got {value!r}"
            )
        selector[resolved] = cleaned
    if not selector:
        raise ValueError(f"manual rules: {where}: empty selector ({_PROVIDER_HINT})")
    return selector


def _parse_selectors(text: str, where: str) -> list[dict[str, Any]]:
    return [
        _parse_selector(part, where)
        for part in _split_unquoted(text, {"|"}, where)
        if part.strip()
    ]


def _parse_set(text: str, where: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for part in _split_unquoted(text, {";"}, where):
        if not part.strip():
            continue
        key, value = _split_key_value(part, where)
        if not key.strip():
            raise ValueError(f"manual rules: {where}: empty field name in {part!r}")
        resolved = _validated_key(key, where)
        if resolved in result:
            raise ValueError(f"manual rules: {where}: duplicate set field {key!r}")
        cleaned = _clean_value(value, where)
        result[resolved] = (
            int(cleaned) if re.fullmatch(r"-?\d+", cleaned) else (cleaned or None)
        )
    return result


def load_manual_rules(path: str | Path = DEFAULT_RULES_PATH) -> ManualRules:
    """Load and validate the TSV ruleset; a missing file means no rules."""
    p = Path(path)
    if not p.exists():
        return ManualRules()

    numbered = [
        (lineno, line)
        for lineno, line in enumerate(
            p.read_text(encoding="utf-8").splitlines(), start=1
        )
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not numbered:
        return ManualRules()
    header = [c.strip() for c in numbered[0][1].split("\t")]
    if header != _HEADER:
        raise ValueError(
            f"manual rules: {p}: header must be {'/'.join(_HEADER)} tab-separated"
        )

    rules = ManualRules()
    for lineno, line in numbered[1:]:
        cells = [c.strip() for c in line.split("\t")]
        if len(cells) > len(_HEADER):
            cells = cells[:3] + ["\t".join(cells[3:])]
        cells += [""] * (len(_HEADER) - len(cells))
        action, match_text, set_text, reason = (
            c.lower() if i == 0 else c for i, c in enumerate(cells)
        )
        where = f"{p}:{lineno}"
        selectors = _parse_selectors(match_text, where)

        if action == "map":
            if len(selectors) != 1:
                raise ValueError(
                    f"manual rules: {where}: map needs exactly one selector"
                )
            assignments = _parse_set(set_text, where)
            if not assignments or set_text.strip() in {"", "-"}:
                raise ValueError(f"manual rules: {where}: map needs a set column")
            rules.maps.append(
                {"match": selectors[0], "set": assignments, "reason": reason}
            )
        elif action == "drop":
            if len(selectors) != 1:
                raise ValueError(
                    f"manual rules: {where}: drop needs exactly one selector"
                )
            rules.drop.append({"match": selectors[0], "reason": reason})
        elif action in {"merge", "keep"}:
            if len(selectors) < 2:
                raise ValueError(
                    f"manual rules: {where}: {action} needs at least two selectors separated by ' | '"
                )
            target = rules.merge_groups if action == "merge" else rules.keep_split
            target.append({"entries": selectors, "reason": reason})
        else:
            raise ValueError(
                f"manual rules: {where}: unknown action {action!r} (map|drop|merge|keep)"
            )
    return rules


def _season_year(entry: dict[str, Any]) -> tuple[Any, Any]:
    season_data = entry.get("animeSeason")
    if isinstance(season_data, dict):
        return season_data.get("season"), season_data.get("year")
    return entry.get("season"), entry.get("year")


def selector_matches(selector: dict[str, Any], entry: dict[str, Any]) -> bool:
    """True when every field specified by *selector* equals the entry's."""
    season_value, year_value = _season_year(entry)
    for raw_key, expected in selector.items():
        key = resolve_platform_key(raw_key)
        if key == "title":
            if normalize_title_key(entry.get("title")) != normalize_title_key(expected):
                return False
        elif key == "type":
            if str(entry.get("type") or "").upper() != str(expected).upper():
                return False
        elif key == "season":
            if str(season_value or "").upper() != str(expected).upper():
                return False
        elif key == "year":
            try:
                if int(year_value) != int(expected):
                    return False
            except (TypeError, ValueError):
                return False
        else:
            actual = entry.get(key)
            if actual is None or str(actual) != str(expected):
                return False
    return True


def matches_any(selectors: list[dict[str, Any]], entry: dict[str, Any]) -> bool:
    return any(selector_matches(sel, entry) for sel in selectors)


def keep_split_blocks(rules: ManualRules, a: dict[str, Any], b: dict[str, Any]) -> bool:
    """True when a keep_split pair separates *a* and *b* (either orientation)."""
    for rule in rules.keep_split:
        sels = rule["entries"]
        if matches_any(sels, a) and matches_any(sels, b):
            # Same selector matching both sides is not a split pair.
            a_only = any(
                selector_matches(s, a) and not selector_matches(s, b) for s in sels
            )
            b_only = any(
                selector_matches(s, b) and not selector_matches(s, a) for s in sels
            )
            if a_only or b_only:
                return True
    return False
