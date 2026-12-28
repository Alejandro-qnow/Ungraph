"""Crea un grafo con la versión de ungraph instalada en el intérprete que lo ejecuta.

Lo lanza ``tests/integration/test_migration_from_021_integration.py`` con el Python de un
entorno que tiene la 0.2.1 de PyPI. Usa solo la API pública; el modelo de embeddings se
sustituye por uno falso para no descargarlo.
"""

import hashlib
import sys
from importlib.metadata import version
from pathlib import Path


class FakeEncoder:
    """Vector de 384 números derivado del texto."""

    def __init__(self, **_kwargs):
        pass

    def embed_query(self, text):
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        return [(b + 1) / 256 for b in digest] * 12


def use_fake_encoder():
    from ungraph.infrastructure.services import huggingface_embedding_service as hf

    hf.HuggingFaceEmbeddings = FakeEncoder


def main(folder: Path) -> None:
    import ungraph

    # Sin esto, un PYTHONPATH heredado sembraría el grafo con el código nuevo.
    if "site-packages" not in Path(ungraph.__file__).parts:
        sys.exit(f"ungraph is not the installed package: {ungraph.__file__}")
    use_fake_encoder()
    options = {"chunk_size": 500, "chunk_overlap": 0}
    for name in ("single.txt", "keep.txt"):
        ungraph.ingest_document(folder / name, inference_mode="none", **options)
    outcomes = ungraph.bulk_ingest_documents(
        [folder / "page.html", folder / "guide.md"], inference_mode="none", **options
    )
    outcomes += ungraph.bulk_ingest_documents(
        [folder / "scoped.html"], saber_id="s1", inference_mode="none", **options
    )
    failed = [o for o in outcomes if o[1] != "ok"]
    if failed:
        sys.exit(f"seed failed: {failed}")
    print("SEEDED", version("ungraph"))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
