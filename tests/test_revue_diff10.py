"""Effets de bord du dixième tour, trouvés par la relecture neuve du diff et gelés : la purge d'une campagne
ne retire des cassettes que ses propres entrées (rejeu des campagnes gardées intact, réponses courtes
comprises), un nom collé à un chiffre n'est pas masqué (identifiants hexadécimaux du rapport et de l'API),
un jeu ou une suite importés avant l'ajout d'un nom restent utilisables, une renotation coupée par le quota
se finit par `resume`, une erreur du juge tolérée ne bloque pas le rapport d'audit."""

import json
import sqlite3
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from evalab.cli import app
from evalab.config import activer_mission, load_config
from evalab.providers import testing
from evalab.providers.base import ChatRequest, ChatResponse
from evalab.providers.retry import QuotaEpuise
from evalab.providers.testing import MockProvider

JUGE = '{"raisonnement": "ok", "accuracy": 1}'


def _invoque(*args: str) -> tuple[int, str]:
    res = CliRunner().invoke(app, list(args))
    activer_mission(None)
    assert res.exception is None or isinstance(res.exception, SystemExit), f"trace : {res.exception!r}"
    return res.exit_code, res.output


def _cas(i: str, question: str, suite: str = "s") -> dict[str, object]:
    return {"id": i, "suite": suite, "question": question, "reference": "R", "metrics": ["accuracy"]}


def _importe(tmp_path: Path, nom: str, cas: list[dict[str, object]]) -> None:
    source = tmp_path / f"{nom}.jsonl"
    source.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cas), encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", nom)
    assert code == 0, sortie


def _campagnes(tmp_path: Path) -> list[str]:
    with sqlite3.connect(tmp_path / "missions" / "acme" / "evalab.db") as base:
        return [str(r[0]) for r in base.execute("SELECT id FROM runs ORDER BY created_at, rowid")]


def _run(jeu: str, cache: str) -> tuple[int, str]:
    return _invoque(
        "--mission", "acme", "run", "mock:echo", "-d", jeu, "--judge", "mock:juge", "--cache", cache
    )


# --- cassettes : oublier_reponses


def test_purge_d_une_ancienne_campagne_casse_le_rejeu_des_campagnes_gardees(
    projet_acme: Path, tmp_path: Path
) -> None:
    """Une cassette est indexée par requête, pas par campagne : purger la campagne de janvier retire les
    entrées qu'une campagne gardée (même jeu, même cible) rejoue. `run --cache replay` (CI hors ligne)
    marchait avant la purge et échoue après."""
    _importe(tmp_path, "faq", [_cas("c1", "Délai de remboursement ?"), _cas("c2", "Horaires du magasin ?")])
    assert _run("faq", "record")[0] == 0
    ancienne = _campagnes(tmp_path)[0]
    code, sortie = _run("faq", "replay")
    assert code == 0, sortie
    code, sortie = _invoque("--mission", "acme", "purge", "--run", ancienne)
    assert code == 0, sortie
    code, sortie = _run("faq", "replay")
    assert code == 0, sortie


def test_purge_reponse_courte_retire_les_entrees_d_autres_jeux(projet_acme: Path, tmp_path: Path) -> None:
    """Réponse effacée « Oui » : toute entrée du juge dont la requête contient « Oui » (sous-chaîne) part,
    même pour un autre jeu jamais purgé ; son rejeu hors ligne échoue ensuite."""
    _importe(tmp_path, "court", [_cas("k1", "Oui")])
    _importe(tmp_path, "autre", [_cas("a1", "Oui ou non : ouvert le dimanche ?")])
    assert _run("court", "record")[0] == 0
    assert _run("autre", "record")[0] == 0
    court = _campagnes(tmp_path)[0]
    code, sortie = _invoque("--mission", "acme", "purge", "--run", court)
    assert code == 0, sortie
    code, sortie = _run("autre", "replay")
    assert code == 0, sortie


# --- motif de nom : plus borné par les chiffres


def _id_hexa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Identifiant de campagne « AAAAMMJJ-HHMMSS-ed41f0 » (6 premiers caractères hexadécimaux d'un uuid4)."""
    import types

    import evalab.store.db as module_db

    fixes = [uuid.UUID("ed41f000-0000-4000-8000-000000000000")]
    monkeypatch.setattr(
        module_db, "uuid", types.SimpleNamespace(uuid4=lambda: fixes.pop() if fixes else uuid.uuid4())
    )


def test_nom_en_lettres_hexa_masque_l_identifiant_de_campagne_dans_le_rapport(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """noms.txt contient « Ed » : l'identifiant de campagne « …-ed41f0 » (lettres entre un tiret et un
    chiffre) sort « …-[NOM-1]41f0 » dans le rapport d'audit livré ; même sort pour un commit ou une empreinte
    hexadécimale (« 3ed4… »)."""
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Ed\n", encoding="utf-8")
    _importe(tmp_path, "faq", [_cas("c1", "Délai de remboursement ?")])
    _id_hexa(monkeypatch)
    code, sortie = _run("faq", "off")
    assert code == 0, sortie
    run_id = _campagnes(tmp_path)[-1]
    assert run_id.endswith("-ed41f0")
    code, sortie = _invoque("--mission", "acme", "audit-report", run_id, "--out", "r.html")
    assert code == 0, sortie
    html = (tmp_path / "missions" / "acme" / "rapports" / "r.html").read_text(encoding="utf-8")
    assert run_id in html, "identifiant de campagne abîmé dans le livrable"


def test_nom_en_lettres_hexa_casse_l_identifiant_de_campagne_dans_l_api(
    projet_acme: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le filtre `livrable` passe sur tout JSON de /api/ : le tableau de bord reçoit « …-[NOM-1]41f0 » et
    ne peut plus ouvrir la campagne (GET /api/runs/<id reçu>)."""
    from evalab.api.app import create_app

    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Ed\n", encoding="utf-8")
    _importe(tmp_path, "faq", [_cas("c1", "Délai de remboursement ?")])
    _id_hexa(monkeypatch)
    code, sortie = _run("faq", "off")
    assert code == 0, sortie
    run_id = _campagnes(tmp_path)[-1]
    from evalab.config import EspaceMission
    from evalab.mission import charger_mission

    m = charger_mission("acme")
    activer_mission(EspaceMission(m.nom, m.db, m.cassettes, m.jeux, m.baselines, m.exports, m.langue))
    try:
        client = TestClient(create_app(load_config(projet_acme)), base_url="http://localhost")
        ids = [r["id"] for r in client.get("/api/runs").json()]
    finally:
        activer_mission(None)
    assert run_id in ids, ids


def test_jeu_importe_avant_le_correctif_refuse(projet_acme: Path, tmp_path: Path) -> None:
    """Mission préparée avec la version d'avant : jeu « faq_dupont » (le tiret bas n'était pas une frontière,
    le nom du dossier est resté en clair). Après mise à jour, `run -d faq_dupont` et `score --fewshot` de la
    campagne existante sortent en code 2 (« le nom du jeu contient une donnée du client »)."""
    source = tmp_path / "faq_dupont.jsonl"
    source.write_text(json.dumps(_cas("c1", "Délai ?", suite="dupont_2024")) + "\n", encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "faq_dupont")
    assert code == 0, sortie
    code, sortie = _invoque(
        "--mission", "acme", "run", "mock:echo", "-d", "faq_dupont", "--judge", "mock:juge"
    )
    assert code == 0, sortie
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    echecs = []
    code, sortie = _invoque("--mission", "acme", "audit-report", "last", "--out", "r.html")
    if code != 0:
        echecs.append(f"audit-report de la campagne existante : code {code} {sortie[-300:]}")
    code, sortie = _invoque(
        "--mission", "acme", "run", "mock:echo", "-d", "faq_dupont", "--judge", "mock:juge"
    )
    if code != 0:
        echecs.append(f"run -d faq_dupont : code {code} {sortie[-300:]}")
    code, sortie = _invoque("--mission", "acme", "score", "last", "--judge", "mock:juge", "--fewshot", "2")
    if code != 0:
        echecs.append(f"score --fewshot de la campagne existante : code {code} {sortie[-300:]}")
    assert not echecs, "\n".join(echecs)


def test_suite_importee_avant_le_correctif_donne_une_campagne_vide(projet_acme: Path, tmp_path: Path) -> None:
    """Suite « dupont_2024 » importée avant le correctif (gardée telle quelle à la lecture, « fige ») : le
    filtre `--suite dupont_2024` est maintenant pseudonymisé en « [NOM-1]_2024 », ne retient aucun cas, et
    `run` rend 0 sur une campagne de 0 cas, sans un mot."""
    source = tmp_path / "faq.jsonl"
    source.write_text(json.dumps(_cas("c1", "Délai ?", suite="dupont_2024")) + "\n", encoding="utf-8")
    code, sortie = _invoque("--mission", "acme", "dataset", "import", str(source), "--name", "faq")
    assert code == 0, sortie
    (tmp_path / "missions" / "acme" / "noms.txt").write_text("Dupont\n", encoding="utf-8")
    code, sortie = _invoque(
        "--mission", "acme", "run", "mock:echo", "-d", "faq", "--suite", "dupont_2024", "--judge", "mock:juge"
    )
    assert code == 0, sortie
    assert " : 1 cas sur " in sortie, sortie


# --- juge officiel gardé


class _JugeAQuota(MockProvider):
    reste = 2

    def __init__(self) -> None:
        super().__init__(lambda _: JUGE)

    def generate(self, request: ChatRequest) -> ChatResponse:
        if _JugeAQuota.reste <= 0:
            raise QuotaEpuise("quota du juge épuisé (HTTP 429 simulé)")
        _JugeAQuota.reste -= 1
        return super().generate(request)


def test_renotation_coupee_par_le_quota_resume_ne_la_finit_plus(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`score --judge J2` sur une campagne notée par J1, quota de J2 épuisé (code 3, message « puis evalab
    resume »). J2 n'est plus posé en juge officiel tant qu'il n'a pas tout noté : `resume` reprend donc J1
    (déjà complet), ne note rien, et la renotation demandée n'est jamais finie (J1 reste officiel)."""
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(
            json.dumps(_cas(f"c{i}", f"Question {i} ?") | {"expected": "answer"}) + "\n" for i in range(4)
        ),
        encoding="utf-8",
    )
    monkeypatch.setitem(testing.SIMULES, "jq", _JugeAQuota)
    assert _invoque("run", "mock:echo", "--judge", "mock:juge", "-c", "1")[0] == 0
    _JugeAQuota.reste = 2
    code, sortie = _invoque("score", "last", "--judge", "mock:jq", "-c", "1")
    assert code == 3, sortie
    assert "evalab resume" in sortie
    _JugeAQuota.reste = 10  # quota rétabli
    code, sortie = _invoque("resume", "last", "-c", "1")
    assert code == 0, sortie
    with sqlite3.connect(projet_acme / "data" / "evalab.db") as base:
        juge = str(base.execute("SELECT judge FROM runs").fetchone()[0])
        notes_jq = base.execute(
            "SELECT COUNT(DISTINCT case_id) FROM scores WHERE source LIKE '%jq%'"
        ).fetchone()[0]
    assert notes_jq == 4, f"renotation par mock:jq restée à {notes_jq}/4 cas après resume"
    assert "jq" in juge, juge


# --- cas sans note du juge = campagne inachevée


def test_une_erreur_du_juge_toleree_bloque_le_rapport_d_audit(
    projet_acme: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1 erreur du juge sur 40 cas : `run` rend 0 (sous le seuil --max-errors de 5 %), mais la campagne est
    « interrupted » et `audit-report` refuse (code 2) un livrable qu'il écrivait avant."""
    (projet_acme / "datasets" / "v1" / "cases.jsonl").write_text(
        "".join(
            json.dumps(_cas(f"c{i}", f"Question {i} ?") | {"expected": "answer"}) + "\n" for i in range(40)
        ),
        encoding="utf-8",
    )
    monkeypatch.setitem(
        testing.COMPORTEMENTS, "juge", lambda r: "pas du json" if "Question 7 ?" in r.user else JUGE
    )
    code, sortie = _invoque("run", "mock:echo", "--judge", "mock:juge")
    assert code == 0, sortie
    code, sortie = _invoque("audit-report", "last", "--out", "r.html")
    assert code == 0, sortie
