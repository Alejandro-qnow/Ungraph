"""Contrato de consumidor: lo que el consumidor importa y usa de ungraph.

Solo importaciones y firmas: sin Neo4j, sin red y sin cargar modelos. Si uno de estos tests
falla, un cambio en ungraph rompería al consumidor. La regla de versionado está en
``docs/api/sp-stable-api.md``: romper algo estable exige avisarlo en el CHANGELOG y actualizar
este archivo en el mismo cambio.
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect

import pytest

pytestmark = pytest.mark.unit

_P = inspect.Parameter


def _resolve(module: str, name: str):
    return getattr(importlib.import_module(module), name)


def _params(obj) -> dict[str, inspect.Parameter]:
    return dict(inspect.signature(obj).parameters)


def _fields(cls) -> set[str]:
    return {f.name for f in dataclasses.fields(cls)}


# --------------------------------------------------------------------------------------
# 1. Símbolos importables desde la ruta exacta que usa el consumidor.
# --------------------------------------------------------------------------------------

IMPORT_CONTRACT = [
    pytest.param(
        "ungraph.core.configuration",
        "get_settings",
        "embeddings, ingesta",
        id="get_settings",
    ),
    pytest.param(
        "ungraph.infrastructure.services.huggingface_embedding_service",
        "HuggingFaceEmbeddingService",
        "embeddings",
        id="HuggingFaceEmbeddingService",
    ),
    pytest.param(
        "ungraph.domain.value_objects.document_context",
        "DocumentContext",
        "hypothetical_questions.py",
        id="DocumentContext",
    ),
    pytest.param(
        "ungraph.infrastructure.services.template_domain_question_generator",
        "TemplateDomainQuestionGenerator",
        "hypothetical_questions.py",
        id="TemplateDomainQuestionGenerator",
    ),
    pytest.param(
        "ungraph.domain.value_objects.embedding",
        "Embedding",
        "ingest_pipeline.py",
        id="Embedding",
    ),
    pytest.param(
        "ungraph.application.use_cases.bulk_ingest_documents",
        "BulkIngestDocumentsUseCase",
        "ingesta",
        id="BulkIngestDocumentsUseCase",
    ),
    pytest.param(
        "ungraph.application.use_cases.ingest_document",
        "IngestDocumentUseCase",
        "ingesta",
        id="IngestDocumentUseCase",
    ),
    pytest.param(
        "ungraph.domain.entities.chunk",
        "Chunk",
        "ingesta, escritura por lotes",
        id="Chunk",
    ),
    pytest.param(
        "ungraph.domain.entities.document",
        "Document",
        "ingesta (troceador propio)",
        id="Document",
    ),
    pytest.param(
        "ungraph.domain.value_objects.deduplication",
        "DuplicateCheckResult",
        "ingesta",
        id="DuplicateCheckResult",
    ),
    pytest.param(
        "ungraph.infrastructure.repositories.neo4j_catalog_repository",
        "Neo4jCatalogRepository",
        "ingesta",
        id="Neo4jCatalogRepository",
    ),
    pytest.param(
        "ungraph.infrastructure.services.heuristic_context_optimization_service",
        "HeuristicContextOptimizationService",
        "ingesta",
        id="HeuristicContextOptimizationService",
    ),
    pytest.param(
        "ungraph.infrastructure.services.langchain_chunking_service",
        "LangChainChunkingService",
        "ingesta",
        id="LangChainChunkingService",
    ),
    pytest.param(
        "ungraph.infrastructure.services.langchain_document_loader_service",
        "LangChainDocumentLoaderService",
        "ingesta",
        id="LangChainDocumentLoaderService",
    ),
    pytest.param(
        "ungraph.infrastructure.services.neo4j_index_service",
        "Neo4jIndexService",
        "ingesta",
        id="Neo4jIndexService",
    ),
    pytest.param(
        "ungraph.infrastructure.repositories.neo4j_chunk_repository",
        "Neo4jChunkRepository",
        "escritura por lotes",
        id="Neo4jChunkRepository",
    ),
    pytest.param(
        "ungraph.infrastructure.repositories.neo4j_chunk_repository",
        "_chunk_lineage_params",
        "escritura por lotes",
        id="_chunk_lineage_params",
    ),
    pytest.param(
        "ungraph.infrastructure.repositories.neo4j_chunk_repository",
        "chunk_structure_row",
        "contrato de fila de fragmentos (migración)",
        id="chunk_structure_row",
    ),
    pytest.param(
        "ungraph.infrastructure.repositories.neo4j_chunk_repository",
        "chunk_lineage_params",
        "contrato de fila de fragmentos (migración)",
        id="chunk_lineage_params",
    ),
    pytest.param(
        "ungraph.utils.graph_operations",
        "merge_retrieval_context_view",
        "escritura por lotes",
        id="merge_retrieval_context_view",
    ),
    pytest.param(
        "ungraph.application.dependencies",
        "create_ingest_document_use_case",
        "migración del consumidor (keyword-only)",
        id="create_ingest_document_use_case",
    ),
    pytest.param(
        "ungraph.application.dependencies",
        "create_bulk_ingest_documents_use_case",
        "migración del consumidor (keyword-only)",
        id="create_bulk_ingest_documents_use_case",
    ),
    pytest.param(
        "ungraph.application.dependencies",
        "INFERENCE_DISABLED_MODES",
        'migración del consumidor (inference_mode="none")',
        id="INFERENCE_DISABLED_MODES",
    ),
]


@pytest.mark.parametrize("module, name, where", IMPORT_CONTRACT)
def test_consumer_imports_symbol(module, name, where):
    try:
        obj = _resolve(module, name)
    except (
        ImportError,
        AttributeError,
    ) as exc:  # noqa: PERF203 - mensaje claro por símbolo
        pytest.fail(
            f"El consumidor usa {module}:{name} en {where}, y no existe: {exc!r}"
        )
    assert obj is not None


def test_bulk_ingest_documents_is_public_and_exported():
    import ungraph

    assert (
        "bulk_ingest_documents" in ungraph.__all__
    ), "El consumidor usa ungraph.bulk_ingest_documents en ingesta (fallback) y no está en __all__"
    assert callable(ungraph.bulk_ingest_documents)


def test_bulk_ingest_documents_signature():
    import ungraph

    params = _params(ungraph.bulk_ingest_documents)
    assert (
        list(params)[0] == "paths"
    ), "El consumidor llama bulk_ingest_documents(paths, ...) con paths posicional"
    for kw in ("chunk_size", "chunk_overlap", "clean_text"):
        assert (
            kw in params
        ), f"El consumidor pasa {kw}= a ungraph.bulk_ingest_documents en ingesta"


def test_ungraph_top_level_chunk_and_ingest_are_exported():
    import ungraph

    for name in ("IngestDocumentUseCase", "Chunk"):
        assert (
            name in ungraph.__all__
        ), f"{name} debe seguir exportado en ungraph.__all__"


# --------------------------------------------------------------------------------------
# 2. Argumentos con nombre que el consumidor pasa a los constructores y métodos.
# --------------------------------------------------------------------------------------

CALL_CONTRACT = [
    pytest.param(
        "ungraph.application.use_cases.bulk_ingest_documents",
        "BulkIngestDocumentsUseCase",
        "__init__",
        {
            "ingest_document_use_case",
            "duplicate_guard",
            "catalog_repository",
            "settings",
        },
        "ingesta: BulkIngestDocumentsUseCase(ingest_document_use_case=, duplicate_guard=, "
        "catalog_repository=, settings=)",
        id="BulkIngestDocumentsUseCase.__init__",
    ),
    pytest.param(
        "ungraph.application.use_cases.ingest_document",
        "IngestDocumentUseCase",
        "__init__",
        {
            "document_loader_service",
            "chunking_service",
            "embedding_service",
            "index_service",
            "chunk_repository",
            "inference_service",
            "context_optimization_service",
            "catalog_repository",
        },
        "ingesta: IngestDocumentUseCase(document_loader_service=, chunking_service=, embedding_service=, "
        "index_service=, chunk_repository=, inference_service=, context_optimization_service=, catalog_repository=)",
        id="IngestDocumentUseCase.__init__",
    ),
    pytest.param(
        "ungraph.application.use_cases.bulk_ingest_documents",
        "BulkIngestDocumentsUseCase",
        "execute",
        set(),
        "ingesta: uc.execute(paths, chunk_size=, chunk_overlap=, clean_text=) (vía **execute_kwargs)",
        id="BulkIngestDocumentsUseCase.execute",
    ),
    pytest.param(
        "ungraph.application.use_cases.ingest_document",
        "IngestDocumentUseCase",
        "execute",
        {"chunk_size", "chunk_overlap", "clean_text"},
        "contrato de ingesta por documento: chunk_size=, chunk_overlap=, clean_text=",
        id="IngestDocumentUseCase.execute",
    ),
    pytest.param(
        "ungraph.infrastructure.services.neo4j_index_service",
        "Neo4jIndexService",
        "__init__",
        {"database"},
        "ingesta: Neo4jIndexService(database=)",
        id="Neo4jIndexService.__init__",
    ),
    pytest.param(
        "ungraph.infrastructure.repositories.neo4j_catalog_repository",
        "Neo4jCatalogRepository",
        "__init__",
        {"database"},
        "ingesta: Neo4jCatalogRepository(database=)",
        id="Neo4jCatalogRepository.__init__",
    ),
    pytest.param(
        "ungraph.infrastructure.repositories.neo4j_chunk_repository",
        "Neo4jChunkRepository",
        "__init__",
        {"database"},
        "escritura por lotes: super().__init__(database=) y el consumidor ChunkRepository(database=)",
        id="Neo4jChunkRepository.__init__",
    ),
    pytest.param(
        "ungraph.infrastructure.services.langchain_document_loader_service",
        "LangChainDocumentLoaderService",
        "__init__",
        {"text_cleaning_service"},
        "ingesta: LangChainDocumentLoaderService(text_cleaning_service=)",
        id="LangChainDocumentLoaderService.__init__",
    ),
    pytest.param(
        "ungraph.infrastructure.services.huggingface_embedding_service",
        "HuggingFaceEmbeddingService",
        "__init__",
        {"model_name"},
        "embeddings: HuggingFaceEmbeddingService(model_name=)",
        id="HuggingFaceEmbeddingService.__init__",
    ),
    pytest.param(
        "ungraph.infrastructure.services.template_domain_question_generator",
        "TemplateDomainQuestionGenerator",
        "generate",
        {"max_questions"},
        "hypothetical_questions.py: _GENERATOR.generate(text, context, max_questions=)",
        id="TemplateDomainQuestionGenerator.generate",
    ),
    pytest.param(
        "ungraph.infrastructure.services.langchain_chunking_service",
        "LangChainChunkingService",
        "chunk",
        {"chunk_size", "chunk_overlap"},
        "ingesta: troceador propio llama al chunk() de ungraph con chunk_size/chunk_overlap",
        id="LangChainChunkingService.chunk",
    ),
    pytest.param(
        "ungraph.infrastructure.services.heuristic_context_optimization_service",
        "HeuristicContextOptimizationService",
        "__init__",
        set(),
        "ingesta: HeuristicContextOptimizationService() sin argumentos",
        id="HeuristicContextOptimizationService.__init__",
    ),
]


@pytest.mark.parametrize("module, cls_name, method, kw_names, where", CALL_CONTRACT)
def test_consumer_call_arguments_exist(module, cls_name, method, kw_names, where):
    owner = _resolve(module, cls_name)
    target = getattr(owner, method)
    params = _params(target)
    for name in sorted(kw_names):
        assert (
            name in params
        ), f"El consumidor usa {where}; falta el parámetro '{name}' en {cls_name}.{method}"
        assert (
            params[name].kind is not _P.POSITIONAL_ONLY
        ), f"'{name}' en {cls_name}.{method} debe aceptar nombre"


def test_chunk_repository_contract_methods():
    from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
        Neo4jChunkRepository,
    )

    # El consumidor subclasea Neo4jChunkRepository (subclase propia) y usa estos miembros.
    for meth in ("save_batch", "close", "_get_driver"):
        assert hasattr(
            Neo4jChunkRepository, meth
        ), f"escritura por lotes (subclase propia) depende de Neo4jChunkRepository.{meth}"
    repo = Neo4jChunkRepository(database="contract_probe")
    assert (
        repo.database == "contract_probe"
    ), "El consumidor lee self.database en save_batch"
    assert "batch_size" in _params(
        Neo4jChunkRepository.__init__
    ), "El consumidor llama super().__init__(database=) y el ungraph nuevo define batch_size keyword-only"


def test_bulk_use_case_close_exists():
    from ungraph.application.use_cases.bulk_ingest_documents import (
        BulkIngestDocumentsUseCase,
    )

    assert callable(
        getattr(BulkIngestDocumentsUseCase, "close", None)
    ), "ingesta llama self._uc.close() en la sesión de ingesta.close"


def test_duplicate_guard_evaluate_takes_file_path_first():
    # ingesta: guardia propio.evaluate(self, file_path, **_kwargs). Ungraph debe seguir
    # llamando evaluate(file_path, ...) con la ruta como primer argumento posicional o con nombre.
    from ungraph.domain.services.duplicate_guard_service import DuplicateGuardService

    params = _params(DuplicateGuardService.evaluate)
    assert (
        "file_path" in params
    ), "DuplicateGuardService.evaluate debe recibir file_path (el consumidor lo usa)"
    assert (
        list(params)[1] == "file_path"
    ), "file_path debe ser el primer argumento tras self"


def test_embedding_service_contract_methods():
    from ungraph.domain.services.embedding_service import EmbeddingService

    for meth in ("generate_embedding", "generate_embeddings_batch"):
        assert (
            meth in EmbeddingService.__abstractmethods__
        ), f"CachingEmbeddingService (ingest_pipeline.py) envuelve EmbeddingService y reenvía {meth}"


def test_chunking_service_contract_signature():
    from ungraph.domain.services.chunking_service import ChunkingService

    params = _params(ChunkingService.chunk)
    for name in ("document", "chunk_size", "chunk_overlap"):
        assert (
            name in params
        ), f"ChunkingService.chunk debe seguir recibiendo '{name}' (el consumidor lo implementa)"


def test_document_loader_contract_signature():
    from ungraph.domain.services.document_loader_service import DocumentLoaderService

    params = _params(DocumentLoaderService.load)
    assert (
        "file_path" in params and "clean" in params
    ), "El consumidor usa el cargador de ungraph con clean=; DocumentLoaderService.load debe aceptarlo"


def test_inference_disabled_mode_none_is_supported():
    from ungraph.application.dependencies import INFERENCE_DISABLED_MODES

    assert (
        "none" in INFERENCE_DISABLED_MODES
    ), 'El consumidor pasa inference_mode="none" para apagar la inferencia'


# --------------------------------------------------------------------------------------
# 3. Parámetros keyword-only de la API nueva de la migración.
# --------------------------------------------------------------------------------------

KEYWORD_ONLY_MIGRATION = [
    pytest.param(
        "ungraph.application.dependencies",
        "create_ingest_document_use_case",
        {
            "inference_mode",
            "embedding_service",
            "chunking_service",
            "document_loader_service",
            "chunk_repository",
        },
        id="create_ingest_document_use_case",
    ),
    pytest.param(
        "ungraph.application.dependencies",
        "create_bulk_ingest_documents_use_case",
        {
            "inference_mode",
            "embedding_service",
            "chunking_service",
            "document_loader_service",
            "chunk_repository",
            "duplicate_guard",
        },
        id="create_bulk_ingest_documents_use_case",
    ),
]


@pytest.mark.parametrize("module, name, kw_only", KEYWORD_ONLY_MIGRATION)
def test_migration_factory_params_are_keyword_only(module, name, kw_only):
    params = _params(_resolve(module, name))
    for pname in sorted(kw_only):
        assert pname in params, f"la migración del consumidor pasa {pname}= a {name}"
        assert (
            params[pname].kind is _P.KEYWORD_ONLY
        ), f"{name}({pname}=) debe ser keyword-only"


# --------------------------------------------------------------------------------------
# 4. Campos de dataclasses y atributos que el consumidor lee o escribe.
# --------------------------------------------------------------------------------------

DATACLASS_CONTRACT = [
    pytest.param(
        "ungraph.domain.entities.chunk",
        "Chunk",
        {
            "id",
            "page_content",
            "metadata",
            "chunk_id_consecutive",
            "embeddings",
            "embeddings_dimensions",
            "embedding_encoder_info",
            "is_unitary",
            "source_document_uid",
            "source_parent_uids",
            "doi_norm",
            "primary_parent_uid",
            "retrieval_optimized_text",
            "retrieval_optimization_strategy",
            "retrieval_token_estimate",
        },
        "ingesta / escritura por lotes: Chunk(id=, page_content=, metadata=, chunk_id_consecutive=) "
        "y lectura de chunk.is_unitary, embeddings, embeddings_dimensions, embedding_encoder_info, "
        "source_*/doi_norm/primary_parent_uid, retrieval_*",
        id="Chunk",
    ),
    pytest.param(
        "ungraph.domain.value_objects.embedding",
        "Embedding",
        {"vector", "dimensions", "encoder_info"},
        "ingest_pipeline.py: Embedding(vector=, dimensions=, encoder_info=) y lectura de .vector",
        id="Embedding",
    ),
    pytest.param(
        "ungraph.domain.value_objects.document_context",
        "DocumentContext",
        {"source_id", "summary", "key_entities_hint"},
        "hypothetical_questions.py: DocumentContext(source_id=, summary=, key_entities_hint=)",
        id="DocumentContext",
    ),
    pytest.param(
        "ungraph.domain.value_objects.deduplication",
        "DuplicateCheckResult",
        {"should_skip_ingest", "reason", "source_sha256"},
        'ingesta: DuplicateCheckResult(False, "proceed", digest) (orden posicional)',
        id="DuplicateCheckResult",
    ),
    pytest.param(
        "ungraph.domain.entities.document",
        "Document",
        {"filename", "file_type", "metadata"},
        "ingesta (troceador propio): document.filename, document.file_type, document.metadata",
        id="Document",
    ),
]


@pytest.mark.parametrize("module, cls_name, names, where", DATACLASS_CONTRACT)
def test_consumer_reads_dataclass_fields(module, cls_name, names, where):
    cls = _resolve(module, cls_name)
    assert dataclasses.is_dataclass(
        cls
    ), f"{cls_name} debe seguir siendo dataclass (el consumidor usa dataclasses.fields)"
    missing = names - _fields(cls)
    assert (
        not missing
    ), f"El consumidor usa {where}; faltan campos en {cls_name}: {sorted(missing)}"


def test_duplicate_check_result_positional_order():
    from ungraph.domain.value_objects.deduplication import DuplicateCheckResult

    # El consumidor construye DuplicateCheckResult(False, "proceed", digest): el orden importa.
    names = [f.name for f in dataclasses.fields(DuplicateCheckResult)]
    assert names[:3] == [
        "should_skip_ingest",
        "reason",
        "source_sha256",
    ], f"ingesta pasa posicionalmente (skip, reason, sha256); orden actual: {names}"


def test_chunk_constructor_accepts_consumer_kwargs():
    from ungraph.domain.entities.chunk import Chunk

    params = _params(Chunk)
    for name in ("id", "page_content", "metadata", "chunk_id_consecutive"):
        assert name in params, f"El consumidor construye Chunk({name}=...) en ingesta"


def test_settings_fields_read_by_consumer():
    from ungraph.core.configuration import Settings

    fields = set(Settings.model_fields)
    for name in ("neo4j_database", "embedding_model"):
        assert (
            name in fields
        ), f"El consumidor lee get_settings().{name} (getattr) en ingesta / embeddings"


# --------------------------------------------------------------------------------------
# 5. Contrato de la fila de fragmentos (UNWIND en escritura por lotes).
# --------------------------------------------------------------------------------------

# Claves que el UNWIND del consumidor lee de `row`. ungraph debe seguir produciéndolas en
# chunk_structure_row, o un renombrado rompe la escritura en silencio.
CONSUMER_UNWIND_ROW_KEYS = {
    "filename",
    "page_number",
    "chunk_id",
    "page_content",
    "is_unitary",
    "embeddings",
    "embeddings_dimensions",
    "embedding_encoder_info",
    "chunk_id_consecutive",
    "source_document_uid",
    "source_parent_uids",
    "doi_norm",
    "primary_parent_uid",
}


def test_chunk_structure_row_keys_cover_consumer_unwind():
    from ungraph.domain.entities.chunk import Chunk
    from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
        chunk_structure_row,
    )

    chunk = Chunk(
        id="c1", page_content="texto", metadata={"filename": "f.md", "page_number": 1}
    )
    keys = set(chunk_structure_row(chunk))
    missing = CONSUMER_UNWIND_ROW_KEYS - keys
    assert not missing, (
        "El consumidor (su consulta por lotes) lee estas claves de row y chunk_structure_row no las trae: "
        f"{sorted(missing)}"
    )


def test_lineage_params_keys_used_by_consumer():
    from ungraph.domain.entities.chunk import Chunk
    from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
        _chunk_lineage_params,
        chunk_lineage_params,
    )

    chunk = Chunk(id="c1", page_content="texto", metadata={})
    expected = {
        "source_document_uid",
        "source_parent_uids",
        "doi_norm",
        "primary_parent_uid",
    }
    for fn in (_chunk_lineage_params, chunk_lineage_params):
        missing = expected - set(fn(chunk))
        assert (
            not missing
        ), f"ungraph_batch_write.chunk_row lee {sorted(missing)} de {fn.__name__}()"


def test_merge_retrieval_context_view_signature():
    from ungraph.utils.graph_operations import merge_retrieval_context_view

    params = _params(merge_retrieval_context_view)
    for name in (
        "tx",
        "parent_chunk_id",
        "optimized_text",
        "strategy",
        "token_estimate",
    ):
        assert (
            name in params
        ), f"escritura por lotes llama merge_retrieval_context_view(tx, {name}=...)"
