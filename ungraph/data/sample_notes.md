# Notas de ejemplo: grafos de conocimiento

Un grafo de conocimiento representa entidades y las relaciones entre ellas. En Neo4j,
las entidades son nodos con etiquetas (por ejemplo `Person` u `Organization`) y las
relaciones son aristas con tipo y dirección.

## Del texto al grafo

1. **Extraer:** cargar el documento y dividirlo en fragmentos (chunks).
2. **Transformar:** guardar la estructura `File → Page → Chunk` y calcular embeddings.
3. **Inferir:** reconocer entidades (por ejemplo "Marie Curie", "Universidad de París")
   y relaciones entre ellas, ancladas al fragmento del que salieron.

## Por qué importa la procedencia

Si cada hecho apunta al fragmento de origen, cualquiera puede verificarlo. Marie Curie
recibió el Premio Nobel de Física en 1903 y el de Química en 1911; un grafo bien
construido guarda ambos hechos junto con el texto que los respalda.
