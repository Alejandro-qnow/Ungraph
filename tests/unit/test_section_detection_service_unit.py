"""Unit: detección de secciones IEEE sobre markdown post-Docling
(``section_detection_service.py``). El fixture ``REPEATED_HEADER_SNIPPET``
está tomado literalmente de
``benchmarks/domains/corpus_c/corpus/2609.15728_...software_stack_for_entanglement_bas.md``
(Docling repite la cabecera de sección en cada página)."""

from __future__ import annotations

import pytest

from ungraph.infrastructure.services.section_detection_service import (
    SectionDetectionService,
)

pytestmark = pytest.mark.unit

# Recorte real de 2609.15728 (corpus_c): "I. INTRODUCTION" se repite
# 3 veces consecutivas (cabecera de página) antes de pasar a la siguiente
# sección real.
REPEATED_HEADER_SNIPPET = """quantum scheduling, hardware-software co-design

I. INTRODUCTION
Distributed quantum computing (DQC) offers a path toward scaling beyond the
limitations of monolithic processors.

I. INTRODUCTION
These functional attributes present a large design space in terms of
optimal local and remote protocols.

I. INTRODUCTION
An ideal software framework for DQC must extend existing monolithic
software frameworks.

III. SOFTWARE ARCHITECTURE
We now describe the modular, topology-aware software stack.

V. RESULTS
We evaluate the stack on representative distributed workloads.
"""

NO_SECTIONS_TEXT = """Expressivity of IQP Feature-Map Quantum Kernels via Reproducing Kernel
Hilbert Spaces. Quantum kernels are among the most promising methods in
quantum machine learning.
"""


def test_collapses_consecutive_repeated_page_headers():
    svc = SectionDetectionService()
    sections = svc.detect_sections(REPEATED_HEADER_SNIPPET)
    assert [s.title for s in sections] == ["INTRODUCTION", "SOFTWARE ARCHITECTURE", "RESULTS"]


def test_assigns_sequential_order():
    svc = SectionDetectionService()
    sections = svc.detect_sections(REPEATED_HEADER_SNIPPET)
    assert [s.order for s in sections] == [0, 1, 2]


def test_no_sections_returns_empty_list():
    svc = SectionDetectionService()
    assert svc.detect_sections(NO_SECTIONS_TEXT) == []


def test_section_for_offset_finds_containing_section():
    svc = SectionDetectionService()
    sections = svc.detect_sections(REPEATED_HEADER_SNIPPET)
    results_offset = REPEATED_HEADER_SNIPPET.index("We evaluate the stack")
    found = svc.section_for_offset(sections, results_offset)
    assert found is not None
    assert found.title == "RESULTS"


def test_section_for_offset_before_first_section_is_none():
    svc = SectionDetectionService()
    sections = svc.detect_sections(REPEATED_HEADER_SNIPPET)
    found = svc.section_for_offset(sections, 0)
    assert found is None


def test_coverage_ratio_mixed_corpus():
    svc = SectionDetectionService()
    ratio = svc.coverage_ratio([REPEATED_HEADER_SNIPPET, NO_SECTIONS_TEXT])
    assert ratio == 0.5
