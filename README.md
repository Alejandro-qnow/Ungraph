# Ungraph

<div align="center">
  <img src="https://assets.zyrosite.com/cdn-cgi/image/format=auto,w=375,h=375,fit=crop/YKbJXD52PBIp5944/logo-negro-mxBMJBrV9GTPeBBq.png" alt="Qnow Logo" width="200">
</div>

<div align="center">
  <strong>A Python framework for building Knowledge Graphs from unstructured text.</strong>
</div>

---

## What is Ungraph?

Ungraph transforms unstructured documents into structured **Lexical Graphs** stored in Neo4j, enabling advanced information retrieval and semantic search through GraphRAG patterns. Built on the **Extract-Transform-Inference (ETI)** pattern, Ungraph goes beyond traditional ETL by adding an explicit inference phase (experimental) that generates traceable knowledge artifacts with PROV-O provenance.

**Note:** GraphRAG refers to retrieval patterns for expressing text in graph structures. Neo4j is the knowledge graph database where Ungraph stores the graphs (other graph databases can be supported).

**Universal Knowledge Extraction**: Ungraph is designed for **any knowledge domain**—scientific papers, financial reports, research literature, or any field requiring structured knowledge extraction.

Ungraph uses a **File-Page-Chunk** topology as its base graph structure, providing hierarchical document representation that preserves document structure while enabling granular semantic search. The framework implements the ETI pattern with full traceability, ensuring that every extracted fact can be traced back to its source document.


### Problems It Solves

- **Information Overload**: Converts unstructured text into queryable knowledge graphs
- **Context Loss**: Preserves document structure and relationships through hierarchical graph patterns
- **Limited Search**: Enables semantic, hybrid, and graph-enhanced search beyond keyword matching
- **Knowledge Fragmentation**: Connects related concepts across documents through entity extraction and relationships

### Project Orientation

Ungraph is designed for:

- **RAG Applications**: Enhanced retrieval for LLM-based systems using GraphRAG patterns
- **Knowledge Management**: Building searchable knowledge bases from document collections
- **Research & Analysis**: Extracting and connecting entities, facts, and relationships from text
- **Production Systems**: Clean architecture with comprehensive testing and error handling (Note: Currently in alpha, API may change)

### Cross-Domain Applicability

Ungraph is **domain-agnostic** and designed to extract knowledge from any field: sciences, finance, quantum computing, machine learning, biomedical research, legal documents, or any other knowledge domain. The framework's **inference phase** enables domain-specific knowledge discovery through NER for general entities or LLM-based extraction for domain-specific relationships.

## Installation

### Requirements

- Python 3.12+
- Neo4j 5.x+ (running and accessible)

### Basic Installation

```bash
pip install ungraph
```

### Optional Add-ons

```bash
# Command-line interface (Typer): Neo4j ping, indexes, wipe, ingest from terminal
pip install ungraph[cli]
# Then: ungraph --help

# Entity extraction and inference (spaCy NER)
pip install ungraph[infer]
python -m spacy download en_core_web_sm  # or es_core_news_sm for Spanish

# Zero-shot entity types (GLiNER, experimental): inference_mode="gliner"
pip install ungraph[infer-gliner]

# PDF files (Docling: text, tables and OCR)
pip install 'ungraph[pdf]'

# CSV / XLSX into the graph
pip install ungraph[tabular]

# Advanced search patterns (Neo4j GDS)
pip install ungraph[gds]

# Graph visualization in Jupyter
pip install ungraph[ynet]

# Development tools
pip install ungraph[dev]

# Developer docs site (MkDocs Material)
pip install ungraph[docs]
# Then: mkdocs serve -a 127.0.0.1:8000

# All extensions
pip install ungraph[all]
```

### Neo4j Setup

**Docker (recommended):**

```bash
docker run -d --name neo4j -p 7474:7474 -p 7687:7687 \
  -e NEO4J_AUTH=neo4j/password neo4j:latest
```

**Or download:** [Neo4j Desktop](https://neo4j.com/download/) | [Community Edition](https://neo4j.com/download-center/#community)

### Configuration

```python
import ungraph

ungraph.configure(
    neo4j_uri="bolt://localhost:7687",
    neo4j_user="neo4j",
    neo4j_password="your_password",
    neo4j_database="neo4j"
)
```

**Or use environment variables:**

```bash
export UNGRAPH_NEO4J_URI="bolt://localhost:7687"
export UNGRAPH_NEO4J_USER="neo4j"
export UNGRAPH_NEO4J_PASSWORD="your_password"
export UNGRAPH_NEO4J_DATABASE="neo4j"
```

## Core Functions: The ETI Pattern

Ungraph implements the **Extract-Transform-Inference (ETI)** pattern, an evolution of traditional ETL that explicitly adds an inference phase to generate traceable knowledge artifacts. This pattern addresses the fundamental need to transform information into a queryable format that goes beyond raw data—enabling knowledge extraction through LLMs, neuro-symbolic reasoning systems, and other inference mechanisms to discover new relationships within any knowledge domain.

The ETI pattern is designed for building **traceable knowledge graphs** with PROV-O provenance, making it suitable for any domain requiring reliable knowledge extraction: sciences, finance, quantum computing, machine learning, and beyond.

### 1. Extract

Extract text from documents and split into semantically meaningful chunks.

```python
import ungraph

# Extract and chunk a document
chunks = ungraph.ingest_document("document.pdf")
print(f"Extracted {len(chunks)} chunks")

# Get intelligent chunking recommendations
recommendation = ungraph.suggest_chunking_strategy("document.md")
print(f"Strategy: {recommendation.strategy}")
print(f"Chunk size: {recommendation.chunk_size}")
```

**Supported formats:** Markdown, TXT, Word, PDF (with `ungraph[pdf]`; each chunk keeps its page), Jupyter notebooks (`.ipynb`, one cell = one page; text outputs included, images excluded)
**Features:** Automatic encoding detection, intelligent chunking, text cleaning

### 2. Transform

Transform extracted chunks into a structured graph with embeddings and relationships.

```python
import ungraph

# Transform document into graph (automatic with ingest_document)
chunks = ungraph.ingest_document("document.md")

# The graph structure is automatically created:
# File → Page → Chunk (with NEXT_CHUNK relationships)
# Each chunk has vector embeddings for semantic search
```

**Graph Pattern:**

```
File -[:CONTAINS]-> Page -[:HAS_CHUNK]-> Chunk
Chunk -[:NEXT_CHUNK]-> Chunk
```

**Features:** Vector embeddings (HuggingFace), configurable graph patterns, automatic indexing


### Graph Topology Constructor

Ungraph provides services that enable the construction of any graph pattern topology. These services allow you to define custom graph structures beyond the base File-Page-Chunk pattern, creating domain-specific knowledge graph topologies while maintaining traceability and provenance.


### 3. Infer

The **Inference** phase distinguishes ETI from traditional ETL. It generates normalized facts, relations, and explanations with confidence scores and PROV-O traceability using inference models (NER, LLM, or neuro-symbolic systems).

**Current Status:** Infer is a **slot** (`InferenceService`), not one mega-design. MVP families: **spaCy NER** (`ner`), **lexical/symbolic** (`pattern`), **GLiNER** (`gliner`, zero-shot entity types), plus **lexical-only control** (`none`). **LLM** remains **experimental** (`llm`). Compare architectures with **doekit** (`pip install 'ungraph[experiments]'`; see `docs/concepts/inference-slot.md`).

**Key Capabilities (when inference is enabled):**
- **Entity Extraction**: NER and/or lexical patterns (and experimental LLM)
- **Relation Extraction**: Co-occurrence and (experimental) semantic relations
- **Fact Generation**: Structured facts (subject-predicate-object) with confidence
- **Provenance Tracking**: Facts traceable to source via PROV-O / `DERIVED_FROM`

**Inference Modes:**

- **NER** (available): spaCy; facts `(chunk_id, "MENTIONS", entity_name)` + co-occurrence. Requires `ungraph[infer]` / `ungraph[infer-en]`.
- **pattern** (available): deterministic Title-Case lexical + co-occurrence (`extraction_method=lexical_pattern`); no API key.
- **LLM** (experimental): language-model extraction for richer relations (`OPENAI_API_KEY` / `UNGRAPH_OPENAI_API_KEY`).
- **Hybrid** (experimental): local entities (GLiNER + spaCy) plus typed relations proposed by an external process (agent, person or batch) and verified against the text before they reach the graph.

**Traceability:** Inferred facts include provenance so you can trace them to document / page / chunk.

**Note:** Production path today is Extract–Transform + GraphRAG retrieval, with Infer as a measurable plug-in slot (NER/pattern first; LLM experimental).

## Example Usage

```python
import ungraph

# Configure and ingest a document
ungraph.configure(neo4j_uri="bolt://localhost:7687", neo4j_password="your_password")
chunks = ungraph.ingest_document("document.pdf")

# Vector search (semantic similarity)
results = ungraph.vector_search("Apple Inc.", limit=5)
for result in results:
    print(f"Content: {result.content}")
    print(f"Score: {result.score:.3f}")
```

### Ingesting a knowledge base ("saber")

A *saber* is a set of documents that is ingested, updated and deleted together (for example, the docs of a repository). Unchanged documents are skipped, changed ones replace their previous version.

```python
import ungraph
from ungraph import DocumentSpec, IngestSession

docs = [DocumentSpec("/repo/README.md", logical_name="README.md")]

with IngestSession(inference_mode="none", embedding_offline="auto") as s:
    s.ingest(docs, saber_id="my-repo")          # [(path, status, detail), ...]
    s.list_saber_documents("my-repo")           # {logical_name: sha256}

ungraph.delete_saber("my-repo")                 # removes everything the saber created
```

See the [public API](docs/api/sp-public-api.md) for `bulk_ingest_documents`, `properties=` and per-document deletion.

## Search Capabilities

### Basic Search

```python
# Text search
results = ungraph.search("quantum computing", limit=5)

# Vector search (semantic similarity)
results = ungraph.vector_search("machine learning", limit=5)

# Hybrid search (text + vector)
results = ungraph.hybrid_search(
    "artificial intelligence",
    limit=10,
    weights=(0.4, 0.6)  # text_weight, vector_weight
)
```

### GraphRAG Patterns

```python
# Basic Retriever: Direct vector search
results = ungraph.search_with_pattern(
    "neural networks",
    pattern_type="basic",
    limit=5
)

# Parent-Child Retriever: Small chunks + full context
results = ungraph.search_with_pattern(
    "quantum entanglement",
    pattern_type="parent_child",
    limit=3
)

# Graph-Enhanced Search (requires ungraph[gds])
results = ungraph.search_with_pattern(
    "machine learning",
    pattern_type="graph_enhanced",
    limit=5,
    max_traversal_depth=2
)
```

## Research Foundation

Ungraph implements the **Extract-Transform-Inference (ETI)** pattern, a research-driven approach to building traceable knowledge graphs. The ETI pattern is formally defined as a pipeline P = (E, T, I, O, M) where:

- **E (Extractors)**: Extract structured documents with metadata from various sources
- **T (Transformers)**: Transform documents into chunks with embeddings and semantic annotations
- **I (Inference)**: Generate facts, relations, and explanations with confidence and traceability
- **O (Ontology)**: Formal schema defining entity types, relationships, and mappings to standard vocabularies (schema.org, PROV-O)
- **M (Metadata)**: PROV-O provenance structure tracking derivation chains

### ETI vs Traditional ETL

| Aspect | ETL (Traditional) | ETI (Ungraph) |
|--------|-------------------|---------------|
| **Phases** | Extract, Transform, Load | Extract, Transform, **Infer** |
| **Objective** | Prepare data for storage | Build traceable knowledge |
| **Artifacts** | Structured data | Facts, relations, explanations |
| **Traceability** | Limited (basic metadata) | Complete (PROV-O provenance) |
| **Validation** | Format verification | Knowledge validation |
| **Reasoning** | Not included | Explicit inference phase |
| **Domain Focus** | Data preparation | Knowledge construction |

**Key Research Contributions:**
- **Evolution from ETL to ETI**: Adding explicit inference phase for knowledge construction, not just data transformation
- **PROV-O traceability**: Every fact is traceable to its source through provenance chains, enabling validation and trust
- **Domain-agnostic design**: the pipeline makes no assumptions about the subject of the documents
- **GraphRAG patterns**: Implements retrieval patterns from the GraphRAG literature (Peng et al., 2024) for expressing text in graph structures
- **Neuro-symbolic computing**: Combines statistical models (LLMs) with symbolic reasoning for explainable inferences

For what is stable, what is experimental, and known limits, see [Scope and known limits](docs/concepts/sp-scope.md).

## Architecture

Ungraph follows **Clean Architecture** principles:

```
src/
├── domain/          # Entities, Value Objects, Interfaces
├── application/     # Use cases
├── infrastructure/  # Neo4j, LangChain implementations
└── utils/           # Legacy code (being migrated)
```

**Key Features:**

- **Domain-driven design**: Clear separation of concerns with domain, application, and infrastructure layers
- **Configurable graph patterns**: Build custom graph topologies through graph construction services
- **Production-ready architecture**: Clean architecture with comprehensive testing and error handling (Note: Currently in alpha, API may change)
- **Modular design**: Optional dependencies for inference (`ungraph[infer]`), graph algorithms (`ungraph[gds]`), and visualization (`ungraph[ynet]`)
- **ETI pattern implementation**: Full Extract-Transform-Inference pipeline with PROV-O traceability

## Documentation

- [Complete Documentation](docs/README.md)
- [Quick Start Guide](docs/guides/quickstart.md)
- [Scope and known limits (Spanish)](docs/concepts/sp-scope.md): what is stable, what is experimental, and where Ungraph is not the right tool
- [GraphRAG Search Patterns](docs/api/search-patterns.md)
- [Advanced Search Patterns](docs/api/advanced-search-patterns.md)
- [Graph Patterns](docs/concepts/graph-patterns.md)

## Contributing

Contributions are welcome. Use **stable `main` + branches + PRs**:

- **[Development workflow (branches, tags, commit types, labels)](docs/ops/DEVELOPMENT_WORKFLOW.md)** — feature / fix / chore / docs / research / test / refactor.
- **[CONTRIBUTING.md](CONTRIBUTING.md)** — puntero al flujo anterior.
- Pull request template: [`.github/PULL_REQUEST_TEMPLATE.md`](.github/PULL_REQUEST_TEMPLATE.md).
- Issue templates: [`.github/ISSUE_TEMPLATE/`](.github/ISSUE_TEMPLATE/).

Changes per version are listed in [`CHANGELOG.md`](CHANGELOG.md).

## License

MIT License

## Author

Alejandro Giraldo Londoño - alejandro@qnow.tech

<div align="center">
  <small>
    Developed by <a href="https://www.linkedin.com/company/qnow-tech" target="_blank">Qnow</a>
  </small>
</div>

## Citation

If you use Ungraph in your research, please cite:

```bibtex
@software{ungraph2026,
  author = {Giraldo Londoño, Alejandro},
  title = {Ungraph: Knowledge Graph Construction with GraphRAG Patterns},
  year = {2026},
  note = {In preparation},
  url = {https://github.com/Alejandro-qnow}
}

@article{giraldo2026eti,
  author = {Giraldo Londoño, Alejandro},
  title = {Extract-Transform-Inference: A Pattern for Building Traceable Knowledge Graphs in GraphRAG Systems},
  journal = {arXiv preprint},
  year = {2026},
  note = {In preparation},
}
```
