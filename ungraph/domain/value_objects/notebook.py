"""
Utilidades puras (solo biblioteca estándar) para notebooks Jupyter (.ipynb).

Lee el JSON de nbformat v4 y calcula dos huellas a nivel de documento:

- ``notebook_source_sha256``: tipos y fuentes de las celdas (SIN salidas,
  execution_count ni metadatos). Cambia solo si cambia el código/narrativa.
- ``notebook_outputs_sha256``: salidas de texto de las celdas. Cambia al re-ejecutar.

Sirve para distinguir «cambió el contenido» de «solo se re-ejecutó».
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def read_notebook(path: Path) -> Dict[str, Any]:
    """Lee un .ipynb (nbformat v4). Error claro si no es v4 o no es JSON válido."""
    try:
        nb = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Notebook inválido (no es JSON): {path}: {exc}") from exc
    if not isinstance(nb, dict):
        raise ValueError(f"Notebook inválido (raíz no es un objeto): {path}")
    if "worksheets" in nb and "cells" not in nb:
        raise ValueError(
            f"Notebook nbformat v3 no soportado ({path}); conviértelo a v4 "
            "con `jupyter nbconvert --to notebook`."
        )
    if not isinstance(nb.get("cells"), list):
        raise ValueError(f"Notebook sin lista 'cells' (¿nbformat v4?): {path}")
    return nb


def join_text(value: Any) -> str:
    """nbformat guarda texto como str o como lista de líneas."""
    if value is None:
        return ""
    if isinstance(value, list):
        return "".join(str(x) for x in value)
    return str(value)


def cell_source(cell: Dict[str, Any]) -> str:
    return join_text(cell.get("source"))


def cell_text_outputs(cell: Dict[str, Any]) -> Tuple[List[str], bool, bool]:
    """Devuelve (fragmentos de texto, has_image_output, has_error_output)."""
    texts: List[str] = []
    has_image = False
    has_error = False
    for out in cell.get("outputs") or []:
        otype = out.get("output_type")
        if otype == "stream":
            texts.append(join_text(out.get("text")))
        elif otype in ("execute_result", "display_data"):
            data = out.get("data") or {}
            if any(str(k).startswith("image/") for k in data):
                has_image = True
            if "text/plain" in data:
                texts.append(join_text(data["text/plain"]))
        elif otype == "error":
            has_error = True
            texts.append(f"{out.get('ename', 'Error')}: {out.get('evalue', '')}")
    return texts, has_image, has_error


def notebook_language(nb: Dict[str, Any]) -> str:
    meta = nb.get("metadata") or {}
    lang = (meta.get("kernelspec") or {}).get("language") or (
        meta.get("language_info") or {}
    ).get("name")
    return str(lang or "python").lower()


def parse_heading(source: str, current: Tuple[str | None, int | None] = (None, None)):
    """Último encabezado markdown de la fuente (ignora bloques cercados)."""
    section, level = current
    in_fence = False
    for line in source.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING_RE.match(line)
        if m:
            section, level = m.group(2).strip(), len(m.group(1))
    return section, level


def _sha(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def notebook_fingerprints(nb: Dict[str, Any]) -> Dict[str, str]:
    """Huellas de fuente y de salidas de texto (ver docstring del módulo)."""
    cells = nb.get("cells") or []
    source = [[c.get("cell_type"), cell_source(c)] for c in cells]
    outputs = [
        [i, cell_text_outputs(c)[0]]
        for i, c in enumerate(cells)
        if c.get("cell_type") == "code"
    ]
    return {
        "notebook_source_sha256": _sha(source),
        "notebook_outputs_sha256": _sha(outputs),
    }


def source_identity_sha256(path: Path, notebook_identity: str = "source") -> str:
    """sha256 de identidad de un archivo para el catálogo/guard de duplicados.

    Para cualquier formato es el sha256 de los bytes, salvo ``.ipynb`` con
    ``notebook_identity="source"`` (por defecto): entonces es
    ``notebook_source_sha256``, de modo que re-ejecutar no cuenta como cambio.
    Use ``notebook_identity="bytes"`` para el comportamiento por bytes.
    Si el notebook no se puede parsear, cae a bytes.
    """
    path = Path(path)
    if path.suffix.lower() == ".ipynb" and notebook_identity == "source":
        try:
            return notebook_fingerprints(read_notebook(path))["notebook_source_sha256"]
        except ValueError:
            pass
    return hashlib.sha256(path.read_bytes()).hexdigest()
