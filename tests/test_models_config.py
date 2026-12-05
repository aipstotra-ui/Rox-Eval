"""config/models.json is the single model list (CLAUDE.md): well-formed and in step with docs/models.md."""

import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_models_config_is_consistent_with_docs():
    cfg = json.loads((REPO / "config/models.json").read_text(encoding="utf-8"))
    models = cfg["models"]
    assert models and cfg["api_key_secret"]
    keys = [m["key"] for m in models]
    assert len(set(keys)) == len(keys)
    assert len({m["url_secret"] for m in models}) == len(models)  # one endpoint per model
    doc = (REPO / "docs/models.md").read_text(encoding="utf-8")
    for m in models:
        assert "/" in m["id"] and f"`{m['id']}`" in doc and f"`{m['url_secret']}`" in doc
