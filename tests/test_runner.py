from pathlib import Path

from evalab.core.models import Case, ResultStatus
from evalab.prompts import SystemPrompt
from evalab.providers.base import ChatRequest, ProviderError
from evalab.providers.testing import MockProvider
from evalab.runner import execute
from evalab.store.db import Store

PROMPT = SystemPrompt("p", "Réponds.")


def _run(store: Store, cases: list[Case], mock: MockProvider, tmp_path: Path) -> str:
    run_id = store.create_run(
        label="t",
        provider="mock",
        model="m",
        prompt_id="p",
        prompt_version="v",
        dataset="d",
        dataset_hash="h",
        judge=None,
        git_sha=None,
        config={},
    )
    (tmp_path / "images").mkdir(exist_ok=True)
    (tmp_path / "images" / "x.png").write_bytes(b"png")
    execute(store, run_id, cases, mock, "m", PROMPT, tmp_path, concurrency=3)
    return run_id


def test_une_erreur_n_arrete_pas_la_campagne(store: Store, cases: list[Case], tmp_path: Path) -> None:
    def answer(r: ChatRequest) -> str:
        if "Italie" in r.user:
            raise ProviderError("réseau coupé")
        return "Paris"

    run_id = _run(store, cases, MockProvider(answer), tmp_path)
    statuts = {
        r["case_id"]: r["status"] for r in store.query("SELECT * FROM results WHERE run_id=?", (run_id,))
    }
    assert statuts == {"c1": ResultStatus.OK, "c2": ResultStatus.ERROR, "img": ResultStatus.OK}
    spans = store.query("SELECT case_id, status, error FROM spans WHERE run_id=? ORDER BY case_id", (run_id,))
    assert [(s["case_id"], s["status"]) for s in spans] == [("c1", "ok"), ("c2", "error"), ("img", "ok")]
    assert "réseau" in spans[1]["error"]


def test_image_ignoree_si_la_cible_ne_voit_pas(store: Store, cases: list[Case], tmp_path: Path) -> None:
    mock = MockProvider(lambda r: "x", supports_images=False)
    run_id = _run(store, cases, mock, tmp_path)
    img = store.query("SELECT status FROM results WHERE run_id=? AND case_id='img'", (run_id,))
    assert img[0]["status"] == ResultStatus.SKIPPED
    assert all(c.image is None for c in mock.calls)


def test_l_image_est_transmise(store: Store, cases: list[Case], tmp_path: Path) -> None:
    mock = MockProvider(lambda r: "3")
    _run(store, cases, mock, tmp_path)
    assert [c.image for c in mock.calls if c.image] == [b"png"]
