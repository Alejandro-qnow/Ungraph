"""
Normalización de menciones y tipos de relación para comparar texto extraído.

La usan la verificación de relaciones del modo ``hybrid`` y las métricas de
``ungraph.evaluation.extraction_metrics``.
"""

from __future__ import annotations

import re
import unicodedata

_ARTICLES = ("the ", "a ", "an ")
_EDGE_PUNCT = " \t\n\"'`“”‘’.,;:!?()[]{}"


def normalize_mention(text: str) -> str:
    """Forma canónica para comparar menciones: minúsculas, NFKC, sin espacios antes de
    signos, sin comillas/puntuación en los bordes y sin artículo inglés inicial."""
    s = unicodedata.normalize("NFKC", text or "").lower()
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([,.;:!?)\]}'’])", r"\1", s)
    s = re.sub(r"([(\[{])\s+", r"\1", s)
    s = s.strip(_EDGE_PUNCT)
    for art in _ARTICLES:
        if s.startswith(art) and len(s) > len(art) + 2:
            s = s[len(art):].strip(_EDGE_PUNCT)
            break
    return s


def normalize_relation_type(text: str) -> str:
    """``"COUNTRY_OF_CITIZENSHIP"``, ``"country-of-citizenship"`` y
    ``"country of citizenship"`` comparan igual."""
    s = unicodedata.normalize("NFKC", text or "").lower()
    s = re.sub(r"[_\-/]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()
