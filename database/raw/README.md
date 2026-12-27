# Raw Database

This folder holds the raw provider dumps used to build AnimeAPI, plus `manual_rules.txt` for manual fixes when automation merges entries wrong, misses an ID, or keeps unwanted entries.

- [Quick start](#quick-start)
- [Actions](#actions)
- [Writing a match](#writing-a-match)
- [Writing `set`](#writing-set)
- [Quoting and DSL quirks](#quoting-and-dsl-quirks)
- [Examples](#examples)
- [How rules are applied](#how-rules-are-applied)
- [Platform keys and aliases](#platform-keys-and-aliases)
- [Licensing](#licensing)

## Quick start

Found two entries that should be one, a wrong ID, or an entry that needs to be removed? Add a rule to `manual_rules.txt`.

Each rule is one line with four columns separated by **real tabs** (`\t`), not spaces:

| Column | What to write |
| --- | --- |
| `action` | `map`, `drop`, `merge`, or `keep` (case-insensitive) |
| `match` | Which entry (or entries) you mean |
| `set` | New field values (only used by `map`) |
| `reason` | Plain-text note explaining why the rule exists |

The first non-blank, non-comment line must be this exact header (case-sensitive):

```tsv
action	match	set	reason
```

Then add your rule below it. For example, this gives an AniDB ID to the entry with MyAnimeList ID `11031`:

```tsv
map	mal=11031	anidb=8551	Vampire Pink OVA needs AniDB
```

Blank lines and comment lines (`#`, with optional leading whitespace) are ignored.

> [!TIP]
>
> Check that your editor does not convert tabs into spaces, or the loader will reject the row.
> Although we have `.editorconfig` set up for this repo, not all editor may understand it
> natively and requires additional add-on!

## Actions

| Action | What it does | Matches needed | `set` |
| --- | --- | --- | --- |
| `map` | Fix or clear fields on matching entries | Exactly one | Required |
| `drop` | Delete matching entries | Exactly one | Ignored |
| `merge` | Force the matched entries into one | Two or more | Ignored |
| `keep` | Never merge entries matched by different selectors in this group | Two or more | Ignored |

When `set` is ignored, write `-` or leave the column empty. If you leave it empty and include a `reason`, keep **both tabs** around it so `reason` stays in the fourth column.

## Writing a match

A match (selector) is one or more `key=value` pairs joined by `;`. An entry must satisfy **all** of them:

```text
title=Vampire;anidb=14803
```

`merge` and `keep` take two or more selectors separated by `|` (spaces around `|` are optional, though ` | ` is preferred for readability):

```text
title=Vampire;anidb=14803 | title=Vampire;myanimelist=11031
```

| Key | How it is compared |
| --- | --- |
| `title` | Normalized key (see below) |
| `type` | Case-insensitive |
| `season` | Case-insensitive (reads `animeSeason.season` if present, else top-level `season`) |
| `year` | Integer (must match `-?\d+`; reads `animeSeason.year` if present, else top-level `year`) |
| Provider field | Exact string comparison (e.g., `anidb`, `mal`, `kaize_id`) |

Keys are case-insensitive and resolved through [platform aliases](#platform-keys-and-aliases). Each canonical key can only appear once per selector—writing `mal=1;myanimelist=1` is rejected as a duplicate key.

### Prefer IDs over titles

IDs point to exactly what you mean. Title matching can hit more entries than you expect, which is especially risky with `drop`.

When matching by `title`, the parser applies NFKD normalization and builds a key that:

1. Drops non-ASCII characters (including accents and non-Latin scripts).
2. Lowercases the text.
3. Replaces every `ou` with `o` and every `uu` with `u`.
4. Strips spaces and punctuation.

> [!WARNING]
>
> If a title mixes non-Latin characters with **any** ASCII letters or digits, the non-Latin characters are dropped during normalization. Two different Japanese titles that both end in `2` will both normalize to `2` and match each other. Purely non-Latin titles with zero ASCII letters/digits fall back to raw casefolding (spaces and punctuation are **not** stripped). Always prefer IDs for these.

## Writing `set`

`set` is only parsed for `map` rules (a blank value or `-` is rejected on `map`). It uses the same `field=value` syntax joined by `;`:

```text
kaize=android-girl;kaize_id=
```

- An empty value (like `kaize_id=` above) clears the field to `null`.
- Values matching `-?\d+` are converted to integers (note: leading zeros such as `007` become `7`). Everything else is saved as text.
- Each canonical field can only appear once per `set` column.

## Quoting and DSL quirks

`manual_rules.txt` is **not** standard RFC TSV/CSV or strict Bash. It uses a **two-layer custom format**:

- **Outer layer (loose tab-delimited columns):** Lines are split on literal `\t` characters (`line.split("\t")`). Quotes do **not** protect a tab—a tab always starts a new column. Surrounding whitespace in each cell is stripped, short rows are padded with `""`, and extra tabs past column 4 are rejoined back into `reason` with `\t`.
- **Inner layer (shell-like DSL):** Inside `match` (and `set` for `map`), `;`, `|`, and `=` are structural separators outside quotes. `reason` is plain text and never parsed by the DSL.

Quote any value containing spaces or any of these characters: `;` `|` `=` `'` `"` `\`.

```text
title="Some CM";type=SPECIAL
title="Kino's Journey"
```

- **Double quotes (`"..."`):** Accept `\n`, `\t`, `\r`, `\\`, `\"`, and `\'`. Any other escape sequence raises an error. Because Unicode control characters (category `C`) are rejected *after* trimming whitespace, `\n`, `\t`, and `\r` fail inside a value and only pass if stripped at the edges.
- **Single quotes (`'...'`):** Almost literal—unlike strict Bash/POSIX, `\'` and `\\` still act as escapes inside single quotes.
- **Outside quotes:** `\` escapes the immediately following character literally (so `title=Kino\ Journey` works, though quoting is easier to read). A trailing `\` raises an error.

## Examples

Copy these directly—columns are separated by real tabs:

```tsv
action	match	set	reason
map	mal=11031	anidb=8551	Vampire Pink OVA needs AniDB
map	title="Android Girl feat. Hatsune Miku"	kaize=android-girl;kaize_id=	Set slug and clear kaize_id
drop	title="Some CM";type=SPECIAL	-	duplicate CM
merge	title="Tanuki to Kitsune (2026)";type=TV | title="Tanuki to Kitsune (2026)";type=ONA	-	Same Fall 2026 work split by distribution type
keep	title=Vampire;anidb=14803 | title=Vampire;myanimelist=11031	-	1968 TV vs 2011 OVA are different works
```

## How rules are applied

Rules are loaded and applied once during the dedupe stage (`generator/dumper.py`) after automatic linking:

1. `map` rules
2. `drop` rules
3. `merge` rules
4. Automatic merging (respecting `keep` rules)

A missing `manual_rules.txt` silently loads zero rules. Invalid rules stop the build with an error naming the file and line (header errors report the file path without a line number). Common causes:

- Spaces used instead of tabs
- Invalid or differently cased header row
- An unquoted value with spaces, or an unterminated quote / trailing backslash
- An unknown or duplicate key (including aliases that resolve to the same canonical key)
- A non-numeric `year` value
- `merge` or `keep` with fewer than two selectors, or `map` with a missing/`-` `set` column

## Platform keys and aliases

Keys are case-insensitive and accept the same aliases as API lookups:

| Key | Aliases |
| --- | --- |
| `anidb` | `ad`, `adb`, `anidb.net` |
| `anilist` | `al`, `anilist.co` |
| `animenewsnetwork` | `an`, `ann`, `animenewsnetwork.com` |
| `animeplanet` | `ap`, `anime-planet`, `anime-planet.com`, `animeplanet.com` |
| `anisearch` | `as`, `anisearch.de`, `anisearch.com` |
| `annict` | `ac`, `act`, `anc`, `annict.com` |
| `hikka` | `hk`, `hka`, `hikka.io` |
| `imdb` | `im`, `imdb.com` |
| `kaize` | `kz`, `kaize.io` |
| `kitsu` | `kt`, `kts`, `kitsu.app`, `kitsu.io` |
| `livechart` | `lc`, `livechart.me` |
| `myanimelist` | `ma`, `mal`, `myanimelist.net` |
| `nautiljon` | `nj`, `ntj`, `nautiljon.com` |
| `notify` | `nf`, `ntf`, `ntm`, `notifymoe`, `notify.moe` |
| `otakotaku` | `oo`, `otakotaku.com` |
| `shikimori` | `sh`, `shk`, `shiki`, `shiki.one`, `shikimori.io` |
| `shoboi` | `sb`, `shb`, `syb`, `syoboi`, `shobocal`, `syobocal` |
| `silveryasha` | `sy`, `dbti`, `db.silveryasha.id` |
| `simkl` | `sm`, `smk`, `simkl.com`, `animecountdown`, `animecountdown.com` |
| `themoviedb` | `tm`, `tmdb`, `tmdb.org`, `themoviedb.org` |
| `thetvdb` | `tv`, `tvdb`, `thetvdb.com`, `tvtime` |
| `trakt` | `tr`, `trk`, `trakt.tv` |

These sub-fields have no alias, so write them in full:

`kaize_id`, `letterboxd_lid`, `letterboxd_slug`, `letterboxd_uid`, `nautiljon_id`, `themoviedb_season_id`, `themoviedb_type`, `thetvdb_season_id`, `trakt_may_invalid`, `trakt_season`, `trakt_season_id`, `trakt_slug`, `trakt_type`.

## Licensing

Files in this folder keep the licenses of their respective sources. Check with the maintainers of each dataset before redistributing them.

Exceptions:

- **CC0-1.0** ([Creative Commons Zero 1.0 Universal][cc0]): `kaize.json`, `nautiljon.json`, `otakotaku.json`, `silveryasha.json`
- **MIT:** `manual_rules.txt`

[cc0]: https://creativecommons.org/publicdomain/zero/1.0/legalcode
