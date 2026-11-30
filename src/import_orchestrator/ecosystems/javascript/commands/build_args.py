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
import os
import sys

from import_orchestrator.ecosystems.javascript import config
from import_orchestrator.ecosystems.javascript.ecosystem import JavaScriptEcosystem


def add_build_args(parser: argparse.ArgumentParser, ecosystem: JavaScriptEcosystem) -> None:
    """Attach shared javascript build CLI flags."""
    ecosystem.add_target_argument(parser)
    parser.add_argument(
        "--source-git-url",
        default=os.environ.get("LIGHTWELL_JAVASCRIPT_SOURCE_GIT_URL", config.DEFAULT_SOURCE_GIT_URL),
        help="Recipe monorepo URL (default: calunga-javascript build-configs)",
    )
    parser.add_argument(
        "--source-revision",
        default=os.environ.get("LIGHTWELL_JAVASCRIPT_SOURCE_REVISION", config.DEFAULT_SOURCE_REVISION),
        help="Recipe monorepo git revision (default: main)",
    )
    parser.add_argument(
        "--builder-image",
        default=os.environ.get("LIGHTWELL_JAVASCRIPT_BUILDER_IMAGE", config.DEFAULT_BUILDER_IMAGE),
        help="Pinned npm-builder image reference",
    )
    parser.add_argument(
        "--task-build-npm-package-bundle",
        default=os.environ.get(
            "LIGHTWELL_JAVASCRIPT_TASK_BUILD_BUNDLE",
            config.DEFAULT_TASK_BUILD_NPM_PACKAGE_BUNDLE,
        ),
        help="Tekton bundle for build-npm-package-oci-ta",
    )
    parser.add_argument(
        "--task-assess-npm-compliance-bundle",
        default=os.environ.get("LIGHTWELL_JAVASCRIPT_TASK_ASSESS_BUNDLE") or None,
        help=(
            "Tekton bundle for assess-npm-compliance-oci-ta "
            "(default: pinned catalog digest when the target includes assess; "
            "or LIGHTWELL_JAVASCRIPT_TASK_ASSESS_BUNDLE)"
        ),
    )
    parser.add_argument(
        "--tl-npm-registry-url",
        default=os.environ.get("LIGHTWELL_JAVASCRIPT_TL_NPM_REGISTRY_URL") or None,
        help=(
            "TL npm registry URL for assess-npm-compliance "
            "(default: from --target; or LIGHTWELL_JAVASCRIPT_TL_NPM_REGISTRY_URL)"
        ),
    )
    parser.add_argument(
        "--pulp-read-secret-name",
        default=os.environ.get("LIGHTWELL_JAVASCRIPT_PULP_READ_SECRET_NAME") or None,
        help=(
            "K8s Secret name with Pulp read basic-auth for TL registry "
            "(default: lightwell-pulp-read-secret when the target includes assess; "
            "or LIGHTWELL_JAVASCRIPT_PULP_READ_SECRET_NAME)"
        ),
    )
    suffix_targets = ", ".join(
        name for name, target in ecosystem.targets.items() if target.allow_publish_version_suffix
    )
    parser.add_argument(
        "--sbom-repository-url",
        default=os.environ.get("LIGHTWELL_JAVASCRIPT_SBOM_REPOSITORY_URL") or None,
        help=(
            "CycloneDX purl repository_url "
            "(default: the target's npm content URL; "
            "or LIGHTWELL_JAVASCRIPT_SBOM_REPOSITORY_URL)"
        ),
    )
    parser.add_argument(
        "--publish-version-suffix",
        default=None,
        metavar="SUFFIX",
        help=(
            "Have the recipes publish <version>-SUFFIX instead of <version> (e.g. lwci.0), "
            f"to exercise re-versioning without editing the manifest. Allowed targets: {suffix_targets or 'none'}."
        ),
    )


def check_build_args(args: argparse.Namespace) -> bool:
    """Reject build flag combinations argparse cannot express; print the error to stderr."""
    suffix = getattr(args, "publish_version_suffix", None)
    ecosystem: JavaScriptEcosystem = args.ecosystem
    target = getattr(args, "target", ecosystem.default_target)
    cfg = ecosystem.targets[target]
    if suffix and not cfg.allow_publish_version_suffix:
        allowed = ", ".join(t for t, c in ecosystem.targets.items() if c.allow_publish_version_suffix)
        print(
            f"ERROR: --publish-version-suffix is not allowed for target {target} (allowed: {allowed})",
            file=sys.stderr,
        )
        return False
    if not cfg.include_assess:
        forbidden = [
            flag
            for flag, attr in (
                ("--tl-npm-registry-url", "tl_npm_registry_url"),
                ("--pulp-read-secret-name", "pulp_read_secret_name"),
                ("--task-assess-npm-compliance-bundle", "task_assess_npm_compliance_bundle"),
            )
            if getattr(args, attr, None)
        ]
        if forbidden:
            print(
                f"ERROR: {', '.join(forbidden)} not allowed for target {target} "
                "(that target omits assess; unset the flags/env or use a validated target)",
                file=sys.stderr,
            )
            return False
    return True
