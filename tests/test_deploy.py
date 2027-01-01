from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "deploy" / "helm" / "ai-obs-gateway"
K8S = ROOT / "deploy" / "k8s"


def _load_all(path: Path) -> list[dict[str, Any]]:
    documents: list[dict[str, Any]] = []
    for document in yaml.safe_load_all(path.read_text()):
        if isinstance(document, dict):
            documents.append(document)
    return documents


def _helm(*args: str) -> subprocess.CompletedProcess[str]:
    helm = shutil.which("helm")
    if helm is None:
        pytest.fail("helm is required for deployment validation")
    return subprocess.run(
        [helm, *args],
        check=False,
        capture_output=True,
        text=True,
    )


def _rendered(values: str | None = None) -> list[dict[str, Any]]:
    args = ["template", "ai-obs", str(CHART)]
    if values:
        args.extend(["-f", values])
    result = _helm(*args)
    assert result.returncode == 0, result.stderr
    docs = []
    for document in yaml.safe_load_all(result.stdout):
        if isinstance(document, dict):
            docs.append(document)
    return docs


def _by_kind(docs: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    matches = [doc for doc in docs if doc.get("kind") == kind]
    assert matches, f"missing {kind}"
    return matches[0]


def _containers(deployment: dict[str, Any]) -> list[dict[str, Any]]:
    return deployment["spec"]["template"]["spec"]["containers"]


def test_helm_lint_default_and_prod() -> None:
    default = _helm("lint", str(CHART))
    assert default.returncode == 0, default.stdout + default.stderr
    prod = _helm("lint", str(CHART), "-f", str(CHART / "values-prod.yaml"))
    assert prod.returncode == 0, prod.stdout + prod.stderr


def test_helm_template_contains_production_resources() -> None:
    docs = _rendered()
    kinds = {doc["kind"] for doc in docs}
    assert {
        "Deployment",
        "Service",
        "HorizontalPodAutoscaler",
        "PodDisruptionBudget",
        "NetworkPolicy",
        "ServiceAccount",
        "ConfigMap",
        "ServiceMonitor",
    } <= kinds


def test_helm_security_posture() -> None:
    for values in (None, str(CHART / "values-prod.yaml")):
        docs = _rendered(values)
        deployment = _by_kind(docs, "Deployment")
        pod = deployment["spec"]["template"]["spec"]
        assert pod["securityContext"]["runAsNonRoot"] is True
        assert pod["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
        container = _containers(deployment)[0]
        security = container["securityContext"]
        assert security["runAsNonRoot"] is True
        assert security["readOnlyRootFilesystem"] is True
        assert security["allowPrivilegeEscalation"] is False
        assert "ALL" in security["capabilities"]["drop"]
        image = container["image"]
        assert not image.endswith(":latest")
        assert ":" in image.rsplit("/", 1)[-1]
        for probe in ("startupProbe", "livenessProbe", "readinessProbe"):
            assert probe in container
            assert container[probe]["httpGet"]["path"] in {"/healthz", "/readyz"}
        assert container["resources"]["requests"]["cpu"]
        assert container["resources"]["limits"]["memory"]
        _by_kind(docs, "PodDisruptionBudget")
        policy = _by_kind(docs, "NetworkPolicy")
        assert set(policy["spec"]["policyTypes"]) == {"Ingress", "Egress"}
        account = _by_kind(docs, "ServiceAccount")
        assert account["automountServiceAccountToken"] is False


def test_prod_values_raise_disruption_budget() -> None:
    docs = _rendered(str(CHART / "values-prod.yaml"))
    pdb = _by_kind(docs, "PodDisruptionBudget")
    assert pdb["spec"]["minAvailable"] == 2
    hpa = _by_kind(docs, "HorizontalPodAutoscaler")
    assert hpa["spec"]["minReplicas"] == 3
    assert hpa["spec"]["maxReplicas"] == 10


def test_kustomize_base_and_overlays_are_valid_yaml() -> None:
    base = K8S / "base"
    expected = {
        "namespace.yaml",
        "serviceaccount.yaml",
        "configmap.yaml",
        "deployment.yaml",
        "service.yaml",
        "hpa.yaml",
        "pdb.yaml",
        "networkpolicy.yaml",
        "kustomization.yaml",
    }
    assert expected <= {path.name for path in base.iterdir()}
    kustomization = yaml.safe_load((base / "kustomization.yaml").read_text())
    assert set(kustomization["resources"]) >= {
        "deployment.yaml",
        "networkpolicy.yaml",
        "pdb.yaml",
    }
    deployment = yaml.safe_load((base / "deployment.yaml").read_text())
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert deployment["spec"]["template"]["spec"]["securityContext"]["runAsNonRoot"] is True
    assert not str(container["image"]).endswith(":latest")
    assert "startupProbe" in container
    assert "livenessProbe" in container
    assert "readinessProbe" in container

    staging = yaml.safe_load((K8S / "overlays" / "staging" / "kustomization.yaml").read_text())
    prod = yaml.safe_load((K8S / "overlays" / "prod" / "kustomization.yaml").read_text())
    assert "../../base" in staging["resources"]
    assert "../../base" in prod["resources"]
    assert staging["namespace"] == "ai-obs-staging"
    assert "value: 1" in staging["patches"][0]["patch"]
    assert "value: 3" in prod["patches"][0]["patch"]


def test_collector_compose_and_dockerfile_are_pinned_and_non_root() -> None:
    collector_path = ROOT / "deploy" / "otel" / "otel-collector-config.yaml"
    collector = yaml.safe_load(collector_path.read_text())
    assert "otlp" in collector["receivers"]
    assert "grpc" in collector["receivers"]["otlp"]["protocols"]
    assert "http" in collector["receivers"]["otlp"]["protocols"]
    assert "traces" in collector["service"]["pipelines"]

    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    assert {"gateway", "otel-collector", "prometheus"} <= set(compose["services"])
    for name, service in compose["services"].items():
        image = str(service.get("image", ""))
        assert not image.endswith(":latest"), name
    gateway = compose["services"]["gateway"]
    assert gateway["read_only"] is True
    assert gateway["user"] == "10001:10001"

    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "AS builder" in dockerfile
    assert "USER 10001:10001" in dockerfile
    assert ":latest" not in dockerfile

    prometheus = yaml.safe_load((ROOT / "deploy" / "otel" / "prometheus.yml").read_text())
    jobs = {item["job_name"] for item in prometheus["scrape_configs"]}
    assert "ai-obs-gateway" in jobs
