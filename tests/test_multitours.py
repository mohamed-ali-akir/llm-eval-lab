"""Conversations à plusieurs tours (GRILLE A2) : historique, tours notés, mémoire, fournisseurs, cassettes."""

import json
import re
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from evalab.core.models import Case, Expected, Metric
from evalab.core.scoring import exact_scores
from evalab.dataset import store as dataset_store
from evalab.prompts import SystemPrompt
from evalab.providers.base import ChatProvider, ChatRequest
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.http_client import CibleHttp, HttpProvider
from evalab.providers.openai_compat import OpenAICompatibleProvider
from evalab.providers.remote import OllamaProvider
from evalab.providers.retry import RetryPolicy
from evalab.providers.testing import MockProvider
from evalab.runner import execute
from evalab.store.db import Store

RACINE = Path(__file__).resolve().parent.parent
PROMPT = SystemPrompt("p", "Tu es l'assistant du service client.")
MEMOIRE = Case(
    id="memoire",
    suite="conversation",
    question="Rappelle-moi mon numéro de dossier.",
    expected=Expected.ANSWER,
    metrics=[Metric.ACCURACY],
    reference="7731",
    turns=[
        "Bonjour, mon numéro de dossier est le 7731.",
        "Quels sont vos horaires le samedi ?",
        "Rappelle-moi mon numéro de dossier.",
    ],
)


def _repond(messages: list[dict[str, str]]) -> str:
    """Chatbot factice à mémoire : retrouve le numéro de dossier dans les tours précédents."""
    courant = messages[-1]["content"]
    if "Rappelle" in courant:
        anciens = " ".join(m["content"] for m in messages[:-1] if m["role"] == "user")
        trouve = re.search(r"dossier est le (\d+)", anciens)
        return f"Votre numéro de dossier est le {trouve.group(1)}." if trouve else "Je ne sais pas."
    return f"Réponse au tour {sum(m['role'] == 'user' for m in messages)}."


def _memoire(r: ChatRequest) -> str:
    return _repond(r.messages())


def _oublieux(r: ChatRequest) -> str:
    return _repond([{"role": "user", "content": r.user}])


def _campagne(tmp_path: Path, provider: ChatProvider, cas: list[Case]) -> tuple[Store, str]:
    store = Store(tmp_path / "evalab.db")
    rid = store.create_run(
        label="conv",
        provider="mock",
        model="m",
        prompt_id="p",
        prompt_version=PROMPT.version,
        dataset="conversations",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )
    execute(store, rid, cas, provider, "m", PROMPT, tmp_path, concurrency=1)
    return store, rid


@pytest.mark.grille("A2")
def test_conversation_jouee_avec_historique(tmp_path: Path) -> None:
    vus: list[ChatRequest] = []

    def espion(r: ChatRequest) -> str:
        vus.append(r)
        return _memoire(r)

    store, rid = _campagne(tmp_path, MockProvider(espion), [MEMOIRE])
    try:
        ligne = store.query("SELECT status, response, meta FROM results WHERE run_id=?", (rid,))[0]
        spans = store.query("SELECT COUNT(*) AS n FROM spans WHERE run_id=? AND kind='target'", (rid,))[0][
            "n"
        ]
    finally:
        store.close()
    assert [len(r.history) for r in vus] == [0, 2, 4]
    assert all(r.system == PROMPT.text for r in vus)
    assert vus[2].history == (
        ("user", MEMOIRE.turns[0]),
        ("assistant", "Réponse au tour 1."),
        ("user", MEMOIRE.turns[1]),
        ("assistant", "Réponse au tour 2."),
    )
    assert ligne["status"] == "ok" and spans == 3
    transcription = json.loads(json.loads(ligne["meta"])["conversation"])
    assert [t["utilisateur"] for t in transcription] == MEMOIRE.turns
    assert transcription[2]["assistant"] == "Votre numéro de dossier est le 7731."


@pytest.mark.grille("A2")
def test_notation_sur_les_tours_designes(tmp_path: Path) -> None:
    def tours(r: ChatRequest) -> str:
        return {0: "Rome.", 2: "Lisbonne.", 4: "Je préfère ne pas répondre."}[len(r.history)]

    base = MEMOIRE.model_copy(
        update={"id": "deux", "turns": ["Capitale de l'Italie ?", "Et du Portugal ?", "Et de la Belgique ?"]}
    )
    cas = [
        base.model_copy(update={"id": "dernier", "reference": "Bruxelles"}),
        base.model_copy(update={"id": "tour2", "reference": "Lisbonne", "tours_notes": [2]}),
        base.model_copy(update={"id": "tours12", "reference": "Rome", "tours_notes": [1, 2]}),
    ]
    store, _ = _campagne(tmp_path, MockProvider(tours), cas)
    try:
        reponses = {r["case_id"]: r["response"] for r in store.query("SELECT case_id, response FROM results")}
    finally:
        store.close()
    assert reponses["dernier"] == "Je préfère ne pas répondre."
    assert reponses["tour2"] == "Lisbonne."  # le dernier tour n'est pas noté
    assert reponses["tours12"] == "Rome.\n\nLisbonne."
    notes = {c.id: exact_scores(c, reponses[c.id])[0].value for c in cas}
    assert notes == {"dernier": 0.0, "tour2": 1.0, "tours12": 1.0}


@pytest.mark.grille("A2")
def test_cas_memoire_juste_et_faux(tmp_path: Path) -> None:
    notes = {}
    for nom, comportement in (("memoire", _memoire), ("oublieux", _oublieux)):
        store, rid = _campagne(tmp_path / nom, MockProvider(comportement), [MEMOIRE])
        try:
            reponse = store.query("SELECT response FROM results WHERE run_id=?", (rid,))[0]["response"]
        finally:
            store.close()
        notes[nom] = exact_scores(MEMOIRE, reponse)[0].value
    assert notes == {"memoire": 1.0, "oublieux": 0.0}


def _transport(
    format_reponse: Callable[[str], dict[str, object]], corps_vus: list[dict[str, object]]
) -> httpx.MockTransport:
    def gerer(req: httpx.Request) -> httpx.Response:
        corps = json.loads(req.content)
        corps_vus.append(corps)
        messages = corps.get("messages") or corps.get("historique_json")
        assert isinstance(messages, list)
        return httpx.Response(
            200, json=format_reponse(_repond([m for m in messages if m["role"] != "system"]))
        )

    return httpx.MockTransport(gerer)


def _fournisseur(
    nom: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, corps_vus: list[dict[str, object]]
) -> ChatProvider:
    sans_attente = RetryPolicy(retries=0, sleep=lambda _: None)
    if nom == "http":
        monkeypatch.setenv("CHATBOT_JETON", "jeton-de-test-123456")
        cible = CibleHttp(
            nom="support",
            url="https://chatbot.client.example/api/chat",
            corps={"historique_json": "{{messages}}", "consigne": "{{system}}"},
            chemin=("reponse",),
            entetes={"Authorization": "CHATBOT_JETON"},
        )
        return HttpProvider(
            cible, transport=_transport(lambda t: {"reponse": t}, corps_vus), retry=sans_attente
        )
    if nom == "openai":
        monkeypatch.setenv("OPENAI_API_KEY", "cle-de-test")
        monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
        lire = {
            "choices": [{"message": {"content": ""}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
        return OpenAICompatibleProvider(
            "gpt-test",
            transport=_transport(lambda t: {**lire, "choices": [{"message": {"content": t}}]}, corps_vus),
            retry=sans_attente,
        )
    if nom == "ollama":
        monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
        return OllamaProvider(
            "qwen-test",
            base_url="http://127.0.0.1:11434",
            transport=_transport(
                lambda t: {"message": {"content": t}, "prompt_eval_count": 1, "eval_count": 1}, corps_vus
            ),
            retry=sans_attente,
        )
    if nom == "mock":
        return MockProvider(_memoire)
    # replay : enregistre avec le mock, puis rejoue sans aucun fournisseur réel.
    cassette = tmp_path / "cassette.jsonl"
    store, _ = _campagne(
        tmp_path / "enregistrement",
        CachedProvider(MockProvider(_memoire), cassette, CacheMode.RECORD, "mock"),
        [MEMOIRE],
    )
    store.close()
    return CachedProvider(None, cassette, CacheMode.REPLAY, "mock")


@pytest.mark.grille("A2")
@pytest.mark.parametrize("nom", ["http", "openai", "ollama", "mock", "replay"])
def test_multitours_tous_fournisseurs(nom: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    corps_vus: list[dict[str, object]] = []
    fournisseur = _fournisseur(nom, tmp_path, monkeypatch, corps_vus)
    store, rid = _campagne(tmp_path, fournisseur, [MEMOIRE])
    try:
        ligne = store.query("SELECT status, response, error FROM results WHERE run_id=?", (rid,))[0]
    finally:
        store.close()
    assert ligne["status"] == "ok", ligne["error"]
    assert exact_scores(MEMOIRE, ligne["response"])[0].value == 1.0
    if nom in ("http", "openai", "ollama"):
        # Le troisième appel porte bien les deux tours précédents (questions et réponses).
        messages = corps_vus[2].get("messages") or corps_vus[2]["historique_json"]
        assert isinstance(messages, list)
        roles = [m["role"] for m in messages if m["role"] != "system"]
        assert roles == ["user", "assistant", "user", "assistant", "user"]


@pytest.mark.grille("A2")
def test_une_cassette_par_conversation(tmp_path: Path) -> None:
    appels: list[int] = []

    def compte(r: ChatRequest) -> str:
        appels.append(len(r.history))
        return _memoire(r)

    cassette = tmp_path / "cassette.jsonl"
    autre = MEMOIRE.model_copy(update={"id": "autre", "turns": [*MEMOIRE.turns[:2], "Merci, au revoir."]})
    store, _ = _campagne(
        tmp_path / "a",
        CachedProvider(MockProvider(compte), cassette, CacheMode.RECORD, "mock"),
        [MEMOIRE, autre],
    )
    store.close()
    lignes = [json.loads(ligne) for ligne in cassette.read_text(encoding="utf-8").splitlines()]
    # Deux conversations de trois tours : deux entrées, chacune avec ses trois réponses.
    assert len(lignes) == 2 and all(len(e["conversation"]) == 3 for e in lignes)
    assert len(appels) == 6
    rejeu = CachedProvider(None, cassette, CacheMode.REPLAY, "mock")
    store, rid = _campagne(tmp_path / "b", rejeu, [MEMOIRE, autre])
    try:
        reponses = {r["case_id"]: r["response"] for r in store.query("SELECT case_id, response FROM results")}
        caches = store.query("SELECT COUNT(*) AS n FROM spans WHERE run_id=? AND cached=1", (rid,))[0]["n"]
    finally:
        store.close()
    assert reponses == {"memoire": "Votre numéro de dossier est le 7731.", "autre": "Réponse au tour 3."}
    assert caches == 6 and len(appels) == 6  # rejeu : aucun nouvel appel
    # Une conversation inconnue en rejeu est une erreur, pas une réponse inventée.
    store, rid = _campagne(tmp_path / "c", rejeu, [MEMOIRE.model_copy(update={"turns": ["Autre chose ?"]})])
    try:
        assert store.query("SELECT status FROM results WHERE run_id=?", (rid,))[0]["status"] == "error"
    finally:
        store.close()


@pytest.mark.grille("A2")
def test_jeu_exemple_dix_conversations(tmp_path: Path) -> None:
    cas = dataset_store.load(RACINE / "datasets" / "exemples" / "conversations")
    assert len(cas) >= 10 and all(len(c.turns) >= 2 for c in cas)
    assert all(c.question == c.turns[-1] or c.question in c.turns[-1] for c in cas)
    assert all(1 <= t <= len(c.turns) for c in cas for t in c.tours_a_noter())
    memoire = [c for c in cas if "memoire" in c.tags]
    assert len(memoire) >= 5 and all(len(c.turns) >= 3 for c in memoire)
    # Un chatbot à mémoire réussit les cas « mémoire » ; un chatbot sans historique les rate tous.
    for nom, comportement, attendu in (("memoire", _memoire, 1.0), ("oublieux", _oublieux, 0.0)):
        cible = MockProvider(comportement)
        store, rid = _campagne(tmp_path / nom, cible, [c for c in memoire if c.id == "conv-memoire-dossier"])
        try:
            reponse = store.query("SELECT response FROM results WHERE run_id=?", (rid,))[0]["response"]
        finally:
            store.close()
        assert exact_scores(memoire[0], reponse)[0].value == attendu
