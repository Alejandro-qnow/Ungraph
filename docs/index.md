# Ungraph — documentación para desarrolladores

Librería Python: texto no estructurado → grafo en Neo4j vía **Extract → Transform → Inference (ETI)**. GraphRAG / búsqueda / MCP son **interfaz** sobre el almacén; no definen “conocimiento”.

## Empezar (usar)

1. [Inicio rápido](guides/sp-quickstart.md)
2. [API pública](api/sp-public-api.md)
3. Guías opcionales: [ingesta](guides/sp-ingestion.md) · [búsqueda](guides/search.md) · [patrones](guides/sp-custom-patterns.md)
4. Repro: [ejemplos básicos](examples/sp-basic-examples.md) · [avanzados](examples/sp-advanced-examples.md) · [notebooks](examples/sp-notebooks.md)

## Espina ETI (entender)

1. [Espina ETI](concepts/eti-spine.md)
2. [Extracción](concepts/extraction.md) · [Transformación](concepts/transformation.md) · [Inferencia](concepts/inference.md) · [Slot Infer](concepts/inference-slot.md)
3. Contexto: [introducción](concepts/sp-introduction.md) · [alcance y límites](concepts/sp-scope.md) · [arquitectura](concepts/sp-architecture.md) · [patrones](concepts/sp-graph-patterns.md) · [léxicos](concepts/sp-lexical-graphs.md)

## Mapa por capas

| Orden | Capa | Entrada |
|------:|------|---------|
| 1 | Fundamento | [ETI](concepts/eti-spine.md) · [Teoría GraphRAG](theory/sp-graphrag.md) |
| 2 | Estandarización | [API](api/sp-public-api.md) · [Configuración](api/sp-configuration.md) |
| 3 | Uso / repro | [Guías](guides/sp-quickstart.md) · [Tutoriales → guías](tutoriales/README.md) · [Ejemplos básicos](examples/sp-basic-examples.md) · [avanzados](examples/sp-advanced-examples.md) · [notebooks](examples/sp-notebooks.md) |

Ops: [flujo de trabajo](ops/DEVELOPMENT_WORKFLOW.md). Cambios por versión: `CHANGELOG.md` en la raíz del repositorio.

## Vista previa local

```bash
uv sync --extra docs
uv run mkdocs serve -a 127.0.0.1:8000
```

Abre [http://127.0.0.1:8000](http://127.0.0.1:8000).
