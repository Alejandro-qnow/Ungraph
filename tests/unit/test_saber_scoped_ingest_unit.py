"""Unit: identidad lógica por documento, saber, inferencia apagable, sesión y borrado por saber.

Todo con fakes (sin Neo4j ni modelo de embeddings). Cubre:
(a) ``DocumentIdentity`` / ``DocumentSpec`` → File/Page/Chunk/catálogo con saber y
    propiedades, MERGE y guard de duplicados por saber.
(b) ``inference_mode="none"`` público.
(c) ``IngestSession`` (un caso de uso por sesión) y ``embedding_offline``.
(d) ``Neo4jSaberRepository`` / ``ungraph.delete_saber``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

import ungraph
from ungraph.core.configuration import configure, get_settings, reset_configuration
from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.document import Document
from ungraph.domain.value_objects.deduplication import DuplicateCheckResult
from ungraph.domain.value_objects.document_identity import (
    META_GRAPH_PROPERTIES,
    META_SABER_ID,
    DocumentIdentity,
    DocumentSpec,
    saber_claim_key,
)
from ungraph.domain.value_objects.embedding import Embedding

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_settings():
    reset_configuration()
    yield
    reset_configuration()


# --------------------------------------------------------------------------- (a) identidad


def test_document_identity_validates_properties():
    ident = DocumentIdentity(
        logical_name=" docs/README.md ",
        saber_id="s1",
        properties={"projectId": "p1", "tags": ["a", "b"], "n": 3},
    )
    assert ident.logical_name == "docs/README.md"
    assert ident.is_scoped and not ident.is_empty
    assert ident.properties["tags"] == ["a", "b"]
    with pytest.raises(ValueError):
        DocumentIdentity(properties={"bad-key": 1})
    with pytest.raises(ValueError):
        DocumentIdentity(properties={"saberId": "x"})  # reservada
    with pytest.raises(ValueError):
        DocumentIdentity(properties={"filename": "x"})  # reservada
    with pytest.raises(ValueError):
        DocumentIdentity(properties={"nested": {"a": 1}})
    with pytest.raises(ValueError):
        DocumentIdentity(saber_id="  ")
    assert DocumentIdentity().is_empty


def test_build_bulk_inputs_legacy_paths_have_no_per_file_kwargs():
    from ungraph.application.ingest_session import build_bulk_inputs

    paths, per_file = build_bulk_inputs(["a.md", Path("b.md")])
    assert paths == [Path("a.md"), Path("b.md")]
    assert per_file == {}


def test_build_bulk_inputs_merges_defaults_with_spec():
    from ungraph.application.ingest_session import build_bulk_inputs

    paths, per_file = build_bulk_inputs(
        [
            DocumentSpec(
                "x/README.md",
                logical_name="repo1/README.md",
                properties={"relPath": "README.md"},
            ),
            "plain.md",
        ],
        saber_id="s1",
        properties={"projectId": "p1", "relPath": "default"},
    )
    ident = per_file[Path("x/README.md")]["document_identity"]
    assert ident.saber_id == "s1"
    assert ident.logical_name == "repo1/README.md"
    assert ident.properties == {"projectId": "p1", "relPath": "README.md"}
    plain = per_file[Path("plain.md")]["document_identity"]
    assert plain.saber_id == "s1" and plain.logical_name is None
    with pytest.raises(ValueError):
        build_bulk_inputs(["a.md", "a.md"], saber_id="s1")


def test_scope_query_is_unchanged_without_identity():
    from ungraph.utils.graph_operations import _scope_document_structure_query

    q = "MERGE (f:File {filename: $filename})\nMERGE (p:Page {filename: $filename, page_number: toInteger($page_number)})\n"
    assert _scope_document_structure_query(q, scoped=False, with_props=False) is q
    scoped = _scope_document_structure_query(q, scoped=True, with_props=True)
    assert "MERGE (f:File {filename: $filename, saberId: $saber_id})" in scoped
    assert "saberId: $saber_id})" in scoped.split("MERGE (p:Page")[1]
    assert "SET c.saberId = $saber_id" in scoped
    assert "SET f += $props, p += $props, c += $props" in scoped
    props_only = _scope_document_structure_query(q, scoped=False, with_props=True)
    assert "MERGE (f:File {filename: $filename})" in props_only
    assert "saberId" not in props_only


def _run_extract(**kw):
    from ungraph.utils.graph_operations import extract_document_structure

    tx = MagicMock()
    extract_document_structure(
        tx,
        filename="repo1/README.md",
        page_number=1,
        chunk_id="c1",
        page_content="hola",
        is_unitary=False,
        embeddings=[0.1],
        embeddings_dimensions=1,
        embedding_encoder_info="fake",
        chunk_id_consecutive=1,
        **kw,
    )
    args, kwargs = tx.run.call_args
    return args[0], kwargs


def test_extract_document_structure_legacy_and_scoped():
    q_legacy, kw_legacy = _run_extract()
    assert "MERGE (f:File {filename: $filename})" in q_legacy
    assert "saber_id" not in kw_legacy and "props" not in kw_legacy

    q, kw = _run_extract(saber_id="s1", extra_properties={"projectId": "p1"})
    assert "MERGE (f:File {filename: $filename, saberId: $saber_id})" in q
    assert kw["saber_id"] == "s1"
    assert kw["props"] == {"projectId": "p1"}


def test_chunk_repository_passes_scope_from_metadata():
    from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
        Neo4jChunkRepository,
    )

    repo = Neo4jChunkRepository(database="db")
    driver = MagicMock()
    session = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    repo._driver = driver

    legacy = Chunk(id="c0", page_content="x", metadata={"filename": "a.md"})
    scoped = Chunk(
        id="c1",
        page_content="y",
        metadata={
            "filename": "repo/a.md",
            META_SABER_ID: "s1",
            META_GRAPH_PROPERTIES: {"projectId": "p1"},
        },
    )
    repo.save_batch([legacy, scoped])
    calls = session.execute_write.call_args_list
    assert (
        "saber_id" not in calls[0].kwargs and "extra_properties" not in calls[0].kwargs
    )
    assert calls[1].kwargs["saber_id"] == "s1"
    assert calls[1].kwargs["extra_properties"] == {"projectId": "p1"}
    assert calls[1].kwargs["filename"] == "repo/a.md"


def test_chunk_repository_rejects_scope_with_custom_pattern():
    from ungraph.infrastructure.repositories.neo4j_chunk_repository import (
        Neo4jChunkRepository,
    )

    repo = Neo4jChunkRepository(database="db")
    pattern = MagicMock()
    pattern.name = "OTHER"
    ch = Chunk(
        id="c1", page_content="y", metadata={"filename": "a", META_SABER_ID: "s1"}
    )
    with pytest.raises(ValueError):
        repo.save_with_pattern([ch], pattern)


class _FakeChunking:
    def chunk(self, document, chunk_size=1000, chunk_overlap=200):
        return [
            Chunk(
                id=f"{document.filename}_{i}",
                page_content=f"texto {i}",
                metadata={"filename": document.filename, "page_number": 1},
                chunk_id_consecutive=i,
            )
            for i in (1, 2)
        ]


class _FakeEmbedding:
    def generate_embeddings_batch(self, chunks):
        return [
            Embedding(vector=[0.1, 0.2], dimensions=2, encoder_info="fake")
            for _ in chunks
        ]

    def generate_embedding(self, text):
        return Embedding(vector=[0.1, 0.2], dimensions=2, encoder_info="fake")


def _ingest_use_case(tmp_path: Path, catalog=None, inference=None):
    from ungraph.application.use_cases.ingest_document import IngestDocumentUseCase

    loader = MagicMock()

    def _load(file_path, clean=True, **_kw):
        return [
            Document(
                id="d1",
                content="contenido",
                filename=Path(file_path).name,
                file_type="markdown",
                metadata={"file_path": str(Path(file_path).resolve())},
            )
        ]

    loader.load.side_effect = _load
    repo = MagicMock()
    uc = IngestDocumentUseCase(
        document_loader_service=loader,
        chunking_service=_FakeChunking(),
        embedding_service=_FakeEmbedding(),
        index_service=MagicMock(),
        chunk_repository=repo,
        inference_service=inference,
        catalog_repository=catalog,
    )
    return uc, repo


def test_ingest_use_case_applies_identity(tmp_path: Path):
    f = tmp_path / "proj__docs__README.md"
    f.write_text("# hola", encoding="utf-8")
    catalog = MagicMock()
    uc, repo = _ingest_use_case(tmp_path, catalog=catalog)
    ident = DocumentIdentity(
        logical_name="docs/README.md", saber_id="s1", properties={"projectId": "p1"}
    )
    chunks = uc.execute(f, document_identity=ident)

    saved = repo.save_with_pattern.call_args.args[0]
    assert saved is chunks
    for ch in chunks:
        assert ch.metadata["filename"] == "docs/README.md"
        assert ch.metadata[META_SABER_ID] == "s1"
        assert ch.metadata[META_GRAPH_PROPERTIES] == {"projectId": "p1"}
        # La ruta absoluta de la copia no queda en el grafo.
        assert ch.source_parent_uids == ["docs/README.md"]
        assert str(tmp_path) not in " ".join(ch.source_parent_uids)
    record = catalog.merge_article.call_args.args[0]
    assert record.canonical_filename == "docs/README.md"
    assert record.saber_id == "s1"
    assert record.properties == {"projectId": "p1"}


def test_ingest_use_case_without_identity_is_unchanged(tmp_path: Path):
    f = tmp_path / "a.md"
    f.write_text("# hola", encoding="utf-8")
    uc, repo = _ingest_use_case(tmp_path)
    chunks = uc.execute(f)
    for ch in chunks:
        assert ch.metadata["filename"] == "a.md"
        assert META_SABER_ID not in ch.metadata
        assert ch.source_parent_uids == [str(f.resolve())]


class _FakeCatalog:
    """Catálogo en memoria con ámbito opcional."""

    def __init__(self, rows: Optional[List[Dict[str, Any]]] = None):
        self.rows = rows or []
        self.calls: List[tuple] = []

    def _match(self, key, value, saber_id):
        return any(
            r.get(key) == value and (saber_id is None or r.get("saber") == saber_id)
            for r in self.rows
        )

    def exists_with_sha256(self, sha, *, saber_id=None):
        self.calls.append(("sha", saber_id))
        return self._match("sha", sha, saber_id)

    def exists_with_doi_norm(self, doi, *, saber_id=None):
        return self._match("doi", doi, saber_id)

    def exists_with_external_id(self, eid, *, saber_id=None):
        return self._match("eid", eid, saber_id)

    def list_abstract_embedding_rows(self, limit=256, *, saber_id=None):
        return []

    def find_document_sha256(self, logical_name, *, saber_id):
        for r in self.rows:
            if r.get("name") == logical_name and r.get("saber") == saber_id:
                return r["sha"]
        return None


def _sha(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_duplicate_guard_scoped_by_saber(tmp_path: Path):
    from ungraph.domain.services.duplicate_guard_service import DuplicateGuardService

    f = tmp_path / "README.md"
    f.write_text("mismo contenido", encoding="utf-8")
    sha = _sha(f)
    # Ya existe en OTRO saber: global lo salta, por saber no.
    catalog = _FakeCatalog([{"sha": sha, "saber": "otro", "name": "README.md"}])
    guard = DuplicateGuardService(catalog)
    assert guard.evaluate(f).should_skip_ingest
    res = guard.evaluate(f, saber_id="s1", logical_name="repo1/README.md")
    assert not res.should_skip_ingest and res.reason == "proceed"
    assert not res.replaces_previous_version

    # Mismo documento lógico, mismo contenido → sin cambios.
    catalog.rows.append({"sha": sha, "saber": "s1", "name": "repo1/README.md"})
    res = guard.evaluate(f, saber_id="s1", logical_name="repo1/README.md")
    assert res.should_skip_ingest and res.reason == "saber_document_unchanged"

    # Otro documento lógico del mismo saber con el mismo contenido → duplicado en el saber.
    res = guard.evaluate(f, saber_id="s1", logical_name="repo1/COPY.md")
    assert res.should_skip_ingest and res.reason == "saber_sha256_match"

    # Contenido cambiado → se ingiere y reemplaza la versión anterior.
    f.write_text("contenido nuevo", encoding="utf-8")
    res = guard.evaluate(f, saber_id="s1", logical_name="repo1/README.md")
    assert not res.should_skip_ingest
    assert res.replaces_previous_version and res.reason == "saber_document_changed"


def test_duplicate_guard_legacy_never_passes_saber_kwargs(tmp_path: Path):
    """Catálogos de terceros sin ``saber_id`` siguen funcionando sin ámbito."""
    from ungraph.domain.services.duplicate_guard_service import DuplicateGuardService

    class LegacyCatalog:
        def exists_with_sha256(self, sha):
            return False

        def exists_with_doi_norm(self, doi):
            return False

        def exists_with_external_id(self, eid):
            return False

        def list_abstract_embedding_rows(self, limit=256):
            return []

    f = tmp_path / "a.md"
    f.write_text("x", encoding="utf-8")
    res = DuplicateGuardService(LegacyCatalog()).evaluate(
        f, doi="10.1/x", external_id="e"
    )
    assert res == DuplicateCheckResult(False, "proceed", _sha(f))


def _bulk(tmp_path: Path, guard_result: DuplicateCheckResult, saber_repo=None):
    from ungraph.application.use_cases.bulk_ingest_documents import (
        BulkIngestDocumentsUseCase,
    )

    ingest = MagicMock()
    ingest.execute.return_value = [MagicMock()]
    ingest.embedding_service = None
    guard = MagicMock()
    guard.evaluate.return_value = guard_result
    catalog = MagicMock()
    catalog.try_claim_ingest.return_value = True
    settings = get_settings().model_copy(update={"ingest_max_workers": 1})
    bulk = BulkIngestDocumentsUseCase(
        ingest, guard, catalog, settings=settings, saber_repository=saber_repo
    )
    return bulk, ingest, guard, catalog


def test_bulk_use_case_scoped_identity_flows_to_guard_ingest_and_catalog(
    tmp_path: Path,
):
    f = tmp_path / "copy.md"
    f.write_text("x", encoding="utf-8")
    saber_repo = MagicMock()
    bulk, ingest, guard, catalog = _bulk(
        tmp_path,
        DuplicateCheckResult(
            False, "saber_document_changed", "abc", replaces_previous_version=True
        ),
        saber_repo=saber_repo,
    )
    ident = DocumentIdentity(
        logical_name="docs/a.md", saber_id="s1", properties={"projectId": "p"}
    )
    out = bulk.execute(
        [f],
        per_file_kwargs={f: {"document_identity": ident, "doi": "10.1/X"}},
        chunk_size=10,
    )
    assert out[0][1] == "ok"
    uid = out[0][2]
    assert guard.evaluate.call_args.kwargs["saber_id"] == "s1"
    assert guard.evaluate.call_args.kwargs["logical_name"] == "docs/a.md"
    assert ingest.execute.call_args.kwargs["document_identity"] is ident
    assert catalog.try_claim_ingest.call_args.args[0] == saber_claim_key("s1", "10.1/x")
    rec = catalog.merge_article.call_args.args[0]
    assert rec.canonical_filename == "docs/a.md"
    assert rec.saber_id == "s1" and rec.properties == {"projectId": "p"}
    saber_repo.prune_previous_versions.assert_called_once_with("s1", "docs/a.md", uid)


def test_bulk_use_case_legacy_call_unchanged(tmp_path: Path):
    f = tmp_path / "a.md"
    f.write_text("x", encoding="utf-8")
    bulk, ingest, guard, catalog = _bulk(
        tmp_path, DuplicateCheckResult(False, "proceed", "abc")
    )
    out = bulk.execute([f])
    assert out[0][1] == "ok"
    assert "saber_id" not in guard.evaluate.call_args.kwargs
    assert "document_identity" not in ingest.execute.call_args.kwargs
    rec = catalog.merge_article.call_args.args[0]
    assert rec.canonical_filename == "a.md" and rec.saber_id is None


def test_bulk_use_case_skips_unchanged_document(tmp_path: Path):
    f = tmp_path / "a.md"
    f.write_text("x", encoding="utf-8")
    bulk, ingest, _guard, _catalog = _bulk(
        tmp_path, DuplicateCheckResult(True, "saber_document_unchanged", "abc")
    )
    out = bulk.execute(
        [f], per_file_kwargs={f: {"document_identity": DocumentIdentity(saber_id="s1")}}
    )
    assert out == [(f, "skipped", "saber_document_unchanged")]
    ingest.execute.assert_not_called()


# --------------------------------------------------------------------------- (b) inferencia


def test_create_inference_service_none_mode():
    from ungraph.application.dependencies import create_inference_service

    for mode in ("none", "off", "disabled", "NONE"):
        configure(inference_mode=mode)
        assert create_inference_service() is None


def _patched_infra():
    return (
        patch(
            "ungraph.application.dependencies.Neo4jChunkRepository",
            return_value=MagicMock(),
        ),
        patch(
            "ungraph.application.dependencies.Neo4jIndexService",
            return_value=MagicMock(),
        ),
        patch(
            "ungraph.application.dependencies.Neo4jCatalogRepository",
            return_value=MagicMock(),
        ),
        patch(
            "ungraph.application.dependencies.HuggingFaceEmbeddingService",
            return_value=MagicMock(),
        ),
    )


def test_factory_inference_mode_override_does_not_touch_global_settings():
    from ungraph.application.dependencies import create_ingest_document_use_case

    configure(inference_mode="pattern")
    p1, p2, p3, p4 = _patched_infra()
    with p1, p2, p3, p4:
        uc = create_ingest_document_use_case(inference_mode="none")
    assert uc.inference_service is None
    assert get_settings().inference_mode == "pattern"


def test_public_bulk_ingest_passes_new_options(tmp_path: Path):
    captured: Dict[str, Any] = {}
    fake_bulk = MagicMock()
    fake_bulk.execute.return_value = []

    def _factory(**kw):
        captured.update(kw)
        return fake_bulk

    with patch(
        "ungraph.application.dependencies.create_bulk_ingest_documents_use_case",
        side_effect=_factory,
    ):
        ungraph.bulk_ingest_documents(
            [DocumentSpec(tmp_path / "a.md", logical_name="a/README.md")],
            saber_id="s1",
            properties={"projectId": "p1"},
            inference_mode="none",
            embedding_offline="always",
        )
    assert captured["inference_mode"] == "none"
    assert captured["embedding_offline"] == "always"
    per_file = fake_bulk.execute.call_args.kwargs["per_file_kwargs"]
    ident = per_file[tmp_path / "a.md"]["document_identity"]
    assert ident.saber_id == "s1" and ident.logical_name == "a/README.md"
    fake_bulk.close.assert_called_once()


def test_public_bulk_ingest_legacy_call_has_no_new_kwargs():
    captured: Dict[str, Any] = {}
    fake_bulk = MagicMock()
    fake_bulk.execute.return_value = []

    def _factory(**kw):
        captured.update(kw)
        return fake_bulk

    with patch(
        "ungraph.application.dependencies.create_bulk_ingest_documents_use_case",
        side_effect=_factory,
    ):
        ungraph.bulk_ingest_documents(["a.md"])
    assert "inference_mode" not in captured and "embedding_offline" not in captured
    assert "per_file_kwargs" not in fake_bulk.execute.call_args.kwargs


# --------------------------------------------------------------------------- (c) sesión


def test_ingest_session_builds_use_case_once_and_closes(tmp_path: Path):
    from ungraph.application.ingest_session import IngestSession

    fake_bulk = MagicMock()
    fake_bulk.execute.return_value = [(tmp_path / "a.md", "ok", "uid")]
    factory = MagicMock(return_value=fake_bulk)
    with patch(
        "ungraph.application.dependencies.create_bulk_ingest_documents_use_case",
        factory,
    ):
        with IngestSession(inference_mode="none") as session:
            assert factory.call_count == 0  # perezosa
            r1 = session.ingest([tmp_path / "a.md"], saber_id="s1")
            session.ingest(
                [DocumentSpec(tmp_path / "b.md", logical_name="b")], saber_id="s1"
            )
            session.list_saber_documents("s1")
            session.delete_saber("s1", documents=["b"])
    assert factory.call_count == 1
    kw = factory.call_args.kwargs
    assert kw["inference_mode"] == "none"
    assert kw["embedding_offline"] == "auto"
    assert r1 == [(str(tmp_path / "a.md"), "ok", "uid")]
    fake_bulk.saber_repository.list_documents.assert_called_once_with("s1")
    fake_bulk.saber_repository.delete_saber.assert_called_once_with(
        "s1", documents=["b"]
    )
    fake_bulk.close.assert_called_once()
    with pytest.raises(RuntimeError):
        session.ingest(["x.md"])


def test_ingest_session_delete_only_does_not_load_model():
    from ungraph.application.ingest_session import IngestSession

    repo = MagicMock()
    factory = MagicMock()
    with (
        patch(
            "ungraph.application.dependencies.create_bulk_ingest_documents_use_case",
            factory,
        ),
        patch(
            "ungraph.application.dependencies.create_saber_repository",
            return_value=repo,
        ),
    ):
        with IngestSession() as session:
            session.delete_saber("s1")
    factory.assert_not_called()
    repo.delete_saber.assert_called_once_with("s1", documents=None)
    repo.close.assert_called_once()


def test_embedding_offline_modes():
    from ungraph.infrastructure.services import huggingface_embedding_service as mod

    calls: List[Dict[str, Any]] = []

    def _fake_hf(**kw):
        calls.append(kw["model_kwargs"])
        if kw["model_kwargs"].get("local_files_only") and _fake_hf.missing:
            raise OSError("not in cache")
        return MagicMock()

    _fake_hf.missing = False
    with patch.object(mod, "HuggingFaceEmbeddings", side_effect=_fake_hf):
        mod.HuggingFaceEmbeddingService("m")
        assert "local_files_only" not in calls[-1]  # default 0.1.6

        mod.HuggingFaceEmbeddingService("m", offline="auto")
        assert calls[-1]["local_files_only"] is True

        _fake_hf.missing = True
        calls.clear()
        mod.HuggingFaceEmbeddingService("m", offline="auto")
        assert [c.get("local_files_only") for c in calls] == [True, None]

        with pytest.raises(RuntimeError):
            mod.HuggingFaceEmbeddingService("m", offline="always")
        with pytest.raises(ValueError):
            mod.HuggingFaceEmbeddingService("m", offline="sometimes")


def test_factory_passes_embedding_offline_from_settings():
    from ungraph.application.dependencies import create_ingest_document_use_case

    configure(inference_mode="none", embedding_offline="auto")
    p1, p2, p3, p4 = _patched_infra()
    with p1, p2, p3, p4 as emb_cls:
        create_ingest_document_use_case()
    assert emb_cls.call_args.kwargs["offline"] == "auto"


# --------------------------------------------------------------------------- (d) borrado


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def single(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class _FakeTx:
    def __init__(self, log):
        self.log = log

    def run(self, query, **params):
        self.log.append((query, params))
        if "RETURN c.chunk_id AS id" in query:
            return _Result([{"id": "c1"}, {"id": "c2"}])
        if "collect(DISTINCT e.name)" in query:
            return _Result([{"names": ["Ada"]}])
        if "collect(DISTINCT q.text)" in query:
            return _Result([{"texts": []}])
        if "RETURN a.canonical_filename AS name" in query:
            return _Result([{"name": "docs/a.md", "sha": "abc", "at": 1}])
        return _Result([{"n": 1}])


def _saber_repo():
    from ungraph.infrastructure.repositories.neo4j_saber_repository import (
        Neo4jSaberRepository,
    )

    log: List[tuple] = []
    session = MagicMock()
    session.execute_read.side_effect = lambda fn: fn(_FakeTx(log))
    session.execute_write.side_effect = lambda fn: fn(_FakeTx(log))
    driver = MagicMock()
    driver.session.return_value.__enter__.return_value = session
    return Neo4jSaberRepository(database="db", driver=driver), log, driver


def test_delete_saber_whole_saber():
    repo, log, _driver = _saber_repo()
    counts = repo.delete_saber("s1")
    queries = "\n".join(q for q, _ in log)
    assert counts["chunks"] == 1 and counts["catalog"] == 1 and counts["claims"] == 1
    assert counts["entities"] == 1 and counts["questions"] == 0
    for fragment in (
        "MATCH (c:Chunk {saberId: $saber_id})",
        "MATCH (f:Fact)-[:DERIVED_FROM]->(c:Chunk)",
        "HAS_RETRIEVAL_VIEW",
        "r.provenance_ref IN $ids",
        "MATCH (p:Page {saberId: $saber_id})",
        "MATCH (f:File {saberId: $saber_id})",
        "MATCH (a:BibliographicArticle {saberId: $saber_id})",
        "l.claim_key STARTS WITH $prefix",
        "NOT (e)--()",
    ):
        assert fragment in queries, fragment
    chunk_q = next(p for q, p in log if "RETURN c.chunk_id AS id" in q)
    assert chunk_q == {"saber_id": "s1", "docs": None, "keep_uid": None}
    claim = next(p for q, p in log if "claim_key STARTS WITH" in q)
    assert claim["prefix"] == "s1::"
    ids = next(p for q, p in log if "DETACH DELETE c" in q)["ids"]
    assert ids == ["c1", "c2"]


def test_delete_saber_documents_filter_and_noop():
    repo, log, _ = _saber_repo()
    repo.delete_saber("s1", documents=["docs/b.md", "docs/a.md"])
    chunk_q = next(p for q, p in log if "RETURN c.chunk_id AS id" in q)
    assert chunk_q["docs"] == ["docs/a.md", "docs/b.md"]
    # Solo los claims de los DOI de esos documentos, no todos los del saber.
    ((claim_q, claim_p),) = [(q, p) for q, p in log if "claim_key" in q]
    assert "STARTS WITH" not in claim_q and "{saberId: $saber_id}" in claim_q
    assert claim_p["prefix"] == "s1::" and claim_p["docs"] == chunk_q["docs"]

    repo2, log2, _ = _saber_repo()
    counts = repo2.delete_saber("s1", documents=[])
    assert log2 == [] and all(v == 0 for v in counts.values())
    with pytest.raises(ValueError):
        repo2.delete_saber("")


def test_prune_previous_versions_keeps_new_uid():
    repo, log, _ = _saber_repo()
    repo.prune_previous_versions("s1", "docs/a.md", "uid-new")
    chunk_q = next(p for q, p in log if "RETURN c.chunk_id AS id" in q)
    assert chunk_q == {"saber_id": "s1", "docs": ["docs/a.md"], "keep_uid": "uid-new"}
    cat = next(p for q, p in log if "BibliographicArticle" in q)
    assert cat["keep_uid"] == "uid-new"


def test_list_documents_and_injected_driver_not_closed():
    repo, _log, driver = _saber_repo()
    assert repo.list_documents("s1") == {"docs/a.md": "abc"}
    repo.close()
    driver.close.assert_not_called()


def test_public_delete_saber_and_list_close_repository():
    repo = MagicMock()
    repo.delete_saber.return_value = {"chunks": 3}
    repo.list_documents.return_value = {"a": "sha"}
    with patch(
        "ungraph.application.dependencies.create_saber_repository", return_value=repo
    ):
        assert ungraph.delete_saber("s1", documents=["a"]) == {"chunks": 3}
        assert ungraph.list_saber_documents("s1") == {"a": "sha"}
    repo.delete_saber.assert_called_once_with("s1", documents=["a"])
    assert repo.close.call_count == 2
    for name in (
        "delete_saber",
        "list_saber_documents",
        "DocumentSpec",
        "IngestSession",
    ):
        assert name in ungraph.__all__


def test_delete_documents_only_targets_documents_without_saber():
    repo, log, _ = _saber_repo()
    counts = repo.delete_documents(["b.md", "a.md", "a.md"])
    assert counts["chunks"] == 1 and counts["claims"] == 1
    scoped = [q for q, p in log if "docs" in p]
    assert len(scoped) == 5  # claims, chunks, pages, files, catálogo
    for query in scoped:
        assert "saberId IS NULL" in query and "$saber_id" not in query
    assert all(p["docs"] == ["a.md", "b.md"] for _, p in log if "docs" in p)

    repo2, log2, _ = _saber_repo()
    assert set(repo2.delete_documents([]).values()) == {0} and log2 == []


def test_public_delete_documents_takes_names_and_closes_repository(tmp_path):
    repo = MagicMock()
    repo.delete_documents.return_value = {"chunks": 2}
    with patch(
        "ungraph.application.dependencies.create_saber_repository", return_value=repo
    ):
        assert ungraph.delete_documents([tmp_path / "a.pdf", "docs/b.md"]) == {
            "chunks": 2
        }
        with pytest.raises(TypeError):
            ungraph.delete_documents("a.pdf")
    repo.delete_documents.assert_called_once_with(["a.pdf", "docs/b.md"])
    repo.close.assert_called_once()
    assert "delete_documents" in ungraph.__all__
