from typer.testing import CliRunner

from evalab import __version__
from evalab.cli import app


def test_version_affiche_la_version() -> None:
    result = CliRunner().invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.output
