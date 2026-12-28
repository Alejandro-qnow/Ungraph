"""Unit: inyección opcional en las fábricas de ingesta (sin Neo4j ni modelo de embeddings).

``create_ingest_document_use_case`` y ``create_bulk_ingest_documents_use_case`` aceptan
servicios propios (embeddings, partidor, cargador, repositorio de chunks, guardia de
duplicados). Lo que se inyecta se usa tal cual y la fábrica no construye su versión por
defecto; sin inyecciones todo queda como antes.
"""

from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import pytest

from ungraph.core.configuration import configure, reset_configuration
from ungraph.domain.repositories.chunk_repository import ChunkRepository
from ungraph.domain.services.chunking_service import ChunkingService
from ungraph.domain.services.document_loader_service import DocumentLoaderService
from ungraph.domain.services.embedding_service import EmbeddingService

pytestmark = pytest.mark.unit

DEP = "ungraph.application.dependencies"


@pytest.fixture(autouse=True)
def _reset_settings():
    reset_configuration()
    yield
    reset_configuration()


def _forbid(name: str):
    """Parche que falla si la fábrica instancia ``name``."""
    return patch(
        f"{DEP}.{name}", side_effect=AssertionError(f"{name} must not be built")
    )


def _infra(stack: ExitStack, **overrides) -> dict:
    """Neo4j e índices simulados; ``overrides`` reemplaza algún parche (p. ej. _forbid)."""
    names = (
        "Neo4jChunkRepository",
        "Neo4jIndexService",
        "Neo4jCatalogRepository",
        "HuggingFaceEmbeddingService",
        "LangChainChunkingService",
        "LangChainDocumentLoaderService",
        "SimpleTextCleaningService",
        "create_saber_repository",
    )
    out = {}
    for name in names:
        p = overrides.get(name) or patch(f"{DEP}.{name}", return_value=MagicMock())
        out[name] = stack.enter_context(p)
    return out


def _injected():
    return {
        "embedding_service": MagicMock(spec=EmbeddingService),
        "chunking_service": MagicMock(spec=ChunkingService),
        "document_loader_service": MagicMock(spec=DocumentLoaderService),
        "chunk_repository": MagicMock(spec=ChunkRepository),
    }


def test_ingest_factory_defaults_are_unchanged():
    from ungraph.application.dependencies import create_ingest_document_use_case

    configure(inference_mode="none")
    with ExitStack() as stack:
        m = _infra(stack)
        uc = create_ingest_document_use_case(database="db1")
    m["HuggingFaceEmbeddingService"].assert_called_once_with(
        model_name="sentence-transformers/all-MiniLM-L6-v2"
    )
    m["Neo4jChunkRepository"].assert_called_once_with(database="db1")
    m["LangChainChunkingService"].assert_called_once_with()
    m["LangChainDocumentLoaderService"].assert_called_once_with(
        text_cleaning_service=m["SimpleTextCleaningService"].return_value
    )
    assert uc.embedding_service is m["HuggingFaceEmbeddingService"].return_value
    assert uc.chunk_repository is m["Neo4jChunkRepository"].return_value


def test_ingest_factory_uses_every_injected_service_and_builds_none_of_them():
    from ungraph.application.dependencies import create_ingest_document_use_case

    configure(inference_mode="none")
    inj = _injected()
    with ExitStack() as stack:
        forbidden = {
            n: _forbid(n)
            for n in (
                "HuggingFaceEmbeddingService",
                "Neo4jChunkRepository",
                "LangChainChunkingService",
                "LangChainDocumentLoaderService",
                "SimpleTextCleaningService",
            )
        }
        _infra(stack, **forbidden)
        uc = create_ingest_document_use_case(**inj)
    assert uc.embedding_service is inj["embedding_service"]
    assert uc.chunking_service is inj["chunking_service"]
    assert uc.document_loader_service is inj["document_loader_service"]
    assert uc.chunk_repository is inj["chunk_repository"]
    assert uc.inference_service is None


@pytest.mark.parametrize(
    "offline", [None, "auto", "always"], ids=["default", "auto", "always"]
)
def test_injected_embedding_service_loads_no_model(offline):
    """Con ``embedding_service`` inyectado no se instancia HuggingFace (ni con offline)."""
    from ungraph.application.dependencies import create_ingest_document_use_case

    configure(inference_mode="none")
    emb = MagicMock(spec=EmbeddingService)
    with ExitStack() as stack:
        _infra(
            stack, HuggingFaceEmbeddingService=_forbid("HuggingFaceEmbeddingService")
        )
        stack.enter_context(
            patch(
                "ungraph.infrastructure.services.huggingface_embedding_service."
                "HuggingFaceEmbeddingService.__init__",
                side_effect=AssertionError("no model load"),
            )
        )
        uc = create_ingest_document_use_case(
            embedding_service=emb,
            embedding_model="other/model",
            embedding_offline=offline,
        )
    assert uc.embedding_service is emb


@pytest.mark.parametrize("mode", ["none", "off", "disabled"])
def test_inference_none_builds_no_inference_service(mode):
    """``inference_mode="none"`` (también off/disabled) no prepara ningún servicio."""
    from ungraph.application.dependencies import create_ingest_document_use_case

    configure(inference_mode="ner")  # el global pediría spaCy
    with ExitStack() as stack:
        _infra(stack)
        for target in (
            "ungraph.infrastructure.services.spacy_inference_service."
            "SpacyInferenceService",
            f"{DEP}._create_hybrid_inference_service",
        ):
            stack.enter_context(
                patch(target, side_effect=AssertionError("inference built"))
            )
        uc = create_ingest_document_use_case(inference_mode=mode)
    assert uc.inference_service is None


def test_bulk_factory_passes_injections_and_custom_guard():
    from ungraph.application.dependencies import create_bulk_ingest_documents_use_case

    configure(inference_mode="none")
    inj = _injected()
    guard = MagicMock()
    with ExitStack() as stack:
        m = _infra(
            stack, HuggingFaceEmbeddingService=_forbid("HuggingFaceEmbeddingService")
        )
        stack.enter_context(
            patch(
                "ungraph.domain.services.duplicate_guard_service.DuplicateGuardService",
                side_effect=AssertionError("default guard built"),
            )
        )
        bulk = create_bulk_ingest_documents_use_case(
            database="db2", duplicate_guard=guard, **inj
        )
    ingest = bulk._ingest
    assert bulk._guard is guard
    assert ingest.embedding_service is inj["embedding_service"]
    assert ingest.chunking_service is inj["chunking_service"]
    assert ingest.document_loader_service is inj["document_loader_service"]
    assert ingest.chunk_repository is inj["chunk_repository"]
    assert ingest.inference_service is None
    assert bulk._catalog is m["Neo4jCatalogRepository"].return_value
    m["create_saber_repository"].assert_called_once_with(database="db2")


def test_bulk_default_guard_uses_injected_embedding_service():
    from ungraph.application.dependencies import create_bulk_ingest_documents_use_case
    from ungraph.domain.services.duplicate_guard_service import DuplicateGuardService

    configure(inference_mode="none")
    emb = MagicMock(spec=EmbeddingService)
    with ExitStack() as stack:
        _infra(
            stack, HuggingFaceEmbeddingService=_forbid("HuggingFaceEmbeddingService")
        )
        bulk = create_bulk_ingest_documents_use_case(embedding_service=emb)
    assert isinstance(bulk._guard, DuplicateGuardService)
    assert bulk._guard._embedding is emb


def test_bulk_factory_without_injections_calls_ingest_factory_as_before():
    """Sin inyecciones, la fábrica bulk no pasa claves nuevas (los dobles de 0.2.x valen)."""
    from ungraph.application import dependencies

    configure(inference_mode="none")
    fake_ingest = MagicMock()
    with ExitStack() as stack:
        _infra(stack)
        spy = stack.enter_context(
            patch(f"{DEP}.create_ingest_document_use_case", return_value=fake_ingest)
        )
        dependencies.create_bulk_ingest_documents_use_case()
    assert set(spy.call_args.kwargs) == {
        "settings",
        "database",
        "embedding_model",
        "inference_language",
    }
