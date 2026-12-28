"""Integration: la escritura por lotes ``UNWIND`` deja el mismo grafo que fila a fila.

Usa la fixture ``neo4j_clean_bundle`` (skip si no hay servidor; vacía el grafo al
inicio y al final, así que no debe apuntar a una base con datos). Escribe el mismo
conjunto de chunks dos veces con nombres distintos (prefijo ``a`` fila a fila, ``b`` por
lotes) y compara nodos, propiedades (salvo las horas ``createdAt``/``updatedAt``) y relaciones sin el prefijo:

- dos archivos, dos páginas y lotes que cortan a mitad de archivo;
- chunks con saber y propiedades extra (consulta con ámbito) mezclados con chunks sin él;
- propiedades de celda/notebook;
- vista de recuperación (``RetrievalChunk``);
- reescritura (``ON MATCH``): conserva los padres si llegan vacíos.
"""

from __future__ import annotations

import pytest

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.value_objects.document_identity import (
    META_GRAPH_PROPERTIES,
    META_SABER_ID,
)
from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
    Neo4jChunkRepository,
)

pytestmark = pytest.mark.integration

A, B = "rowwise__", "batched__"


def _chunks(prefix: str, second_pass: bool = False):
    def mk(name, n, page=1, **meta):
        c = Chunk(
            id=f"{prefix}{name}_{n}",
            page_content=f"texto {name} {n}" + (" v2" if second_pass else ""),
            metadata={"filename": f"{prefix}{name}", "page_number": page, **meta},
            chunk_id_consecutive=n,
            embeddings=[0.1 * n, 0.2],
            embeddings_dimensions=2,
            embedding_encoder_info="enc",
            source_document_uid=f"uid-{name}",
            source_parent_uids=[] if second_pass else ["p1"],
        )
        if n == 1:
            c.retrieval_optimized_text = f"vista {name}"
        return c

    out = [mk("one.md", i, page=1 + (i > 2)) for i in range(1, 5)]
    out += [mk("two.md", i) for i in range(1, 3)]
    out += [
        mk(
            "scoped.md",
            i,
            **{META_SABER_ID: "s1", META_GRAPH_PROPERTIES: {"projectId": "p"}},
        )
        for i in range(1, 3)
    ]
    out += [mk("nb.ipynb", 1, cell_index=0, cell_type="code", notebook_cell_count=1)]
    return out


def _strip(value, prefix):
    if isinstance(value, str):
        return value.replace(prefix, "")
    if isinstance(value, list):
        return [_strip(v, prefix) for v in value]
    return value


def _graph(bundle, prefix: str) -> dict:
    def props(node):
        return {
            k: _strip(v, prefix)
            for k, v in dict(node).items()
            if k not in ("createdAt", "updatedAt")
        }

    with bundle["driver"].session(database=bundle["database"]) as s:
        nodes = sorted(
            (
                r["label"],
                sorted(props(r["n"]).items(), key=lambda kv: kv[0]),
                r["created"],
            )
            for r in s.run(
                "MATCH (n) WHERE coalesce(n.filename, n.parent_chunk_id, '') "
                "STARTS WITH $p RETURN labels(n)[0] AS label, n, "
                "n.createdAt IS NOT NULL AS created",
                p=prefix,
            )
        )
        rels = sorted(
            tuple(_strip(x, prefix) for x in (r["a"], r["t"], r["b"]))
            for r in s.run(
                "MATCH (a)-[r]->(b) "
                "WHERE coalesce(a.filename, '') STARTS WITH $p "
                "RETURN labels(a)[0] + ':' + coalesce(a.chunk_id, a.filename + '#' "
                "+ toString(coalesce(a.page_number, 0))) AS a, type(r) AS t, "
                "labels(b)[0] + ':' + coalesce(b.chunk_id, b.parent_chunk_id, "
                "b.filename + '#' + toString(coalesce(b.page_number, 0))) AS b",
                p=prefix,
            )
        )
    return {"nodes": [repr(n) for n in nodes], "rels": rels}


def test_batch_write_produces_the_same_graph_as_row_by_row(neo4j_clean_bundle):
    db = neo4j_clean_bundle["database"]
    rowwise = Neo4jChunkRepository(database=db)
    batched = Neo4jChunkRepository(database=db, batch_size=3)
    try:
        rowwise.save_batch(_chunks(A))
        batched.save_batch(_chunks(B))
        ga, gb = _graph(neo4j_clean_bundle, A), _graph(neo4j_clean_bundle, B)
        assert ga == gb
        assert sum(1 for n in gb["nodes"] if n.startswith("('Chunk'")) == 9
        assert sum(1 for n in gb["nodes"] if n.startswith("('RetrievalChunk'")) == 4
        assert any("saberId" in n for n in gb["nodes"])

        rowwise.save_batch(_chunks(A, second_pass=True))
        batched.save_batch(_chunks(B, second_pass=True))
        ga, gb = _graph(neo4j_clean_bundle, A), _graph(neo4j_clean_bundle, B)
        assert ga == gb
        assert "v2" in "".join(gb["nodes"])
        # ON MATCH: padres vacíos no borran los anteriores
        assert all(
            "('source_parent_uids', ['p1'])" in n
            for n in gb["nodes"]
            if n.startswith("('Chunk'")
        )
    finally:
        rowwise.close()
        batched.close()
