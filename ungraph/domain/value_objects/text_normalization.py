"""
Normalización de menciones y tipos de relación para comparar texto extraído.

La usan la verificación de relaciones del modo ``hybrid`` y las métricas de
``ungraph.evaluation.extraction_metrics``.
"""

from __future__ import annotations

import re
import unicodedata

# artículos iniciales que se ignoran al comparar menciones (inglés y español)
_ARTICLES = ("the ", "a ", "an ", "el ", "la ", "los ", "las ", "lo ", "un ", "una ", "unos ", "unas ")
_EDGE_PUNCT = " \t\n\"'`“”‘’.,;:!?()[]{}"


def normalize_mention(text: str) -> str:
    """Forma canónica para comparar menciones: minúsculas, NFKC, sin espacios antes de
    signos, sin comillas/puntuación en los bordes y sin artículo inicial (inglés o español)."""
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


# fragmentos de evidencia no contiguos: "frase uno ... frase dos" o "frase uno | frase dos"
_EVIDENCE_SPLIT = re.compile(r"\s*(?:\.\.\.|…|\|)\s*")


def evidence_fragments(evidence: str) -> list:
    """Fragmentos normalizados de una evidencia que puede juntar frases no contiguas."""
    return [f for f in (normalize_mention(x) for x in _EVIDENCE_SPLIT.split(evidence or "")) if f]


def evidence_in_text(evidence: str, text: str) -> bool:
    """True si todos los fragmentos de ``evidence`` están literalmente en ``text``."""
    fragments = evidence_fragments(evidence)
    text_n = normalize_mention(text)
    return bool(fragments) and all(f in text_n for f in fragments)
