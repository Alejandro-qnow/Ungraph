"""
Implementación: LangChainDocumentLoaderService

Implementa DocumentLoaderService usando LangChain.
Envuelve el código existente del notebook.
"""

from importlib.util import find_spec
from typing import List
from pathlib import Path
import logging

from ungraph.domain.services.document_loader_service import DocumentLoaderService
from ungraph.domain.entities.document import Document
from ungraph.domain.value_objects.document_type import DocumentType
from ungraph.domain.value_objects.web_document import ExtractionRecipe
from ungraph.domain.value_objects import notebook as nbk
from ungraph.infrastructure.services.html_cir_extractor import extract_web_document

# Imports de LangChain (infrastructure puede usar frameworks)
from langchain_community.document_loaders import (
    UnstructuredMarkdownLoader,
    UnstructuredWordDocumentLoader,
    TextLoader
)

# Docling lee los PDF y es opcional (extra `pdf`). Que `langchain_docling` se pueda importar no
# basta: desde la versión 3 instala un Docling recortado, sin `docling-parse`, que es quien abre
# un PDF. Se miran las piezas sin importarlas: cargarlas tarda segundos.
DOCLING_AVAILABLE = all(
    find_spec(module) is not None for module in ("docling", "docling_parse", "pypdfium2")
)
PDF_INSTALL_HINT = (
    "Leer PDF pide el extra `pdf`. Instala con: pip install 'ungraph[pdf]'"
)

# Importar función de detección de encoding
from ...utils.handlers import detect_encoding

logger = logging.getLogger(__name__)


class LangChainDocumentLoaderService(DocumentLoaderService):
    """
    Implementación de DocumentLoaderService usando LangChain.
    
    Soporta:
    - Markdown (.md, .markdown)
    - Texto plano (.txt)
    - Word (.doc, .docx)
    - PDF (.pdf) con Docling (extra `pdf`): una página = un Document
    - HTML (.html, .htm) vía CIR (extracción estructurada y markdown outline)
    - Notebooks Jupyter (.ipynb, nbformat v4): una celda = un Document
    """
    
    def __init__(self, text_cleaning_service=None):
        """
        Inicializa el servicio.

        Args:
            text_cleaning_service: Servicio opcional para limpiar texto
        """
        self.text_cleaning_service = text_cleaning_service
        self._docling_converter = None  # lazy, compartido entre llamadas a _load_pdf
    
    def supports(self, file_path: Path) -> bool:
        """Verifica si puede cargar el tipo de archivo."""
        suffix = file_path.suffix.lower()
        supported = ['.md', '.markdown', '.txt', '.doc', '.docx', '.html', '.htm', '.ipynb']
        if DOCLING_AVAILABLE:
            supported.append('.pdf')
        return suffix in supported
    
    def load(self, file_path: Path, clean: bool = True, **kwargs) -> List[Document]:
        """
        Carga un archivo y lo convierte en Document(s).
        
        Usa el código del notebook adaptado a nuestras entidades.
        """
        if not file_path.exists():
            raise FileNotFoundError(f"El archivo no existe: {file_path}")
        
        suffix = file_path.suffix.lower()
        
        # Cargar según el tipo de archivo
        if suffix in ['.md', '.markdown']:
            return self._load_markdown(file_path, clean)
        elif suffix == '.txt':
            return self._load_txt(file_path, clean)
        elif suffix in ['.doc', '.docx']:
            return self._load_word(file_path, clean)
        elif suffix == '.pdf':
            return self._load_pdf(file_path, clean)
        elif suffix == '.ipynb':
            return self._load_notebook(
                file_path, clean, max_output_chars=kwargs.get("max_output_chars", 2000)
            )
        elif suffix in ('.html', '.htm'):
            recipe = kwargs.get("extraction_recipe")
            if recipe is not None and not isinstance(recipe, ExtractionRecipe):
                raise TypeError("extraction_recipe debe ser ExtractionRecipe o None")
            return self._load_html(
                file_path,
                clean,
                recipe,
                source_url=kwargs.get("source_url"),
            )
        else:
            raise ValueError(f"Tipo de archivo no soportado: {suffix}")
    
    def _load_markdown(self, file_path: Path, clean: bool) -> List[Document]:
        """Carga un archivo Markdown."""
        logger.info(f"Cargando archivo Markdown: {file_path}")

        loader = UnstructuredMarkdownLoader(str(file_path))
        langchain_docs = loader.load()

        documents = []
        for lc_doc in langchain_docs:
            content = lc_doc.page_content

            # Limpiar si está habilitado
            if clean and self.text_cleaning_service:
                content = self.text_cleaning_service.clean(content)

            # Crear entidad Document del dominio
            doc = Document.create(
                content=content,
                filename=file_path.name,
                file_type=DocumentType.MARKDOWN.value,
                metadata={
                    'file_path': str(file_path),
                    **lc_doc.metadata
                }
            )
            documents.append(doc)

        logger.info(f"Archivo cargado exitosamente. Documentos generados: {len(documents)}")
        return documents

    def _load_notebook(
        self, file_path: Path, clean: bool, max_output_chars: int = 2000
    ) -> List[Document]:
        """Carga un notebook .ipynb: una celda no vacía = un Document (en orden).

        Metadatos escalares por página: cell_index (índice original), cell_type,
        execution_count, cell_language, has_output, has_image_output,
        has_error_output, section, section_level. Más, en todas las páginas, las
        huellas ``notebook_source_sha256`` / ``notebook_outputs_sha256``.
        El código nunca pasa por el servicio de limpieza (rompería la sangría).
        """
        logger.info(f"Cargando notebook: {file_path}")
        nb = nbk.read_notebook(file_path)
        lang = nbk.notebook_language(nb)
        fingerprints = nbk.notebook_fingerprints(nb)
        cells = nb["cells"]
        section, level = None, None
        documents: List[Document] = []

        for idx, cell in enumerate(cells):
            ctype = cell.get("cell_type", "raw")
            source = nbk.cell_source(cell)
            if ctype == "markdown":
                section, level = nbk.parse_heading(source, (section, level))
            if not source.strip():
                continue  # celda vacía: se omite, cell_index conserva el original

            texts, has_image, has_error = (
                nbk.cell_text_outputs(cell) if ctype == "code" else ([], False, False)
            )
            if ctype == "code":
                content = self._format_code_cell(source, lang, texts, max_output_chars)
            else:
                content = source
                if clean and self.text_cleaning_service:
                    content = self.text_cleaning_service.clean(content)
                if not content.strip():
                    continue

            documents.append(
                Document.create(
                    content=content,
                    filename=file_path.name,
                    file_type=DocumentType.NOTEBOOK.value,
                    metadata={
                        "file_path": str(file_path),
                        "cell_index": idx,
                        "cell_type": ctype,
                        "execution_count": cell.get("execution_count") if ctype == "code" else None,
                        "cell_language": lang if ctype == "code" else None,
                        "has_output": bool(cell.get("outputs")) if ctype == "code" else False,
                        "has_image_output": has_image,
                        "has_error_output": has_error,
                        "section": section,
                        "section_level": level,
                        "notebook_cell_count": len(cells),
                        **fingerprints,
                    },
                )
            )

        if not documents:
            raise ValueError(f"Notebook sin contenido: {file_path}")
        logger.info(f"Notebook cargado. Páginas (celdas) generadas: {len(documents)}")
        return documents

    @staticmethod
    def _format_code_cell(
        source: str, lang: str, texts: List[str], max_output_chars: int
    ) -> str:
        """Código en bloque cercado + salidas de texto (truncadas) bajo ``Salida:``."""
        fence = "```"
        while fence in source:
            fence += "`"
        parts = [f"{fence}{lang}\n{source.rstrip()}\n{fence}"]
        out = "\n".join(t.rstrip("\n") for t in texts if t and t.strip())
        if out:
            if max_output_chars is not None and len(out) > max_output_chars:
                omitted = len(out) - max_output_chars
                out = out[:max_output_chars] + f"\n[... salida truncada: {omitted} caracteres omitidos]"
            parts.append("Salida:\n" + out)
        return "\n".join(parts)

    def _load_html(
        self,
        file_path: Path,
        clean: bool,
        recipe: ExtractionRecipe | None,
        source_url: str | None = None,
    ) -> List[Document]:
        """Carga HTML: extrae CIR y serializa a markdown outline para chunking jerárquico."""
        logger.info(f"Cargando HTML: {file_path}")
        raw = file_path.read_bytes()
        # URL canónica para crawls; si no, ruta absoluta del archivo
        source_id = (source_url or "").strip() or str(file_path.resolve())
        web_doc = extract_web_document(raw, source_id=source_id, recipe=recipe)
        content = web_doc.to_markdown_outline()
        if clean and self.text_cleaning_service:
            content = self.text_cleaning_service.clean(content)
        if not content.strip():
            raise ValueError(f"Sin contenido extraíble del HTML: {file_path}")
        meta = {
            "file_path": str(file_path),
            "content_format": "markdown_outline",
            "web_document": web_doc.to_dict(),
            "source_id": web_doc.source_id,
            "recipe_id": web_doc.recipe_id,
            "recipe_version": web_doc.recipe_version,
            "canonical_url": source_url,
        }
        doc = Document.create(
            content=content,
            filename=file_path.name,
            file_type=DocumentType.HTML.value,
            metadata=meta,
        )
        logger.info("HTML convertido a markdown outline para ingestión")
        return [doc]

    def _load_txt(self, file_path: Path, clean: bool) -> List[Document]:
        """
        Carga un archivo de texto con detección automática de codificación.
        
        Usa detect_encoding para detectar la codificación automáticamente,
        con fallback a codificaciones comunes si falla.
        """
        logger.info(f"Cargando archivo de texto: {file_path}")
        
        # Detectar encoding automáticamente
        encoding = detect_encoding(file_path)
        logger.info(f"Codificación detectada: {encoding}")
        
        # Lista de codificaciones de fallback si la detectada falla
        fallback_encodings = ['windows-1252', 'latin-1', 'iso-8859-1', 'cp1252', 'utf-8']
        
        # Intentar cargar con la codificación detectada
        last_error = None
        langchain_docs = None
        
        # Probar primero con la codificación detectada
        try:
            loader = TextLoader(str(file_path), encoding=encoding)
            langchain_docs = loader.load()
            logger.info(f"Archivo cargado exitosamente con codificación: {encoding}")
        except (UnicodeDecodeError, RuntimeError) as e:
            last_error = e
            logger.warning(f"Error al cargar con codificación detectada {encoding}: {e}")
            
            # Intentar con codificaciones de fallback
            logger.info("Intentando con codificaciones de fallback...")
            for fallback_enc in fallback_encodings:
                if fallback_enc == encoding:
                    continue  # Ya probamos esta
                try:
                    logger.info(f"Intentando con codificación: {fallback_enc}")
                    loader = TextLoader(str(file_path), encoding=fallback_enc)
                    langchain_docs = loader.load()
                    encoding = fallback_enc  # Actualizar la codificación usada
                    logger.info(f"Archivo cargado exitosamente con codificación: {encoding}")
                    break
                except (UnicodeDecodeError, RuntimeError) as e:
                    last_error = e
                    continue
            
            # Si todas las codificaciones fallan, lanzar error
            if langchain_docs is None:
                raise RuntimeError(
                    f"No se pudo cargar el archivo {file_path} con ninguna codificación. "
                    f"Último error: {last_error}"
                ) from last_error
        
        documents = []
        for lc_doc in langchain_docs:
            content = lc_doc.page_content
            
            # Limpiar si está habilitado
            if clean and self.text_cleaning_service:
                content = self.text_cleaning_service.clean(content)
            
            # Crear entidad Document del dominio
            doc = Document.create(
                content=content,
                filename=file_path.name,
                file_type=DocumentType.TXT.value,
                metadata={
                    'file_path': str(file_path),
                    'encoding': encoding,
                    **lc_doc.metadata
                }
            )
            documents.append(doc)
        
        logger.info(f"Archivo cargado exitosamente. Documentos generados: {len(documents)}")
        return documents
    
    def _load_word(self, file_path: Path, clean: bool) -> List[Document]:
        """Carga un archivo Word."""
        logger.info(f"Cargando archivo Word: {file_path}")
        
        loader = UnstructuredWordDocumentLoader(str(file_path))
        langchain_docs = loader.load()
        
        documents = []
        for lc_doc in langchain_docs:
            content = lc_doc.page_content
            
            # Limpiar si está habilitado
            if clean and self.text_cleaning_service:
                content = self.text_cleaning_service.clean(content)
            
            # Crear entidad Document del dominio
            doc = Document.create(
                content=content,
                filename=file_path.name,
                file_type=DocumentType.DOCX.value,
                metadata={
                    'file_path': str(file_path),
                    **lc_doc.metadata
                }
            )
            documents.append(doc)
        
        logger.info(f"Archivo cargado exitosamente. Documentos generados: {len(documents)}")
        return documents
    
    @staticmethod
    def _pdf_embedded_text(file_path: Path) -> List[str]:
        """El texto que trae el propio PDF, una entrada por página (vacía si es un escaneo)."""
        import pypdfium2
        from docling.utils.locks import pypdfium2_lock  # PDFium no admite uso concurrente

        with pypdfium2_lock:
            pdf = pypdfium2.PdfDocument(str(file_path))
            try:
                return [
                    page.get_textpage().get_text_bounded().replace("\r\n", "\n")
                    for page in pdf
                ]
            finally:
                pdf.close()

    def _load_pdf(self, file_path: Path, clean: bool) -> List[Document]:
        """
        Carga un PDF con Docling: un Document por página con texto.

        `page_number` es la página del archivo, aunque haya páginas vacías antes. Cada página
        va en Markdown (encabezados, listas y tablas). Si Docling deja una página sin texto (p. ej.
        porque falla su OCR, que no detiene la conversión), se usa el texto que trae el propio PDF
        y queda un aviso en el log: nunca se pierde una página en silencio.

        Reusa un ``DocumentConverter`` entre llamadas: inicializar el pipeline (modelos de
        layout, tablas y OCR) en cada PDF agrega segundos por documento.

        Args:
            file_path: Ruta al archivo PDF
            clean: Si True, limpia el texto antes de procesar

        Returns:
            Lista de Document entities, en el orden de las páginas

        Raises:
            ImportError: Si falta el lector de PDF (extra `pdf`)
            ValueError: Si ninguna página tiene texto
            RuntimeError: Si hay un error al cargar el PDF
        """
        if not DOCLING_AVAILABLE:
            raise ImportError(PDF_INSTALL_HINT)

        logger.info(f"Cargando archivo PDF con Docling: {file_path}")

        try:
            if self._docling_converter is None:
                from docling.document_converter import DocumentConverter

                self._docling_converter = DocumentConverter()
            result = self._docling_converter.convert(str(file_path), raises_on_error=False)
            errors = [str(getattr(e, "error_message", e)) for e in (result.errors or [])]
            embedded = self._pdf_embedded_text(file_path)
            parsed = result.document
            pages = []
            recovered = []
            for number in range(1, len(embedded) + 1):
                content = (
                    parsed.export_to_markdown(page_no=number, image_placeholder="")
                    if number in parsed.pages
                    else ""
                )
                if not content.strip() and embedded[number - 1].strip():
                    content = embedded[number - 1]
                    recovered.append(number)
                pages.append((number, content))
        except Exception as e:
            logger.error(f"Error al cargar PDF con Docling: {e}", exc_info=True)
            raise RuntimeError(f"Error al cargar PDF {file_path}: {e}") from e

        if recovered:
            logger.warning(
                "Docling dejó sin texto las páginas %s de %s; se usa el texto del PDF, sin estructura",
                recovered,
                file_path.name,
            )
        if errors:
            logger.warning(
                "Docling leyó %s con %d errores; el primero: %s",
                file_path.name,
                len(errors),
                errors[0][:300],
            )

        documents = []
        for number, content in pages:
            if clean and self.text_cleaning_service:
                content = self.text_cleaning_service.clean(content)
            if not content.strip():
                continue
            documents.append(
                Document.create(
                    content=content,
                    filename=file_path.name,
                    file_type=DocumentType.PDF.value,
                    metadata={
                        'file_path': str(file_path),
                        'file_type': 'pdf',
                        'page_number': number,
                        'page_count': len(pages),
                    },
                )
            )
        if not documents:
            detail = f" (Docling: {errors[0][:300]})" if errors else ""
            raise ValueError(f"El PDF no tiene texto en ninguna página: {file_path}{detail}")

        logger.info(f"PDF cargado con Docling: {len(documents)} de {len(pages)} páginas con texto")
        return documents
