#!/usr/bin/env python3
# SPDX-License-Identifier: MIT

"""
Validate database/raw/manual_rules.txt (the manual dedupe overrider).

Parses the ruleset with the same loader the generator uses, so syntax,
selector, quoting, and key errors fail before they reach a build.
An optional path argument validates a different file.

Usage:
    python3 scripts/validate_manual_rules.py [path]
    task validate:manual-rules
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "generator"))

from manual_rules import DEFAULT_RULES_PATH, load_manual_rules


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(DEFAULT_RULES_PATH)
    if not path.exists():
        print(f"error: {path} not found", file=sys.stderr)
        return 1
    try:
        rules = load_manual_rules(path)
    except (ValueError, TypeError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1

    print(
        f"{path}: OK "
        f"(maps={len(rules.maps)}, drops={len(rules.drop)}, "
        f"merges={len(rules.merge_groups)}, keeps={len(rules.keep_split)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
