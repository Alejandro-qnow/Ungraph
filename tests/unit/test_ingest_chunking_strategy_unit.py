"""
Unit: ingest_document.execute() rutea el chunking según ``chunking_strategy``.

- ``chunking_strategy`` no-default (semantic/markdown_header) → ``smart_chunk``.
- ``None`` / ``recursive`` → ``chunk`` (backward-compatible).

Se mockean loader/embedding/index/repo; se usan entidades reales Document/Chunk.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ungraph.application.use_cases.ingest_document import IngestDocumentUseCase
from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.document import Document
from ungraph.domain.value_objects.document_type import DocumentType


def _fake_chunks(n: int = 2):
    return [
        Chunk(
            id=f"doc_{i}",
            page_content=f"chunk {i}",
            metadata={"filename": "doc.md", "file_type": DocumentType.MARKDOWN.value},
            chunk_id_consecutive=i,
        )
        for i in range(1, n + 1)
    ]


def _build_use_case():
    loader = MagicMock()
    doc = Document.create(
        content="# H\n\ncuerpo del documento",
        filename="doc.md",
        file_type=DocumentType.MARKDOWN.value,
        metadata={"file_path": "doc.md"},
    )
    loader.load.return_value = [doc]

    chunking = MagicMock()
    chunking.chunk.return_value = _fake_chunks()
    chunking.smart_chunk.return_value = (_fake_chunks(), {"strategy": "smart"})

    embedding = MagicMock()
    embedding.generate_embeddings_batch.side_effect = lambda chunks: [
        MagicMock(vector=[0.0], dimensions=1, encoder_info={}) for _ in chunks
    ]

    use_case = IngestDocumentUseCase(
        document_loader_service=loader,
        chunking_service=chunking,
        embedding_service=embedding,
        index_service=MagicMock(),
        chunk_repository=MagicMock(),
        inference_service=None,
    )
    return use_case, chunking


@pytest.mark.parametrize("strategy", ["semantic", "markdown_header"])
def test_non_default_strategy_routes_to_smart_chunk(strategy):
    use_case, chunking = _build_use_case()
    use_case.execute(Path("doc.md"), chunking_strategy=strategy)
    chunking.smart_chunk.assert_called_once()
    chunking.chunk.assert_not_called()
    # se propaga la estrategia normalizada
    assert chunking.smart_chunk.call_args.kwargs["preferred_strategy"] == strategy


@pytest.mark.parametrize("strategy", [None, "recursive", "RECURSIVE"])
def test_default_strategy_uses_plain_chunk(strategy):
    use_case, chunking = _build_use_case()
    kwargs = {} if strategy is None else {"chunking_strategy": strategy}
    use_case.execute(Path("doc.md"), **kwargs)
    chunking.chunk.assert_called_once()
    chunking.smart_chunk.assert_not_called()
