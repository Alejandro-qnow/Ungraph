"""Unit: la limpieza de texto por defecto conserva el Unicode y solo normaliza.

Especificación (decisión del dueño):
- Por defecto: NFC, eliminar caracteres de control (conservar "\\n" y "\\t"),
  colapsar espacios repetidos sin unir párrafos.
- Quitar acentos / pasar a ASCII solo con ``remove_accents=True`` explícito.

Sin Neo4j ni red.
"""

from __future__ import annotations

import unicodedata
from unittest.mock import MagicMock

import pytest

from ungraph.infrastructure.services.langchain_document_loader_service import (
    LangChainDocumentLoaderService,
)
from ungraph.infrastructure.services.simple_text_cleaning_service import (
    SimpleTextCleaningService,
)


@pytest.fixture
def cleaner() -> SimpleTextCleaningService:
    return SimpleTextCleaningService()


# --- Conservación de Unicode con el default -------------------------------


def test_ejemplo_de_referencia_sale_intacto(cleaner):
    texto = "Canción del niño: ¿dónde está? Año 2024 — €5"
    assert cleaner.clean(texto) == "Canción del niño: ¿dónde está? Año 2024 — €5"


@pytest.mark.parametrize(
    "texto",
    [
        "niño",
        "Pingüino",
        "Fachada de fábrica",
        "¿Qué hora es?",
        "¡Hola!",
        "Precio: 5 €",
        "rango 1—10",
    ],
)
def test_caracteres_espanoles_y_puntuacion_se_conservan(cleaner, texto):
    assert cleaner.clean(texto) == texto


def test_griego_se_conserva(cleaner):
    assert cleaner.clean("α-helix") == "α-helix"
    assert cleaner.clean("Δ") == "Δ"


def test_cjk_se_conserva(cleaner):
    texto = "東京 データ 知識"
    assert cleaner.clean(texto) == texto


def test_emoji_se_conserva(cleaner):
    assert cleaner.clean("buen día 😀") == "buen día 😀"


# --- Normalización Unicode NFC --------------------------------------------


def test_entrada_nfd_sale_en_nfc(cleaner):
    nfd = "Cancio\u0301n"  # "e" + combinante agudo, forma NFD de "Canción"
    assert nfd != "Canción"
    resultado = cleaner.clean(nfd)
    assert resultado == unicodedata.normalize("NFC", nfd)
    assert resultado == "Canción"


# --- Caracteres de control -------------------------------------------------


@pytest.mark.parametrize("control", ["\x00", "\x07", "\x1b"])
def test_caracteres_de_control_se_eliminan(cleaner, control):
    assert cleaner.clean(f"ab{control}cd") == "abcd"


def test_salto_de_linea_y_tabulador_se_conservan(cleaner):
    texto = "columna1\tcolumna2\nfila2"
    assert cleaner.clean(texto) == "columna1\tcolumna2\nfila2"


# --- Espacios y párrafos ---------------------------------------------------


def test_espacios_repetidos_se_colapsan(cleaner):
    assert cleaner.clean("uno     dos   tres") == "uno dos tres"


def test_parrafos_sobreviven(cleaner):
    texto = "primer párrafo.\n\nsegundo párrafo."
    assert cleaner.clean(texto) == "primer párrafo.\n\nsegundo párrafo."


def test_colapsar_espacios_no_une_parrafos(cleaner):
    texto = "fin del primero.  \n\nInicio del segundo."
    resultado = cleaner.clean(texto)
    assert "\n\n" in resultado
    assert resultado.split("\n\n") == ["fin del primero.", "Inicio del segundo."]


# --- remove_accents explícito ---------------------------------------------


def test_remove_accents_explicito_quita_tildes(cleaner):
    assert cleaner.clean("canción", remove_accents=True) == "cancion"


def test_remove_accents_explicito_pasa_a_ascii(cleaner):
    assert cleaner.clean("Año niño", remove_accents=True) == "Ano nino"


def test_remove_accents_false_explicito_conserva_tildes(cleaner):
    assert cleaner.clean("canción", remove_accents=False) == "canción"


# --- Ruta de ingesta: el loader no fuerza remove_accents=True -------------


def test_loader_llama_al_cleaner_sin_forzar_remove_accents(tmp_path):
    """La ingesta de un .txt limpia con el default, sin pasar remove_accents=True."""
    archivo = tmp_path / "doc.txt"
    archivo.write_text("Canción del niño — €5\n\nSegundo párrafo.", encoding="utf-8")

    spy = MagicMock(wraps=SimpleTextCleaningService())
    loader = LangChainDocumentLoaderService(text_cleaning_service=spy)

    documentos = loader.load(archivo, clean=True)

    assert spy.clean.called
    for llamada in spy.clean.call_args_list:
        assert llamada.kwargs.get("remove_accents", False) is not True
    assert "Canción" in documentos[0].content
    assert "€5" in documentos[0].content
