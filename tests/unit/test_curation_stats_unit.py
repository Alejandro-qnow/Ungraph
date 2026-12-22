"""Unit: agregación read-only de curation_state (ungraph.evaluation.curation_stats)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from ungraph.evaluation.curation_stats import (
    CurationStateStats,
    collect_curation_state_stats,
)

pytestmark = pytest.mark.unit


def _fake_driver(rel_rows, fact_rows):
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    session.run.side_effect = [rel_rows, fact_rows]
    return driver


def test_collect_curation_state_stats_aggregates_both_queries():
    rel_rows = [{"state": "Curated", "c": 3}, {"state": "Invalid", "c": 1}]
    fact_rows = [{"state": "Extracted", "c": 5}]
    driver = _fake_driver(rel_rows, fact_rows)

    stats = collect_curation_state_stats(driver, database="neo4j")

    assert stats.relation_counts == {"Curated": 3, "Invalid": 1}
    assert stats.fact_counts == {"Extracted": 5}
    assert stats.relation_invalid_ratio == 0.25


def test_relation_invalid_ratio_is_none_when_nothing_critiqued():
    stats = CurationStateStats(
        relation_counts={"Extracted": 10},
        fact_counts={},
        collected_at_utc="2026-10-26T00:00:00Z",
    )
    assert stats.relation_invalid_ratio is None


def test_to_json_obj_is_serializable():
    stats = CurationStateStats(
        relation_counts={"Curated": 2, "Invalid": 2},
        fact_counts={"Extracted": 1},
        collected_at_utc="2026-10-26T00:00:00Z",
    )
    obj = stats.to_json_obj()
    assert obj["relation_invalid_ratio"] == 0.5
    assert obj["relation_counts"] == {"Curated": 2, "Invalid": 2}
