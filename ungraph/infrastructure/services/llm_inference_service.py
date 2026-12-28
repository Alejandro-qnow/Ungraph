"""
LLM-based Inference Service

Implements InferenceService interface using LangChain's LLMGraphTransformer
for entity and relationship extraction from text chunks.

This implementation uses a Language Model (LLM) to extract structured knowledge
from unstructured text, producing entities, relationships, and facts suitable
for knowledge graph construction.

Architecture:
    - LLMInferenceService: Main service implementing InferenceService interface
    - LangGraph StateGraph (``build_llm_extraction_graph``): spacy_hints → context → extract
    - LangChainAdapter: conversión tipos LangChain ↔ dominio

Dependencies:
    - langgraph: orquestación (StateGraph)
    - langchain_experimental.graph_transformers.LLMGraphTransformer (vía el grafo)
    - langchain_core.documents.Document
    - langchain_community.graphs.graph_document.GraphDocument

Usage:
    from langchain_openai import ChatOpenAI
    from ungraph.infrastructure.services.llm_inference_service import LLMInferenceService
    
    llm = ChatOpenAI(model="gpt-4", temperature=0)
    service = LLMInferenceService(
        llm=llm,
        allowed_nodes=["Person", "Organization", "Location"],
        allowed_relationships=["WORKS_FOR", "LOCATED_IN"]
    )
    
    entities = service.extract_entities(chunk)
    relations = service.extract_relations(chunk, entities)
    facts = service.infer_facts(chunk)

Status: Experimental.

Note: This implementation provides basic LLM-based extraction. Dynamic example
selection, confidence scoring and external evaluation are not implemented yet
(no committed version).
"""

from typing import Dict, List, Optional, Any

from langchain_core.language_models import BaseLanguageModel
from langchain_community.graphs.graph_document import GraphDocument

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.entity import Entity
from ungraph.domain.entities.fact import Fact
from ungraph.domain.entities.relation import Relation
from ungraph.domain.services.document_context_service import DocumentContextService
from ungraph.domain.services.domain_question_service import DomainQuestionService
from ungraph.domain.services.inference_service import InferenceService
from ungraph.domain.value_objects.entity_quality import filter_low_value_entities
from ungraph.domain.value_objects.ontology_profile import OntologyProfile
from ungraph.infrastructure.services.langchain_adapter import LangChainAdapter


class LLMInferenceService(InferenceService):
    """
    LLM-based implementation of InferenceService.
    
    Uses LangChain's LLMGraphTransformer to extract entities, relationships,
    and facts from text chunks using a Language Model (LLM).
    
    This implementation runs a LangGraph pipeline (optional spaCy hints, context, extract)
    backed by LLMGraphTransformer, integrating with Ungraph via LangChainAdapter.
    
    Attributes:
        _extraction_graph: Grafo LangGraph compilado (spacy_hints → context → extract)
        adapter: LangChainAdapter for type conversion
        
    Configuration:
        - allowed_nodes: List of permitted entity types (e.g., ["Person", "Company"])
        - allowed_relationships: List of permitted relation types (e.g., ["WORKS_FOR"])
        - prompt: Optional custom ChatPromptTemplate (defaults to LLMGraphTransformer's)
        - strict_mode: Enable filtering to allowed_nodes/allowed_relationships (default: True)
        
    Performance Characteristics:
        - Latency: ~2-5s per chunk (LLM-dependent)
        - Accuracy: Higher than NER for complex domains (domain-dependent)
        - Cost: LLM API calls required
        
    Example:
        >>> from langchain_openai import ChatOpenAI
        >>> llm = ChatOpenAI(model="gpt-4", temperature=0)
        >>> service = LLMInferenceService(
        ...     llm=llm,
        ...     allowed_nodes=["Person", "Organization"],
        ...     allowed_relationships=["WORKS_FOR"]
        ... )
        >>> chunk = Chunk(id="1", page_content="Alice works at Google.", metadata={})
        >>> entities = service.extract_entities(chunk)
        >>> len(entities)
        2
    """
    
    def __init__(
        self,
        llm: BaseLanguageModel,
        allowed_nodes: Optional[List[str]] = None,
        allowed_relationships: Optional[List[str]] = None,
        prompt: Optional[Any] = None,
        strict_mode: bool = True,
        document_context_service: Optional[DocumentContextService] = None,
        domain_question_service: Optional[DomainQuestionService] = None,
        context_addon_max_chars: int = 6000,
        ontology_profile: Optional[OntologyProfile] = None,
        spacy_lexical_service: Any = None,
        filter_low_value_entities: bool = True,
    ) -> None:
        """
        Initialize LLMInferenceService with LLM and schema configuration.
        
        Args:
            llm: LangChain-compatible chat model (expected: ChatOpenAI for the default factory).
            allowed_nodes: Permitted entity types. If None, all types allowed.
            allowed_relationships: Permitted relation types. If None, all types allowed.
            prompt: Custom ChatPromptTemplate for extraction. If None, uses default.
            strict_mode: If True, filter results to allowed_nodes/allowed_relationships.
                        If False, permit all extracted types (useful for exploration).
            document_context_service: Si viene junto con domain_question_service, el grafo
                enriquece el texto antes de ``LLMGraphTransformer``.
            domain_question_service: Par del anterior; ambos o ninguno tienen efecto.
            context_addon_max_chars: Tope para el snippet inyectado vía
                ``build_graph_transformer_context_addon``.
            ontology_profile: Perfil usado para ``ontology_class_uri`` / ``ontology_property_uri``
                cuando el mapa SPARQL o preset los define.
            spacy_lexical_service: Opcional; si expone ``extract_entities(chunk)``, el grafo antepone
                candidatos NER (p. ej. ``SpacyInferenceService``) al prompt del extractor.
                        
        Raises:
            ValueError: If llm is None or not a BaseLanguageModel
            
        Note:
            Default allowed_nodes and allowed_relationships are empty lists,
            which means LLMGraphTransformer will extract all types found.
            Set strict_mode=True to enforce filtering.
        """
        if llm is None:
            raise ValueError("llm parameter is required and cannot be None")
        
        # Use empty lists as defaults (allow all types)
        self.allowed_nodes = allowed_nodes or []
        self.allowed_relationships = allowed_relationships or []

        self._ontology_profile = ontology_profile
        self._filter_low_value = bool(filter_low_value_entities)

        from ungraph.infrastructure.agents.inference_state_graph import (
            build_llm_extraction_graph,
        )

        self._extraction_graph = build_llm_extraction_graph(
            llm,
            allowed_nodes=self.allowed_nodes,
            allowed_relationships=self.allowed_relationships,
            prompt=prompt,
            strict_mode=strict_mode,
            document_context_service=document_context_service,
            domain_question_service=domain_question_service,
            context_addon_max_chars=context_addon_max_chars,
            spacy_lexical_service=spacy_lexical_service,
        )

        # Initialize adapter
        self.adapter = LangChainAdapter()

        # Una sola llamada a LLMGraphTransformer por chunk_id (reutiliza GraphDocument)
        self._graph_cache: Dict[str, GraphDocument] = {}
        self._max_graph_cache_entries: int = 128

    def _cache_put_graph(self, chunk_id: str, graph_document: GraphDocument) -> None:
        if (
            len(self._graph_cache) >= self._max_graph_cache_entries
            and chunk_id not in self._graph_cache
        ):
            self._graph_cache.pop(next(iter(self._graph_cache)))
        self._graph_cache[chunk_id] = graph_document

    def _get_graph_document(self, chunk: Chunk) -> GraphDocument:
        """Una invocación a process_response por chunk (salvo caché)."""
        cached = self._graph_cache.get(chunk.id)
        if cached is not None:
            return cached
        out = self._extraction_graph.invoke({"chunk": chunk})
        graph_document = out.get("graph_document")
        if graph_document is None:
            raise RuntimeError("LangGraph extraction did not return graph_document")
        self._cache_put_graph(chunk.id, graph_document)
        return graph_document

    def _enrich_entities_ontology(self, entities: List[Entity]) -> None:
        prof = self._ontology_profile
        if not prof:
            return
        for e in entities:
            uri = prof.resolve_class_uri(e.type)
            if uri:
                e.ontology_class_uri = uri

    def _enrich_relations_ontology(self, relations: List[Relation]) -> None:
        prof = self._ontology_profile
        if not prof:
            return
        for r in relations:
            uri = prof.resolve_property_uri(r.relation_type)
            if uri:
                r.ontology_property_uri = uri

    def extract_entities(self, chunk: Chunk) -> List[Entity]:
        """
        Extract entities from chunk using LLM.
        
        Args:
            chunk: Input chunk containing text to analyze
            
        Returns:
            List of Entity objects extracted from chunk
            
        Process:
            1. Ejecutar grafo LangGraph (extract con LLMGraphTransformer)
            2. Extraer nodos del GraphDocument y convertir a Entity
            
        Example:
            >>> chunk = Chunk(
            ...     id="chunk_1",
            ...     page_content="Apple Inc. released iPhone 15.",
            ...     metadata={}
            ... )
            >>> entities = service.extract_entities(chunk)
            >>> [e.name for e in entities]
            ['Apple Inc.', 'iPhone 15']
        """
        graph_document = self._get_graph_document(chunk)

        entities = self.adapter.langchain_nodes_to_entities(
            nodes=graph_document.nodes,
            chunk_id=chunk.id,
        )
        if self._filter_low_value:
            entities = filter_low_value_entities(entities)
        self._enrich_entities_ontology(entities)
        return entities
    
    def extract_relations(
        self,
        chunk: Chunk,
        entities: List[Entity],
    ) -> List[Relation]:
        """
        Extract relations between entities from chunk using LLM.
        
        Args:
            chunk: Input chunk containing text to analyze
            entities: Previously extracted entities from same chunk
            
        Returns:
            List of Relation objects connecting entities
            
        Note:
            Reutiliza el mismo GraphDocument que ``extract_entities`` para este
            ``chunk.id`` (una sola llamada LLM por chunk cuando se llama a ambos).
            
        Process:
            1. Obtener GraphDocument (caché o grafo LangGraph)
            2. Convertir relationships a Relation con resolución de IDs
            
        Example:
            >>> relations = service.extract_relations(chunk, entities)
            >>> rel = relations[0]
            >>> rel.relation_type
            'PRODUCED_BY'
        """
        graph_document = self._get_graph_document(chunk)

        relations = self.adapter.langchain_relationships_to_relations(
            relationships=graph_document.relationships,
            entities=entities,
            chunk_id=chunk.id,
        )
        self._enrich_relations_ontology(relations)
        return relations
    
    def infer_facts(self, chunk: Chunk, entities: Optional[List[Entity]] = None) -> List[Fact]:
        """
        Infer facts from chunk (entity mentions).
        
        Args:
            chunk: Input chunk containing text to analyze
            
        Returns:
            List of Fact objects representing chunk-entity relationships
            
        Note:
            This implementation generates MENTIONS facts from extracted entities.
            Each fact represents: chunk MENTIONS entity_name
            
        Process:
            1. Reutilizar GraphDocument en caché si existe (misma ejecución del grafo que extract_entities)
            2. Generar MENTIONS fact por entidad
            
        Example:
            >>> facts = service.infer_facts(chunk)
            >>> fact = facts[0]
            >>> fact.predicate
            'MENTIONS'
        """
        if entities is not None:
            self._enrich_entities_ontology(entities)
            return self.adapter.entities_to_facts(
                entities=entities,
                chunk_id=chunk.id,
            )
        graph_document = self._get_graph_document(chunk)
        built = self.adapter.langchain_nodes_to_entities(
            nodes=graph_document.nodes,
            chunk_id=chunk.id,
        )
        if self._filter_low_value:
            built = filter_low_value_entities(built)
        self._enrich_entities_ontology(built)

        return self.adapter.entities_to_facts(
            entities=built,
            chunk_id=chunk.id,
        )
