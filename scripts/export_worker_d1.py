"""Generate a staged D1 import from the canonical AnimeAPI TSV."""

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

_MAX_D1_STATEMENT_BYTES = 100_000
_DEFAULT_MAX_STATEMENT_BYTES = 90_000

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.data_loader import _parse_cell
from api.models import row_to_entry


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def sha256_file(source: Path) -> str:
    """Return the SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with source.open("rb") as file_:
        for chunk in iter(lambda: file_.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def export_tsv(
    source: Path,
    output: Path,
    batch_size: int,
    max_statement_bytes: int = _DEFAULT_MAX_STATEMENT_BYTES,
) -> tuple[int, str]:
    """Write a staged D1 replacement seed plus its source fingerprint.

    Rows are flushed by both count and encoded statement size so a batch does
    not cross D1's SQL statement limit when individual rows are unusually
    long. The generated import records the source hash and row count in
    ``anime_data_sync_state`` after the staged swap succeeds.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be greater than zero")
    if not 1024 <= max_statement_bytes <= _MAX_D1_STATEMENT_BYTES:
        raise ValueError(
            "max_statement_bytes must be between 1024 and "
            f"{_MAX_D1_STATEMENT_BYTES}"
        )

    source_sha256 = sha256_file(source)
    row_count = 0
    with source.open("r", encoding="utf-8", newline="") as source_file:
        reader = csv.DictReader(source_file, delimiter="\t")
        columns = reader.fieldnames
        if not columns or "title" not in columns:
            raise ValueError(f"Invalid AnimeAPI TSV header in {source}")

        import_columns = ["row_index", "payload", *columns]
        column_sql = ", ".join(import_columns)
        insert_prefix = f"INSERT INTO anime_data_import ({column_sql}) VALUES\n"
        statement_overhead = len(insert_prefix.encode("utf-8")) + len(";\n")
        batch: list[str] = []
        batch_bytes = statement_overhead

        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("w", encoding="utf-8", newline="\n") as sql_file:
            sql_file.write("DROP TABLE IF EXISTS anime_data_import;\n")
            sql_file.write(
                "CREATE TABLE anime_data_import AS "
                "SELECT * FROM anime_data WHERE 0;\n"
            )

            for row_index, raw_row in enumerate(reader):
                row = {
                    column: _parse_cell(column, raw_row.get(column))
                    for column in columns
                }
                entry = row_to_entry(row).to_dict()
                payload = json.dumps(
                    entry, ensure_ascii=False, separators=(",", ":")
                )
                values = [row_index, payload, *(row[column] for column in columns)]
                row_sql = (
                    "(" + ",".join(_sql_literal(value) for value in values) + ")"
                )
                row_bytes = len(row_sql.encode("utf-8"))
                separator_bytes = len(",\n") if batch else 0

                if batch and (
                    len(batch) >= batch_size
                    or batch_bytes + separator_bytes + row_bytes
                    > max_statement_bytes
                ):
                    _write_batch(sql_file, insert_prefix, batch)
                    batch.clear()
                    batch_bytes = statement_overhead
                    separator_bytes = 0

                if statement_overhead + row_bytes > max_statement_bytes:
                    raise ValueError(
                        f"Row {row_index} alone exceeds the maximum D1 "
                        f"statement size ({max_statement_bytes} bytes)"
                    )

                batch.append(row_sql)
                batch_bytes += separator_bytes + row_bytes
                row_count += 1

            if batch:
                _write_batch(sql_file, insert_prefix, batch)

            sql_file.write("DELETE FROM anime_data;\n")
            sql_file.write(
                "INSERT INTO anime_data SELECT * FROM anime_data_import;\n"
            )
            sql_file.write("DROP TABLE anime_data_import;\n")
            sql_file.write(
                "INSERT INTO anime_data_sync_state "
                "(id, source_sha256, row_count, updated_at) VALUES "
                f"(1, {_sql_literal(source_sha256)}, {row_count}, CURRENT_TIMESTAMP) "
                "ON CONFLICT(id) DO UPDATE SET "
                "source_sha256 = excluded.source_sha256, "
                "row_count = excluded.row_count, "
                "updated_at = excluded.updated_at;\n"
            )

    return row_count, source_sha256


def _write_batch(sql_file: Any, insert_prefix: str, batch: list[str]) -> None:
    sql_file.write(insert_prefix + ",\n".join(batch) + ";\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, default=Path("api/animeapi.tsv"), help="Source TSV"
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="Generated SQL file destination"
    )
    parser.add_argument(
        "--batch-size", type=int, default=50, help="Maximum rows per INSERT statement"
    )
    parser.add_argument(
        "--max-statement-bytes",
        type=int,
        default=_DEFAULT_MAX_STATEMENT_BYTES,
        help="Maximum encoded size of one INSERT statement (default: %(default)s)",
    )
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be greater than zero")
    if not 1024 <= args.max_statement_bytes <= _MAX_D1_STATEMENT_BYTES:
        parser.error(
            f"--max-statement-bytes must be between 1024 and "
            f"{_MAX_D1_STATEMENT_BYTES}"
        )

    row_count, source_sha256 = export_tsv(
        args.source,
        args.output,
        args.batch_size,
        args.max_statement_bytes,
    )
    print(
        f"Exported {row_count:,} rows to {args.output} "
        f"({args.output.stat().st_size / 1024 / 1024:.1f} MiB); "
        f"sha256={source_sha256}"
    )


if __name__ == "__main__":
    main()
