"""Unit: ``UnPipeline`` (orquestador de ingesta en ungraph/application/)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ungraph.application.retry_policy import RetryPolicy
from ungraph.application.un_pipeline import PipelineResult, UnPipeline

pytestmark = pytest.mark.unit


def _fake_bulk(execute_side_effect):
    fake = MagicMock()
    fake.execute.side_effect = execute_side_effect
    return fake


def test_graph_shape_optimizer_not_none_raises():
    with pytest.raises(NotImplementedError):
        UnPipeline(
            sources=["a.md"],
            target={"database": "x"},
            graph_shape_optimizer="something",
        )


def test_non_ingestable_pattern_raises():
    with pytest.raises(ValueError, match="descriptivo"):
        UnPipeline(
            sources=["a.md"],
            target={"database": "x"},
            graph_shape_pattern="GRAPHRAG_ENTITY_COMMUNITY",
        )


def test_missing_database_key_raises():
    with pytest.raises(KeyError):
        UnPipeline(sources=["a.md"], target={})


def test_no_sources_raises():
    with pytest.raises(ValueError):
        UnPipeline(sources=[], target={"database": "x"})


def test_raw_folder_resolves_supported_files(tmp_path):
    (tmp_path / "doc.md").write_text("hola", encoding="utf-8")
    (tmp_path / "ignore.exe").write_bytes(b"\x00")
    pipeline = UnPipeline(raw_folder=tmp_path, target={"database": "x"})
    assert pipeline._paths == [tmp_path / "doc.md"]


def test_run_happy_path_no_retry():
    outcomes = [(Path("a.md"), "ok", "uid-1")]
    fake_bulk = _fake_bulk([outcomes])
    with patch(
        "ungraph.application.un_pipeline.create_bulk_ingest_documents_use_case",
        return_value=fake_bulk,
    ):
        pipeline = UnPipeline(
            sources=["a.md"],
            target={"database": "x", "ensure_database": False},
        )
        result = pipeline.run()

    assert isinstance(result, PipelineResult)
    assert result.ok == 1 and result.error == 0 and result.skipped == 0
    assert result.attempts_used == 1
    assert result.database == "x"
    assert result.pattern_name == "FILE_PAGE_CHUNK"
    fake_bulk.close.assert_called_once()


def test_run_retries_only_failed_paths_until_ok():
    first = [(Path("a.md"), "ok", "uid-1"), (Path("b.md"), "error", "boom")]
    second = [(Path("b.md"), "ok", "uid-2")]
    fake_bulk = _fake_bulk([first, second])
    with (
        patch(
            "ungraph.application.un_pipeline.create_bulk_ingest_documents_use_case",
            return_value=fake_bulk,
        ),
        patch("time.sleep"),
    ):
        pipeline = UnPipeline(
            sources=["a.md", "b.md"],
            target={"database": "x", "ensure_database": False},
            retry_policy=True,
        )
        result = pipeline.run()

    assert result.ok == 2
    assert result.error == 0
    assert result.attempts_used == 2
    # segunda llamada a execute() debe haber recibido solo la ruta fallida
    second_call_paths = fake_bulk.execute.call_args_list[1].args[0]
    assert second_call_paths == [Path("b.md")]


def test_run_retry_exhausts_attempts_keeps_error():
    always_error = [Path("a.md"), "error", "boom"]
    fake_bulk = _fake_bulk([[tuple(always_error)], [tuple(always_error)]])
    with (
        patch(
            "ungraph.application.un_pipeline.create_bulk_ingest_documents_use_case",
            return_value=fake_bulk,
        ),
        patch("time.sleep"),
    ):
        pipeline = UnPipeline(
            sources=["a.md"],
            target={"database": "x", "ensure_database": False},
            retry_policy=RetryPolicy(max_attempts=2, backoff_seconds=0.0),
        )
        result = pipeline.run()

    assert result.error == 1
    assert result.attempts_used == 2


def test_settings_override_never_calls_configure():
    outcomes = [(Path("a.md"), "ok", "uid-1")]
    fake_bulk = _fake_bulk([outcomes])
    with (
        patch(
            "ungraph.application.un_pipeline.create_bulk_ingest_documents_use_case",
            return_value=fake_bulk,
        ),
        patch("ungraph.core.configuration.configure") as fake_configure,
    ):
        pipeline = UnPipeline(
            sources=["a.md"],
            target={"database": "x", "ensure_database": False},
            inference_mode="llm",
        )
        pipeline.run()

    fake_configure.assert_not_called()


def test_ensure_database_false_skips_graph_session():
    outcomes = [(Path("a.md"), "ok", "uid-1")]
    fake_bulk = _fake_bulk([outcomes])
    with (
        patch(
            "ungraph.application.un_pipeline.create_bulk_ingest_documents_use_case",
            return_value=fake_bulk,
        ),
        patch("ungraph.utils.graph_operations.graph_session") as fake_session,
    ):
        pipeline = UnPipeline(
            sources=["a.md"],
            target={"database": "x", "ensure_database": False},
        )
        pipeline.run()

    fake_session.assert_not_called()


def test_ensure_database_true_creates_and_polls_online():
    outcomes = [(Path("a.md"), "ok", "uid-1")]
    fake_bulk = _fake_bulk([outcomes])
    fake_driver = MagicMock()
    fake_session_cm = MagicMock()
    fake_driver.session.return_value.__enter__.return_value = fake_session_cm
    fake_session_cm.run.return_value.data.return_value = [{"currentStatus": "online"}]

    with (
        patch(
            "ungraph.application.un_pipeline.create_bulk_ingest_documents_use_case",
            return_value=fake_bulk,
        ),
        patch("ungraph.utils.graph_operations.graph_session", return_value=fake_driver),
    ):
        pipeline = UnPipeline(sources=["a.md"], target={"database": "x"})
        pipeline.run()

    fake_driver.close.assert_called_once()
