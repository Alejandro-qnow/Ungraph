import os
import ast
import re
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

from neo4j import GraphDatabase
from neo4j.exceptions import ClientError
import logging

logger = logging.getLogger(__name__)


# DB Connection
def graph_session() -> GraphDatabase:
    """
    Creates and returns a connection session to the Neo4j database.

    This function uses configuration from src.core.configuration (centralized).

    Returns:
        GraphDatabase: A Neo4j database driver that allows performing operations
        on the database.

    Raises:
        ValueError: If NEO4J_URI or NEO4J_PASSWORD are not set.
        RuntimeError: If an error occurs while trying to create the database session.
    """
    from ..core.configuration import get_settings
    
    settings = get_settings()
    URI = settings.neo4j_uri
    USER = settings.neo4j_user
    PASSWORD = settings.neo4j_password

    if not URI or not PASSWORD:
        raise ValueError(
            "Faltan credenciales Neo4j. Define UNGRAPH_NEO4J_URI y UNGRAPH_NEO4J_PASSWORD "
            "(o NEO4J_URI y NEO4J_PASSWORD), o usa ungraph.configure(...). "
            "Si usas un .env en la carpeta del paquete, puede ir en ungraph/.env junto a este proyecto."
        )
    
    AUTH = (USER, PASSWORD)

    try:
        logger.info(f"Connecting to Neo4j at {URI} with user {USER}")
        driver = GraphDatabase.driver(URI, auth=AUTH)
        driver.verify_connectivity()
        logger.info("Successfully connected to Neo4j")
        return driver
    except Exception as e:
        error_msg = (
            f"Failed to create a graph session: {e}\n"
            f"URI: {URI}\n"
            f"User: {USER}\n"
            "Please check:\n"
            "1. Neo4j is running\n"
            "2. Credentials are correct\n"
            "3. URI is accessible"
        )
        logger.error(error_msg)
        raise RuntimeError(error_msg) from e




#: Consulta FILE-PAGE-CHUNK de UNA fila (parámetros ``$nombre``). Es la única definición:
#: la variante con saber/propiedades sale de ``_scope_document_structure_query`` y la de
#: lotes (``UNWIND $rows AS row``) de ``document_structure_batch_query``, que reescribe cada
#: ``$nombre`` como ``row.nombre``. Así la escritura fila a fila y la de lotes no pueden
#: divergir.
DOCUMENT_STRUCTURE_QUERY = """
MERGE (f:File {filename: $filename})
ON CREATE SET f.createdAt = timestamp()

MERGE (p:Page {filename: $filename, page_number: toInteger($page_number)})

MERGE (c:Chunk {chunk_id: $chunk_id})
ON CREATE SET c.page_content = $page_content,
              c.is_unitary = $is_unitary,
              c.embeddings = $embeddings,
              c.embeddings_dimensions = toInteger($embeddings_dimensions),
              c.embedding_encoder_info = $embedding_encoder_info,
              c.chunk_id_consecutive = toInteger($chunk_id_consecutive),
              c.filename = $filename,
              c.page_number = toInteger($page_number),
              c.source_document_uid = $source_document_uid,
              c.source_parent_uids = $source_parent_uids,
              c.doi_norm = $doi_norm,
              c.primary_parent_uid = $primary_parent_uid
ON MATCH SET c.page_content = $page_content,
             c.is_unitary = $is_unitary,
             c.embeddings = $embeddings,
             c.embeddings_dimensions = toInteger($embeddings_dimensions),
             c.embedding_encoder_info = $embedding_encoder_info,
             c.chunk_id_consecutive = toInteger($chunk_id_consecutive),
             c.filename = $filename,
             c.page_number = toInteger($page_number),
             c.source_document_uid = CASE WHEN $source_document_uid IS NULL THEN c.source_document_uid ELSE $source_document_uid END,
             c.source_parent_uids = CASE WHEN size($source_parent_uids) = 0 AND c.source_parent_uids IS NOT NULL THEN c.source_parent_uids ELSE $source_parent_uids END,
             c.doi_norm = CASE WHEN $doi_norm IS NULL THEN c.doi_norm ELSE $doi_norm END,
             c.primary_parent_uid = CASE WHEN $primary_parent_uid IS NULL THEN c.primary_parent_uid ELSE $primary_parent_uid END

MERGE (f)-[:CONTAINS]->(p)
MERGE (p)-[:HAS_CHUNK]->(c)
"""

#: Claves opcionales de la fila que cambian la forma de la consulta (ver
#: ``_scope_document_structure_query``). Ausentes = consulta 0.1.6.
_SHAPE_KEYS = (
    ("scoped", "saber_id"),
    ("with_props", "props"),
    ("with_chunk_props", "chunk_props"),
    ("with_file_props", "file_props"),
)

_PARAM_RE = re.compile(r"\$(\w+)")


def document_structure_params(
    *,
    filename,
    page_number,
    chunk_id,
    page_content,
    is_unitary,
    embeddings,
    embeddings_dimensions,
    embedding_encoder_info,
    chunk_id_consecutive,
    source_document_uid: Optional[str] = None,
    source_parent_uids: Optional[Sequence[str]] = None,
    doi_norm: Optional[str] = None,
    primary_parent_uid: Optional[str] = None,
    saber_id: Optional[str] = None,
    extra_properties: Optional[dict] = None,
    chunk_properties: Optional[dict] = None,
    file_properties: Optional[dict] = None,
) -> Dict[str, Any]:
    """Parámetros Cypher de una fila FILE-PAGE-CHUNK (lo que recibe ``tx.run``).

    Las claves opcionales (``saber_id``, ``props``, ``chunk_props``, ``file_props``) solo
    aparecen si traen valor, como en 0.1.6/0.2.x: su presencia define la forma de la
    consulta (``document_structure_shape``).
    """
    params: Dict[str, Any] = {
        "filename": filename,
        "page_number": page_number,
        "chunk_id": chunk_id,
        "page_content": page_content,
        "is_unitary": is_unitary,
        "embeddings": embeddings,
        "embeddings_dimensions": embeddings_dimensions,
        "embedding_encoder_info": embedding_encoder_info,
        "chunk_id_consecutive": chunk_id_consecutive,
        "source_document_uid": source_document_uid,
        "source_parent_uids": list(source_parent_uids or []),
        "doi_norm": doi_norm,
        "primary_parent_uid": primary_parent_uid,
    }
    if saber_id is not None:
        params["saber_id"] = saber_id
    props = dict(extra_properties or {})
    if props:
        params["props"] = props
    if chunk_properties:
        params["chunk_props"] = dict(chunk_properties)
    if file_properties:
        params["file_props"] = dict(file_properties)
    return params


def document_structure_shape(params: Mapping[str, Any]) -> Dict[str, bool]:
    """Forma de la consulta que necesita una fila (argumentos de ``document_structure_query``)."""
    return {flag: key in params for flag, key in _SHAPE_KEYS}


def document_structure_query(
    *,
    scoped: bool = False,
    with_props: bool = False,
    with_chunk_props: bool = False,
    with_file_props: bool = False,
) -> str:
    """Consulta FILE-PAGE-CHUNK de una fila (``$nombre``) para la forma dada."""
    return _scope_document_structure_query(
        DOCUMENT_STRUCTURE_QUERY,
        scoped=scoped,
        with_props=with_props,
        with_chunk_props=with_chunk_props,
        with_file_props=with_file_props,
    )


def document_structure_batch_query(
    *,
    scoped: bool = False,
    with_props: bool = False,
    with_chunk_props: bool = False,
    with_file_props: bool = False,
) -> str:
    """La misma consulta de ``document_structure_query`` sobre ``UNWIND $rows AS row``.

    Se deriva del texto de la consulta de una fila (cada ``$nombre`` pasa a ``row.nombre``):
    no hay una segunda copia que mantener.
    """
    single = document_structure_query(
        scoped=scoped,
        with_props=with_props,
        with_chunk_props=with_chunk_props,
        with_file_props=with_file_props,
    )
    return "UNWIND $rows AS row\n" + _PARAM_RE.sub(r"row.\1", single)


def _shape_key(params: Mapping[str, Any]) -> Tuple[bool, ...]:
    return tuple(key in params for _flag, key in _SHAPE_KEYS)


def iter_document_structure_batches(
    rows: Iterable[Mapping[str, Any]], batch_size: int
) -> Iterator[List[Mapping[str, Any]]]:
    """Trocea ``rows`` en lotes de a lo sumo ``batch_size`` filas de la MISMA forma.

    Conserva el orden: un cambio de forma (p. ej. una fila con ``saber_id`` tras una sin él)
    cierra el lote en curso. Cada lote se escribe con una sola consulta ``UNWIND``.
    """
    if isinstance(batch_size, bool) or int(batch_size) < 1:
        raise ValueError(f"batch_size must be a positive integer, got {batch_size!r}")
    size = int(batch_size)
    batch: List[Mapping[str, Any]] = []
    key: Optional[Tuple[bool, ...]] = None
    for row in rows:
        k = _shape_key(row)
        if batch and (k != key or len(batch) >= size):
            yield batch
            batch = []
        key = k
        batch.append(row)
    if batch:
        yield batch


def extract_document_structure_batch(tx, rows: Sequence[Mapping[str, Any]]):
    """Escribe varias filas FILE-PAGE-CHUNK en una sola consulta ``UNWIND``.

    ``rows``: filas de ``document_structure_params`` (o ``chunk_structure_row``) de la misma
    forma (usa ``iter_document_structure_batches``). Deja el mismo grafo que llamar a
    ``extract_document_structure`` fila por fila, en el mismo orden. Devuelve el resumen
    del resultado (``ResultSummary``).
    """
    rows = list(rows)
    if not rows:
        return None
    shapes = {_shape_key(r) for r in rows}
    if len(shapes) != 1:
        raise ValueError(
            "extract_document_structure_batch needs rows of the same shape; "
            "split them with iter_document_structure_batches"
        )
    query = document_structure_batch_query(**document_structure_shape(rows[0]))
    try:
        return tx.run(query, rows=[dict(r) for r in rows]).consume()
    except ClientError:
        logger.error("Database error (batch)", exc_info=True)
        raise


## PROCESAMIENTO DE DOCUMENT DATA OBJECT A GRAFO.
# Función para extraer estructura de documento
def extract_document_structure(
    tx,
    filename,
    page_number,
    chunk_id,
    page_content,
    is_unitary,
    embeddings,
    embeddings_dimensions,
    embedding_encoder_info,
    chunk_id_consecutive,
    source_document_uid: Optional[str] = None,
    source_parent_uids: Optional[Sequence[str]] = None,
    doi_norm: Optional[str] = None,
    primary_parent_uid: Optional[str] = None,
    saber_id: Optional[str] = None,
    extra_properties: Optional[dict] = None,
    chunk_properties: Optional[dict] = None,
    file_properties: Optional[dict] = None,
):
    """
    Extrae y persiste la estructura FILE-PAGE-CHUNK en Neo4j.

    ``saber_id`` (opcional): ``File`` y ``Page`` se identifican por ``(filename, saberId)``
    en vez de solo ``filename``, y File/Page/Chunk quedan con ``saberId``. Sin él, el
    MERGE es el de siempre (global por nombre).
    ``extra_properties`` (opcional, ya validadas): se añaden con ``SET n += $props`` a
    File, Page y Chunk.
    ``chunk_properties`` (opcional, escalares): ``SET p += $chunk_props, c += $chunk_props``
    en Page y Chunk (no File), p. ej. metadatos de celda de un notebook.
    ``file_properties`` (opcional, escalares): ``SET f += $file_props`` solo en File.
    
    Esta función implementa el patrón básico de estructura del grafo:
    File -[:CONTAINS]-> Page -[:HAS_CHUNK]-> Chunk
    
    TODO: CREAR EL FUNCIONAMIENTO DE DOD PARA QUE SIRVA CON LO QUE SE LEE EN EL DCUMENTO DE DOCLING.
    
    NOTA: Patrón actual hardcodeado. Para implementar patrones configurables:
    
    ```python
    # Pseudo-implementación de sistema de patrones:
    
    # 1. Definir Value Object para patrones
    @dataclass(frozen=True)
    class GraphPattern:
        name: str
        node_types: List[str]  # ["File", "Page", "Chunk"]
        relationships: Dict[str, List[str]]  # {"File": ["CONTAINS"], "Page": ["HAS_CHUNK"]}
        node_properties: Dict[str, Dict[str, Any]]  # Propiedades por tipo de nodo
    
    # 2. Patrón básico actual
    BASIC_PATTERN = GraphPattern(
        name="FILE_PAGE_CHUNK",
        node_types=["File", "Page", "Chunk"],
        relationships={
            "File": ["CONTAINS"],
            "Page": ["HAS_CHUNK"],
            "Chunk": ["NEXT_CHUNK"]
        },
        node_properties={
            "File": {"filename": str, "createdAt": int},
            "Page": {"filename": str, "page_number": int},
            "Chunk": {"chunk_id": str, "page_content": str, ...}
        }
    )
    
    # 3. Función genérica que usa el patrón
    def extract_document_structure_with_pattern(
        tx, pattern: GraphPattern, **data
    ):
        # Generar query Cypher dinámicamente basado en el patrón
        query = generate_cypher_from_pattern(pattern, data)
        return tx.run(query, **data)
    
    # 4. Permitir pasar patrón como parámetro
    def ingest_document(file_path, pattern: GraphPattern = BASIC_PATTERN):
        # Usar patrón para estructurar el grafo
        ...
    ```
    """
    try:
        params = document_structure_params(
            filename=filename,
            page_number=page_number,
            chunk_id=chunk_id,
            page_content=page_content,
            is_unitary=is_unitary,
            embeddings=embeddings,
            embeddings_dimensions=embeddings_dimensions,
            embedding_encoder_info=embedding_encoder_info,
            chunk_id_consecutive=chunk_id_consecutive,
            source_document_uid=source_document_uid,
            source_parent_uids=source_parent_uids,
            doi_norm=doi_norm,
            primary_parent_uid=primary_parent_uid,
            saber_id=saber_id,
            extra_properties=extra_properties,
            chunk_properties=chunk_properties,
            file_properties=file_properties,
        )
        query = document_structure_query(**document_structure_shape(params))
        result = tx.run(query, **params)
        return result
    except ClientError as e:
        logger.error("Database error", exc_info=True)
        tx.rollback()
        raise


def _scope_document_structure_query(
    query: str,
    *,
    scoped: bool,
    with_props: bool,
    with_chunk_props: bool = False,
    with_file_props: bool = False,
) -> str:
    """Deriva la variante con saber/propiedades del query FILE-PAGE-CHUNK legacy.

    Sin ámbito ni propiedades devuelve ``query`` intacto (comportamiento 0.1.6).
    """
    if not (scoped or with_props or with_chunk_props or with_file_props):
        return query
    out = query
    if scoped:
        file_old = "MERGE (f:File {filename: $filename})"
        page_old = "MERGE (p:Page {filename: $filename, page_number: toInteger($page_number)})"
        if file_old not in out or page_old not in out:  # pragma: no cover - guard de refactor
            raise RuntimeError("FILE_PAGE_CHUNK query changed; update the saber scoping")
        out = out.replace(file_old, "MERGE (f:File {filename: $filename, saberId: $saber_id})")
        out = out.replace(
            page_old,
            "MERGE (p:Page {filename: $filename, page_number: toInteger($page_number), "
            "saberId: $saber_id})",
        )
    tail = []
    if scoped:
        tail.append("SET c.saberId = $saber_id")
    if with_props:
        tail.append("SET f += $props, p += $props, c += $props")
    if with_chunk_props:
        tail.append("SET p += $chunk_props, c += $chunk_props")
    if with_file_props:
        tail.append("SET f += $file_props")
    return out.rstrip() + "\n" + "\n".join(tail) + "\n"


def merge_retrieval_context_view(
    tx,
    parent_chunk_id: str,
    optimized_text: str,
    strategy: str,
    token_estimate: int,
):
    """
    Crea/actualiza un nodo RetrievalChunk y la relación HAS_RETRIEVAL_VIEW desde Chunk.

    El texto completo permanece en ``Chunk.page_content``; ``optimized_text`` es la
    vista reducida para ventanas de LLM y búsquedas con menos ruido.
    """
    try:
        query = """
            MATCH (c:Chunk {chunk_id: $parent_chunk_id})
            MERGE (v:RetrievalChunk {parent_chunk_id: $parent_chunk_id})
            SET v.text = $optimized_text,
                v.strategy = $strategy,
                v.token_estimate = toInteger($token_estimate),
                v.updatedAt = timestamp()
            MERGE (c)-[:HAS_RETRIEVAL_VIEW]->(v)
            """
        return tx.run(
            query,
            parent_chunk_id=parent_chunk_id,
            optimized_text=optimized_text,
            strategy=strategy,
            token_estimate=int(token_estimate),
        )
    except ClientError as e:
        logger.error("merge_retrieval_context_view error", exc_info=True)
        tx.rollback()
        raise


def create_chunk_relationships_tx(
    tx,
    *,
    source_document_uid: Optional[str] = None,
    filename: Optional[str] = None,
    chunk_ids: Optional[Sequence[str]] = None,
    global_legacy: bool = False,
) -> None:
    """
    NEXT_CHUNK dentro del mismo ámbito de documento.

    Preferir ``source_document_uid``; si falta usar ``filename`` via patrón File→Page→Chunk;
    si ``chunk_ids`` se proporciona enlaza en orden tras ordenar por ``chunk_id_consecutive``
    dentro de ese conjunto (compat reparación); ``global_legacy`` conserva comportamiento anterior.
    """
    if global_legacy:
        q = """
        MATCH (c1:Chunk), (c2:Chunk)
        WHERE c1.chunk_id_consecutive + 1 = c2.chunk_id_consecutive
        MERGE (c1)-[:NEXT_CHUNK]->(c2)
        """
        tx.run(q)
        return

    if source_document_uid:
        q = """
        MATCH (c1:Chunk), (c2:Chunk)
        WHERE c1.source_document_uid = $uid
          AND c2.source_document_uid = $uid
          AND c1.chunk_id_consecutive + 1 = c2.chunk_id_consecutive
        MERGE (c1)-[:NEXT_CHUNK]->(c2)
        """
        tx.run(q, uid=source_document_uid)
        return

    if filename:
        q = """
        MATCH (f:File {filename: $fn})-[:CONTAINS]->(:Page)-[:HAS_CHUNK]->(c1:Chunk)
        MATCH (f)-[:CONTAINS]->(:Page)-[:HAS_CHUNK]->(c2:Chunk)
        WHERE c1.chunk_id_consecutive + 1 = c2.chunk_id_consecutive
        MERGE (c1)-[:NEXT_CHUNK]->(c2)
        """
        tx.run(q, fn=filename)
        return

    if chunk_ids:
        q = """
        MATCH (c:Chunk)
        WHERE c.chunk_id IN $ids
        WITH c ORDER BY c.chunk_id_consecutive ASC
        WITH collect(c) AS nodes
        UNWIND range(0, size(nodes) - 2) AS i
        WITH nodes[i] AS c1, nodes[i + 1] AS c2
        MERGE (c1)-[:NEXT_CHUNK]->(c2)
        """
        tx.run(q, ids=list(chunk_ids))
        return

    raise ValueError(
        "create_chunk_relationships_tx requires source_document_uid, filename, chunk_ids, or global_legacy=True"
    )


def create_chunk_relationships(
    session,
    *,
    source_document_uid: Optional[str] = None,
    filename: Optional[str] = None,
    chunk_ids: Optional[Sequence[str]] = None,
    global_legacy: bool = False,
) -> None:
    """Crear relaciones NEXT_CHUNK; envoltorio de sesión Neo4j."""

    def work(tx):
        create_chunk_relationships_tx(
            tx,
            source_document_uid=source_document_uid,
            filename=filename,
            chunk_ids=chunk_ids,
            global_legacy=global_legacy,
        )

    try:
        session.execute_write(work)
        logger.info(
            "Chunk relationships created successfully (scoped=%s)",
            source_document_uid or filename or chunk_ids or "global_legacy",
        )
    except Exception as e:
        logger.exception("Error creating chunk relationships: %s", e)
        raise


def create_chunk_relationships_global(session) -> None:
    """Solo saneamiento/admin: cadena NEXT_CHUNK entre todos los chunks consecutivos compartidos (legacy)."""
    create_chunk_relationships(session, global_legacy=True)


def delete_next_chunk_edges_for_chunks_tx(tx, chunk_ids: Sequence[str]) -> None:
    """Elimina aristas NEXT_CHUNK incidentes sobre los chunks dados (incoming y outgoing)."""
    ids = list(chunk_ids)
    if not ids:
        return
    q_out = """
    UNWIND $ids AS cid
    MATCH (c:Chunk {chunk_id: cid})-[r:NEXT_CHUNK]->()
    DELETE r
    """
    q_in = """
    UNWIND $ids AS cid
    MATCH (c:Chunk {chunk_id: cid})<-[r:NEXT_CHUNK]-()
    DELETE r
    """
    tx.run(q_out, ids=ids)
    tx.run(q_in, ids=ids)


def repair_next_chunk_chain_tx(tx, chunk_ids: Sequence[str]) -> None:
    """
    Borra los NEXT_CHUNK que toquen estos ids y recrea la cadena por chunk_id_consecutive.
    Requiere que los chunks ya existan y compartan ámbito lógico.
    """
    delete_next_chunk_edges_for_chunks_tx(tx, chunk_ids)
    create_chunk_relationships_tx(tx, chunk_ids=chunk_ids)


def sanitize_illegitimate_next_chunk_tx(tx) -> None:
    """
    Borra NEXT_CHUNK donde ambos extremos tienen source_document_uid distinto (ambos definidos).
    """
    q = """
    MATCH (c1:Chunk)-[r:NEXT_CHUNK]->(c2:Chunk)
    WHERE c1.source_document_uid IS NOT NULL AND c2.source_document_uid IS NOT NULL
      AND c1.source_document_uid <> c2.source_document_uid
    DELETE r
    """
    tx.run(q)


def sanitize_illegitimate_next_chunk(session) -> None:
    session.execute_write(sanitize_illegitimate_next_chunk_tx)



#  Valido que el DataFrame tenga la estructura correcta.
def validate_dataframe(df, expected_dim=384):
    """Validar que el DataFrame tenga la estructura correcta"""
    required_columns = [
        'filename', 'page_number', 'chunk_id', 'page_content',
        'is_unitary', 'embeddings', 'embeddings_dimensions',
        'embedding_encoder_info', 'chunk_id_consecutive'
    ]
    
    missing_columns = [col for col in required_columns if col not in df.columns]
    if missing_columns:
        raise ValueError(f"Missing required columns: {missing_columns}")
    
    # Validar dimensiones de embeddings
    # Aqui podemos poner las demas dimensiones de los modelo, y ligarlos a la columna de encoder_info.
    if not all(len(emb) == expected_dim for emb in df['embeddings']):
        raise ValueError(f"All embeddings must have {expected_dim} dimensions")
    
    # Validar que chunk_id_consecutive sea secuencial
    # 
    expected_range = range(1, len(df) + 1)
    if not all(df['chunk_id_consecutive'] == expected_range):
        raise ValueError("chunk_id_consecutive must be sequential starting from 1")
    
    return True



# Configuración de índices avanzados, para la búsqueda por contenido y por vector.
def setup_advanced_indexes(session):
    """Configuración de índices avanzados"""
    try:
        # Índice vectorial mejorado
        vector_index_query = """
        CALL db.index.vector.createNodeIndex(
            'chunk_embeddings',           // nombre del índice
            'Chunk',                      // label del nodo
            'embeddings',                 // propiedad que contiene el vector
            384,                          // dimensiones del vector
            'cosine'                      // similitud por coseno
        )
        """
        
        # Índice de texto completo mejorado
        fulltext_index_query = """
        CREATE FULLTEXT INDEX chunk_content IF NOT EXISTS
        FOR (c:Chunk)
        ON EACH [c.page_content]
        OPTIONS {
            indexConfig: {
                `fulltext.analyzer`: 'spanish',
                `fulltext.eventually_consistent`: false
            }
        }
        """
        # Índice regular para búsquedas por chunk_id_consecutive
        regular_index_query = """
        CREATE INDEX chunk_consecutive_idx IF NOT EXISTS
        FOR (c:Chunk)
        ON (c.chunk_id_consecutive)
        """
        

        try:
            session.execute_write(lambda tx: tx.run(regular_index_query))
            logger.info("Regular index created successfully")
        except Exception as e:
            logger.exception("Regular index creation message: %s", e)
            
        try:
            session.execute_write(lambda tx: tx.run(vector_index_query))
            logger.info("Vector index created successfully")
        except Exception as e:
            if "An equivalent index already exists" not in str(e):
                logger.exception("Error creating vector index: %s", e)
                raise e
            logger.info("Vector index already exists")

        try:
            session.execute_write(lambda tx: tx.run(fulltext_index_query))
            logger.info("Full-text index created successfully")
        except Exception as e:
            logger.exception("Full-text index creation message: %s", e)

    except Exception as e:
        print(f"Error in index setup: {e}")



# Tratamiento de columnas para añadir secuencialidad y tipo de dato
def colummn_pretreatment(df):
    # Se les da el formato necesario, esto lo peudo llevar al momento en que se escribe la data en el modulo de ingestión
    df["embeddings"] = df["embeddings"].apply(ast.literal_eval)
    df['chunk_id_consecutive'] = range(1, len(df) + 1)
    return df


# Función para centralizar  el proceso de ingestión de datos al grafo.
def process_with_neo4j(df, batch_size=100, target_database="neo4j"):
    ''' 
    Función que busca:
    1. Configurar los índices en la base de datos.
    2. Validar la idoneidad del dataframe
    3. Procesar en lotes los chunks del texto.
    3.1 Cada lote procesarlo con el query que facilita extraer la extructura del texto.
    4. Una vez creado, populamos con relaciones consecutivas.
    
    '''
    with graph_session() as driver:
        with driver.session(database = target_database) as session:
            # Configurar índices
            setup_advanced_indexes(session)
            
            # Validar datos
            if validate_dataframe(df):
            
                # Procesar chunks en lotes
                for i in range(0, len(df), batch_size):
                    batch = df.iloc[i:i + batch_size]
                    total_batches = (len(df) + batch_size - 1) // batch_size
                    logger.info("Processing batch %d of %d", i // batch_size + 1, total_batches)

                    # Expected default embedding dimension (can be parameterized in the future)
                    embeddings_expected_dim = 384

                    batch.apply(
                        lambda row: session.execute_write(
                            extract_document_structure,
                            filename=row['filename'],
                            page_number=int(row['page_number']),
                            chunk_id=row['chunk_id'],
                            page_content=row['page_content'],
                            is_unitary=bool(row.get('is_unitary', False)),
                            embeddings=row['embeddings'],
                            embeddings_dimensions=int(row.get('embeddings_dimensions', embeddings_expected_dim)),
                            embedding_encoder_info=row.get('embedding_encoder_info', 'unknown'),
                            chunk_id_consecutive=int(row['chunk_id_consecutive'])
                        ),
                        axis=1
                    )

                # Crear relaciones entre chunks consecutivos (legacy global; DataFrame batch path)
                create_chunk_relationships(session, global_legacy=True)
            else:
                logger.error("Data validation failed for DataFrame")
                raise ValueError("Data validation failed for provided DataFrame")



