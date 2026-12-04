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
import textwrap
from pathlib import Path

from import_orchestrator.clusters import CLUSTERS, DEFAULT_CLUSTER
from import_orchestrator.database import ClusterDatabaseError, reset_cluster_db
from import_orchestrator.ecosystems import ECOSYSTEMS


def _cluster_parser(cluster: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="orchestrator", add_help=False, allow_abbrev=False)
    parser.add_argument("--cluster", choices=CLUSTERS, default=cluster, help="Konflux cluster (default: %(default)s)")
    return parser


class _ClusterParser(argparse.ArgumentParser):
    """Parse ecosystem commands with the target definitions for this invocation."""

    def parse_args(self, args=None, namespace=None):
        selector = _cluster_parser(self.get_default("cluster"))
        selected, _ = selector.parse_known_args(args)
        if selected.cluster != self.get_default("cluster"):
            return make_parser(selected.cluster).parse_args(args, namespace)
        return super().parse_args(args, namespace)


def make_parser(cluster: str = DEFAULT_CLUSTER) -> argparse.ArgumentParser:
    """Build the top-level argument parser with one subparser per ecosystem."""
    parser = _ClusterParser(
        prog="orchestrator",
        parents=[_cluster_parser(cluster)],
        allow_abbrev=False,
        description="Orchestrate Konflux PipelineRuns across ecosystems",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent(
            """
        Environment Variables:
          KONFLUX_TOKEN or KUBECONFIG  Required for cluster auth
          LIGHTWELL_ARTIFACT_TYPE   Java target (see java run --help for cluster-specific choices)
          LIGHTWELL_ENABLE_RECONCILIATION   Opt in to cluster reconciliation (default: off; --enable-reconciliation)
          TEKTON_PIPELINE_DIR   Path to the pipeline definitions (defaults to {repo_root}/tekton)

        Examples:
          # Import OCI references from a text file
          orchestrator java import-file refs.txt

          # Import OCI references from a consolidated build manifest
          orchestrator java import-manifest consolidated.yaml

          # Orchestrate imports (up to 10 parallel)
          orchestrator java orchestrate --max-parallel 10

          # Trigger a single PNC import PipelineRun
          orchestrator java trigger 'quay.io/example/image:tag@sha256:abc123...'

          # Full workflow
          orchestrator java import-file refs.txt && orchestrator java orchestrate
        """
        ),
    )

    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="SQLite database path (default: per-ecosystem)",
    )

    parser.add_argument(
        "--reset",
        action="store_true",
        help="Clear workflow history for the selected cluster before running",
    )

    subparsers = parser.add_subparsers(dest="ecosystem_name", parser_class=argparse.ArgumentParser)
    for ecosystem in ECOSYSTEMS:
        if cluster in ecosystem.clusters:
            ecosystem(cluster).register_cli(subparsers)

    return parser


def _handle_reset(args: argparse.Namespace) -> None:
    """Clear workflow history for the selected cluster."""
    if args.reset and reset_cluster_db(args.db, args.cluster):
        print(f"Reset workflow history for {args.cluster} in {args.db}", file=sys.stderr)


def main() -> int:
    """CLI entry point."""
    args = make_parser().parse_args()

    if getattr(args, "ecosystem_name", None) is None:
        make_parser(args.cluster).print_help(sys.stderr)
        return 2

    if getattr(args, "func", None) is None:
        # Ecosystem chosen but no command given.
        args._ecosystem_parser.print_help(sys.stderr)
        return 2

    if getattr(args, "print_resources", False) and args.cluster != "stone-prod-p01":
        make_parser(args.cluster).error("--print-resources currently supports only stone-prod-p01")
    if hasattr(args, "release_plan"):
        name = getattr(args, "artifact_type", None) or getattr(args, "target", None)
        target = args.ecosystem.targets.get(name)
        if target is not None:
            if args.release_plan is None:
                args.release_plan = target.release_plan or None
            args.preserve_snapshot = target.preserve_snapshot

    # Record whether the user supplied --db before we fill in the default, so
    # commands like 'run' can distinguish an explicit persistent database from
    # the implicit per-ecosystem default.
    args.db_explicit = args.db is not None
    if args.db is None:
        args.db = Path(args.ecosystem.default_db_path)

    try:
        _handle_reset(args)
        return args.func(args)
    except ClusterDatabaseError as exc:
        print(f"orchestrator: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
