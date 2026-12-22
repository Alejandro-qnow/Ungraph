"""Importar Ungraph no escribe en el entorno de quien lo usa.

Hasta 0.1.6, `ungraph.core.configuration` hacía `load_dotenv(find_dotenv())` al importarse:
buscaba hacia arriba desde el paquete (dentro del venv del proyecto anfitrión) y cargaba
TODAS las variables de ese `.env` en `os.environ`. Visto en Construct: rellenaba
`NEO4J_URI` en un proceso que lo había quitado a propósito."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import ungraph

PKG_PARENT = str(Path(ungraph.__file__).resolve().parent.parent)


def _run(code: str, cwd: Path, extra_env: dict[str, str] | None = None) -> str:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(
            ("UNGRAPH_", "NEO4J_", "OPENAI_", "SENTINEL_", "PYTHON_DOTENV")
        )
    }
    env["PYTHONPATH"] = PKG_PARENT + os.pathsep + env.get("PYTHONPATH", "")
    env.update(extra_env or {})
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    return out.stdout.strip().splitlines()[-1]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".env").write_text(
        "SENTINEL_HOST_VAR=from-host-dotenv\nNEO4J_URI=bolt://from-dotenv:7687\n",
        encoding="utf-8",
    )
    return tmp_path


def test_importing_ungraph_writes_nothing_into_the_environment(project):
    code = (
        "import os, ungraph.core.configuration; "
        "print(sorted(k for k in os.environ if k.startswith(('SENTINEL_', 'NEO4J_'))))"
    )
    assert _run(code, project) == "[]"


def test_settings_still_read_the_project_dotenv_without_exporting_it(project):
    code = (
        "import os; from ungraph.core.configuration import Settings; "
        "print(Settings().neo4j_uri, 'NEO4J_URI' in os.environ)"
    )
    assert _run(code, project) == "bolt://from-dotenv:7687 False"


def test_the_process_environment_wins_over_the_dotenv(project):
    code = (
        "from ungraph.core.configuration import Settings; print(Settings().neo4j_uri)"
    )
    assert (
        _run(code, project, {"NEO4J_URI": "bolt://from-process:7687"})
        == "bolt://from-process:7687"
    )


def test_python_dotenv_disabled_turns_the_fallback_off(project):
    code = (
        "from ungraph.core.configuration import Settings; print(Settings().neo4j_uri)"
    )
    assert _run(code, project, {"PYTHON_DOTENV_DISABLED": "1"}) == "None"


def test_load_dotenv_files_is_the_explicit_way_for_applications(project):
    code = (
        "import os; from ungraph.core.configuration import load_dotenv_files; "
        "load_dotenv_files(package_dotenv=False); print(os.environ.get('SENTINEL_HOST_VAR'))"
    )
    assert _run(code, project) == "from-host-dotenv"


def test_the_cli_loads_the_dotenv_because_it_is_an_application(monkeypatch):
    pytest.importorskip("typer")  # extra `ungraph[cli]`
    import ungraph.core.configuration as configuration
    from ungraph.cli import entrypoint

    calls: list = []
    monkeypatch.setattr(
        configuration, "load_dotenv_files", lambda **kw: calls.append(kw)
    )
    import ungraph.cli.main as cli_main

    monkeypatch.setattr(cli_main, "app", lambda: None)
    entrypoint.run()
    assert calls == [{}]
