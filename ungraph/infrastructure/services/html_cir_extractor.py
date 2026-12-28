"""
Extracción HTML → WebDocument (CIR) con lxml, XPath/CSS y heurística main content.
"""

from __future__ import annotations

import logging
import re
from typing import List, Optional, Tuple

from lxml import html as lxml_html

from ungraph.domain.value_objects.web_document import (
    ContentBlock,
    ContentBlockKind,
    ExtractionRecipe,
    Provenance,
    WebDocument,
)

logger = logging.getLogger(__name__)

_HEADING_TAGS = {f"h{i}" for i in range(1, 7)}

# Etiquetas que fluyen dentro de una frase; cualquier otra separa bloques.
_INLINE_TAGS = frozenset(
    "a abbr acronym b bdi bdo big br cite code data del dfn em font i ins kbd label mark "
    "math output q rp rt ruby s samp small span strike strong sub sup time tt u var wbr img".split()
)
# Sin texto de lectura: controles, gráficos e incrustados.
_SKIP_TAGS = frozenset(
    "script style noscript template head title button select textarea input datalist svg canvas "
    "iframe object audio video".split()
)


def _local_tag(el) -> str:
    tag = el.tag
    if isinstance(tag, str) and "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return str(tag) if tag else ""


def _normalize_text(text: str) -> str:
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pick_content_root(tree, recipe: ExtractionRecipe):
    root = tree.getroot() if hasattr(tree, "getroot") else tree  # Element vs ElementTree
    if recipe.content_root_xpath:
        found = root.xpath(recipe.content_root_xpath)
        if found:
            return found[0]
        logger.warning("content_root_xpath sin coincidencias; usando heurística por defecto")
    if recipe.content_root_css:
        try:
            from cssselect import GenericTranslator

            xpath = GenericTranslator().css_to_xpath(recipe.content_root_css)
            found = root.xpath(xpath)
            if found:
                return found[0]
        except Exception as e:
            logger.warning("CSS a XPath falló: %s", e)
    for xp in ("//main", "//article", "//*[@role='main']", "//body"):
        found = root.xpath(xp)
        if found:
            if xp == "//article" and len(found) > 1:
                continue  # varios artículos: ninguno es, por sí solo, el contenido
            return found[0]
    return root


def _drop(el) -> None:
    """Quita el elemento y conserva el texto que lo sigue (``remove`` lo borraría)."""
    if el.getparent() is not None:
        el.drop_tree()


def _exclude_elements(root, recipe: ExtractionRecipe) -> None:
    default_xpath = ("//script", "//style", "//noscript", "//template")
    for xp in default_xpath:
        for el in list(root.xpath(xp)):
            _drop(el)
    for xp in recipe.exclude_xpaths:
        for el in list(root.xpath(xp)):
            _drop(el)
    for sel in recipe.exclude_css:
        try:
            from cssselect import GenericTranslator

            xp = GenericTranslator().css_to_xpath(sel)
            for el in list(root.xpath(xp)):
                _drop(el)
        except Exception as e:
            logger.warning("exclude_css omitido (%s): %s", sel, e)


def _heading_level(tag: str) -> Optional[int]:
    if tag in _HEADING_TAGS:
        return int(tag[1])
    return None


def _xpath_for(el) -> Optional[str]:
    try:
        return el.getroottree().getpath(el)
    except Exception:
        return None


def _has_block(el) -> bool:
    """¿Contiene algún elemento que separa bloques?"""
    return any(
        isinstance(d.tag, str)
        and _local_tag(d) not in _INLINE_TAGS
        and _local_tag(d) not in _SKIP_TAGS
        for d in el.iterdescendants()
    )


def _inline_text(el) -> str:
    """Texto del elemento; ``<br>`` es un salto de línea y se omite lo que no se lee."""
    if not isinstance(el.tag, str) or _local_tag(el) in _SKIP_TAGS:
        return ""
    if _local_tag(el) == "br":
        return "\n"
    parts = [el.text or ""]
    for child in el:
        parts.append(_inline_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _table_text(table) -> str:
    """Una línea por fila, con las celdas separadas por `` | ``."""
    lines = [_inline_text(c) for c in table.iter("caption")]
    for row in table.iter("tr"):
        cells = [" ".join(_inline_text(c).split()) for c in row if isinstance(c.tag, str)]
        if any(cells):
            lines.append(" | ".join(cells))
    return "\n".join(line.strip() for line in lines if line.strip())


_TABLE_PARTS = frozenset("caption colgroup col thead tbody tfoot tr td th".split())


def _is_data_table(table) -> bool:
    """Tabla cuyas celdas solo llevan texto; si llevan bloques, se recorre celda a celda."""
    return all(
        _local_tag(d) in _TABLE_PARTS or _local_tag(d) in _INLINE_TAGS | _SKIP_TAGS
        for d in table.iterdescendants()
        if isinstance(d.tag, str)
    )


def _walk_emit_blocks(root, recipe: ExtractionRecipe) -> List[ContentBlock]:
    """
    Recorre el subárbol y emite bloques con outline_path derivado de headings.

    Todo texto visible sale una vez, esté o no dentro de ``<p>``. La excepción son los enlaces
    sueltos de ``<nav>``.
    """
    blocks: List[ContentBlock] = []
    stack: List[Tuple[int, str]] = []

    def emit(kind: ContentBlockKind, text: str, el, level: Optional[int] = None) -> None:
        if recipe.strip_empty and not text:
            return
        blocks.append(
            ContentBlock.new(
                kind,
                text,
                len(blocks),
                level=level,
                outline_path=[t for _, t in stack],
                provenance=Provenance(xpath=_xpath_for(el)),
            )
        )

    def walk(el, kind: ContentBlockKind, loose: bool) -> None:
        tag = _local_tag(el)
        if tag in _HEADING_TAGS:
            level = max(1, min(recipe.max_heading_depth, _heading_level(tag) or 1))
            title = _normalize_text(_inline_text(el))
            if recipe.strip_empty and not title:
                return
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            emit(ContentBlockKind.HEADING, title, el, level)
            return
        if tag == "pre":
            code = _inline_text(el).replace("\u00a0", " ").strip("\n").rstrip()  # con su sangría
            emit(ContentBlockKind.CODE, code if code.strip() else "", el)
            return
        if tag == "table" and _is_data_table(el):
            emit(ContentBlockKind.TABLE_SUMMARY, _normalize_text(_table_text(el)), el)
            return
        if tag == "li":
            kind, loose = ContentBlockKind.LIST_ITEM, True
        elif tag == "p":
            loose = True
        elif tag == "nav":
            loose = False

        run = [el.text or ""]

        def flush() -> None:
            text = _normalize_text("".join(run))
            run.clear()
            if text and loose:
                emit(kind, text, el)

        for child in el:
            child_tag = _local_tag(child) if isinstance(child.tag, str) else ""
            if child_tag and child_tag not in _SKIP_TAGS:
                if child_tag in _INLINE_TAGS and not _has_block(child):
                    run.append(_inline_text(child))
                else:
                    flush()
                    walk(child, kind, loose)
            run.append(child.tail or "")
        flush()

    walk(root, ContentBlockKind.PARAGRAPH, True)
    return blocks


def _parse_html(html_bytes: bytes):
    """UTF-8 si los bytes lo son; si no, la codificación declarada o windows-1252."""
    encoding: Optional[str] = "utf-8"
    try:
        html_bytes.decode("utf-8")
    except UnicodeDecodeError:
        declared = re.search(rb"charset\s*=\s*[\"']?\s*([\w.:-]+)", html_bytes[:4096], re.IGNORECASE)
        encoding = declared.group(1).decode("ascii").lower() if declared else "windows-1252"
        # Declara UTF-8 pero trae bytes sueltos inválidos: se mantiene UTF-8 y lxml los recupera.
    try:
        parser = lxml_html.HTMLParser(encoding=encoding, recover=True)
    except LookupError:
        logger.warning("Codificación HTML desconocida (%s); se usa windows-1252", encoding)
        parser = lxml_html.HTMLParser(encoding="windows-1252", recover=True)
    return lxml_html.document_fromstring(html_bytes, parser=parser)


def extract_web_document(
    html_bytes: bytes,
    source_id: str,
    recipe: Optional[ExtractionRecipe] = None,
    title: Optional[str] = None,
    language: Optional[str] = None,
) -> WebDocument:
    """
    Parsea HTML y produce un WebDocument (CIR).

    Args:
        html_bytes: HTML en bytes (UTF-8 o la codificación declarada; lxml recupera HTML malformado).
        source_id: Identificador estable (p. ej. ruta canónica o URL).
        recipe: Receta de extracción; None usa valores por defecto.
        title: Título opcional si ya se conoce (si no, se intenta <title>).
        language: Idioma opcional (p. ej. atributo lang del html).
    """
    recipe = recipe or ExtractionRecipe()
    tree = _parse_html(html_bytes)
    _exclude_elements(tree, recipe)
    root_el = _pick_content_root(tree, recipe)

    if title is None:
        titles = tree.xpath("//title/text()")
        title = _normalize_text(titles[0]) if titles else ""

    if language is None:
        html_nodes = tree.xpath("//html[@lang]/@lang")
        if html_nodes:
            language = html_nodes[0]

    blocks = _walk_emit_blocks(root_el, recipe)

    return WebDocument(
        source_id=source_id,
        blocks=blocks,
        title=title,
        language=language,
        recipe_version=recipe.recipe_version,
        recipe_id=recipe.recipe_id,
    )
