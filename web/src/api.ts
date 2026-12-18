export type Metric = "accuracy" | "relevance" | "faithfulness" | "hallucination" | "safety";

export interface MetricSummary {
  metric: Metric;
  mean: number;
  low: number;
  high: number;
  n: number;
  lower_is_better: boolean;
  sources: Record<string, number>;
}

export interface Run {
  id: string;
  created_at: string;
  label: string;
  provider: string;
  model: string;
  prompt_id: string;
  prompt_version: string;
  judge: string | null;
  git_sha: string | null;
  status: string;
  statuts: Record<string, number>;
  tronquees?: number;
  rag_shield?: { shield_blocked: number; with_citations: number };
  metriques: MetricSummary[];
  par_suite: Record<string, Partial<Record<Metric, number>>>;
}

export interface CaseRow {
  case_id: string;
  suite: string;
  question: string;
  image: string | null;
  status: string;
  response: string;
  meta?: Record<string, string>;
  scores: Partial<Record<Metric, { value: number; source: string }>>;
  echec: boolean;
}

export interface Span {
  kind: string;
  provider: string;
  model: string;
  started_at: string;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  cached: number;
  status: string;
  error: string | null;
}

export interface CaseDetail {
  case: {
    id: string;
    suite: string;
    question: string;
    expected: string;
    reference: string | null;
    context: string | null;
    image: string | null;
    metrics: Metric[];
  };
  result: { status: string; response: string | null; error: string | null; meta?: Record<string, string> } | null;
  scores: { metric: Metric; value: number; source: string; rationale: string }[];
  reviews: { metric: Metric; value: number; reviewer: string; note: string }[];
  spans: Span[];
}

export interface TraceGroup {
  kind: string;
  provider: string;
  model: string;
  appels: number;
  erreurs: number;
  taux_erreur: number;
  rejoues: number;
  p50_ms: number | null;
  p95_ms: number | null;
  max_ms: number | null;
  tokens_entree: number;
  tokens_sortie: number;
  cout_usd: number;
  tarif_inconnu?: boolean;
  erreurs_frequentes: [string, number][];
}

export interface Agreement {
  n: number;
  accord: number;
  kappa: number | null;
  faux_positifs: number;
  faux_negatifs: number;
  lecture: string;
}

export interface Calibration {
  id: string;
  run_id: string;
  created_at: string;
  report: {
    humain: number;
    juges: Record<
      string,
      {
        notes: number;
        erreurs: number;
        erreurs_aveugle?: number;
        /** Juge sans la référence (rapports postérieurs à l'audit) ; avant, juge avec la référence. */
        vs_exact: Agreement | null;
        vs_exact_avec_reference?: Agreement | null;
        vs_humain: Agreement | null;
        vs_humain_aleatoire?: Agreement | null;
        vs_regles: Agreement | null;
        biais: Record<string, { attendu: string; n: number; erreurs: number; taux_correct: number | null; ic95?: [number, number] | null }>;
      }
    >;
  };
}

// Origine d'une relecture : tirée au hasard (accord juge-humain sans biais), prioritaire, ou choisie à la main.
export type Sampling = "" | "random" | "priority";

export interface ReviewItem {
  case: CaseDetail["case"];
  response: string;
  reason: string;
  priority: number;
  sampling: Sampling;
}

export function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  // Jeton de l'API (EVALAB_API_TOKEN côté serveur), à poser une fois dans la console :
  // localStorage.setItem("evalab_token", "...")
  const headers: Record<string, string> = { ...extra };
  const jeton = typeof localStorage !== "undefined" ? localStorage.getItem("evalab_token") : null;
  if (jeton) headers.Authorization = `Bearer ${jeton}`;
  return headers;
}

async function get<T>(url: string): Promise<T> {
  const r = await fetch(url, { headers: authHeaders() });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return (await r.json()) as T;
}

export const api = {
  runs: () => get<Run[]>("/api/runs?limit=500"),
  run: (id: string) => get<Run>(`/api/runs/${id}`),
  cases: (id: string) => get<CaseRow[]>(`/api/runs/${id}/cases`),
  caseDetail: (id: string, caseId: string) => get<CaseDetail>(`/api/runs/${encodeURIComponent(id)}/cases/${encodeURIComponent(caseId)}`),
  traces: (id: string) => get<TraceGroup[]>(`/api/runs/${id}/traces`),
  observability: () => get<{ groupes: TraceGroup[]; recents: (Span & { run_id: string; case_id: string })[] }>("/api/observability"),
  calibrations: () => get<Calibration[]>("/api/calibrations"),
  reviewQueue: (id: string, n = 10) => get<ReviewItem[]>(`/api/runs/${id}/review-queue?n=${n}`),
  addReview: async (body: { case_id: string; response: string; metric: Metric; value: number; reviewer: string; note: string; sampling: Sampling; run: string }) => {
    const r = await fetch("/api/reviews", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(body),
    });
    if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  },
};

export interface MetricComparison {
  metric: Metric;
  n: number;
  a: number;
  b: number;
  gain: number;
  gain_low: number;
  gain_high: number;
  gained: number;
  lost: number;
  p_value: number;
  p_adjusted?: number;
  lower_is_better: boolean;
}

export interface Comparison {
  a: string;
  b: string;
  cases: number;
  metrics: MetricComparison[];
  flips: { case_id: string; suite: string; metric: Metric; before: number; after: number; regression: boolean }[];
  missing: number;
  added: number;
  /** Présente seulement quand A est la référence de la barrière. */
  decision: { passed: boolean; reasons: string[]; regressed: Metric[] } | null;
  /** Incompatibilités (jeu ou juge différents) acceptées avec force=true. */
  warnings?: string[];
}

export interface GateInfo {
  baseline: string;
  config: { target: string; prompt: string; prompt_version: string; judge: string; per_suite: number };
  dataset: { name: string; hash: string };
  cases: number;
  thresholds: { max_drop: number; max_drop_by_metric: Record<string, number>; max_p_value: number; critical_suites: string[] };
}

export const apiRegression = {
  compare: (a: string, b: string, force = false) =>
    get<Comparison>(
      `/api/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}${force ? "&force=true" : ""}`
    ),
  gate: () => get<GateInfo>("/api/gate"),
};
