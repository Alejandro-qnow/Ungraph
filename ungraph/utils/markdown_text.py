"""Operaciones sobre texto Markdown que respetan su estructura (sin dependencias)."""

from __future__ import annotations

import re
from typing import Callable, Dict, Iterator, List, Tuple

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_DATA_URI = re.compile(r"data:[\w.+-]+/[\w.+-]+;base64,[A-Za-z0-9+/=]{64,}")


def _lines_with_code_flag(text: str) -> Iterator[Tuple[str, bool]]:
    """Cada línea y si pertenece a un bloque de código cercado (cercas incluidas)."""
    fence = ""
    for line in text.split("\n"):
        match = _FENCE.match(line)
        if fence:
            yield line, True
            if match and match.group(1).startswith(fence) and not match.group(2).strip():
                fence = ""
        elif match and not (match.group(1)[0] == "`" and "`" in match.group(2)):
            fence = match.group(1)
            yield line, True
        else:
            yield line, False


def fenced_code(code: str, language: str = "") -> str:
    """Bloque cercado cuya cerca es más larga que cualquiera que haya dentro."""
    fence = "```"
    while fence in code:
        fence += "`"
    return f"{fence}{language}\n{code}\n{fence}"


def drop_embedded_data(text: str) -> str:
    """Quita el contenido de los archivos incrustados en base64, que no es texto."""
    return _DATA_URI.sub("data:omitido", text)


def clean_markdown(text: str, clean: Callable[[str], str]) -> str:
    """Limpia la prosa línea a línea; conserva la sangría y no toca los bloques de código."""
    out: List[str] = []
    after_blank = False
    for line, is_code in _lines_with_code_flag(text):
        body = line.strip()
        if is_code:
            out.append(line)
        elif body:
            out.append(line[: len(line) - len(line.lstrip())] + clean(body))
        elif not after_blank:  # una línea en blanco separa; más seguidas no aportan
            out.append("")
        after_blank = not is_code and not body
    return "\n".join(out).strip("\n").rstrip()


def split_markdown_sections(text: str, max_level: int = 3) -> List[Tuple[str, Dict[str, str]]]:
    """Parte por encabezados ``#`` (hasta ``max_level``) sin alterar el texto.

    Devuelve ``(texto, {"Header 1": ..., "Header 2": ...})`` por sección. El encabezado se queda
    en el texto. ``MarkdownHeaderTextSplitter`` no sirve aquí: recorta cada línea y con ello
    borra la sangría del código y de las listas.
    """
    sections: List[Tuple[str, Dict[str, str]]] = []
    headers: Dict[str, str] = {}
    current: List[str] = []

    def flush() -> None:
        body = "\n".join(current)
        if body.strip():
            sections.append((body, dict(headers)))
        current.clear()

    for line, is_code in _lines_with_code_flag(text.rstrip("\n")):
        match = None if is_code else _HEADING.match(line)
        if match and len(match.group(1)) <= max_level and match.group(2):
            level = len(match.group(1))
            flush()
            headers = {k: v for k, v in headers.items() if int(k.split()[1]) < level}
            headers[f"Header {level}"] = match.group(2).strip()
        current.append(line)
    flush()
    return sections
