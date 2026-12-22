# Contrato I/O del slot Infer

**Idioma:** español. Archivo canónico compartido (sin prefijo `sp-`).

Audiencia: research / developer. Argumento epistémico y taxonomía de familias: [`inference.md`](inference.md). Espina: [`eti-spine.md`](eti-spine.md).

## Motivation

Sin un **contrato de artefacto** compartido, cada motor de “inferencia” inventa su propia salida y las Y dejan de ser conmensurables. El problema epistémico no es elegir el mejor NER: es poder **comparar** proposiciones de conocimiento (entidades, relaciones, hechos anclados) bajo la misma vara, aunque cambie la familia (spaCy, patrón léxico, LLM, solver, …).

Abstraer Infer ≠ generalizar el diseño de inferir. El slot fija *qué* se emite y *cómo se ancla* a evidencia; no unifica *cómo* se razona por dentro.

## Theory

En KBC clásico (DeepDive, NELL) lo medible no es el parser interno sino la **creencia calibrada** o el candidato con confianza y linaje (I01, I02). En pipelines LLM modernos, extract → aggregate → resolve (KGGen, I19) solo es comparable si el artefacto intermedio es estable. El patrón Logic-LM / LINC (I08) separa *formular* de *inferir*: el contrato del slot es el punto donde esas familias vuelven a hablar el mismo idioma (Entity / Relation / Fact + provenance).

**Regla:** los internos (tokens, temperatura, hops, autocritica) son **covariables**; no mueven la portería de las Y de capa B (`entity_recall`, `relation_pair_recall`, `evidence_coverage`, `answer_correctness` @ top-k).

### is vs will be

| | |
|--|--|
| **is** | `InferenceService` en dominio; modos `ner` / `pattern` (+ LLM según extras); baseline `inference=none` (solo Extract + Transform); campos `extraction_method` y provenance a chunk; `hybrid` **experimental** (entidades locales + relaciones externas verificadas) |
| **will be** | Artefactos Belief/Claim first-class; `supports`/`challenges` (EVI, I15); solvers FOL/OWL como familias enchufables al mismo I/O; promoción bronze→gold como estado de curación medible (I23) — no afirmado como producción |

## In Ungraph

El pipeline de ingesta llama al slot **después** de chunking + embeddings (Transform). El servicio no debe depender de Neo4j ni de LangChain en `domain/`.

### Entrada

| Campo | Tipo | Notas |
|-------|------|--------|
| `chunk` | `Chunk` | `id`, `page_content`, `metadata` (filename, `source_document_uid`, …) |
| `entities` (opcional) | `List[Entity]` | Si se pasa a `infer_facts`, evita segunda pasada de extracción |

### Salida obligatoria (artefacto)

1. **`Entity`** — `id`, `name`, `type`, `mentions` (chunk ids), `extraction_method`
2. **`Relation`** — extremos (`source`/`target` id + name), `relation_type`, `confidence`, `provenance_ref` (chunk id), `extraction_method`
3. **`Fact`** — tripleta `subject` / `predicate` / `object`, `confidence`, `provenance_ref`; opcional `object_entity_type`

### `extraction_method` (covariable, no veredicto)

| Valor | Familia | Modo `inference_mode` |
|-------|---------|------------------------|
| `spacy` | Transductiva NER | `ner` |
| `lexical_pattern` | Simbólica / léxica | `pattern` |
| (LLM) | Neural | `llm` |

### Provenance

- `provenance_ref` / `mentions` → anclar al `chunk.id`
- En Neo4j (probe de persistencia): facts con `DERIVED_FROM`; `evidence_coverage` en el scorecard
- `curation_state`: ciclo Extracted → Curated / Invalid (operativo; no es una métrica de calidad)

### API del slot (probe)

```python
class InferenceService(ABC):
    def extract_entities(self, chunk: Chunk) -> List[Entity]: ...
    def extract_relations(self, chunk: Chunk, entities: List[Entity]) -> List[Relation]: ...
    def infer_facts(self, chunk: Chunk, entities: Optional[List[Entity]] = None) -> List[Fact]: ...
```

Factory: `create_inference_service(settings, language=…)` en el composition root de aplicación.

### Harness propose → critique → verify (opcional, no reemplaza el slot)

El slot produce (`propose`); `ungraph.reasoning.agentic` aporta el `critique`/`verify`
anclado (señales deterministas: co-ocurrencia, ontología + `FactCritic` LLM opcional
vía `make_llm_fact_critic`, inyectado — sin import de `langchain_*` en el crítico).
Antes solo se usaba en `ungraph/evaluation/ablation_harness.py` (DoE de evaluación);
con `inference_critique_enabled=True`, `create_knowledge_mining_use_case` lo cablea
en el minado real: cada `Relation` extraída se critica contra la evidencia del propio
chunk y su `curation_state` queda `Curated`/`Invalid` antes de persistir (`Extracted`
si la bandera está apagada — comportamiento sin cambios).

Esto es exactamente el patrón "Ungraph dirige al LLM" que pide el harness: Ungraph
arma el prompt de faithfulness, exige un juicio JSON estructurado y decide con señales
propias — el LLM nunca decide solo. El `FactCritic` acepta cualquier objeto con
`.invoke(str) -> mensaje con .content` (no acopla a OpenAI); `OPENAI_API_KEY` es hoy
la única vía de prueba configurada vía `ChatOpenAI`, no una dependencia del contrato.

### Auto-evaluación

`ungraph.reasoning` expone dos funciones para que un consumidor (por ejemplo, un agente)
sepa si la extracción se está desviando. Reusan `ungraph/evaluation/`:

| Función | Fachada | Tipo | Reusa |
|----------|---------|------|-------|
| `curation_drift` | `ungraph.reasoning.curation_drift` | Determinista | `ungraph/evaluation/curation_stats.py` (nuevo, agrega `curation_state` sobre el grafo) |
| `evaluate_extraction` | `ungraph.reasoning.evaluate_chunk_extraction` | No-determinista (LLM) | `ungraph/evaluation/extraction_deepeval.py` (ya existía, solo no estaba expuesto) |

`curation_drift` responde "¿cuántas relaciones rechazó el crítico?" (`relation_invalid_ratio`,
`None` si `inference_critique_enabled` está apagado — no hay nada que medir, no "todo bien").
`evaluate_extraction` responde "¿esta entidad tiene apoyo real en el texto?" vía
`ContextualRelevancyMetric` de DeepEval, re-extrayendo sin persistir.

### Qué no es el contrato

- Un mega-diseño multiagente o “verify” post-hoc (Capa 2) no sustituye este I/O.
- `hybrid` es experimental: la verificación garantiza evidencia literal, no que la relación sea correcta.
- `inference=none` es la línea base ET (sin inferencia), no una familia Infer.

Para comparar familias: misma receta de Capa 0, cambiar solo `inference` y medir por separado. Ver [`inference.md`](inference.md).
