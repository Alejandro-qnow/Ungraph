"""Unit: escritura FILE-PAGE-CHUNK por lotes ``UNWIND`` (sin Neo4j).

Un doble del driver captura cada consulta y sus parámetros. Cubre:
- la fila de parámetros pública (``chunk_structure_row``) es lo que recibe ``tx.run``
  fila a fila;
- la consulta de lotes sale del mismo texto que la de una fila (una sola fuente);
- el troceo en lotes (tamaño y forma) y una transacción por lote;
- la vista de recuperación se escribe igual que fila a fila;
- ``batch_size=None`` (default) deja la ruta de siempre.
"""

from __future__ import annotations

import itertools
import re

import pytest

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.value_objects.document_identity import (
    META_GRAPH_PROPERTIES,
    META_SABER_ID,
)
from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
    Neo4jChunkRepository,
    _chunk_lineage_params,
    chunk_lineage_params,
    chunk_structure_row,
)
from ungraph.utils import graph_operations as go

pytestmark = pytest.mark.unit

SHAPES = [
    dict(zip(("scoped", "with_props", "with_chunk_props", "with_file_props"), flags))
    for flags in itertools.product((False, True), repeat=4)
]


# --------------------------------------------------------------------------- dobles


class _Tx:
    def __init__(self, log):
        self.log = log

    def run(self, query, **params):
        self.log.append((query, params))
        return self

    def consume(self):
        return None


class _Session:
    def __init__(self, log):
        self.log = log
        self.writes = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute_write(self, fn, *args, **kwargs):
        self.writes.append(fn.__name__)
        return fn(_Tx(self.log), *args, **kwargs)


class _Driver:
    def __init__(self):
        self.log: list = []
        self.sessions: list = []

    def session(self, database=None):
        s = _Session(self.log)
        self.sessions.append(s)
        return s

    @property
    def writes(self):
        return [w for s in self.sessions for w in s.writes]


def _repo(**kw):
    repo = Neo4jChunkRepository(database="db", **kw)
    repo._driver = _Driver()
    return repo


def _chunk(n, filename="f.md", page=1, **meta):
    c = Chunk(
        id=f"{filename}_{n}",
        page_content=f"texto {n}",
        metadata={"filename": filename, "page_number": page, **meta},
        chunk_id_consecutive=n,
        embeddings=[0.1 * n, 0.2],
        embeddings_dimensions=2,
        embedding_encoder_info="enc",
        source_document_uid="uid-1",
        source_parent_uids=["p1"],
    )
    return c


def _norm(q):
    return re.sub(r"\s+", " ", q).strip()


# --------------------------------------------------------------------------- una fuente


@pytest.mark.parametrize(
    "shape", SHAPES, ids=lambda s: "-".join(k for k, v in s.items() if v) or "plain"
)
def test_batch_query_is_the_single_row_query_over_unwind(shape):
    single = go.document_structure_query(**shape)
    batch = go.document_structure_batch_query(**shape)
    assert batch.startswith("UNWIND $rows AS row\n")
    body = batch[len("UNWIND $rows AS row\n") :]
    assert "$" not in body  # todo parámetro pasa a row.<nombre>
    assert body == re.sub(r"\$(\w+)", r"row.\1", single)


def test_single_row_query_comes_from_the_module_constant():
    plain = go.document_structure_query()
    assert plain is go.DOCUMENT_STRUCTURE_QUERY
    scoped = go.document_structure_query(scoped=True, with_props=True)
    assert scoped == go._scope_document_structure_query(
        go.DOCUMENT_STRUCTURE_QUERY, scoped=True, with_props=True
    )


def test_extract_document_structure_runs_the_shared_query():
    tx_log: list = []
    row = chunk_structure_row(_chunk(1, **{META_SABER_ID: "s1"}))
    go.extract_document_structure(_Tx(tx_log), **_kwargs_from_row(row))
    [(query, params)] = tx_log
    assert query == go.document_structure_query(scoped=True)
    assert params == row


def _kwargs_from_row(row):
    kw = dict(row)
    if "props" in kw:
        kw["extra_properties"] = kw.pop("props")
    if "chunk_props" in kw:
        kw["chunk_properties"] = kw.pop("chunk_props")
    if "file_props" in kw:
        kw["file_properties"] = kw.pop("file_props")
    return kw


# --------------------------------------------------------------------------- la fila


def test_row_is_exactly_what_row_by_row_sends():
    chunks = [
        _chunk(1),
        _chunk(2, page=2),
        _chunk(3, **{META_SABER_ID: "s1", META_GRAPH_PROPERTIES: {"projectId": "p"}}),
        _chunk(4, filename="n.ipynb", cell_index=3, notebook_cell_count=9),
    ]
    repo = _repo()
    repo.save_batch(chunks)
    sent = [params for _q, params in repo._driver.log]
    assert [chunk_structure_row(c) for c in chunks] == sent


def test_row_defaults_and_keys():
    c = Chunk(id="c1", page_content="x", metadata={})
    row = chunk_structure_row(c)
    assert row == {
        "filename": "unknown",
        "page_number": 1,
        "chunk_id": "c1",
        "page_content": "x",
        "is_unitary": False,
        "embeddings": [],
        "embeddings_dimensions": 384,
        "embedding_encoder_info": "unknown",
        "chunk_id_consecutive": 0,
        "source_document_uid": None,
        "source_parent_uids": [],
        "doi_norm": None,
        "primary_parent_uid": None,
    }
    scoped = chunk_structure_row(
        Chunk(
            id="c2",
            page_content="y",
            metadata={META_SABER_ID: "s", META_GRAPH_PROPERTIES: {"a": 1}},
        )
    )
    assert scoped["saber_id"] == "s" and scoped["props"] == {"a": 1}


def test_private_lineage_alias_is_kept():
    c = _chunk(1)
    assert _chunk_lineage_params is chunk_lineage_params
    assert set(_chunk_lineage_params(c)) == {
        "source_document_uid",
        "source_parent_uids",
        "doi_norm",
        "primary_parent_uid",
    }


# --------------------------------------------------------------------------- troceo


def test_batches_split_by_size_and_keep_order():
    rows = [chunk_structure_row(_chunk(i)) for i in range(1, 6)]
    batches = list(go.iter_document_structure_batches(rows, 2))
    assert [len(b) for b in batches] == [2, 2, 1]
    assert [r for b in batches for r in b] == rows


def test_batches_split_on_shape_change():
    rows = [
        chunk_structure_row(_chunk(1)),
        chunk_structure_row(_chunk(2)),
        chunk_structure_row(_chunk(3, **{META_SABER_ID: "s"})),
        chunk_structure_row(_chunk(4)),
    ]
    batches = list(go.iter_document_structure_batches(rows, 10))
    assert [[r["chunk_id"] for r in b] for b in batches] == [
        ["f.md_1", "f.md_2"],
        ["f.md_3"],
        ["f.md_4"],
    ]


@pytest.mark.parametrize("bad", [0, -1, True])
def test_invalid_batch_size(bad):
    with pytest.raises(ValueError):
        list(go.iter_document_structure_batches([{}], bad))
    with pytest.raises(ValueError):
        Neo4jChunkRepository(batch_size=bad)


def test_batch_function_rejects_mixed_shapes():
    rows = [
        chunk_structure_row(_chunk(1)),
        chunk_structure_row(_chunk(2, **{META_SABER_ID: "s"})),
    ]
    with pytest.raises(ValueError):
        go.extract_document_structure_batch(_Tx([]), rows)


# --------------------------------------------------------------------------- repositorio


def test_one_write_transaction_per_batch():
    chunks = [_chunk(i) for i in range(1, 6)]
    repo = _repo(batch_size=2)
    repo.save_batch(chunks)
    log = repo._driver.log
    assert repo._driver.writes == ["extract_document_structure_batch"] * 3
    assert [len(p["rows"]) for _q, p in log] == [2, 2, 1]
    assert all(q == go.document_structure_batch_query() for q, _p in log)
    assert [r for _q, p in log for r in p["rows"]] == [
        chunk_structure_row(c) for c in chunks
    ]


def test_batch_uses_the_scoped_query_for_scoped_rows():
    chunks = [_chunk(1, **{META_SABER_ID: "s", META_GRAPH_PROPERTIES: {"k": "v"}})]
    repo = _repo(batch_size=200)
    repo.save_batch(chunks)
    [(query, params)] = repo._driver.log
    assert query == go.document_structure_batch_query(scoped=True, with_props=True)
    assert "row.saber_id" in query and "row.props" in query
    assert params["rows"][0]["saber_id"] == "s"


def test_retrieval_view_is_written_like_row_by_row():
    def chunks():
        a, b = _chunk(1), _chunk(2)
        a.retrieval_optimized_text = "  resumen  "
        b.retrieval_optimized_text = "otro"
        b.retrieval_token_estimate = 7
        b.retrieval_optimization_strategy = "s2"
        return [a, b]

    def views(repo):
        return [p for q, p in repo._driver.log if "RetrievalChunk" in q]

    rowwise, batched = _repo(), _repo(batch_size=50)
    rowwise.save_batch(chunks())
    batched.save_batch(chunks())
    assert views(batched) == views(rowwise)
    assert views(batched)[0] == {
        "parent_chunk_id": "f.md_1",
        "optimized_text": "resumen",
        "strategy": "heuristic_v1",
        "token_estimate": 2,  # len("  resumen  ") // 4, como hoy
    }
    assert batched._driver.writes == [
        "extract_document_structure_batch",
        "merge_retrieval_context_view",
        "merge_retrieval_context_view",
    ]


def test_default_repository_is_row_by_row():
    repo = _repo()
    assert repo.batch_size is None
    repo.save_batch([_chunk(1), _chunk(2)])
    assert repo._driver.writes == ["extract_document_structure"] * 2


def test_empty_batch_writes_nothing():
    repo = _repo(batch_size=10)
    repo.save_batch([])
    assert repo._driver.sessions == []
