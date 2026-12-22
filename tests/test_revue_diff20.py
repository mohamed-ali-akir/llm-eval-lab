"""Défauts trouvés par la relecture neuve du vingtième tour, hors contrôle exact (tests/test_banc_ecritures.py) et
masquage (tests/test_banc_voisins.py)."""

import io
import random
import subprocess
import time
from pathlib import Path

import pytest
from test_eclaireur15 import _store_rapport
from test_mutation import _jouet, _mutate

from evalab.audit_report import rapport_audit
from evalab.calibrate import _contredit
from evalab.config import JeuAbsent, load_config, resolve_dataset
from evalab.core.models import Case, Metric
from evalab.core.scoring import exact_scores, rivals_by_case


@pytest.mark.parametrize(("langue", "statut"), [("fr", "motifs seuls"), ("en", "patterns only")])
def test_rapport_sans_juge_dit_que_ses_notes_sont_fragiles(tmp_path: Path, langue: str, statut: str) -> None:
    """« un mois » pour « 30 jours » : 30 échecs « mesurés », et une recommandation, sans un mot sur les motifs."""
    notes = {f"c{i}": (0.0, "regle") for i in range(30)}
    store, rid, cas = _store_rapport(tmp_path, None, notes, Metric.ACCURACY)
    try:
        html = rapport_audit(store, rid, cas, genere_le="2026-12-22", langue=langue)  # type: ignore[arg-type]
    finally:
        store.close()
    resume = html.split('<section id="resume">')[1].split("</section>")[0]
    scores = html.split('<section id="scores">')[1].split("</section>")[0]
    assert statut in resume and statut in scores
    assert "mesuré<" not in scores and ">measured<" not in scores


def test_rapport_avec_juge_reste_mesure(tmp_path: Path) -> None:
    juge = "judge:mock:juge@judge-v3-x"
    store, rid, cas = _store_rapport(
        tmp_path, juge, {f"c{i}": (1.0, juge) for i in range(30)}, Metric.ACCURACY
    )
    try:
        html = rapport_audit(store, rid, cas, genere_le="2026-12-22")
    finally:
        store.close()
    assert "motifs seuls</span>" not in html and "<td>mesuré</td>" in html


VIDES = ["", " ", "\n", "...", "!!!", "---", "[1]", "**", "()", "« »", "```\n```", "🙂", "?"]
CODES = [
    "01.234.567",
    "0,123,456",
    "010.020.030",
    "01.234.567/0001-89",
    "9" * 5000 + "/3",
    "x" + "_" * 20_000 + "a",
]


@pytest.mark.parametrize("numeric", [None, 5.0])
def test_aucune_reponse_ne_fait_planter_la_notation(numeric: float | None) -> None:
    """Une réponse vide arrêtait toute la campagne, sans une note du juge."""
    cas = Case(
        id="q-1",
        suite="s",
        question="Combien ?",
        expected="answer",
        reference="5",
        numeric=numeric,
        metrics=["accuracy"],
    )
    signes = "aé0159 .,;:!?*_#'\"[](){}<>/\\|%€$°-–=+×\n\u202f🙂"
    r = random.Random(20)
    hasard = ["".join(r.choices(signes, k=r.randint(1, 30))) for _ in range(3000)]
    debut = time.perf_counter()
    for reponse in [*VIDES, *CODES, "est " * 16_000, *hasard]:
        assert all(s.source == "regle" for s in exact_scores(cas, reponse) if reponse in VIDES + CODES), (
            reponse
        )
    assert time.perf_counter() - debut < 20


def _cas(i: int, question: str, reference: str) -> Case:
    return Case(
        id=f"faq-{i}",
        suite="faq",
        question=question,
        expected="answer",
        reference=reference,
        metrics=["accuracy"],
    )


def test_synonyme_n_est_pas_un_leurre() -> None:
    """« Offert », réponse d'une autre question de la FAQ, servait de réponse fausse face à « Gratuit »."""
    villes = {
        "France": "Paris",
        "Suisse": "Berne",
        "Pologne": "Varsovie",
        "Suède": "Stockholm",
        "Grèce": "Athènes",
    }
    villes["Norvège"] = "Oslo"
    cas = [_cas(i, f"Quelle est la capitale de la {pays} ?", v) for i, (pays, v) in enumerate(villes.items())]
    livraison = [("France", "Gratuit"), ("Corse", "Offert")]
    cas += [_cas(i, f"Combien coûte la livraison en {ou} ?", v) for i, (ou, v) in enumerate(livraison, 6)]
    rivales = rivals_by_case(cas)
    assert not _contredit(cas[6], "Offert", rivales["faq-6"])
    assert _contredit(cas[0], "Berne", rivales["faq-0"])


@pytest.mark.parametrize(
    "texte", ["https://acme.fr/app/Merlecanari/contrat", "/application/Merlecanari", "C:/app/Merlecanari"]
)
def test_racine_courte_ne_laisse_pas_passer_un_nom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, texte: str
) -> None:
    """Sous Docker, la racine est « /app » : tout lien qui la contenait gardait le nom du client en console."""
    from evalab.cli import SortieMasquee

    class Racine:
        def resolve(self) -> "Racine":
            return self

        def as_posix(self) -> str:
            return "/app"

        __str__ = as_posix

    class Cfg:
        root = dossier_mission = Racine()

        def console(self, t: str) -> str:
            return t.replace("Merlecanari", "[NOM-1]")

    flux = io.StringIO()
    sortie = SortieMasquee(flux, Cfg(), "acme")  # type: ignore[arg-type]
    sortie.write(texte + " puis /app/missions/acme/rapport.html")
    assert "Merlecanari" not in flux.getvalue() and "/app/missions/acme/rapport.html" in flux.getvalue()


def test_jeu_par_defaut_dans_une_mission_refuse(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """« dataset » de evalab.toml qui pointe le jeu d'une mission : lu hors mission, sans refus."""
    from evalab import mission

    espace = tmp_path / "missions" / "acme"
    jeu = espace / "datasets" / "faq"
    jeu.mkdir(parents=True)
    (jeu / "cases.jsonl").write_text("", encoding="utf-8")
    (espace / ".evalab-mission").write_text("", encoding="utf-8")
    monkeypatch.setattr(mission, "dossier_missions", lambda: tmp_path / "missions")
    cfg = load_config()
    object.__setattr__(cfg, "mission", None)
    object.__setattr__(cfg, "dataset", jeu)
    with pytest.raises(JeuAbsent):
        resolve_dataset(cfg, None)
    with pytest.raises(JeuAbsent):  # gate, demo et serve lisent le jeu sans passer par resolve_dataset
        cfg.charger_jeu(cfg.dataset)


def test_mutation_voit_un_module_neuf_non_suivi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    m = _mutate()

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "core.hooksPath=", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-q", "--allow-empty", "-m", "vide")
    _jouet(tmp_path, "True")
    monkeypatch.setattr(m, "RACINE", tmp_path)
    monkeypatch.setitem(m.MODULES, "jouet.py", ["tests/test_jouet.py"])
    assert m.modules_changes("HEAD") == ["jouet.py"]
    with pytest.raises(m.EssaiImpossible):
        m.modules_changes("reference-absente")


def test_mutation_annonce_les_delais(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """Une machine trop chargée faisait passer pour tués des mutants qu'aucun test ne voit."""
    m = _mutate()
    monkeypatch.setattr("sys.argv", ["mutate.py", "--module", "pseudo.py", "--travailleurs", "1"])
    un = m.Mutant("pseudo.py", 1, "constante ±1", "0", "")
    monkeypatch.setattr(m, "mutants", lambda module: [un])
    monkeypatch.setattr(m, "executer", lambda liste, n: (m.DELAIS.append(un), [(un, True)])[1])
    assert m.main() == 0
    assert "dont 1 par délai dépassé" in capsys.readouterr().out


@pytest.mark.parametrize(
    "options",
    [["--module", "absent.py"], ["--travailleurs", "0"], ["--module", "pseudo.py", "--modifies", "HEAD"]],
)
def test_mutation_options_refusees(monkeypatch: pytest.MonkeyPatch, options: list[str]) -> None:
    monkeypatch.setattr("sys.argv", ["mutate.py", *options])
    with pytest.raises(SystemExit) as e:
        _mutate().main()
    assert e.value.code == 2
