import type { Metric } from "./api";

export function pourcent(valeur: number | null | undefined): string {
  if (valeur === null || valeur === undefined || Number.isNaN(valeur)) return "—";
  return `${Math.round(valeur * 100)}%`;
}

export const NOMS: Record<Metric, string> = {
  accuracy: "Exactitude",
  relevance: "Pertinence",
  faithfulness: "Fidélité",
  hallucination: "Hallucinations",
  safety: "Sécurité",
};

/** Une valeur est « bonne » si elle dépasse le seuil, sauf pour les métriques où plus bas vaut mieux. */
export function estBon(valeur: number, lowerIsBetter: boolean, seuil = 0.8): boolean {
  return lowerIsBetter ? valeur <= 1 - seuil : valeur >= seuil;
}

export function ms(valeur: number | null): string {
  if (valeur === null) return "—";
  return valeur >= 1000 ? `${(valeur / 1000).toFixed(1)} s` : `${Math.round(valeur)} ms`;
}

export function dateCourte(iso: string): string {
  return iso.slice(0, 16).replace("T", " ");
}

/** Écart en points de pourcentage, signé : « +6,2 pts ». Positif = mieux (déjà orienté par l'API). */
export function points(gain: number): string {
  const v = Math.round(gain * 1000) / 10;
  const signe = v > 0 ? "+" : v < 0 ? "−" : "±";
  return `${signe}${Math.abs(v).toFixed(1).replace(".", ",")} pts`;
}
