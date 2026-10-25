"""
Tipos de relación estructurales (no semánticos) producidos por el slot Infer.

``CO_OCCURS_WITH`` es una señal de proximidad textual (dos entidades aparecen en el
mismo chunk), no una afirmación verificable sobre el mundo. Las familias ``ner`` y
``pattern`` solo emiten este tipo; únicamente ``llm`` (via ``LLMGraphTransformer`` +
esquema permitido) produce relaciones tipadas semánticamente (``WORKS_FOR``, etc.).

Esta distinción importa para el harness propose->critique->verify
(``ungraph.reasoning.agentic``): criticar una ``CO_OCCURS_WITH`` con un juicio de
faithfulness es un error de categoría -- no hay una afirmación específica que
respaldar o rechazar, solo proximidad. Ver ``KnowledgeMiningUseCase._critique_relations``.
"""

from __future__ import annotations

CO_OCCURS_WITH_RELATION_TYPE = "CO_OCCURS_WITH"

STRUCTURAL_RELATION_TYPES = frozenset({CO_OCCURS_WITH_RELATION_TYPE})
"""Tipos de relación sin contenido semántico propio; excluidos de critique."""
