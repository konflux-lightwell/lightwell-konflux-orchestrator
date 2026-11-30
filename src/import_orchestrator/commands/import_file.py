"""
Copyright (C) 2026 Lightwell

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

         http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from import_orchestrator.database import WorkflowDatabase, warn_if_legacy_database
from import_orchestrator.ecosystems.base import Ecosystem
from import_orchestrator.engine import Ingest


def register(subparsers: argparse._SubParsersAction, ecosystem: Ecosystem) -> None:
    """Register the 'import-file' subcommand with the given subparsers."""
    parser = subparsers.add_parser(
        "import-file",
        help="Import OCI references from a text file into the database",
        description="Import OCI references from a text file into the database",
    )

    parser.add_argument(
        "file",
        type=Path,
        help="Path to a text file containing OCI references (one per line)",
    )

    parser.set_defaults(func=run, ecosystem=ecosystem)


def run(args: argparse.Namespace) -> int:
    """Execute the import-file subcommand."""
    if not args.file.exists():
        print(f"ERROR: file not found: {args.file}", file=sys.stderr)
        return 2

    lines = args.file.read_text().splitlines()

    eco = args.ecosystem
    with WorkflowDatabase(args.db, args.cluster) as db:
        warn_if_legacy_database(db)
        ingest = Ingest(db, build_identity=lambda ref: eco.request_identity(ref, args))
        result = ingest.from_lines(lines)

    _print_summary(result)
    return 0


def _print_summary(result) -> None:
    """Print a human-readable summary of the import results to stderr."""
    if result.total == 0:
        print("No OCI references found in file", file=sys.stderr)
    elif result.newly_added == 0:
        print(
            f"Read {result.total} OCI reference(s) from file, all already in database",
            file=sys.stderr,
        )
    elif result.newly_added == result.total:
        print(f"Added {result.newly_added} new OCI reference(s) to database", file=sys.stderr)
    else:
        print(
            f"Read {result.total} OCI reference(s) from file: {result.newly_added} new, {result.duplicates} already in database",  # noqa: E501
            file=sys.stderr,
        )
