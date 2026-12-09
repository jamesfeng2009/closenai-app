from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_prod_compose_passes_model_config_to_api_rpc_and_workers():
    path = ROOT / "deploy/compose/docker-compose.prod.yml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    services = data["services"]
    required = {
        "LLM_PROVIDER", "DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL",
        "DASHSCOPE_MODEL", "DASHSCOPE_LITE_MODEL", "DASHSCOPE_EMBEDDING_MODEL",
        "DOUBAO_API_KEY", "DOUBAO_BASE_URL", "DOUBAO_MODEL",
        "DOUBAO_LITE_MODEL", "DOUBAO_EMBEDDING_MODEL", "EMBEDDING_PROVIDER",
        "OPENAI_API_KEY", "OPENAI_BASE_URL",
    }
    for name in ("py-api", "ai-rpc", "py-ai-worker"):
        env = services[name]["environment"]
        missing = required - set(env)
        assert not missing, f"{name} missing model env: {sorted(missing)}"
        assert env["MEMORY_INJECT_RANK"] == "${MEMORY_INJECT_RANK:-distance}"


def test_k8s_configmap_and_secret_refs_cover_all_python_model_processes():
    config = yaml.safe_load((ROOT / "deploy/k8s/10-config.yaml").read_text(encoding="utf-8"))
    data = config["data"]
    assert data["DASHSCOPE_EMBEDDING_MODEL"] == "text-embedding-v4"
    assert data["MEMORY_INJECT_RANK"] == "distance"
    for filename, deployment in (
        ("40-py-api.yaml", "py-api"),
        ("45-py-ai-worker.yaml", "py-ai-worker"),
        ("50-ai-rpc.yaml", "ai-rpc"),
    ):
        docs = list(yaml.safe_load_all((ROOT / "deploy/k8s" / filename).read_text(encoding="utf-8")))
        doc = next(item for item in docs if item and item.get("kind") == "Deployment")
        containers = doc["spec"]["template"]["spec"]["containers"]
        container = next(c for c in containers if c["name"] == deployment)
        refs = {ref.get("configMapRef", {}).get("name") for ref in container.get("envFrom", [])}
        assert "closenai-config" in refs
        secrets = {ref.get("secretRef", {}).get("name") for ref in container.get("envFrom", [])}
        assert "closenai-runtime" in secrets


def test_env_examples_have_no_real_provider_secret():
    for relative in ("backend/.env.example", "deploy/compose/.env.example"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert "sk-" not in text
        assert "your-dashscope-api-key" in text or "DASHSCOPE_API_KEY=" in text
