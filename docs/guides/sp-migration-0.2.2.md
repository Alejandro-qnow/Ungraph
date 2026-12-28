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

Si el documento se ingirió con `doi`, borra el saber entero: al borrar solo el documento queda
reservado su DOI y la ingesta por lotes lo omite (`claim_not_acquired_same_doi`).

## Documentos sin `saber_id`

```python
ungraph.delete_documents(["informe.pdf", "notas.md"])
ungraph.bulk_ingest_documents(["docs/informe.pdf", "docs/notas.md"])
```

`delete_documents` recibe los nombres de archivo sin carpeta y devuelve cuántos nodos borró. Si
todo sale en cero, ningún documento tenía ese nombre. Dos archivos de carpetas distintas que se
llaman igual comparten nombre en el grafo, así que se borran los dos.
