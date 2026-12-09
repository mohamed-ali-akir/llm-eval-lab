"""Point d'entrée en ligne de commande : `evalab --help`."""

import typer

from evalab import __version__

app = typer.Typer(help="Évaluer des chatbots : jeux de questions, LLM juge, régressions, observabilité.")


@app.callback()
def principal() -> None:
    """Évaluer des chatbots : jeux de questions, LLM juge, régressions, observabilité."""


@app.command()
def version() -> None:
    """Affiche la version."""
    print(f"evalab {__version__}")


if __name__ == "__main__":
    app()
