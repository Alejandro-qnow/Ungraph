"""
Validación única de identificadores que se interpolan en Cypher.

Cypher solo permite parámetros (``$x``) para *valores*. Nombres de índice,
etiquetas, propiedades, tipos de relación, profundidades de ruta
(``[*1..N]``) y opciones de DDL no se pueden parametrizar, así que hay que
interpolarlos en el texto de la consulta. Cualquier valor que llegue ahí debe
pasar por una de estas funciones; si no pasa, se lanza ``ValueError`` y la
consulta no se ejecuta.

Reglas (todas con ``fullmatch``: ``$`` en una regex con ``match`` aceptaría un
``\\n`` final):

* identificador (etiqueta, propiedad, índice): ``[A-Za-z_][A-Za-z0-9_]*``,
  ASCII, máx. 128 caracteres. Sin backticks, comillas, espacios ni unicode.
* tipo de relación: se delega en ``is_safe_interpolated_reltype``
  (``UPPER_SNAKE``, máx. 64) para no duplicar ni relajar esa regla.
* analizador fulltext: ``[a-z][a-z0-9_-]*`` (máx. 64). Los analizadores reales
  de Neo4j llevan guion o guion bajo (``standard-no-stop-words``,
  ``url_or_email``), por eso no sirve la regex de identificador. Se acepta
  cualquier nombre con esa forma (no una lista cerrada) para no romper
  analizadores de plugins; el valor se interpola entre comillas simples y la
  regex excluye comillas, espacios y mayúsculas, así que no puede escapar.
* nombre de base de datos: ``[A-Za-z][A-Za-z0-9._-]*`` (máx. 63), forma que
  Neo4j admite para bases de datos; sin backticks.
* enteros: ``bounded_int`` solo acepta ``int`` (no ``bool``, ``float`` ni
  ``str``) dentro de ``[lo, hi]``.
"""

from __future__ import annotations

import re
from typing import Any

from ungraph.utils.neo4j_infer_reltype import is_safe_interpolated_reltype

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ANALYZER = re.compile(r"[a-z][a-z0-9_-]*")
_DATABASE = re.compile(r"[A-Za-z][A-Za-z0-9._-]*")

MAX_IDENTIFIER_LEN = 128
MAX_ANALYZER_LEN = 64
MAX_DATABASE_LEN = 63


def _check(value: Any, pattern: "re.Pattern[str]", max_len: int, kind: str) -> str:
    if not isinstance(value, str) or isinstance(value, bool):
        raise ValueError(f"Invalid {kind}: expected str, got {type(value).__name__}")
    if not value or len(value) > max_len or not pattern.fullmatch(value):
        raise ValueError(
            f"Invalid {kind}: {value[:80]!r} (allowed: {pattern.pattern}, max {max_len} chars)"
        )
    return value


def cypher_identifier(value: Any, kind: str) -> str:
    """Devuelve ``value`` si es un identificador Cypher seguro; si no, ``ValueError``."""
    return _check(value, _IDENTIFIER, MAX_IDENTIFIER_LEN, kind)


def cypher_relationship_type(value: Any, kind: str) -> str:
    """Tipo de relación interpolable (``UPPER_SNAKE``); reutiliza la regla existente."""
    if not isinstance(value, str) or not is_safe_interpolated_reltype(value):
        raise ValueError(
            f"Invalid {kind}: {str(value)[:80]!r} (expected UPPER_SNAKE relationship type)"
        )
    # is_safe_interpolated_reltype usa ``match`` con ``$``: rechaza el ``\n`` final.
    if value != value.strip() or "\n" in value:
        raise ValueError(f"Invalid {kind}: {value[:80]!r}")
    return value


def cypher_analyzer(value: Any, kind: str) -> str:
    """Nombre de analizador fulltext (admite ``-`` y ``_``)."""
    return _check(value, _ANALYZER, MAX_ANALYZER_LEN, kind)


def cypher_database_name(value: Any, kind: str) -> str:
    """Nombre de base de datos Neo4j (admite ``.`` y ``-``; sin backticks)."""
    return _check(value, _DATABASE, MAX_DATABASE_LEN, kind)


def bounded_int(value: Any, lo: int, hi: int, kind: str) -> int:
    """Entero estricto en ``[lo, hi]``; rechaza bool, float, str y fuera de rango."""
    if type(value) is not int:
        raise ValueError(f"Invalid {kind}: expected int, got {type(value).__name__}")
    if value < lo or value > hi:
        raise ValueError(f"Invalid {kind}: {value} not in [{lo}, {hi}]")
    return value
