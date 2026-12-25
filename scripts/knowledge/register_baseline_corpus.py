"""Check (--check/default) or safely register (--apply) the original 208 chunks."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.baseline_registration import register_baseline


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="Verify only; do not insert rows.")
    action.add_argument("--apply", action="store_true", help="Back up SQLite and register verified baseline.")
    parser.add_argument("--db", type=Path, help="Optional existing SQLite database path.")
    args = parser.parse_args()
    try:
        result = register_baseline(apply=args.apply, db_path=args.db)
    except Exception as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
