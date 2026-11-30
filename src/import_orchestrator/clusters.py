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

import os
from dataclasses import dataclass

DEFAULT_CLUSTER = "stone-prod-p01"

KFLUX_LW_P01_DOMAIN = "kflux-lw-p01-23c2640bcea594f87bc757d4116925b2-0000.us-east.containers.appdomain.cloud"
KFLUX_LW_P01_UI = f"https://konflux-ui.{KFLUX_LW_P01_DOMAIN}"


@dataclass(frozen=True)
class ClusterEndpoints:
    api: str
    ui_ns_base: str
    archive_api: str = ""


STONE_PROD_P01 = ClusterEndpoints(
    api="https://api.stone-prod-p01.wcfb.p1.openshiftapps.com:6443",
    ui_ns_base="https://konflux-ui.apps.stone-prod-p01.wcfb.p1.openshiftapps.com/ns",
    archive_api="https://kubearchive-api-server-product-kubearchive.apps.stone-prod-p01.wcfb.p1.openshiftapps.com",
)
KFLUX_LW_P01_PROXY = ClusterEndpoints(
    api=f"{KFLUX_LW_P01_UI}/api/k8s",
    ui_ns_base=f"{KFLUX_LW_P01_UI}/ns",
    archive_api=f"{KFLUX_LW_P01_UI}/api/k8s/plugins/kubearchive",
)
KFLUX_LW_P01 = ClusterEndpoints(
    api="https://da837cbw0di4ab97asm0.vpe.private.us-east.containers.cloud.ibm.com:31533",
    ui_ns_base=f"{KFLUX_LW_P01_UI}/ns",
    # KONFLUX_TOKEN must be a service-account token: it is used against both the
    # private API and the direct KubeArchive route, and KubeArchive authenticates
    # via TokenReview — SA tokens pass, OIDC/Dex user tokens are rejected (401)
    # even though they work against /api/k8s.
    archive_api=f"https://kubearchive-api-server-product-kubearchive.{KFLUX_LW_P01_DOMAIN}",
)
CLUSTERS = {"stone-prod-p01": STONE_PROD_P01, "kflux-lw-p01": KFLUX_LW_P01}


def cluster_endpoints(cluster: str) -> ClusterEndpoints:
    """LW kubeconfig users authenticate through the UI proxy; CI service accounts use the private API."""
    if cluster == "kflux-lw-p01" and not os.getenv("KONFLUX_TOKEN"):
        return KFLUX_LW_P01_PROXY
    return CLUSTERS[cluster]
