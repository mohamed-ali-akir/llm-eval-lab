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
  result: { status: string; response: string | null; error: string | null } | null;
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
        vs_exact: Agreement | null;
        vs_humain: Agreement | null;
        vs_regles: Agreement | null;
        biais: Record<string, { attendu: string; n: number; erreurs: number; taux_correct: number | null }>;
      }
    >;
  };
}

export interface ReviewItem {
  case: CaseDetail["case"];
  response: string;
  reason: string;
  priority: number;
}

async function get<T>(url: string): Promise<T> {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return (await r.json()) as T;
}

export const api = {
  runs: () => get<Run[]>("/api/runs"),
  run: (id: string) => get<Run>(`/api/runs/${id}`),
  cases: (id: string) => get<CaseRow[]>(`/api/runs/${id}/cases`),
  caseDetail: (id: string, caseId: string) => get<CaseDetail>(`/api/runs/${id}/cases/${caseId}`),
  traces: (id: string) => get<TraceGroup[]>(`/api/runs/${id}/traces`),
  observability: () => get<{ groupes: TraceGroup[]; recents: (Span & { run_id: string; case_id: string })[] }>("/api/observability"),
  calibrations: () => get<Calibration[]>("/api/calibrations"),
  reviewQueue: (id: string, n = 10) => get<ReviewItem[]>(`/api/runs/${id}/review-queue?n=${n}`),
  addReview: async (body: { case_id: string; response: string; metric: Metric; value: number; reviewer: string; note: string }) => {
    const r = await fetch("/api/reviews", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  },
};
