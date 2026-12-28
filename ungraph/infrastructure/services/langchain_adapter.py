"""Conversión entre los tipos de LangChain y las entidades de dominio de Ungraph."""

from __future__ import annotations

from typing import List
from uuid import uuid4

from langchain_community.graphs.graph_document import Node as LangChainNode
from langchain_community.graphs.graph_document import Relationship as LangChainRelationship
from langchain_core.documents import Document as LangChainDocument

from ungraph.domain.entities.chunk import Chunk
from ungraph.domain.entities.entity import Entity
from ungraph.domain.entities.fact import Fact
from ungraph.domain.entities.relation import Relation


class LangChainAdapter:
    """
    Adapter for converting between LangChain and Ungraph domain entities.
    
    This adapter handles bidirectional conversion:
    - Ungraph Chunk → LangChain Document
    - LangChain GraphDocument → Ungraph Entity/Relation/Fact
    
    The adapter ensures type safety and data integrity during conversion,
    handling edge cases like missing properties or invalid references.
    
    Design Pattern: Adapter Pattern (structural)
    Responsibility: Type conversion only, no business logic
    """
    
    @staticmethod
    def chunk_to_langchain_document(chunk: Chunk) -> LangChainDocument:
        """
        Convert Ungraph Chunk to LangChain Document.
        
        Args:
            chunk: Source chunk entity from domain layer
            
        Returns:
            LangChain Document with content and metadata
            
        Example:
            >>> chunk = Chunk(
            ...     id="chunk_1",
            ...     page_content="Apple Inc. is located in Cupertino.",
            ...     metadata={"filename": "doc.txt"}
            ... )
            >>> doc = LangChainAdapter.chunk_to_langchain_document(chunk)
            >>> doc.page_content
            'Apple Inc. is located in Cupertino.'
        """
        return LangChainDocument(
            page_content=chunk.page_content,
            metadata={
                **chunk.metadata,
                "chunk_id": chunk.id,
                "chunk_id_consecutive": chunk.chunk_id_consecutive,
            },
        )
    
    @staticmethod
    def langchain_nodes_to_entities(
        nodes: List[LangChainNode],
        chunk_id: str,
    ) -> List[Entity]:
        """
        Convert LangChain Nodes to Ungraph Entities.
        
        Args:
            nodes: List of LangChain Node objects
            chunk_id: Source chunk ID for provenance tracking
            
        Returns:
            List of Ungraph Entity objects
            
        Note:
            Each Node becomes an Entity with:
            - name: From node.id (human-readable identifier)
            - type: From node.type (entity category), or "UNKNOWN" if empty/None
            - mentions: Single-element list with source chunk_id
        """
        entities = []
        for node in nodes:
            # Handle empty or None type
            entity_type = node.type if node.type and node.type.strip() else "UNKNOWN"
            entity = Entity(
                id=f"entity_{uuid4().hex[:8]}",
                name=node.id,
                type=entity_type,
                mentions=[chunk_id],
                extraction_method="llm",
            )
            entities.append(entity)
        return entities
    
    @staticmethod
    def langchain_relationships_to_relations(
        relationships: List[LangChainRelationship],
        entities: List[Entity],
        chunk_id: str,
    ) -> List[Relation]:
        """
        Convert LangChain Relationships to Ungraph Relations.
        
        Args:
            relationships: List of LangChain Relationship objects
            entities: Corresponding entities for ID resolution
            chunk_id: Source chunk ID for provenance tracking
            
        Returns:
            List of Ungraph Relation objects
            
        Note:
            Entity resolution: Maps node.id (name) to Entity.id via lookup.
            If source or target entity not found, relation is skipped.
            Default confidence: 0.8 (reasonable baseline for LLM extraction)
        """
        # Create lookup: entity_name → entity_id
        entity_lookup = {entity.name: entity.id for entity in entities}
        
        relations = []
        for rel in relationships:
            source_id = entity_lookup.get(rel.source.id)
            target_id = entity_lookup.get(rel.target.id)
            
            # Skip if entities not found (data integrity)
            if not source_id or not target_id:
                continue
            
            relation = Relation(
                id=f"relation_{uuid4().hex[:8]}",
                source_entity_id=source_id,
                target_entity_id=target_id,
                relation_type=rel.type,
                confidence=0.8,  # Default confidence for LLM extraction
                provenance_ref=chunk_id,
                extraction_method="llm",
                source_entity_name=rel.source.id,
                target_entity_name=rel.target.id,
            )
            relations.append(relation)
        return relations
    
    @staticmethod
    def entities_to_facts(entities: List[Entity], chunk_id: str) -> List[Fact]:
        """
        Convert entities to MENTIONS facts for knowledge graph.
        
        Args:
            entities: List of extracted entities
            chunk_id: Source chunk ID
            
        Returns:
            List of Fact objects representing chunk-entity relationships
            
        Note:
            Each entity generates one MENTIONS fact:
            - subject: chunk_id
            - predicate: "MENTIONS"
            - object: entity.name
            - confidence: 1.0 (entity extraction confirmed)
        """
        facts = []
        for entity in entities:
            fact = Fact(
                id=f"fact_{uuid4().hex[:8]}",
                subject=chunk_id,
                predicate="MENTIONS",
                object=entity.name,
                confidence=1.0,
                provenance_ref=chunk_id,
                object_entity_type=entity.type,
                object_ontology_class_uri=entity.ontology_class_uri,
            )
            facts.append(fact)
        return facts
