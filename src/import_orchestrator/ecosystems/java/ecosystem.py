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

from import_orchestrator.ecosystems.base import build_request_identity
from import_orchestrator.ecosystems.java import config
from import_orchestrator.ecosystems.java.pipelinerun import (
    build_pipelinerun_manifest,
    digest_pin_image,
    extract_tag_from_image,
)
from import_orchestrator.ecosystems.targets import Target, TargetedEcosystem
from import_orchestrator.engine.pipeline_loader import apply_pipeline_overrides, load_pipeline


class JavaEcosystem(TargetedEcosystem[Target]):
    """Java (PNC) ecosystem: OCI image imports via the pnc-import pipeline."""

    name = "java"
    default_db_path = config.JAVA_DEFAULT_DB_PATH
    pipelinerun_prefix = config.PIPELINERUN_PREFIX
    clusters = config.CLUSTERS
    target_env = "LIGHTWELL_ARTIFACT_TYPE"
    target_option = "--artifact-type"

    def build_pipelinerun(self, ref: str, args: argparse.Namespace) -> dict:
        artifact_type = getattr(args, "artifact_type", self.default_target)
        cfg = self.targets[artifact_type]

        source_image = digest_pin_image(ref)
        tag = getattr(args, "tag", None) or extract_tag_from_image(source_image)
        dest_image = f"{self.image_repo_base}/{cfg.application}/{cfg.component}:{tag}"

        pipeline_path = config.pipeline_definition_path()
        pipeline_spec = load_pipeline(pipeline_path)
        manifest = build_pipelinerun_manifest(
            source_image=source_image,
            dest_image=dest_image,
            pipeline_spec=pipeline_spec,
            app=cfg.application,
            component=cfg.component,
            service_account=cfg.service_account,
            prefix=self.pipelinerun_prefix,
            verification_secret=config.VERIFICATION_PUBLIC_KEY_SECRET,
            namespace=self.namespace,
        )
        return apply_pipeline_overrides(manifest, pipeline_path)

    def request_identity(self, ref: str, args: argparse.Namespace) -> dict[str, str]:
        artifact_type = getattr(args, "artifact_type", self.default_target)
        cfg = self.targets[artifact_type]
        return build_request_identity(
            namespace=self.namespace,
            application=cfg.application,
            component=cfg.component,
            pipeline=self.pipelinerun_prefix,
            release_plan=getattr(args, "release_plan", None) or cfg.release_plan,
            target=(cfg.canonical_name or artifact_type).lower(),
            artifact=ref,
        )

    def register_cli(self, subparsers: argparse._SubParsersAction) -> None:
        from import_orchestrator.commands import import_file, promote
        from import_orchestrator.ecosystems.java.commands import (
            import_manifest,
            orchestrate,
            run,
            trigger,
        )

        eco_parser = subparsers.add_parser("java", help="Java (PNC) OCI image imports")
        eco_sub = eco_parser.add_subparsers(dest="command")
        import_file.register(eco_sub, self)
        import_manifest.register(eco_sub, self)
        orchestrate.register(eco_sub, self)
        if self.cluster == "kflux-lw-p01":
            promote.register(eco_sub, self)
        run.register(eco_sub, self)
        trigger.register(eco_sub, self)
        eco_parser.set_defaults(_ecosystem_parser=eco_parser)
