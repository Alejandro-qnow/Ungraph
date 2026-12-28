# Migrar a 0.2.2

La 0.2.2 corrige textos que se guardaban incompletos o corruptos. Los documentos ya ingeridos no
se arreglan solos: hay que borrarlos del grafo y volver a ingerirlos.

## Qué documentos

| Formato | Por qué |
|---|---|
| PDF | Solo se guardaba el primer fragmento |
| HTML | Faltaban tablas, citas, texto suelto y encabezados |
| Markdown | Se guardaba como texto plano, sin su estructura |
| TXT | Tildes corruptas ("canciÃ³n") si la primera aparecía después de 10 KB |
| Todos | Con la limpieza activada se quitaban las tildes y los caracteres fuera de ASCII |

## Por qué hay que borrar antes

Volver a ingerir sin borrar no sirve:

- `ingest_document` añade los fragmentos nuevos y deja los viejos: el documento queda duplicado.
- `bulk_ingest_documents` omite el archivo, porque su contenido en disco no ha cambiado.

Haz una copia de seguridad de la base antes de empezar.

## Documentos con `saber_id`

```python
ungraph.delete_saber("mi_saber", documents=["informe.pdf"])
ungraph.bulk_ingest_documents(["informe.pdf"], saber_id="mi_saber")
```

`documents` lleva los nombres con los que se guardaron. Sin él se borra el saber entero.

## Documentos sin `saber_id`

Ejecuta estas consultas en orden. `$filenames` es la lista de nombres de archivo, sin ruta, por
ejemplo `["informe.pdf", "notas.md"]`. Si dos archivos de carpetas distintas se llaman igual,
comparten nombre en el grafo y se borran los dos.

<!-- El test de migración ejecuta este bloque tal cual. -->
```cypher
MATCH (c:Chunk) WHERE c.filename IN $filenames AND c.saberId IS NULL
WITH collect(c.chunk_id) AS ids
MATCH (:Entity)-[r]->(:Entity) WHERE r.provenance_ref IN ids
DELETE r;

MATCH (c:Chunk) WHERE c.filename IN $filenames AND c.saberId IS NULL
OPTIONAL MATCH (f:Fact)-[:DERIVED_FROM]->(c)
OPTIONAL MATCH (c)-[:HAS_RETRIEVAL_VIEW]->(v:RetrievalChunk)
DETACH DELETE f, v, c;

MATCH (n) WHERE (n:Page OR n:File) AND n.filename IN $filenames AND n.saberId IS NULL
DETACH DELETE n;

MATCH (a:BibliographicArticle)
WHERE a.canonical_filename IN $filenames AND a.saberId IS NULL
OPTIONAL MATCH (l:IngestClaim {claim_key: a.doi_norm})
DETACH DELETE l, a;
```

Después, ingiere los archivos como siempre. Las entidades no se borran, porque se comparten entre
documentos por nombre.
