"""EU4-first priority merging; the last supplied mod has the highest priority."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from .build import merge
from .model import Config
from .sources import BuildError


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eu4merge", description=__doc__)
    parser.add_argument("mods", nargs="+", type=Path, help="mod directories/.mod descriptors, lowest -> highest")
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--name", default="Unified EU4 Mods")
    parser.add_argument("--supported-version", default="1.37.*")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--strict-parse", action="store_true")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--mode", choices=("priority", "check"), default="priority")
    parser.add_argument("--ignore-id-case", action="store_true",
        help="compare user-defined IDs without case distinctions")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = create_parser().parse_args(argv)
    config = Config(**vars(args))
    try:
        plan = merge(config)
    except (BuildError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    summary = plan.summary()
    print(f"{summary['mods']} mods; {summary['output_files']} files; "
          f"{summary['indexed_definitions']} definitions; {summary['resolutions']} priority decisions.")
    for issue in plan.issues[:20]:
        print(f"[{issue.severity}] {issue.code}: {issue.message}")
    if len(plan.issues) > 20:
        print("Additional diagnostics are available through --report.")
    if not plan.ok:
        print("Unresolved errors: no mod output was written.")
        return 1
    print("Dry run: no mod written." if config.dry_run else f"Output written to {config.output}")
    return 0
