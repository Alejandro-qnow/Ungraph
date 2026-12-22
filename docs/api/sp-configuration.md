# Configuración

Contrato de settings (`ungraph.core.configuration`).  
Audiencia: developer. Slot Infer (contexto): [`../concepts/inference-slot.md`](../concepts/inference-slot.md).

## Métodos

1. Variables de entorno / `.env` (prefijo `UNGRAPH_`; aliases Neo4j/OpenAI sin prefijo donde aplique).
2. `ungraph.configure(**kwargs)` (prioridad sobre env para los campos que pases).

## Variables frecuentes

| Variable | Descripción | Default / notas |
|----------|-------------|-----------------|
| `UNGRAPH_NEO4J_URI` | URI Bolt | sin default estricto; alias `NEO4J_URI` |
| `UNGRAPH_NEO4J_USER` | Usuario | `neo4j` (alias `NEO4J_USER`) |
| `UNGRAPH_NEO4J_PASSWORD` | Contraseña | requerido en práctica; alias `NEO4J_PASSWORD` |
| `UNGRAPH_NEO4J_DATABASE` | Base | `neo4j` (alias `NEO4J_DB` / `NEO4J_DATABASE`) |
| `UNGRAPH_EMBEDDING_MODEL` | Modelo embedding | `sentence-transformers/all-MiniLM-L6-v2` |
| `UNGRAPH_STORAGE_PROVIDER` | Store | `neo4j` |
| `UNGRAPH_INFERENCE_MODE` | Slot Infer (`ner` \| `pattern` \| `gliner` \| `llm` \| `none`) | `ner` |
| `UNGRAPH_EMBEDDING_OFFLINE` | Red al cargar el modelo de embeddings: `never` \| `auto` (solo caché, descarga si falta) \| `always` (solo caché) | `never` |
| `UNGRAPH_OPENAI_API_KEY` | LLM Infer | opcional; alias `OPENAI_API_KEY` |
| `UNGRAPH_OPENAI_MODEL` | Modelo chat | `gpt-4o-mini` |
| `UNGRAPH_OPENAI_BASE_URL` | Endpoint compatible | opcional |
| `UNGRAPH_INFERENCE_MODEL_BUDGET` | `economy` \| `balanced` \| `quality` | `balanced` |
| `UNGRAPH_INGEST_MAX_WORKERS` | Paralelismo bulk | `4` |

Hay más campos (ontología SPARQL, hints spaCy, modelos por paso de Infer, Ollama reservado). Fuente de verdad: clase `Settings` en `ungraph/core/configuration.py`.

### Ejemplo `.env`

```env
UNGRAPH_NEO4J_URI=bolt://localhost:7687
UNGRAPH_NEO4J_USER=neo4j
UNGRAPH_NEO4J_PASSWORD=mi_contraseña_segura
UNGRAPH_NEO4J_DATABASE=neo4j
UNGRAPH_EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
UNGRAPH_INFERENCE_MODE=ner
```

### Shell

```bash
export UNGRAPH_NEO4J_URI="bolt://localhost:7687"
export UNGRAPH_NEO4J_USER="neo4j"
export UNGRAPH_NEO4J_PASSWORD="mi_contraseña"
export UNGRAPH_NEO4J_DATABASE="neo4j"
```

## Configuración programática

```python
import ungraph

ungraph.configure(
    neo4j_uri="bolt://localhost:7687",
    neo4j_user="neo4j",
    neo4j_password="mi_contraseña",
    neo4j_database="neo4j",
    embedding_model="sentence-transformers/all-MiniLM-L6-v2",
    inference_mode="ner",
)
```

```python
from ungraph.core.configuration import get_settings

s = get_settings()
print(s.neo4j_uri, s.neo4j_user, s.neo4j_database, s.embedding_model, s.inference_mode)
```

## Prioridad

1. Valores pasados a `ungraph.configure(...)` (y estado global de settings).
2. Variables de entorno / `.env` (`UNGRAPH_*`, con aliases documentados).
3. Defaults de `Settings`.

## `inference_mode` (`is`)

| Valor | Comportamiento en `main` |
|-------|---------------------------|
| `ner` | spaCy NER (default) |
| `pattern` | inferencia léxica simbólica |
| `llm` | extracción LLM vía OpenAI-compatible (`UNGRAPH_OPENAI_*` / `OPENAI_*`) |
| `gliner` | NER zero-shot con GLiNER (`ungraph[infer-gliner]`) |
| `hybrid` | **experimental** — entidades de GLiNER + spaCy; relaciones tipadas por un proceso externo, verificadas contra el texto |

Ollama (`UNGRAPH_OLLAMA_*`) está reservado; `inference_mode=llm` usa el cliente OpenAI-compatible hoy.

### Modo `hybrid` (experimental)

Escalera de costo: las entidades salen de extractores locales (GLiNER si está instalado,
y spaCy); las relaciones tipadas las propone un proceso externo —un agente, una persona o
un lote— y Ungraph las verifica antes de escribirlas. Una relación se descarta si su tipo
no está en el esquema o si su evidencia no aparece literal en el chunk.

| Campo | Uso |
|-------|-----|
| `inference_hybrid_queue_dir` | directorio de la cola JSONL; sin él, el modo solo extrae entidades |
| `inference_hybrid_relation_types` | tipos permitidos; por defecto, los del perfil de ontología |
| `inference_hybrid_schema_id` | id del esquema registrado en la cola (`default`) |
| `inference_hybrid_use_gliner` | sumar GLiNER a spaCy (`True`) |
| `inference_hybrid_noun_phrases` | sumar frases nominales como candidatas (`False`); ver abajo |
| `inference_hybrid_min_curated_score` | mínimo de `confianza × fiabilidad del tipo` para marcar `Curated` (`0.4`) |
| `inference_hybrid_min_type_reviews` | revisiones mínimas de un tipo antes de confiar en él (`3`) |
| `inference_gliner_model` | checkpoint de GLiNER; para español, uno multilingüe como `urchade/gliner_multi-v2.1` |

**Límites de entidad.** Las relaciones solo pueden conectar entidades candidatas. Los
extractores de nombres no proponen conceptos comunes ("lenguaje de marcado") y suelen
partir nombres compuestos ("métrica de información de Fisher"). Con
`inference_hybrid_noun_phrases=True`, `NounPhraseCandidateService` suma las frases
nominales de spaCy y su extensión con `de` / `of`, sin cruzar comas ni cláusulas. Más
relaciones quedan al alcance, a cambio de alrededor del doble de candidatas por chunk
(más texto para quien resuelve las tareas). Las frases nominales son apoyo para las
relaciones, no entidades por sí mismas: solo entran en el grafo las que terminan como
extremo de una relación, también cuando la relación llega después por la cola, y no
cuentan para decidir si un chunk se escala (hacen falta dos entidades con nombre).

Para armar el prompt de quien resuelve las tareas, `task.compact_candidates()` da las
candidatas como `"nombre (TIPO)"` (o solo `"nombre"` si son de apoyo): ocupa alrededor de
la mitad que mandar cada candidata como objeto, y las candidatas suelen pesar más que el
propio texto del chunk. Mandarlas es opcional: si quien resuelve solo recibe el texto, la
verificación compara igual sus nombres con las candidatas; los que coinciden y aparecen
en la evidencia pueden quedar `Curated` y el resto queda `Extracted`, para revisión.

La ingesta deja una tarea por chunk con al menos dos entidades. Cuando llegan las
respuestas, se aplican al grafo:

```python
from ungraph.application.dependencies import create_apply_deferred_relations_use_case

result = create_apply_deferred_relations_use_case(settings).execute()
print(result.tasks_applied, result.relations_saved, result.by_state)
```

Cada relación guarda su `evidence` y su `curation_state` (`Curated` o `Extracted`). Los
tipos inversos, las reglas de cadena y las implicaciones se declaran en `RelationSchema`;
las relaciones que derivan se guardan con `extraction_method="hybrid:rule"`.

**Zona gris y revisión.** Que la evidencia sea literal no garantiza que la relación sea
correcta. Un crítico (agente o persona) puede registrar veredictos con
`queue.submit_review(RelationReview(...))`; no cuentan los veredictos de quien extrajo
la misma tarea (`reviewer` igual al `agent` de la respuesta), porque no son
independientes. Con revisiones en la cola, `Curated` exige, además de que ambos extremos
aparezcan en la evidencia, que el tipo de la relación tenga al menos `inference_hybrid_min_type_reviews` revisiones
y que su confianza multiplicada por la fiabilidad del tipo llegue a
`inference_hybrid_min_curated_score`; el resto queda en `Extracted`. Ninguna de las dos
señales por separado es estable en todos los corpus; el producto sí lo es más. `HybridInferenceService.review_order` ordena la zona gris: primero los tipos
de los que menos se sabe. La fiabilidad depende del dominio y de cómo se anota, así que
conviene aprenderla con revisiones del propio corpus.

## Errores de configuración

```python
import ungraph

try:
    ungraph.ingest_document("doc.md")
except Exception as e:
    print(type(e).__name__, e)
```

Casos frecuentes:

| Síntoma | Acción |
|---------|--------|
| URI / password ausentes | `configure` o env |
| `AuthError` Neo4j | revisar URI/usuario/password |
| Fallo LLM | clave/modelo/base_url; modo `ner` como fallback operativo |

```python
from ungraph.core.configuration import get_settings

s = get_settings()
print(s.neo4j_uri, s.neo4j_user)  # password no se imprime por diseño
```

## Multi-database

```python
import ungraph

chunks1 = ungraph.ingest_document("doc1.md", database="db1")
chunks2 = ungraph.ingest_document("doc2.md", database="db2")
```

## Referencias

- [API pública](sp-public-api.md)
- [Inicio rápido](../guides/sp-quickstart.md)
- [Slot Infer](../concepts/inference-slot.md)
