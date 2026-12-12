"""
Fixtures compartidas: Neo4j para integration / e2e.

Las pruebas unitarias no dependen de este módulo.
"""

from __future__ import annotations

import pytest
from neo4j import GraphDatabase

from ungraph.core.configuration import get_settings, reset_configuration
from ungraph.infrastructure.services.neo4j_index_service import Neo4jIndexService


@pytest.fixture
def neo4j_clean_bundle():
    """
    Conexión Neo4j + settings + grafo vacío al inicio y al final del test.

    Omite el test si no hay credenciales o el servidor no responde.
    """
    reset_configuration()
    settings = get_settings()
    uri = settings.neo4j_uri
    password = settings.neo4j_password
    user = settings.neo4j_user or "neo4j"
    database = settings.neo4j_database or "neo4j"

    if not uri or not password:
        pytest.skip(
            "Define UNGRAPH_NEO4J_URI y UNGRAPH_NEO4J_PASSWORD (o NEO4J_*) para integration/e2e."
        )

    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        driver.verify_connectivity()
    except Exception as exc:  # noqa: BLE001 — queremos skip legible
        driver.close()
        pytest.skip(f"Neo4j no disponible: {exc}")

    cleaner = Neo4jIndexService(database=database)
    try:
        cleaner.clean_graph()
    finally:
        cleaner.close()

    bundle = {
        "driver": driver,
        "database": database,
        "settings": settings,
    }
    yield bundle

    fin = Neo4jIndexService(database=database)
    try:
        fin.clean_graph()
    finally:
        fin.close()
    driver.close()
    reset_configuration()
