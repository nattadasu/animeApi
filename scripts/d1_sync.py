"""Incrementally sync D1 ``anime_data`` from the canonical TSV.

Full reseeds rewrite every row (38k x ~31 index writes > 1M). Instead,
diff base vs new TSV locally (zero D1 reads) and push only changed rows.

Identity: (title, occurrence). ``row_index`` is a frozen surrogate --
never renumbered; ``api/worker.py`` orders by ``title``, not ``row_index``.

Delta requires sync-state sha256 + row_count to match the base;
anything else falls back to a full reseed. An invalid *new* TSV is a
hard error, never a fallback.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from dataclasses import dataclass, fields
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from export_worker_d1 import _DEFAULT_MAX_STATEMENT_BYTES, _sql_literal, export_tsv

from api.data_loader import _parse_cell
from api.models import AnimeEntry, row_to_entry

_EXPECTED_COLUMNS = frozenset(f.name for f in fields(AnimeEntry))
_COLUMN_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_DB_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class _FallbackToFull(Exception):
    """Raised when a delta cannot be proven safe; caller falls back to full."""


@dataclass
class _Row:
    values: dict[str, object]

    @property
    def title(self) -> str:
        return str(self.values["title"])


def _payload(row: _Row) -> str:
    return json.dumps(
        row_to_entry(row.values).to_dict(), ensure_ascii=False, separators=(",", ":")
    )


def _parse_tsv_text(text: str, label: str = "TSV") -> tuple[list[str], list[_Row]]:
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    columns = reader.fieldnames
    if not columns:
        raise _FallbackToFull(f"{label}: missing header")
    if len(set(columns)) != len(columns):
        raise _FallbackToFull(f"{label}: duplicate column in header")
    bad = [c for c in columns if not _COLUMN_RE.match(c)]
    if bad:
        raise _FallbackToFull(f"{label}: invalid column name(s) {bad}")
    if "title" not in columns:
        raise _FallbackToFull(f"{label}: no title column")
    rows: list[_Row] = []
    for lineno, raw in enumerate(reader, start=2):
        if None in raw:  # DictReader restkey: extra cells
            raise _FallbackToFull(f"{label}: row {lineno} has too many cells")
        values = {column: _parse_cell(column, raw.get(column)) for column in columns}
        if not values["title"]:
            raise _FallbackToFull(f"{label}: empty title at row {lineno}")
        rows.append(_Row(values))
    return columns, rows


def _check_schema(columns: list[str], label: str) -> None:
    if set(columns) != _EXPECTED_COLUMNS:
        raise _FallbackToFull(
            f"{label}: columns do not match AnimeEntry schema "
            f"(missing={sorted(_EXPECTED_COLUMNS - set(columns))}, "
            f"extra={sorted(set(columns) - _EXPECTED_COLUMNS)}); "
            "a D1 migration is probably needed"
        )


def build_delta_sql(
    base_text: str,
    new_text: str,
    new_sha256: str,
    batch_size: int = 50,
    max_statement_bytes: int = _DEFAULT_MAX_STATEMENT_BYTES,
    base_row_count: int | None = None,
) -> tuple[str, dict[str, int]]:
    """Build delta SQL: deletes, updates, inserts, sync-state upsert last
    (so a partial failure leaves the old sha and the next run reseeds).

    By title: unique titles set only changed columns; duplicated titles
    overwrite every column, since D1 occurrence order may have drifted
    from file order after appends (multiset stays correct regardless).
    """
    if batch_size < 1:
        raise ValueError("batch_size must be greater than zero")
    if not 1024 <= max_statement_bytes <= 100_000:
        raise ValueError("max_statement_bytes must be between 1024 and 100000")
    base_columns, old_rows = _parse_tsv_text(base_text, "base")
    new_columns, new_rows = _parse_tsv_text(new_text, "new")
    _check_schema(base_columns, "base")
    _check_schema(new_columns, "new")
    if base_row_count is not None and len(old_rows) != base_row_count:
        raise _FallbackToFull(
            f"base row count {len(old_rows)} != sync_state row_count {base_row_count}"
        )
    columns = new_columns

    def group_by_title(rows: list[_Row]) -> dict[str, list[int]]:
        grouped: dict[str, list[int]] = defaultdict(list)
        for idx, row in enumerate(rows):
            grouped[row.title].append(idx)
        return grouped

    old_groups = group_by_title(old_rows)
    new_groups = group_by_title(new_rows)

    # Pair occurrences in file order; tail excess = delete/insert.
    pairs: list[tuple[int, int, int]] = []
    deletes: dict[str, int] = {}
    inserts: list[int] = []
    for title in old_groups.keys() | new_groups.keys():
        old_idxs = old_groups.get(title, [])
        new_idxs = new_groups.get(title, [])
        for occurrence, (old_idx, new_idx) in enumerate(zip(old_idxs, new_idxs)):
            pairs.append((old_idx, new_idx, occurrence))
        if len(old_idxs) > len(new_idxs):
            deletes[title] = len(old_idxs) - len(new_idxs)
        inserts.extend(new_idxs[len(old_idxs) :])
    inserts.sort()

    deleted_total = sum(deletes.values())
    if len(new_rows) > 1000 and len(inserts) + deleted_total > len(new_rows) // 2:
        # Mass churn costs more as delete+insert than a full reseed.
        # Scale-gated so small tables (tests) are not blocked.
        raise _FallbackToFull(
            f"mass churn (+{len(inserts)} added, -{deleted_total} deleted "
            f"of {len(new_rows):,} rows)"
        )

    lines: list[str] = []
    stats = {"added": len(inserts), "changed": 0, "deleted": deleted_total}

    def append(statement: str) -> None:
        if len(statement.encode("utf-8")) > max_statement_bytes:
            raise _FallbackToFull("single statement exceeds size limit")
        lines.append(statement)

    # Deletes: excess = tail of each title group.
    for title, excess in deletes.items():
        literal = _sql_literal(title)
        if len(old_groups[title]) == 1:
            append(f"DELETE FROM anime_data WHERE title = {literal};")
        else:
            append(
                "DELETE FROM anime_data WHERE row_index IN ("
                f"SELECT row_index FROM anime_data WHERE title = {literal} "
                f"ORDER BY row_index DESC LIMIT {excess});"
            )

    for old_idx, new_idx, occurrence in pairs:
        old, new = old_rows[old_idx], new_rows[new_idx]
        changed = [c for c in columns if old.values[c] != new.values[c]]
        if not changed:
            continue
        stats["changed"] += 1
        assignments = [f"payload = {_sql_literal(_payload(new))}"]
        if len(old_groups[new.title]) == 1:
            assignments += [f"{c} = {_sql_literal(new.values[c])}" for c in changed]
            where = f"title = {_sql_literal(new.title)}"
        else:
            assignments += [f"{c} = {_sql_literal(new.values[c])}" for c in columns]
            where = (
                "row_index = (SELECT row_index FROM anime_data "
                f"WHERE title = {_sql_literal(new.title)} "
                f"ORDER BY row_index LIMIT 1 OFFSET {occurrence})"
            )
        append(f"UPDATE anime_data SET {', '.join(assignments)} WHERE {where};")

    # Inserts omit row_index: SQLite auto-assigns max+1.
    if inserts:
        column_sql = ", ".join(["payload", *columns])
        insert_prefix = f"INSERT INTO anime_data ({column_sql}) VALUES\n"
        overhead = len(insert_prefix.encode("utf-8")) + len(";\n")
        batch: list[str] = []
        batch_bytes = overhead

        def flush() -> None:
            if batch:
                lines.append(insert_prefix + ",\n".join(batch) + ";")
                batch.clear()

        for new_idx in inserts:
            new = new_rows[new_idx]
            values = [_payload(new), *(new.values[c] for c in columns)]
            row_sql = "(" + ",".join(_sql_literal(v) for v in values) + ")"
            row_bytes = len(row_sql.encode("utf-8"))
            if overhead + row_bytes > max_statement_bytes:
                raise _FallbackToFull("insert row exceeds statement size limit")
            if batch and (
                len(batch) >= batch_size
                or batch_bytes + len(",\n") + row_bytes > max_statement_bytes
            ):
                flush()
                batch_bytes = overhead
            batch.append(row_sql)
            batch_bytes += (len(",\n") if len(batch) > 1 else 0) + row_bytes
        flush()

    # Sync-state upsert last.
    append(
        "INSERT INTO anime_data_sync_state "
        "(id, source_sha256, row_count, updated_at) VALUES "
        f"(1, {_sql_literal(new_sha256)}, {len(new_rows)}, CURRENT_TIMESTAMP) "
        "ON CONFLICT(id) DO UPDATE SET "
        "source_sha256 = excluded.source_sha256, "
        "row_count = excluded.row_count, "
        "updated_at = excluded.updated_at;"
    )
    return "\n".join(lines) + "\n", stats


def _read_base(spec: str) -> bytes | None:
    if spec.startswith("-"):
        return None
    path = Path(spec)
    if path.is_file():
        try:
            return path.read_bytes()
        except OSError:
            return None
    if ":" in spec:
        result = subprocess.run(
            ["git", "--no-pager", "show", spec], capture_output=True, check=False
        )
        if result.returncode == 0:
            return result.stdout
    return None


def _wrangler_base(db: str, remote: bool) -> list[str]:
    cmd = ["uv", "run", "pywrangler", "d1", "execute", db]
    cmd += ["--remote"] if remote else ["--local"]
    return cmd


def _query_state(db: str, remote: bool) -> dict[str, object] | None:
    """Return the sync_state row (1 read row), or None if unavailable/empty."""
    try:
        result = subprocess.run(
            _wrangler_base(db, remote)
            + [
                "--json",
                "--command",
                "SELECT source_sha256, row_count FROM anime_data_sync_state WHERE id = 1;",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        print(
            f"d1_sync: state query failed ({exc}); assuming empty D1.", file=sys.stderr
        )
        return None
    if result.returncode != 0:
        print(
            "d1_sync: state query failed (assuming empty D1): "
            + (result.stderr.strip().splitlines() or [""])[-1],
            file=sys.stderr,
        )
        return None
    start = result.stdout.find("[")
    if start < 0:
        return None
    try:
        payload = json.loads(result.stdout[start:])
        rows = payload[0]["results"]
    except (json.JSONDecodeError, IndexError, KeyError, TypeError):
        return None
    return rows[0] if rows else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("database/animeapi.tsv"))
    parser.add_argument(
        "--base",
        default="HEAD:database/animeapi.tsv",
        help="Previous TSV: file path or git ref:path (delta baseline)",
    )
    parser.add_argument("--db", default="ANIMEAPI_DB")
    location = parser.add_mutually_exclusive_group()
    location.add_argument("--remote", action="store_true", help="Remote D1 (default)")
    location.add_argument("--local", action="store_true", help="Local D1 state")
    parser.add_argument("--force", action="store_true", help="Full reseed")
    parser.add_argument(
        "--dry-run", action="store_true", help="Generate SQL only; touch no database"
    )
    parser.add_argument("--output", type=Path, help="SQL output path (dry-run/temp)")
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument(
        "--max-statement-bytes", type=int, default=_DEFAULT_MAX_STATEMENT_BYTES
    )
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be greater than zero")
    if not 1024 <= args.max_statement_bytes <= 100_000:
        parser.error("--max-statement-bytes must be between 1024 and 100000")
    if not _DB_RE.match(args.db):
        parser.error(f"invalid --db name: {args.db!r}")
    remote = not args.local

    try:
        new_bytes = args.source.read_bytes()
        new_text = new_bytes.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"d1_sync: cannot read source TSV: {exc}", file=sys.stderr)
        return 2
    new_sha256 = hashlib.sha256(new_bytes).hexdigest()
    try:
        new_columns, new_rows = _parse_tsv_text(new_text, "new")
        _check_schema(new_columns, "new")
    except _FallbackToFull as exc:
        print(
            f"d1_sync: invalid source TSV ({exc}); refusing to sync.", file=sys.stderr
        )
        return 2
    expected_rows = len(new_rows)

    state: dict[str, object] | None = None
    state_sha: str | None = None
    state_row_count: int | None = None
    if not args.dry_run:
        if shutil.which("uv") is None:
            print(
                "d1_sync: uv not found on PATH (needed for pywrangler).",
                file=sys.stderr,
            )
            return 2
        if remote and not (
            os.environ.get("CLOUDFLARE_API_TOKEN")
            and os.environ.get("CLOUDFLARE_ACCOUNT_ID")
        ):
            print(
                "d1_sync: CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID "
                "must be set for --remote.",
                file=sys.stderr,
            )
            return 2
        state = _query_state(args.db, remote)
        if state:
            state_sha = str(state.get("source_sha256") or "") or None
            try:
                state_row_count = int(state["row_count"])  # type: ignore[arg-type]
            except (KeyError, TypeError, ValueError):
                state_row_count = None
        if not args.force and state_sha == new_sha256:
            print(f"d1_sync: D1 already matches TSV sha256={new_sha256}; skipping.")
            return 0

    mode = "full"
    stats: dict[str, int] | None = None
    delta_sql: str | None = None
    if not args.force:
        base_bytes = _read_base(args.base)
        base_sha = (
            hashlib.sha256(base_bytes).hexdigest() if base_bytes is not None else None
        )
        eligible = (
            (base_sha == state_sha) if not args.dry_run else base_bytes is not None
        )
        if eligible and base_bytes is not None:
            try:
                delta_sql, stats = build_delta_sql(
                    base_bytes.decode("utf-8"),
                    new_text,
                    new_sha256,
                    args.batch_size,
                    args.max_statement_bytes,
                    base_row_count=state_row_count,
                )
                mode = "delta"
            except (_FallbackToFull, UnicodeDecodeError) as exc:
                print(f"d1_sync: delta unavailable ({exc}); falling back to full.")
        elif not args.dry_run:
            print(
                f"d1_sync: D1 sha256={state_sha} != base sha256={base_sha}; full reseed."
            )

    tmp_path: Path | None = None
    try:
        if args.output is not None:
            output_path = args.output
            output_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            with tempfile.NamedTemporaryFile(suffix=".sql", delete=False) as handle:
                tmp_path = Path(handle.name)
            output_path = tmp_path

        if mode == "delta":
            assert delta_sql is not None and stats is not None
            output_path.write_text(delta_sql, encoding="utf-8")
            print(
                f"d1_sync: delta mode (+{stats['added']} added, "
                f"~{stats['changed']} changed, -{stats['deleted']} deleted; "
                f"target {expected_rows:,} rows, sha256={new_sha256})"
            )
        else:
            try:
                row_count, _ = export_tsv(
                    args.source, output_path, args.batch_size, args.max_statement_bytes
                )
            except (ValueError, OSError) as exc:
                print(f"d1_sync: full export failed: {exc}", file=sys.stderr)
                return 1
            print(f"d1_sync: full mode ({row_count:,} rows, sha256={new_sha256})")

        if args.dry_run:
            print(f"d1_sync: dry-run SQL written to {output_path}")
            tmp_path = None  # keep the generated file for inspection
            return 0

        result = subprocess.run(
            _wrangler_base(args.db, remote) + ["--file", str(output_path), "--yes"],
            check=False,
        )
        if result.returncode != 0:
            print("d1_sync: wrangler execute failed.", file=sys.stderr)
            return 1

        verified = _query_state(args.db, remote)
        try:
            verified_count = int(verified["row_count"]) if verified else None  # type: ignore[arg-type]
        except (KeyError, TypeError, ValueError):
            verified_count = None
        if (
            verified is None
            or str(verified.get("source_sha256")) != new_sha256
            or verified_count != expected_rows
        ):
            print(
                f"d1_sync: verification failed (expected sha256={new_sha256} "
                f"rows={expected_rows}; got {verified}).",
                file=sys.stderr,
            )
            return 1
        print(f"d1_sync: verified {expected_rows:,} rows in D1 ({mode} mode).")
        return 0
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
