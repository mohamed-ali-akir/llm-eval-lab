import base64
import json
from pathlib import Path

import httpx
import pytest

from evalab.providers.base import ChatRequest, ProviderError
from evalab.providers.cache import CachedProvider, CacheMode
from evalab.providers.factory import make_provider, parse_target
from evalab.providers.openai_compat import OpenAICompatibleProvider
from evalab.providers.retry import RetryPolicy
from evalab.runner import traced_call
from evalab.store.db import Store

CLE = "sk-cle-de-test-qui-ne-doit-fuir-nulle-part"
REQ = ChatRequest(model="gpt-test", system="Tu es bref.", user="Capitale de la France ?")


def _sans_attente(_: float) -> None:
    pass


def _ok(finish: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": "Paris"}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 3},
        },
    )


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "http://chatbot.client.test:8080/v1/")
    monkeypatch.setenv("OPENAI_API_KEY", CLE)


def _fournisseur(handler: object) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        "gpt-test",
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
        retry=RetryPolicy(sleep=_sans_attente),
    )


def test_requete_conforme_et_reponse_lue(env: None) -> None:
    vues: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        vues.append(request)
        return _ok()

    req = ChatRequest(
        model="gpt-test", system="s", user="Combien ?", image=b"png", temperature=0.5, seed=7, json_mode=True
    )
    r = _fournisseur(handler).generate(req)
    assert (r.text, r.input_tokens, r.output_tokens, r.truncated, r.attempts) == ("Paris", 12, 3, False, 1)
    envoi = vues[0]
    assert envoi.method == "POST" and str(envoi.url) == "http://chatbot.client.test:8080/v1/chat/completions"
    assert envoi.headers["Authorization"] == f"Bearer {CLE}"
    corps = json.loads(envoi.content)
    assert corps["model"] == "gpt-test"
    assert corps["messages"][0] == {"role": "system", "content": "s"}
    texte, image = corps["messages"][1]["content"]
    assert texte == {"type": "text", "text": "Combien ?"}
    assert image["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(b"png").decode()
    assert (corps["temperature"], corps["max_tokens"], corps["seed"]) == (0.5, 512, 7)
    assert corps["response_format"] == {"type": "json_object"}


def test_sans_image_ni_json_le_message_est_un_texte(env: None) -> None:
    vus: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        vus.append(json.loads(request.content))
        return _ok()

    _fournisseur(handler).generate(REQ)
    assert vus[0]["messages"] == [
        {"role": "system", "content": "Tu es bref."},
        {"role": "user", "content": "Capitale de la France ?"},
    ]
    assert "response_format" not in vus[0]


def test_sans_cle_pas_d_en_tete_et_url_par_defaut(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    vues: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        vues.append(request)
        return _ok()

    p = _fournisseur(handler)
    p.generate(REQ)
    assert "Authorization" not in vues[0].headers
    assert str(vues[0].url) == "https://api.openai.com/v1/chat/completions"
    assert p.version == "gpt-test@api.openai.com"


def test_version_porte_le_modele_et_l_hote(env: None) -> None:
    assert _fournisseur(lambda r: _ok()).version == "gpt-test@chatbot.client.test:8080"


def test_version_sans_identifiants_de_l_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "https://moi:motdepasse@llm.client.test/v1")
    assert _fournisseur(lambda r: _ok()).version == "gpt-test@llm.client.test"


def test_troncature_quand_finish_reason_vaut_length(env: None) -> None:
    assert _fournisseur(lambda r: _ok("length")).generate(REQ).truncated


@pytest.mark.parametrize("statut", [400, 401, 404])
def test_erreur_http_devient_provider_error_sans_reessai(env: None, statut: int) -> None:
    appels: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        appels.append(request)
        return httpx.Response(statut, json={"error": {"message": "refusé"}})

    with pytest.raises(ProviderError, match=str(statut)):
        _fournisseur(handler).generate(REQ)
    assert len(appels) == 1


def test_5xx_reessaye_puis_provider_error(env: None) -> None:
    appels: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        appels.append(request)
        return httpx.Response(502, text="passerelle")

    with pytest.raises(ProviderError, match="502") as e:
        _fournisseur(handler).generate(REQ)
    assert len(appels) == 3 and e.value.attempts == 3


def test_reponse_sans_choix_devient_provider_error(env: None) -> None:
    with pytest.raises(ProviderError, match="sans texte"):
        _fournisseur(lambda r: httpx.Response(200, json={"choices": []})).generate(REQ)


def test_la_cle_n_apparait_dans_aucun_texte_persiste(env: None, tmp_path: Path) -> None:
    store = Store(tmp_path / "evalab.db")
    run_id = store.create_run(
        label="t",
        provider="openai",
        model="gpt-test",
        prompt_id="p",
        prompt_version="v",
        dataset="d",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )
    cassette = tmp_path / "cassettes" / "openai__gpt-test.jsonl"
    # Le serveur recopie la clé dans son message d'erreur : elle ne doit être gardée nulle part.
    reponses = iter([_ok(), httpx.Response(401, text=f"clé refusée : {CLE}")])
    p = CachedProvider(_fournisseur(lambda r: next(reponses)), cassette, CacheMode.RECORD, "openai")
    traced_call(store, p, REQ, run_id, "c1", "target")
    with pytest.raises(ProviderError) as e:
        traced_call(store, p, ChatRequest(model="gpt-test", system="s", user="autre"), run_id, "c2", "target")
    store.conn.commit()
    persistes = [f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()]
    assert cassette.exists() and len(persistes) >= 2
    for contenu in persistes:
        assert CLE.encode() not in contenu
    assert CLE not in str(e.value) and CLE not in p.version


def test_cible_openai_reconnue_par_la_fabrique(tmp_path: Path) -> None:
    assert parse_target("openai:gpt-4o-mini") == ("openai", "gpt-4o-mini")
    p = make_provider("openai", "gpt-4o-mini", tmp_path, CacheMode.REPLAY)
    assert p.name == "openai"
