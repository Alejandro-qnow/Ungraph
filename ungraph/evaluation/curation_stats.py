"""
Estadísticas read-only de ``curation_state`` sobre el grafo (auto-evaluación / drift).

El harness propose->critique->verify (``ungraph.reasoning.agentic``, cableado en
``KnowledgeMiningUseCase`` cuando ``inference_critique_enabled=True``) deja cada
``Relation``/``Fact`` en ``Extracted`` (sin crítica), ``Curated`` o ``Invalid``. Este
módulo agrega esos conteos para que un agente consumidor (vía MCP) pueda preguntar
"¿me estoy desviando?" sin tener que escribir Cypher a mano.

No muta el grafo.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

from neo4j import Driver


@dataclass(frozen=True)
class CurationStateStats:
    """Conteos de ``curation_state`` para relaciones y facts, con ratio de invalidez."""

    relation_counts: Mapping[str, int]
    fact_counts: Mapping[str, int]
    collected_at_utc: str
    database: str = "neo4j"

    @property
    def relation_invalid_ratio(self) -> Optional[float]:
        """Fracción Invalid sobre lo criticado (Curated+Invalid); None si nada se criticó."""
        curated = self.relation_counts.get("Curated", 0)
        invalid = self.relation_counts.get("Invalid", 0)
        total_critiqued = curated + invalid
        if total_critiqued == 0:
            return None
        return round(invalid / total_critiqued, 4)

    def to_json_obj(self) -> Dict[str, Any]:
        d = asdict(self)
        d["relation_counts"] = dict(self.relation_counts)
        d["fact_counts"] = dict(self.fact_counts)
        d["relation_invalid_ratio"] = self.relation_invalid_ratio
        return d


def collect_curation_state_stats(
    driver: Driver,
    *,
    database: str = "neo4j",
) -> CurationStateStats:
    """Agrega ``curation_state`` sobre todas las relaciones extraídas y los :Fact.

    Las relaciones extraídas usan tipos dinámicos (``relation_type`` del dominio), por
    eso se agrega sobre ``()-[r]->()`` filtrando por la presencia de la propiedad en
    vez de un tipo fijo de relación Neo4j.
    """
    rel_q = """
    MATCH ()-[r]->()
    WHERE r.curation_state IS NOT NULL
    RETURN r.curation_state AS state, count(*) AS c
    """
    fact_q = """
    MATCH (f:Fact)
    WHERE f.curation_state IS NOT NULL
    RETURN f.curation_state AS state, count(*) AS c
    """
    rel_counts: Dict[str, int] = {}
    fact_counts: Dict[str, int] = {}
    with driver.session(database=database) as session:
        for rec in session.run(rel_q):
            rel_counts[str(rec["state"])] = int(rec["c"])
        for rec in session.run(fact_q):
            fact_counts[str(rec["state"])] = int(rec["c"])
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return CurationStateStats(
        relation_counts=rel_counts,
        fact_counts=fact_counts,
        collected_at_utc=ts,
        database=database,
    )
