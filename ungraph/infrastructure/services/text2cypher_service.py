"""Text2Cypher / Dynamic Cypher Generation (graphrag.com/reference/).

Primera vez en el repo que un LLM genera Cypher **ejecutable directo**
contra una base real -- por eso lleva una guarda de seguridad explícita que
no existía en ningún otro patrón (todos los demás en
``graphrag_search_patterns.py``/``advanced_search_patterns.py`` solo
construyen ``(query, params)``, nunca ejecutan).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

# Escrituras, administración, lectura de archivos o red y extensiones con efectos.
_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(CREATE|MERGE|DELETE|SET|DROP|REMOVE|DETACH|INSERT|FOREACH|LOAD|SHOW|USE|ALTER"
    r"|GRANT|REVOKE|DENY|TERMINATE|APOC|DBMS)\b",
    re.IGNORECASE,
)
# CALL solo abre una subconsulta o consulta un índice.
_FORBIDDEN_CALL = re.compile(
    r"\bCALL\b(?!\s*[{(]|\s+db\.index\.(?:fulltext|vector)\.query\w+\s*\()", re.IGNORECASE
)
# Literales y comentarios: su texto no es código. Los identificadores entre acentos graves sí
# se conservan, y se reconocen aquí para que una comilla dentro de ellos no abra un literal.
_LITERAL_OR_COMMENT = re.compile(
    r"""(`[^`]*`)|'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|/\*.*?\*/|//[^\n]*""", re.DOTALL
)

_SCHEMA_DESCRIPTION = """\
Nodos (label: propiedades principales):
- File: filename, published_date
- Page: filename, page_number
- Chunk: chunk_id, page_content, filename, page_number, chunk_id_consecutive
- Entity: name, type
- Fact: subject, predicate, object, confidence
- BibliographicArticle: document_uid, title, ingested_at
- Community: community_id, summary, size
- Question: text
- Section: title, order
- Subtopic: name

Relaciones (origen -[:TIPO]-> destino):
- (File)-[:CONTAINS]->(Page)
- (Page)-[:HAS_CHUNK]->(Chunk)
- (Chunk)-[:NEXT_CHUNK]->(Chunk)
- (Chunk)-[:MENTIONS]->(Entity)
- (Chunk)-[:IN_COMMUNITY]->(Community)
- (Question)-[:HAS_QUESTION]->(Chunk)
- (Chunk)-[:PART_OF_SECTION]->(Section)
- (File)-[:BELONGS_TO_SUBTOPIC]->(Subtopic)
- (File)-[:PUBLISHED_BEFORE]->(File)
- (Fact)-[:DERIVED_FROM]->(Chunk)
"""

_PROMPT_TEMPLATE = """\
Eres un generador de Cypher para Neo4j. Dado el esquema real de abajo y una \
pregunta en lenguaje natural, genera UNA sola consulta Cypher de SOLO \
LECTURA que la responda. No expliques nada, responde solo con el Cypher \
(sin markdown, sin comentarios).

Esquema:
{schema}

Pregunta: {question}

Cypher:"""


def _strip_code_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(?:cypher)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"```\s*$", "", text)
    return text.strip()


def _code_only(cypher: str) -> str:
    """El Cypher sin el contenido de sus literales ni de sus comentarios."""
    return _LITERAL_OR_COMMENT.sub(lambda m: m.group(1) or " '' ", cypher)


def _ensure_read_only(cypher: str) -> None:
    # Cypher admite escapes de tipo barra-u fuera de los literales: esconderían una palabra bloqueada.
    code = _code_only(cypher)
    match = (
        re.search(r"\\u", cypher, re.IGNORECASE)
        or _FORBIDDEN_KEYWORDS.search(code)
        or _FORBIDDEN_CALL.search(code)
    )
    if match:
        raise ValueError(
            f"Cypher generado contiene '{match.group(0)}', que está bloqueado -- "
            "Text2CypherRetriever solo ejecuta consultas de lectura. "
            f"Cypher rechazado: {cypher!r}"
        )


def _ensure_limit(cypher: str, max_results: int) -> str:
    if re.search(r"\bLIMIT\b", _code_only(cypher), re.IGNORECASE):
        return cypher
    return f"{cypher.rstrip().rstrip(';')}\nLIMIT {max_results}"


class Text2CypherRetriever:
    """Genera Cypher desde lenguaje natural con un LLM y lo ejecuta, forzando
    solo-lectura y un ``LIMIT``. ``database`` es explícito (no global), igual
    que el resto de servicios de esta sesión (``UnPipeline``)."""

    def __init__(self, llm, *, database: str, max_results: int = 25):
        self._llm = llm
        self._database = database
        self._max_results = max_results

    def generate_cypher(self, question: str) -> str:
        from langchain_core.messages import HumanMessage

        prompt = _PROMPT_TEMPLATE.format(schema=_SCHEMA_DESCRIPTION, question=question)
        response = self._llm.invoke([HumanMessage(content=prompt)])
        raw = getattr(response, "content", str(response))
        cypher = _strip_code_fences(raw)
        _ensure_read_only(cypher)
        return _ensure_limit(cypher, self._max_results)

    def query(self, question: str) -> Tuple[str, List[Dict[str, Any]]]:
        from neo4j import READ_ACCESS

        from ungraph.utils.graph_operations import graph_session

        cypher = self.generate_cypher(question)
        driver = graph_session()
        try:
            # Segunda barrera: el servidor rechaza escrituras en una sesión de lectura.
            with driver.session(
                database=self._database, default_access_mode=READ_ACCESS
            ) as session:
                rows = session.run(cypher).data()
        finally:
            driver.close()
        return cypher, rows
