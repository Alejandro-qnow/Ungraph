"""Console script entry: avoids importing Typer until the extra is installed."""

from __future__ import annotations


def run() -> None:
    try:
        import typer  # noqa: F401
    except ImportError:
        raise SystemExit(
            "The Ungraph CLI requires the optional Typer dependency. "
            "Install with: pip install 'ungraph[cli]'"
        ) from None
    # El CLI es una aplicación: carga el `.env` del directorio de trabajo (y `ungraph/.env`
    # del checkout) en el entorno, como hacía antes la importación de la librería.
    from ungraph.core.configuration import load_dotenv_files

    load_dotenv_files()
    from ungraph.cli.main import app

    app()


if __name__ == "__main__":
    run()
