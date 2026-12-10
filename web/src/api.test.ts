import { afterEach, describe, expect, it, vi } from "vitest";
import { api, apiRegression, authHeaders } from "./api";

describe("api client & authHeaders", () => {
  const store = new Map<string, string>();
  const fakeStorage = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => store.set(k, v),
    removeItem: (k: string) => store.delete(k),
  };

  afterEach(() => {
    store.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("n'ajoute pas Authorization sans jeton et ajoute Bearer avec jeton", () => {
    vi.stubGlobal("localStorage", fakeStorage);
    expect(authHeaders({ "Content-Type": "application/json" })).toEqual({ "Content-Type": "application/json" });
    fakeStorage.setItem("evalab_token", "mon-jeton");
    expect(authHeaders({ "Content-Type": "application/json" })).toEqual({
      "Content-Type": "application/json",
      Authorization: "Bearer mon-jeton",
    });
  });

  it("envoie le jeton sur les lectures et les écritures et propage les erreurs HTTP", async () => {
    vi.stubGlobal("localStorage", fakeStorage);
    fakeStorage.setItem("evalab_token", "secret-123");
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [],
    });
    vi.stubGlobal("fetch", fetchMock);

    await api.runs();
    expect(fetchMock).toHaveBeenCalledWith("/api/runs?limit=500", {
      headers: { Authorization: "Bearer secret-123" },
    });

    await apiRegression.compare("run a", "run/b", true);
    expect(fetchMock).toHaveBeenLastCalledWith("/api/compare?a=run%20a&b=run%2Fb&force=true", {
      headers: { Authorization: "Bearer secret-123" },
    });

    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 401,
      text: async () => "jeton invalide",
    });
    await expect(api.runs()).rejects.toThrow("401 jeton invalide");
  });
});
