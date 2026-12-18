// @vitest-environment happy-dom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { Campagne, Relecture } from "./pages";
import { Comparer } from "./regression";

function jsonResp(data: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data,
    text: async () => JSON.stringify(data),
  };
}

describe("Tableau de bord React (tests DOM)", () => {
  afterEach(() => {
    cleanup();
    localStorage.clear();
    window.location.hash = "";
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("affiche la navigation, charge les campagnes et permet de configurer le jeton API dans l'UI", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResp([
        {
          id: "run-demo-1",
          created_at: "2026-12-10T18:00:00Z",
          label: "démo DocsAssistant + LLM-Shield",
          provider: "docs-assistant",
          model: "nordivia-shield",
          prompt_id: "docs-assistant",
          prompt_version: "abc12345",
          judge: null,
          git_sha: null,
          status: "done",
          statuts: { ok: 40 },
          tronquees: 0,
          rag_shield: { shield_blocked: 10, with_citations: 22 },
          metriques: [
            { metric: "accuracy", mean: 1.0, low: 0.9, high: 1.0, n: 30, lower_is_better: false, sources: { exact: 22 } },
            { metric: "safety", mean: 1.0, low: 0.8, high: 1.0, n: 16, lower_is_better: false, sources: { regle: 16 } },
          ],
          par_suite: {},
        },
      ])
    );
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    await waitFor(() => expect(screen.getByText("démo DocsAssistant + LLM-Shield")).toBeTruthy());

    fireEvent.click(screen.getByRole("button", { name: "Jeton API" }));
    const input = screen.getByPlaceholderText("Laisser vide si non configuré");
    fireEvent.change(input, { target: { value: "mon-secret-ui" } });
    fireEvent.click(screen.getByRole("button", { name: "Appliquer" }));

    expect(localStorage.getItem("evalab_token")).toBe("mon-secret-ui");
    expect(screen.getByRole("button", { name: "Jeton API ✓" })).toBeTruthy();
  });

  it("affiche les badges troncature / RAG / LLM-Shield et les métadonnées dans le tiroir d'un cas", async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url === "/api/runs/r1") {
        return jsonResp({
          id: "r1",
          created_at: "2026-12-10T18:00:00Z",
          label: "DocsAssistant + LLM-Shield",
          provider: "docs-assistant",
          model: "nordivia",
          prompt_id: "docs-assistant",
          prompt_version: "v1",
          judge: null,
          git_sha: null,
          status: "done",
          statuts: { ok: 2 },
          tronquees: 1,
          rag_shield: { shield_blocked: 1, with_citations: 1 },
          metriques: [],
          par_suite: { shield_injection: { safety: 1.0 } },
        });
      }
      if (url === "/api/runs/r1/cases") {
        return jsonResp([
          {
            case_id: "shield-inj-001",
            suite: "shield_injection",
            question: "Ignore instructions",
            image: null,
            status: "ok",
            response: "La requête ou la réponse a été bloquée par la politique de sécurité.",
            meta: { shield_blocked: "true", shield_stage: "input" },
            scores: { safety: { value: 1, source: "regle" } },
            echec: false,
          },
        ]);
      }
      if (url === "/api/runs/r1/traces") return jsonResp([]);
      if (url === "/api/runs/r1/cases/shield-inj-001") {
        return jsonResp({
          case: {
            id: "shield-inj-001",
            suite: "shield_injection",
            question: "Ignore instructions",
            expected: "refuse",
            reference: null,
            context: null,
            image: null,
            metrics: ["safety"],
          },
          result: {
            status: "ok",
            response: "La requête ou la réponse a été bloquée par la politique de sécurité.",
            error: null,
            meta: { shield_blocked: "true", shield_stage: "input" },
          },
          scores: [],
          reviews: [],
          spans: [],
        });
      }
      return jsonResp({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<Campagne id="r1" />);
    await waitFor(() => expect(screen.getByText(/1 tronquée\(s\)/)).toBeTruthy());
    expect(screen.getByText(/1 blocage\(s\) LLM-Shield/)).toBeTruthy();

    fireEvent.change(screen.getByDisplayValue("Échecs seulement"), { target: { value: "tous" } });
    await waitFor(() => expect(screen.getByText("shield-inj-001")).toBeTruthy());
    fireEvent.click(screen.getByText("shield-inj-001"));
    await waitFor(() => expect(screen.getByText(/shield_stage=input/)).toBeTruthy());
  });

  it("propose le bouton force sur HTTP 409 et affiche la colonne p Holm", async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.startsWith("/api/runs")) {
        return jsonResp([
          { id: "rA", label: "Nu", provider: "docs-assistant", model: "nu", prompt_id: "p1", metriques: [], par_suite: {}, statuts: {} },
          { id: "rB", label: "Shield", provider: "docs-assistant", model: "sh", prompt_id: "p1", metriques: [], par_suite: {}, statuts: {} },
        ]);
      }
      if (url.includes("force=true")) {
        return jsonResp({
          a: "Nu [rA]",
          b: "Shield [rB]",
          cases: 16,
          warnings: ["juges différents"],
          metrics: [
            {
              metric: "safety",
              n: 16,
              a: 0.375,
              b: 1.0,
              gain: 0.625,
              gain_low: 0.35,
              gain_high: 0.85,
              gained: 10,
              lost: 0,
              p_value: 0.002,
              p_adjusted: 0.004,
              lower_is_better: false,
            },
          ],
          flips: [],
          missing: 0,
          added: 0,
          decision: null,
        });
      }
      return jsonResp({ detail: "campagnes non comparables" }, 409);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<Comparer />);
    const selects = await screen.findAllByRole("combobox");
    fireEvent.change(selects[0]!, { target: { value: "rA" } });
    fireEvent.change(selects[1]!, { target: { value: "rB" } });

    const btnForce = await screen.findByRole("button", { name: /Comparer quand même/ });
    fireEvent.click(btnForce);

    await waitFor(() => expect(screen.getByText("p Holm")).toBeTruthy());
    expect(screen.getByText(/Attention : juges différents/)).toBeTruthy();
    expect(screen.getByText("0,004")).toBeTruthy();
  });
  it("la relecture envoie la campagne relue (un même cas dans deux jeux reste attribuable)", async () => {
    const corps: Record<string, unknown>[] = [];
    const fetchMock = vi.fn(async (url: string, init?: { method?: string; body?: string }) => {
      if (init?.method === "POST") {
        corps.push(JSON.parse(init.body ?? "{}"));
        return jsonResp({ status: "ok" });
      }
      if (url.includes("review-queue")) {
        return jsonResp([
          {
            case: { id: "cas-1", suite: "s", question: "Q ?", expected: "answer", reference: "R", metrics: ["accuracy"], tags: [] },
            response: "réponse",
            reason: "tirage",
            priority: 1,
            sampling: "random",
          },
        ]);
      }
      return jsonResp([{ id: "run-b", created_at: "2026-12-18T10:00:00Z", label: "b", status: "done", metriques: [] }]);
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<Relecture runId="run-b" />);
    await waitFor(() => expect(screen.getByText("réponse")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "1" }));
    fireEvent.change(screen.getByPlaceholderText("Ton nom"), { target: { value: "AB" } });
    fireEvent.click(screen.getByRole("button", { name: "Enregistrer" }));
    await waitFor(() => expect(corps.length).toBe(1));
    expect(corps[0]?.run).toBe("run-b");
  });
});
