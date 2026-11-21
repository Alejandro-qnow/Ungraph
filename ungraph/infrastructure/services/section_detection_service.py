"""Detección de secciones estilo IEEE (``I. INTRODUCTION``, ``III. METHODS``...)
sobre markdown ya extraído con Docling -- respaldo real del patrón
``PROCEDURAL_MEMORY_GRAPH`` (``ungraph/domain/value_objects/predefined_patterns.py``).

Cobertura PARCIAL por diseño: solo detecta papers que numeran secciones con
números romanos (confirmado ~60-70% en spot-check de ``corpus_c``).
Docling repite la cabecera de cada página como texto plano antes del
contenido real, así que la misma sección aparece varias veces consecutivas
-- se colapsan antes de asignar orden.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import groupby
from typing import List, Optional

_SECTION_PATTERN = re.compile(r"^([IVXL]{1,4})\.\s+([A-Z][A-Za-z0-9 ,\-]{2,60})$", re.MULTILINE)


@dataclass(frozen=True)
class DetectedSection:
    roman: str
    title: str
    order: int
    char_offset: int


class SectionDetectionService:
    def detect_sections(self, text: str) -> List[DetectedSection]:
        """Detecta secciones únicas, en orden de primera aparición.

        Colapsa repeticiones consecutivas (cabecera de página repetida) y
        descarta reapariciones no consecutivas del mismo título (misma
        sección citada de nuevo como cabecera de página en páginas
        posteriores de la misma sección).
        """
        matches = list(_SECTION_PATTERN.finditer(text))
        if not matches:
            return []

        collapsed = [
            next(group)
            for _key, group in groupby(matches, key=lambda m: (m.group(1), m.group(2).strip()))
        ]

        sections: List[DetectedSection] = []
        seen_titles: set[str] = set()
        for m in collapsed:
            title = m.group(2).strip()
            if title in seen_titles:
                continue
            seen_titles.add(title)
            sections.append(
                DetectedSection(
                    roman=m.group(1),
                    title=title,
                    order=len(sections),
                    char_offset=m.start(),
                )
            )
        return sections

    def section_for_offset(
        self, sections: List[DetectedSection], offset: int
    ) -> Optional[DetectedSection]:
        """Última sección cuyo ``char_offset`` es <= ``offset`` (o None si
        ``offset`` cae antes de la primera sección detectada)."""
        candidate: Optional[DetectedSection] = None
        for section in sections:
            if section.char_offset <= offset:
                candidate = section
            else:
                break
        return candidate

    def coverage_ratio(self, texts: List[str]) -> float:
        """Fracción de documentos en ``texts`` con al menos 1 sección
        detectada -- usado para reportar cobertura real sin inflarla."""
        if not texts:
            return 0.0
        with_sections = sum(1 for t in texts if self.detect_sections(t))
        return with_sections / len(texts)
