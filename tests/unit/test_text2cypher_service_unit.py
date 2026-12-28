"""Unit: ``Text2CypherRetriever`` -- LLM mockeado, sin tocar Neo4j.
Foco: la guarda de seguridad (rechaza CREATE/MERGE/DELETE/SET/DROP/REMOVE/
DETACH) debe actuar ANTES de cualquier intento de ejecución, y LIMIT debe
inyectarse si el LLM no lo puso."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from ungraph.infrastructure.services.text2cypher_service import Text2CypherRetriever

pytestmark = pytest.mark.unit


def _llm_returning(text: str) -> MagicMock:
    llm = MagicMock()
    response = MagicMock()
    response.content = text
    llm.invoke.return_value = response
    return llm


def test_generate_cypher_strips_markdown_fences():
    llm = _llm_returning("```cypher\nMATCH (c:Chunk) RETURN c LIMIT 5\n```")
    retriever = Text2CypherRetriever(llm, database="testdb")
    cypher = retriever.generate_cypher("dame 5 chunks")
    assert cypher == "MATCH (c:Chunk) RETURN c LIMIT 5"


@pytest.mark.parametrize(
    "forbidden_query",
    [
        "MATCH (c:Chunk) DETACH DELETE c",
        "CREATE (n:Chunk {chunk_id: 'x'})",
        "MATCH (c:Chunk) SET c.page_content = 'hacked'",
        "MATCH (c:Chunk) MERGE (x:Evil)",
        "MATCH (n) REMOVE n.page_content",
        "DROP INDEX chunk_content",
    ],
)
def test_generate_cypher_rejects_write_queries(forbidden_query):
    llm = _llm_returning(forbidden_query)
    retriever = Text2CypherRetriever(llm, database="testdb")
    with pytest.raises(ValueError, match="solo ejecuta consultas de lectura"):
        retriever.generate_cypher("haz algo")


def test_generate_cypher_injects_limit_when_missing():
    llm = _llm_returning("MATCH (c:Chunk) RETURN c")
    retriever = Text2CypherRetriever(llm, database="testdb", max_results=10)
    cypher = retriever.generate_cypher("dame chunks")
    assert cypher == "MATCH (c:Chunk) RETURN c\nLIMIT 10"


def test_generate_cypher_keeps_existing_limit():
    llm = _llm_returning("MATCH (c:Chunk) RETURN c LIMIT 3")
    retriever = Text2CypherRetriever(llm, database="testdb", max_results=25)
    cypher = retriever.generate_cypher("dame chunks")
    assert cypher == "MATCH (c:Chunk) RETURN c LIMIT 3"


def test_query_does_not_touch_neo4j_when_rejected():
    llm = _llm_returning("MATCH (c:Chunk) DETACH DELETE c")
    retriever = Text2CypherRetriever(llm, database="testdb")
    with patch("ungraph.utils.graph_operations.graph_session") as fake_session:
        with pytest.raises(ValueError):
            retriever.query("borra todo")
        fake_session.assert_not_called()


def test_query_executes_safe_cypher_and_closes_driver():
    llm = _llm_returning("MATCH (c:Chunk) RETURN c.chunk_id AS id LIMIT 2")
    retriever = Text2CypherRetriever(llm, database="testdb")

    fake_driver = MagicMock()
    fake_session = MagicMock()
    fake_driver.session.return_value.__enter__.return_value = fake_session
    fake_session.run.return_value.data.return_value = [{"id": "chunk-1"}]

    with patch(
        "ungraph.utils.graph_operations.graph_session", return_value=fake_driver
    ):
        cypher, rows = retriever.query("dame 2 chunks")

    assert cypher == "MATCH (c:Chunk) RETURN c.chunk_id AS id LIMIT 2"
    assert rows == [{"id": "chunk-1"}]
    fake_driver.close.assert_called_once()


@pytest.mark.parametrize(
    "query",
    [
        "LOAD CSV FROM 'http://169.254.169.254/' AS l RETURN l",
        "LOAD/**/CSV FROM 'file:///etc/passwd' AS l RETURN l",
        "CALL apoc.load.json('http://x') YIELD value RETURN value",
        "CALL `apoc`.`cypher`.`runWrite`('x', {}) YIELD value RETURN value",
        "CALL/**/dbms.listConfig() YIELD name RETURN name",
        "CALL gds.graph.drop('g')",
        "RETURN apoc.text.join(['a'], '')",
        "SHOW USERS",
        "USE system MATCH (n) RETURN n",
        "MATCH (n) FOREACH (x IN [1] | CREATE (:A))",
        "MATCH (n) \\u0044ELETE n",
    ],
)
def test_generate_cypher_rejects_io_procedures_and_escapes(query):
    retriever = Text2CypherRetriever(_llm_returning(query), database="testdb")
    with pytest.raises(ValueError, match="solo ejecuta consultas de lectura"):
        retriever.generate_cypher("haz algo")


@pytest.mark.parametrize(
    "query",
    [
        "CALL db.index.fulltext.queryNodes('chunk_content', 'x') YIELD node RETURN node LIMIT 5",
        "MATCH (c:Chunk) CALL { WITH c RETURN 1 AS x } RETURN x LIMIT 5",
        "MATCH (c:Chunk) CALL (c) { RETURN 1 AS x } RETURN x LIMIT 5",
        "MATCH (c:Chunk) RETURN c LIMIT 5;",
        "MATCH (c:Chunk) WHERE c.page_content CONTAINS 'use set // call' RETURN c LIMIT 5",
    ],
)
def test_generate_cypher_allows_read_queries(query):
    retriever = Text2CypherRetriever(_llm_returning(query), database="testdb")
    assert retriever.generate_cypher("lee") == query


def test_query_opens_a_read_only_session():
    from neo4j import READ_ACCESS

    retriever = Text2CypherRetriever(_llm_returning("RETURN 1 LIMIT 1"), database="db")
    fake_driver = MagicMock()
    with patch(
        "ungraph.utils.graph_operations.graph_session", return_value=fake_driver
    ):
        retriever.query("x")
    fake_driver.session.assert_called_once_with(
        database="db", default_access_mode=READ_ACCESS
    )


def test_limit_inside_a_string_does_not_count_as_limit():
    query = "MATCH (c:Chunk) WHERE c.page_content CONTAINS 'limit' RETURN c"
    retriever = Text2CypherRetriever(_llm_returning(query), database="testdb")
    assert retriever.generate_cypher("lee").endswith("\nLIMIT 25")
