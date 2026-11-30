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
from dataclasses import dataclass
from typing import Generic, Self, TypeVar

from import_orchestrator.clusters import DEFAULT_CLUSTER


@dataclass(frozen=True)
class Target:
    application: str
    component: str
    service_account: str
    release_plan: str = ""
    skip_release: bool = False
    preserve_snapshot: bool = False
    canonical_name: str | None = None

    @classmethod
    def for_application(
        cls,
        application: str,
        *,
        release_plan: str = "",
        preserve_snapshot: bool = False,
        canonical_name: str | None = None,
        skip_release: bool = False,
    ) -> Self:
        """Build a target whose component and service account follow the application name."""
        return cls(
            application,
            application,
            f"build-pipeline-{application}",
            release_plan=release_plan,
            preserve_snapshot=preserve_snapshot,
            canonical_name=canonical_name,
            skip_release=skip_release,
        )


TargetT = TypeVar("TargetT", bound=Target)


@dataclass(frozen=True)
class ClusterTargets(Generic[TargetT]):
    """One ecosystem's target configuration on one cluster."""

    namespace: str
    default_target: str
    image_repo_base: str
    targets: dict[str, TargetT]


class TargetedEcosystem(Generic[TargetT]):
    """Select a cluster's target definitions before registering its command tree."""

    clusters: dict[str, ClusterTargets[TargetT]]
    target_option = "--target"
    target_env: str

    def __init__(self, cluster: str = DEFAULT_CLUSTER) -> None:
        self.cluster = cluster
        config = self.clusters[cluster]
        self.targets = config.targets
        self.namespace = config.namespace
        self.default_target = config.default_target
        self.image_repo_base = config.image_repo_base

    def target_skip_release(self, target: str, release_plan: str | None = None) -> bool:
        config = self.targets.get(target)
        return bool(config and config.skip_release and not release_plan)

    def add_target_argument(self, parser: argparse.ArgumentParser) -> None:
        def valid_target(value: str) -> str:
            # argparse skips its choices check for defaults supplied by the environment.
            if value not in self.targets:
                choices = ", ".join(self.targets)
                raise argparse.ArgumentTypeError(f"{value!r} is unavailable on {self.cluster} (choose from {choices})")
            return value

        parser.add_argument(
            self.target_option,
            type=valid_target,
            choices=list(self.targets),
            default=os.environ.get(self.target_env, self.default_target),
            help=f"Target on {self.cluster} (default: {self.default_target}, or {self.target_env} env var)",
        )


def lw_targets(app_prefix: str, targets: tuple[str, ...], *, target_type: type[TargetT]) -> dict[str, TargetT]:
    """LW builds share a component. Only the stage target has a default release plan."""
    configs = {}
    for target in targets:
        canonical_name = target.removesuffix("-STAGE")
        app = f"{app_prefix}-{canonical_name.lower()}"
        staging = target.endswith("-STAGE")
        configs[target] = target_type.for_application(
            app,
            release_plan=f"{app}-to-stage" if staging else "",
            preserve_snapshot=True,
            canonical_name=canonical_name,
            skip_release=not staging,
        )
    return configs
