"""Unit: identificadores interpolados en Cypher (sin Neo4j real).

Los valores de datos van como parámetros; los identificadores (índices,
etiquetas, propiedades, tipos de relación, profundidades, nombres de grafo
GDS) no pueden parametrizarse en Cypher, así que se validan con
``ungraph.utils.cypher_identifiers`` antes de interpolarse. Estas pruebas
capturan la consulta con dobles del driver y comprueban que ningún payload
de inyección llega al texto Cypher.
"""

from __future__ import annotations

from typing import Any, List, Tuple

import pytest

pytestmark = pytest.mark.unit

INJECTIONS = [
    "Chunk) DETACH DELETE n //",
    "Chunk`) DETACH DELETE n //",
    "`Chunk`",
    "Chunk'",
    'Chunk"',
    "Chunk Label",
    "Chunk\n",
    "Chunk;",
    "Chunk-1",
    "Chunk.prop",
    "",
    " ",
    "1Chunk",
    "Chünk",
    "Ch\u202eunk",
    "Ｃhunk",
]


# ---------------------------------------------------------------- dobles
class _Row(dict):
    def __missing__(self, key: str) -> Any:
        return 1


class _Result:
    def single(self) -> _Row:
        return _Row(exists=False)

    def data(self) -> list:
        return []

    def consume(self) -> Any:
        class _C:
            class counters:
                nodes_deleted = 0

        return _C()

    def __iter__(self):
        return iter([])


class _Tx:
    def __init__(self, sink: List[Tuple[str, dict]]) -> None:
        self._sink = sink

    def run(self, query: str, *args: Any, **params: Any) -> _Result:
        if args and isinstance(args[0], dict):
            params = {**args[0], **params}
        self._sink.append((query, params))
        return _Result()


class _Session:
    def __init__(self, sink: List[Tuple[str, dict]]) -> None:
        self._sink = sink

    def __enter__(self) -> "_Session":
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def run(self, query: str, *args: Any, **params: Any) -> _Result:
        return _Tx(self._sink).run(query, *args, **params)

    def execute_write(self, fn: Any, *a: Any, **k: Any) -> Any:
        return fn(_Tx(self._sink), *a, **k)

    execute_read = execute_write


class _Driver:
    def __init__(self) -> None:
        self.queries: List[Tuple[str, dict]] = []

    def session(self, **_: Any) -> _Session:
        return _Session(self.queries)

    def close(self) -> None:
        pass


def _all_text(driver: _Driver) -> str:
    return "\n".join(q for q, _ in driver.queries)


# ---------------------------------------------------------------- validador
class TestValidator:
    def test_identifier_accepts_plain_names(self) -> None:
        from ungraph.utils.cypher_identifiers import cypher_identifier

        for ok in ["Chunk", "chunk_embeddings", "_x", "a1_B2", "community_id"]:
            assert cypher_identifier(ok, "label") == ok

    @pytest.mark.parametrize("bad", INJECTIONS + [None, 3, b"Chunk"])
    def test_identifier_rejects_injection_and_non_strings(self, bad: Any) -> None:
        from ungraph.utils.cypher_identifiers import cypher_identifier

        with pytest.raises(ValueError, match="label"):
            cypher_identifier(bad, "label")

    def test_identifier_rejects_overlong(self) -> None:
        from ungraph.utils.cypher_identifiers import cypher_identifier

        with pytest.raises(ValueError):
            cypher_identifier("a" * 200, "label")

    def test_relationship_type_reuses_existing_rule(self) -> None:
        from ungraph.utils.cypher_identifiers import cypher_relationship_type

        assert cypher_relationship_type("NEXT_CHUNK", "rel") == "NEXT_CHUNK"
        for bad in ["next_chunk", "A`B", "A B", "", "A]->() DELETE", "A\n", "1A"]:
            with pytest.raises(ValueError, match="rel"):
                cypher_relationship_type(bad, "rel")

    @pytest.mark.parametrize(
        "ok", ["spanish", "standard", "standard-no-stop-words", "url_or_email"]
    )
    def test_analyzer_allows_real_neo4j_names(self, ok: str) -> None:
        from ungraph.utils.cypher_identifiers import cypher_analyzer

        assert cypher_analyzer(ok, "analyzer") == ok

    @pytest.mark.parametrize(
        "bad", ["x', `fulltext.eventually_consistent`: true //", "a b", "A", "", "-x"]
    )
    def test_analyzer_rejects_quotes_spaces_and_caps(self, bad: str) -> None:
        from ungraph.utils.cypher_identifiers import cypher_analyzer

        with pytest.raises(ValueError, match="analyzer"):
            cypher_analyzer(bad, "analyzer")

    def test_bounded_int(self) -> None:
        from ungraph.utils.cypher_identifiers import bounded_int

        assert bounded_int(2, 1, 5, "depth") == 2
        for bad in [0, -1, 6, 10**12, 1.5, "2", None, True, float("nan")]:
            with pytest.raises(ValueError, match="depth"):
                bounded_int(bad, 1, 5, "depth")

    def test_database_name(self) -> None:
        from ungraph.utils.cypher_identifiers import cypher_database_name

        assert cypher_database_name("my-db.v2", "database") == "my-db.v2"
        for bad in ["a`b", "a b", "", "x`; DROP DATABASE neo4j //", "-a"]:
            with pytest.raises(ValueError, match="database"):
                cypher_database_name(bad, "database")


# ---------------------------------------------------------------- índices
def _index_service() -> Tuple[Any, _Driver]:
    from ungraph.infrastructure.services.neo4j_index_service import (
        Neo4jIndexService,
    )

    svc = Neo4jIndexService()
    drv = _Driver()
    svc._driver = drv
    return svc, drv


class TestIndexService:
    @pytest.mark.parametrize("bad", INJECTIONS)
    def test_vector_index_rejects_bad_identifiers(self, bad: str) -> None:
        for kwargs in (
            dict(index_name=bad, node_label="Chunk", property_name="e"),
            dict(index_name="i", node_label=bad, property_name="e"),
            dict(index_name="i", node_label="Chunk", property_name=bad),
        ):
            svc, drv = _index_service()
            with pytest.raises(ValueError):
                svc.setup_vector_index(dimensions=384, **kwargs)
            assert drv.queries == []

    @pytest.mark.parametrize("dims", [0, -3, 10**9, "384; DROP", 1.5, True])
    def test_vector_index_rejects_bad_dimensions(self, dims: Any) -> None:
        svc, drv = _index_service()
        with pytest.raises(ValueError):
            svc.setup_vector_index("i", "Chunk", "e", dims)
        assert drv.queries == []

    def test_vector_index_valid_query(self) -> None:
        svc, drv = _index_service()
        svc.setup_vector_index("chunk_embeddings", "Chunk", "embeddings", 384)
        q = _all_text(drv)
        assert "CREATE VECTOR INDEX chunk_embeddings" in q
        assert "`vector.dimensions`: 384" in q

    @pytest.mark.parametrize("bad", INJECTIONS)
    def test_fulltext_index_rejects_bad_identifiers(self, bad: str) -> None:
        for kwargs in (
            dict(index_name=bad, node_label="Chunk", property_name="p"),
            dict(index_name="i", node_label=bad, property_name="p"),
            dict(index_name="i", node_label="Chunk", property_name=bad),
        ):
            svc, drv = _index_service()
            with pytest.raises(ValueError):
                svc.setup_fulltext_index(**kwargs)
            assert drv.queries == []

    def test_fulltext_index_rejects_injected_analyzer(self) -> None:
        svc, drv = _index_service()
        with pytest.raises(ValueError):
            svc.setup_fulltext_index(
                "i",
                "Chunk",
                "p",
                analyzer="x', `fulltext.eventually_consistent`: true //",
            )
        assert drv.queries == []

    def test_fulltext_index_accepts_hyphenated_analyzer(self) -> None:
        svc, drv = _index_service()
        svc.setup_fulltext_index("i", "Chunk", "p", analyzer="standard-no-stop-words")
        assert "'standard-no-stop-words'" in _all_text(drv)

    @pytest.mark.parametrize("bad", INJECTIONS)
    def test_regular_index_rejects_bad_identifiers(self, bad: str) -> None:
        for kwargs in (
            dict(index_name=bad, node_label="Chunk", property_name="p"),
            dict(index_name="i", node_label=bad, property_name="p"),
            dict(index_name="i", node_label="Chunk", property_name=bad),
        ):
            svc, drv = _index_service()
            with pytest.raises(ValueError):
                svc.setup_regular_index(**kwargs)
            assert drv.queries == []

    @pytest.mark.parametrize("bad", INJECTIONS)
    def test_drop_index_rejects_bad_name(self, bad: str) -> None:
        svc, drv = _index_service()
        with pytest.raises(ValueError):
            svc.drop_index(bad)
        assert drv.queries == []

    def test_drop_index_passes_vector_name_as_parameter(self) -> None:
        svc, drv = _index_service()
        # fuerza el camino de respaldo: el DROP INDEX falla, se usa el procedimiento
        calls = {"n": 0}
        real_run = _Tx.run

        def flaky(self: _Tx, query: str, *a: Any, **k: Any) -> _Result:
            calls["n"] += 1
            if query.startswith("DROP INDEX"):
                raise RuntimeError("boom")
            return real_run(self, query, *a, **k)

        _Tx.run = flaky  # type: ignore[method-assign]
        try:
            svc.drop_index("chunk_embeddings")
        finally:
            _Tx.run = real_run  # type: ignore[method-assign]
        proc = [(q, p) for q, p in drv.queries if "db.index.vector.drop" in q]
        assert proc, "no se intentó el borrado del índice vectorial"
        q, params = proc[0]
        assert "'chunk_embeddings'" not in q
        assert "$index_name" in q
        assert params.get("index_name") == "chunk_embeddings"

    @pytest.mark.parametrize("bad", INJECTIONS)
    def test_clean_graph_rejects_bad_label(self, bad: str) -> None:
        svc, drv = _index_service()
        with pytest.raises(ValueError):
            svc.clean_graph(node_labels=["Chunk", bad])
        # validación previa: ni siquiera se borra el primer label válido
        assert drv.queries == []

    def test_clean_graph_valid_labels(self) -> None:
        svc, drv = _index_service()
        svc.clean_graph(node_labels=["Chunk", "Entity"])
        assert "MATCH (n:Chunk) DETACH DELETE n" in _all_text(drv)
        assert "MATCH (n:Entity) DETACH DELETE n" in _all_text(drv)


# ---------------------------------------------------------------- GDS
def _gds() -> Tuple[Any, _Driver]:
    from ungraph.infrastructure.services.gds_service import GDSService

    svc = GDSService()
    drv = _Driver()
    svc._driver = drv
    svc._gds_available = True
    return svc, drv


class TestGDSService:
    @pytest.mark.parametrize("bad", INJECTIONS)
    def test_write_property_rejected(self, bad: str) -> None:
        svc, drv = _gds()
        with pytest.raises(ValueError):
            svc.detect_communities(write_property=bad)
        assert drv.queries == []

    @pytest.mark.parametrize(
        "bad",
        ["next_chunk", "A', 'B", "A`B", "A B", "", "A]) DETACH DELETE n //"],
    )
    def test_relationship_types_rejected(self, bad: str) -> None:
        svc, drv = _gds()
        with pytest.raises(ValueError):
            svc.detect_communities(relationship_types=["NEXT_CHUNK", bad])
        assert drv.queries == []

    def test_graph_name_is_a_parameter_not_interpolated(self) -> None:
        payload = "g') YIELD x CALL db.dropData() //"
        svc, drv = _gds()
        for algo in ("louvain", "leiden"):
            drv.queries.clear()
            try:
                svc.detect_communities(graph_name=payload, algorithm=algo)
            except ValueError:
                # rechazar el nombre también es aceptable
                continue
            assert payload not in _all_text(drv)
            assert any(p.get("graph_name") == payload for _, p in drv.queries)

    def test_default_calls_still_work_and_use_parameters(self) -> None:
        svc, drv = _gds()
        out = svc.detect_communities()
        text = _all_text(drv)
        assert "'chunk-graph'" not in text
        assert "'community_id'" not in text
        assert out["write_property"] == "community_id"
        projects = [(q, p) for q, p in drv.queries if "gds.graph.project" in q]
        assert projects and projects[0][1]["rel_types"] == ["NEXT_CHUNK", "MENTIONS"]
        writes = [(q, p) for q, p in drv.queries if ".write(" in q]
        assert writes and writes[0][1]["write_property"] == "community_id"

    @pytest.mark.parametrize("bad", INJECTIONS)
    def test_community_summaries_reject_bad_property(self, bad: str) -> None:
        svc, drv = _gds()
        with pytest.raises(ValueError):
            svc.generate_community_summaries(llm=object(), community_property=bad)
        assert drv.queries == []


# ---------------------------------------------------------------- patrones
class TestSearchPatterns:
    @pytest.mark.parametrize("bad", INJECTIONS)
    def test_parent_child_rejects(self, bad: str) -> None:
        from ungraph.infrastructure.services.graphrag_search_patterns import (
            GraphRAGSearchPatterns as P,
        )

        for kw in (
            dict(parent_label=bad),
            dict(child_label=bad),
            dict(relationship_type=bad),
        ):
            with pytest.raises(ValueError):
                P.parent_child_retriever("q", **kw)

    @pytest.mark.parametrize("bad", INJECTIONS)
    def test_graph_enhanced_rejects(self, bad: str) -> None:
        from ungraph.infrastructure.services.advanced_search_patterns import (
            AdvancedSearchPatterns as A,
        )

        for kw in (dict(entity_label=bad), dict(mentions_relationship=bad)):
            with pytest.raises(ValueError):
                A.graph_enhanced_vector_search("q", [0.1], **kw)

    @pytest.mark.parametrize(
        "depth", [0, -1, 4, 10**9, 1.5, "2", "2]-() DETACH DELETE n //", None, True]
    )
    def test_local_retriever_rejects_bad_depth(self, depth: Any) -> None:
        from ungraph.infrastructure.services.advanced_search_patterns import (
            AdvancedSearchPatterns as A,
        )

        with pytest.raises(ValueError):
            A.local_retriever("q", max_depth=depth)

    def test_local_retriever_valid_depth(self) -> None:
        from ungraph.infrastructure.services.advanced_search_patterns import (
            AdvancedSearchPatterns as A,
        )

        query, _ = A.local_retriever("q", max_depth=3)
        assert "[*1..3]" in query

    def test_label_with_trailing_newline_is_rejected(self) -> None:
        from ungraph.infrastructure.services.graphrag_search_patterns import (
            GraphRAGSearchPatterns as P,
        )

        with pytest.raises(ValueError):
            P.parent_child_retriever("q", parent_label="Page\n")


# ---------------------------------------------------------------- tabular
class TestTabularRepository:
    def _proposal(self, **mapping_kw: Any) -> Any:
        from ungraph.domain.value_objects.tabular_schema import (
            ColumnMapping,
            ColumnRole,
            TabularSchemaProposal,
        )

        return TabularSchemaProposal(
            source="s",
            row_node_label="Order",
            row_key_columns=["id"],
            columns=[
                ColumnMapping(column="id", role=ColumnRole.NODE_KEY),
                ColumnMapping(column="amount", role=ColumnRole.ATTRIBUTE, **mapping_kw),
            ],
        )

    def test_explicit_property_name_with_backtick_is_rejected(self) -> None:
        from ungraph.infrastructure.repositories.neo4j_tabular_repository import (
            Neo4jTabularRepository,
        )

        repo = Neo4jTabularRepository()
        prop = "a` = 1 DETACH DELETE n //"
        with pytest.raises(ValueError):
            repo._build_query(self._proposal(property_name=prop))

    def test_explicit_target_key_property_with_backtick_is_rejected(self) -> None:
        from ungraph.domain.value_objects.tabular_schema import (
            ColumnMapping,
            ColumnRole,
            TabularSchemaProposal,
        )
        from ungraph.infrastructure.repositories.neo4j_tabular_repository import (
            Neo4jTabularRepository,
        )

        prop = "k`}) DETACH DELETE n //"
        proposal = TabularSchemaProposal(
            source="s",
            row_node_label="Order",
            row_key_columns=["id"],
            columns=[
                ColumnMapping(column="id", role=ColumnRole.NODE_KEY),
                ColumnMapping(
                    column="cust",
                    role=ColumnRole.RELATION_FK,
                    target_label="Customer",
                    target_key_property=prop,
                ),
            ],
        )
        repo = Neo4jTabularRepository()
        with pytest.raises(ValueError):
            repo._build_query(proposal)
        with pytest.raises(ValueError):
            repo._constraint_statements(proposal)


# ---------------------------------------------------------------- otros
class TestOtherCallSites:
    @pytest.mark.parametrize("bad", ["a`b", "x`; DROP DATABASE neo4j //", "a b", ""])
    def test_un_pipeline_ensure_database_rejects_bad_name(
        self, bad: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from ungraph.application.un_pipeline import UnPipeline

        drv = _Driver()
        monkeypatch.setattr("ungraph.utils.graph_operations.graph_session", lambda: drv)
        pipe = object.__new__(UnPipeline)
        pipe._target = {"database": bad}
        with pytest.raises(ValueError):
            pipe._ensure_database()
        assert drv.queries == []

    def test_scratch_relationship_type_rejected(self) -> None:
        from ungraph.evaluation.knowledge_discovery import (
            detect_entity_communities_attributed,
        )

        drv = _Driver()
        with pytest.raises(ValueError):
            detect_entity_communities_attributed(
                drv, scratch_relationship_type="X]-() DETACH DELETE n //"
            )
        assert drv.queries == []
