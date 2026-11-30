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

from import_orchestrator.clusters import DEFAULT_CLUSTER
from import_orchestrator.ecosystems.base import build_request_identity
from import_orchestrator.ecosystems.javascript import config
from import_orchestrator.ecosystems.javascript.pipelinerun import build_pipelinerun_manifest, parse_ref
from import_orchestrator.ecosystems.targets import TargetedEcosystem
from import_orchestrator.engine.errors import TriggerError
from import_orchestrator.engine.pipeline_loader import load_pipeline


class JavaScriptEcosystem(TargetedEcosystem[config.JavaScriptTarget]):
    """JavaScript npm factory builds (validated + remediated stage targets)."""

    name = "javascript"
    default_db_path = config.JAVASCRIPT_DEFAULT_DB_PATH
    clusters = config.CLUSTERS
    target_env = "LIGHTWELL_JAVASCRIPT_TARGET"

    def __init__(self, cluster: str = DEFAULT_CLUSTER) -> None:
        super().__init__(cluster)
        self.pipelinerun_prefix = self.targets[self.default_target].pipelinerun_prefix

    def pipelinerun_prefix_for(self, args: argparse.Namespace) -> str:
        """Return the PipelineRun/Release ``generateName`` prefix for ``--target``."""
        target = getattr(args, "target", self.default_target)
        return self.targets[target].pipelinerun_prefix

    def build_pipelinerun(self, ref: str, args: argparse.Namespace) -> dict:
        """Build a PipelineRun manifest for one ``package==version`` reference.

        The CycloneDX repository URL comes from ``--sbom-repository-url``
        (argparse already applies LIGHTWELL_JAVASCRIPT_SBOM_REPOSITORY_URL) or
        the target's configured npm / remediated content URL.
        """
        package, version = parse_ref(ref)
        target = getattr(args, "target", self.default_target)
        cfg = self.targets[target]
        sbom_repository_url = getattr(args, "sbom_repository_url", None) or cfg.sbom_repository_url
        if not sbom_repository_url:
            raise TriggerError(
                f"target {target} has no SBOM repository_url; "
                "pass --sbom-repository-url or set LIGHTWELL_JAVASCRIPT_SBOM_REPOSITORY_URL"
            )
        pipeline_spec = load_pipeline(config.pipeline_definition_path(cfg.pipeline_subpath))
        assess_bundle = getattr(args, "task_assess_npm_compliance_bundle", None)
        pulp_secret = getattr(args, "pulp_read_secret_name", None)
        return build_pipelinerun_manifest(
            package=package,
            version=version,
            pipeline_spec=pipeline_spec,
            namespace=self.namespace,
            application=cfg.application,
            component=cfg.component,
            service_account=cfg.service_account,
            prefix=cfg.pipelinerun_prefix,
            image_repo_base=self.image_repo_base,
            source_git_url=getattr(args, "source_git_url", config.DEFAULT_SOURCE_GIT_URL),
            source_revision=getattr(args, "source_revision", config.DEFAULT_SOURCE_REVISION),
            builder_image=getattr(args, "builder_image", config.DEFAULT_BUILDER_IMAGE),
            task_build_npm_package_bundle=getattr(
                args, "task_build_npm_package_bundle", config.DEFAULT_TASK_BUILD_NPM_PACKAGE_BUNDLE
            ),
            task_assess_npm_compliance_bundle=(
                (assess_bundle or config.DEFAULT_TASK_ASSESS_NPM_COMPLIANCE_BUNDLE) if cfg.include_assess else None
            ),
            sbom_repository_url=sbom_repository_url,
            tl_npm_registry_url=getattr(args, "tl_npm_registry_url", None) or cfg.tl_npm_registry_url,
            pulp_read_secret_name=(pulp_secret or config.DEFAULT_PULP_READ_SECRET_NAME),
            git_auth_secret=getattr(args, "git_auth_secret", config.GIT_AUTH_SECRET),
            publish_version_suffix=getattr(args, "publish_version_suffix", None),
            include_assess=cfg.include_assess,
            build_intent="scratch" if cfg.skip_release and cfg.allow_publish_version_suffix else "release",
        )

    def request_identity(self, ref: str, args: argparse.Namespace) -> dict[str, str]:
        """Return ADR-0001 Request fingerprint fields for a package==version ref."""
        target = getattr(args, "target", self.default_target)
        cfg = self.targets[target]
        return build_request_identity(
            namespace=self.namespace,
            application=cfg.application,
            component=cfg.component,
            pipeline=cfg.pipelinerun_prefix,
            release_plan=getattr(args, "release_plan", None) or cfg.release_plan,
            target=target,
            artifact=ref,
            source_repo=getattr(args, "source_git_url", config.DEFAULT_SOURCE_GIT_URL),
        )

    def register_cli(self, subparsers: argparse._SubParsersAction) -> None:
        """Register ``javascript`` CLI commands (build-only; no promote yet)."""
        from import_orchestrator.commands import import_file
        from import_orchestrator.ecosystems.javascript.commands import orchestrate, run, trigger

        eco_parser = subparsers.add_parser(
            "javascript",
            help="JavaScript npm validated factory builds",
        )
        eco_sub = eco_parser.add_subparsers(dest="command")
        import_file.register(eco_sub, self)
        orchestrate.register(eco_sub, self)
        trigger.register(eco_sub, self)
        run.register(eco_sub, self)
        eco_parser.set_defaults(_ecosystem_parser=eco_parser)
