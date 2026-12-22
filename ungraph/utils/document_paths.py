"""Archivos de documento que la ingesta de texto acepta en una carpeta.

Vive fuera de ``ungraph.cli`` para que el núcleo (``UnPipeline``) no dependa
del extra ``cli`` (``typer``).
"""

from __future__ import annotations

from pathlib import Path
from typing import List

SUPPORTED_DOC_SUFFIXES = frozenset(
    {
        ".md",
        ".markdown",
        ".txt",
        ".html",
        ".htm",
        ".pdf",
        ".doc",
        ".docx",
        ".ipynb",
    }
)


def collect_document_paths(folder: Path) -> List[Path]:
    """Lista recursiva y ordenada de documentos soportados en ``folder``.

    Raises:
        NotADirectoryError: si ``folder`` no es una carpeta.
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise NotADirectoryError(f"No es una carpeta: {folder}")
    return [
        p
        for p in sorted(folder.rglob("*"))
        if p.is_file() and p.suffix.lower() in SUPPORTED_DOC_SUFFIXES
    ]
