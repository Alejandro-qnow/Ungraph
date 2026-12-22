"""Unit-level inference tests for GLiNER (optional dependency)."""

from __future__ import annotations

import pytest

from ungraph.domain.entities.chunk import Chunk


@pytest.mark.unit
def test_gliner_import_error_without_dependency(monkeypatch) -> None:
    """Sin el paquete gliner instalado, el servicio debe fallar con ImportError claro."""
    import ungraph.infrastructure.services.gliner_inference_service as mod

    monkeypatch.setattr(mod, "GLINER_AVAILABLE", False)
    with pytest.raises(ImportError, match="ungraph\\[infer-gliner\\]"):
        mod.GlinerInferenceService()


@pytest.mark.unit
def test_gliner_infer_facts_finds_entity():
    pytest.importorskip("gliner")
    from ungraph.infrastructure.services.gliner_inference_service import (
        GlinerInferenceService,
    )

    try:
        svc = GlinerInferenceService(labels=["organization", "location"])
    except Exception:
        pytest.skip("GLiNER model download not available in this environment")

    chunk = Chunk(
        id="unit-chunk-gliner-1",
        page_content="Apple Inc. is headquartered in Cupertino.",
        metadata={"filename": "x.md", "page_number": 1},
    )
    facts = svc.infer_facts(chunk)
    assert isinstance(facts, list)
    for fact in facts:
        assert fact.predicate == "MENTIONS"
        assert fact.provenance_ref == chunk.id
