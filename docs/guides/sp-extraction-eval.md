# Medir la extracción contra un gold

`ungraph.evaluation.extraction_metrics` mide lo que un modo de inferencia deja entrar al
grafo, sin Neo4j y sin escribir nada. Responde cuatro preguntas:

| Pregunta | Métrica |
|---|---|
| ¿Extrae bien las entidades? | Precisión, cobertura y F1 de entidades, con y sin tipo |
| ¿Lo que entra al grafo es correcto? | Precisión de relaciones tipadas |
| ¿Se pierden hechos? | Cobertura de relaciones tipadas (y de pares sin tipo) |
| ¿Cada hecho tiene evidencia anclada? | Evidencia literal en el texto, y coincidencia con las oraciones de evidencia del gold |

## Unidades de conteo

- Una **entidad gold** es un grupo de menciones (alias). Se cuenta como encontrada si una
  entidad extraída coincide con cualquiera de sus menciones, después de normalizar
  mayúsculas, espacios, comillas y un artículo inicial.
- Una **relación gold** es la tripleta dirigida `(cabeza, tipo, cola)`. Los tipos se
  comparan normalizados: `PLACE_OF_BIRTH` y `place of birth` son iguales.
- Las extracciones repetidas se cuentan una vez.
- Las métricas se agregan en *micro*: se suman los conteos de todos los documentos.
- Un documento en el que el servicio falla puntúa como extracción vacía, para no inflar
  las métricas descartando los casos difíciles.

Los modos `ner`, `gliner` y `pattern` solo producen relaciones de co-ocurrencia
(`CO_OCCURS_WITH`). En relaciones tipadas dan 0 por construcción; para ellos la métrica
útil es la de pares sin tipo.

## Con DocRED o Re-DocRED

[DocRED](https://github.com/thunlp/DocRED) anota entidades, relaciones tipadas entre
oraciones y las oraciones de evidencia de cada relación.
[Re-DocRED](https://github.com/tonytan48/Re-DocRED) agrega las relaciones que DocRED no
había anotado, lo que hace más justa la medición de precisión. Ambos tienen licencia MIT.
Ungraph no distribuye los datos: descarga los JSON y el `rel_info.json` (nombres de las
relaciones) por tu cuenta.

```python
from ungraph.core.configuration import Settings
from ungraph.application.dependencies import create_inference_service
from ungraph.evaluation.docred import (
    DOCRED_TYPE_LABELS,
    docred_entity_type,
    document_to_chunk,
    load_docred,
    load_rel_info,
    relation_type_from_rel_info,
)
from ungraph.evaluation.extraction_metrics import run_extraction_eval

rel_info = load_rel_info("data/rel_info.json")
docs = load_docred("data/dev_revised.json", rel_info=rel_info, limit=100)

service = create_inference_service(
    Settings(inference_mode="gliner", inference_gliner_labels=list(DOCRED_TYPE_LABELS.values()))
)
run = run_extraction_eval(
    service,
    docs,
    document_to_chunk,
    method="gliner",
    entity_type_map=docred_entity_type,
    relation_type_map=relation_type_from_rel_info(rel_info),
)
print(run.as_dict())
```

`docred_entity_type` traduce los tipos de spaCy, GLiNER y LLM (`PERSON`, `GPE`, `DATE`,
`organization`…) a las seis clases de DocRED (`PER`, `ORG`, `LOC`, `TIME`, `NUM`, `MISC`).

### Vistas del gold

Ungraph descarta a propósito las entidades cuyo nombre es solo numérico (`1998`,
`1 million`). DocRED las anota, así que esa diferencia de criterio pone un techo a la
cobertura de entidades. Para separarla de los errores del extractor, puntúa también una
vista del gold sin esas entidades:

```python
from ungraph.domain.value_objects.entity_quality import is_low_value_entity_name
from ungraph.evaluation.extraction_metrics import restrict_gold

views = {
    "sin_numericas": lambda d: restrict_gold(
        d, lambda e: not all(is_low_value_entity_name(m) for m in e.mentions)
    )
}
run = run_extraction_eval(service, docs, document_to_chunk, method="gliner", views=views)
```

## Con un gold propio

Arma `GoldDocument` con `GoldEntity` y `GoldRelation` y usa las mismas funciones. Si tu
gold no anota oraciones de evidencia, deja `evidence` vacío: esa relación no entra en la
métrica de coincidencia de evidencia.

## Evidencia de las relaciones

La métrica de evidencia lee el atributo `evidence` de cada relación extraída. Las
relaciones de los modos actuales no lo traen, así que su anclaje sale en 0. Para medir un
extractor que sí devuelve la frase de evidencia, pasa `evidence_getter=` con la función
que la obtiene.
