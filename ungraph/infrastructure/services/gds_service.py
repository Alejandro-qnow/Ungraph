"""
Servicio para Graph Data Science (GDS) - Requiere módulo opcional ungraph[gds]

Este servicio proporciona funcionalidades avanzadas de análisis de grafos
usando Neo4j Graph Data Science Library.
"""

import logging
from typing import Optional, Dict, Any, List
from neo4j import GraphDatabase

from ungraph.utils.cypher_identifiers import (
    cypher_identifier,
    cypher_relationship_type,
)

logger = logging.getLogger(__name__)


class GDSService:
    """
    Servicio para operaciones de Graph Data Science.
    
    Requiere: pip install ungraph[gds]
    """
    
    def __init__(self, database: str = "neo4j"):
        """
        Inicializa el servicio GDS.
        
        Args:
            database: Nombre de la base de datos Neo4j
        """
        self.database = database
        self._driver = None
        self._gds_available = None
    
    def _get_driver(self) -> GraphDatabase:
        """Obtiene o crea el driver de Neo4j."""
        if self._driver is None:
            from ...utils.graph_operations import graph_session
            self._driver = graph_session()
        return self._driver
    
    def _check_gds_available(self) -> bool:
        """Verifica si GDS está disponible."""
        if self._gds_available is not None:
            return self._gds_available
        
        try:
            driver = self._get_driver()
            with driver.session(database=self.database) as session:
                result = session.run("RETURN gds.version() as version")
                version = result.single()["version"]
                logger.info(f"GDS version: {version}")
                self._gds_available = True
                return True
        except Exception as e:
            logger.warning(f"GDS not available: {e}")
            self._gds_available = False
            return False
    
    def detect_communities(
        self,
        graph_name: str = "chunk-graph",
        algorithm: str = "louvain",
        relationship_types: List[str] = None,
        write_property: str = "community_id"
    ) -> Dict[str, Any]:
        """
        Detecta comunidades en el grafo usando GDS.
        
        Args:
            graph_name: Nombre del grafo proyectado en GDS
            algorithm: Algoritmo a usar ("louvain" o "leiden")
            relationship_types: Tipos de relaciones a incluir (default: ["NEXT_CHUNK", "MENTIONS"])
            write_property: Nombre de la propiedad donde escribir el community_id
        
        Returns:
            Dict con estadísticas de las comunidades detectadas
        
        Raises:
            RuntimeError: Si GDS no está disponible
            ValueError: Si el algoritmo no es válido
        """
        # Validar antes de tocar el driver. graph_name va siempre como
        # parámetro ($graph_name); write_property y los tipos de relación
        # también, pero se validan porque acaban como nombre de propiedad /
        # tipo en el grafo.
        if not isinstance(graph_name, str) or not graph_name:
            raise ValueError("Invalid graph_name: expected non-empty str")
        write_property = cypher_identifier(write_property, "write_property")
        if relationship_types is None:
            relationship_types = ["NEXT_CHUNK", "MENTIONS"]
        relationship_types = [
            cypher_relationship_type(rt, "relationship_type")
            for rt in relationship_types
        ]

        if not self._check_gds_available():
            raise RuntimeError(
                "GDS is not available. Install with: pip install ungraph[gds] "
                "and ensure Neo4j GDS plugin is installed."
            )
        
        if algorithm not in ["louvain", "leiden"]:
            raise ValueError(f"Algorithm must be 'louvain' or 'leiden', got: {algorithm}")
        
        driver = self._get_driver()
        
        try:
            with driver.session(database=self.database) as session:
                # 1. Crear grafo proyectado si no existe
                self._create_graph_projection(session, graph_name, relationship_types)
                
                # 2. Ejecutar algoritmo de detección de comunidades
                if algorithm == "louvain":
                    query = """
                    CALL gds.louvain.stream($graph_name)
                    YIELD nodeId, communityId
                    RETURN gds.util.asNode(nodeId) as node, communityId
                    """
                else:  # leiden
                    query = """
                    CALL gds.leiden.stream($graph_name)
                    YIELD nodeId, communityId
                    RETURN gds.util.asNode(nodeId) as node, communityId
                    """
                
                result = session.run(query, graph_name=graph_name)

                # 3. Escribir community_id de vuelta a los nodos.
                # gds.louvain.write (GDS 2.24) no produce `ranIterations`/
                # `didConverge` -- solo `ranLevels`/`communityCount`.
                # gds.leiden.write sí produce `didConverge`, pero tampoco
                # `ranIterations` (es `ranLevels`). Verificado con
                # `SHOW PROCEDURES YIELD name, signature`.
                if algorithm == "louvain":
                    write_query = """
                    CALL gds.louvain.write($graph_name, {
                        writeProperty: $write_property
                    })
                    YIELD communityCount, ranLevels
                    RETURN communityCount, ranLevels, null AS didConverge
                    """
                else:  # leiden
                    write_query = """
                    CALL gds.leiden.write($graph_name, {
                        writeProperty: $write_property
                    })
                    YIELD communityCount, ranLevels, didConverge
                    RETURN communityCount, ranLevels, didConverge
                    """

                write_result = session.run(
                    write_query,
                    graph_name=graph_name,
                    write_property=write_property,
                )
                stats = write_result.single()

                logger.info(f"Detected {stats['communityCount']} communities using {algorithm}")

                return {
                    "algorithm": algorithm,
                    "community_count": stats["communityCount"],
                    "iterations": stats["ranLevels"],
                    "converged": stats["didConverge"],
                    "write_property": write_property
                }
        except Exception as e:
            logger.error(f"Error detecting communities: {e}", exc_info=True)
            raise
    
    def _create_graph_projection(
        self,
        session,
        graph_name: str,
        relationship_types: List[str]
    ) -> None:
        """Crea un grafo proyectado en GDS si no existe."""
        # Verificar si el grafo ya existe
        check_query = "CALL gds.graph.exists($graph_name) YIELD exists"
        result = session.run(check_query, graph_name=graph_name)
        exists = result.single()["exists"]
        
        if exists:
            logger.info(f"Graph projection '{graph_name}' already exists")
            return
        
        # Crear grafo proyectado
        create_query = """
        CALL gds.graph.project(
            $graph_name,
            'Chunk',
            $rel_types
        )
        YIELD graphName, nodeCount, relationshipCount
        RETURN graphName, nodeCount, relationshipCount
        """
        
        result = session.run(
            create_query,
            graph_name=graph_name,
            rel_types=list(relationship_types),
        )
        stats = result.single()
        logger.info(
            f"Created graph projection '{graph_name}': "
            f"{stats['nodeCount']} nodes, {stats['relationshipCount']} relationships"
        )
    
    def generate_community_summaries(
        self,
        llm: Any,
        community_property: str = "community_id",
        min_community_size: int = 5,
        max_chunks_per_summary: int = 20,
        max_chars_per_chunk: int = 300,
    ) -> Dict[str, Any]:
        """
        Precomputa un resumen por comunidad usando un LLM y lo persiste como
        nodo ``:Community`` -- paso de preparación (indexación), no de retrieval.

        Completa el patrón "Global Community Summary Retriever" de graphrag.com:
        requiere que ``detect_communities()`` ya haya escrito
        ``community_property`` en los nodos ``Chunk``. Sin este paso, el
        retriever solo puede concatenar texto crudo (ver
        ``AdvancedSearchPatterns.community_summary_retriever_gds``, que queda
        como fallback sin LLM).

        Cuándo usar: una vez por corpus (o tras cambios estructurales grandes),
        no por query -- el coste de LLM se paga en indexación, no en cada
        búsqueda. Para retrieval en caliente usar
        ``AdvancedSearchPatterns.global_community_summary_retriever``.

        Args:
            llm: Cliente LLM con método ``.invoke(str) -> message.content``
                (p. ej. ``ChatOpenAI``). Inyectado, no instanciado aquí
                (mismo principio que ``LLMInferenceService``).
            community_property: Propiedad escrita por ``detect_communities()``.
            min_community_size: Comunidades más pequeñas no se resumen.
            max_chunks_per_summary: Tope de chunks incluidos en el prompt
                (evita prompts desbordados en comunidades grandes).
            max_chars_per_chunk: Tope de caracteres por chunk en el prompt.

        Returns:
            Dict con conteo de comunidades resumidas y omitidas.

        Raises:
            RuntimeError: Si GDS no está disponible.
        """
        community_property = cypher_identifier(
            community_property, "community_property"
        )
        if not self._check_gds_available():
            raise RuntimeError(
                "GDS is not available. Install with: pip install ungraph[gds] "
                "and ensure Neo4j GDS plugin is installed."
            )

        driver = self._get_driver()
        summarized = 0
        skipped_small = 0

        with driver.session(database=self.database) as session:
            communities = session.run(
                f"""
                MATCH (c:Chunk)
                WHERE c.{community_property} IS NOT NULL
                WITH c.{community_property} AS community_id, collect(c) AS chunks
                WHERE size(chunks) >= $min_size
                RETURN community_id, chunks
                """,
                min_size=min_community_size,
            ).data()

            for row in communities:
                community_id = row["community_id"]
                chunks = row["chunks"][:max_chunks_per_summary]
                texts = [
                    (chunk.get("page_content") or "")[:max_chars_per_chunk]
                    for chunk in chunks
                ]
                joined = "\n---\n".join(t for t in texts if t)

                prompt = (
                    "Resume en 3-5 frases el tema común de los siguientes "
                    "fragmentos de texto, que pertenecen a la misma comunidad "
                    "detectada en un grafo de conocimiento:\n\n"
                    f"{joined}\n\nResumen:"
                )
                response = llm.invoke(prompt)
                summary_text = getattr(response, "content", str(response)).strip()

                session.run(
                    """
                    MERGE (community:Community {community_id: $community_id})
                    SET community.summary = $summary,
                        community.size = $size,
                        community.generated_at = datetime()
                    WITH community
                    MATCH (c:Chunk {community_id: $community_id})
                    MERGE (c)-[:IN_COMMUNITY]->(community)
                    """,
                    community_id=community_id,
                    summary=summary_text,
                    size=len(row["chunks"]),
                )
                summarized += 1

        logger.info(f"Generated {summarized} community summaries via LLM")

        return {"communities_summarized": summarized, "min_community_size": min_community_size}

    def close(self) -> None:
        """Cierra la conexión a Neo4j."""
        if self._driver:
            self._driver.close()
            self._driver = None




