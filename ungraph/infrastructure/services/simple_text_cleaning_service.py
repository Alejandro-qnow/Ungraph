"""
Implementación: SimpleTextCleaningService

Implementa TextCleaningService usando unicodedata y regex.
Envuelve el código existente del notebook.
"""

import unicodedata
import re
import logging
from typing import Optional

from ungraph.domain.services.text_cleaning_service import TextCleaningService

logger = logging.getLogger(__name__)


class SimpleTextCleaningService(TextCleaningService):
    """
    Implementación simple de TextCleaningService.
    
    Limpia texto removiendo caracteres no deseados y acentos.
    """
    
    def clean(
        self,
        text: str,
        allowed_characters: Optional[str] = None,
        remove_accents: bool = False
    ) -> str:
        """
        Limpia un texto.

        Por defecto conserva todo el Unicode y solo normaliza: NFC, elimina
        caracteres de control (conserva "\\n" y "\\t") y colapsa espacios
        repetidos sin unir párrafos. ``remove_accents=True`` pasa a ASCII.
        Si se pasa ``allowed_characters`` se aplica esa lista blanca.
        """
        logger.debug("Starting text cleaning.")

        if remove_accents:
            text = unicodedata.normalize("NFD", text)
            text = text.encode("ascii", "ignore").decode("utf-8")

        text = unicodedata.normalize("NFC", text)

        if allowed_characters is not None:
            # Lista blanca explícita del llamador: comportamiento clásico.
            pattern = f"[^{allowed_characters}]"
            cleaned_text = re.sub(pattern, " ", text)
            cleaned_text = re.sub(r"\s+", " ", cleaned_text).strip()
            logger.debug("Text cleaning completed.")
            return cleaned_text

        text = text.replace("\r\n", "\n").replace("\r", "\n")
        # Control (categoría Cc) fuera de \n y \t
        text = "".join(
            ch for ch in text
            if ch in "\n\t" or unicodedata.category(ch) != "Cc"
        )
        # Colapsar espacios horizontales (no \n ni \t) y recortar junto a saltos
        text = re.sub(r"[^\S\n\t]+", " ", text)
        text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        cleaned_text = text.strip()

        logger.debug("Text cleaning completed.")
        return cleaned_text
