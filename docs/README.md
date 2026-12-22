# Documentación de Ungraph

Documentación de la librería Ungraph (grafos de conocimiento, ETI, GraphRAG como interfaz).

Orden de lectura: entender (fundamento) → estandarizar (API) → usar (guías y ejemplos).

## Sitio MkDocs

```bash
uv sync --extra docs
uv run mkdocs serve -a 127.0.0.1:8000
```

Entrada del sitio: [index.md](index.md). Config: `mkdocs.yml`.

## Índice por capa (alineado a index)

### Empezar (usar)
- [Inicio rápido](guides/sp-quickstart.md) → [API pública](api/sp-public-api.md)
- Opcional: [ingesta](guides/sp-ingestion.md) · [búsqueda](guides/search.md) · [patrones](guides/sp-custom-patterns.md)
- [Tutoriales → guías](tutoriales/README.md)
- Ejemplos: [básicos](examples/sp-basic-examples.md) · [avanzados](examples/sp-advanced-examples.md) · [notebooks](examples/sp-notebooks.md)

### Fundamento (entender)
- [Espina ETI](concepts/eti-spine.md) · [Extracción](concepts/extraction.md) · [Transformación](concepts/transformation.md) · [Inferencia](concepts/inference.md)
- [Slot Infer](concepts/inference-slot.md) · [Arquitectura](concepts/sp-architecture.md)
- [Patrones de grafo](concepts/sp-graph-patterns.md) · [Grafos léxicos](concepts/sp-lexical-graphs.md)
- [Alcance y límites](concepts/sp-scope.md) · [Teoría GraphRAG](theory/sp-graphrag.md)

### Estandarización
- [API pública](api/sp-public-api.md) · [Configuración](api/sp-configuration.md)
- [Patrones de búsqueda](api/sp-search-patterns.md)

### Ops
- [Flujo de trabajo](ops/DEVELOPMENT_WORKFLOW.md) · [CONTRIBUTING](../CONTRIBUTING.md)
- [Instalación e inferencia](ops/INSTALLATION_INFERENCE.md)

### Archive
- Históricos en `archive/` (fuera del sitio).

Cambios por versión: [`CHANGELOG.md`](../CHANGELOG.md).
