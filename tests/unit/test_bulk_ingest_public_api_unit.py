"""Unit: ``ungraph.bulk_ingest_documents`` (API pública, antes solo CLI/caso de uso)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import ungraph

pytestmark = pytest.mark.unit


def test_bulk_ingest_documents_is_exported():
    assert callable(ungraph.bulk_ingest_documents)
    assert "bulk_ingest_documents" in ungraph.__all__


def test_bulk_ingest_documents_delegates_to_use_case_and_closes():
    fake_bulk = MagicMock()
    fake_bulk.execute.return_value = [
        ("a.md", "ok", None),
        ("b.md", "skipped", "duplicate"),
    ]
    with patch(
        "ungraph.application.dependencies.create_bulk_ingest_documents_use_case",
        return_value=fake_bulk,
    ):
        result = ungraph.bulk_ingest_documents(["a.md", "b.md"], chunk_size=500)

    assert result == [("a.md", "ok", None), ("b.md", "skipped", "duplicate")]
    fake_bulk.execute.assert_called_once()
    fake_bulk.close.assert_called_once()
