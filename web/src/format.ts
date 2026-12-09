export function pourcent(valeur: number | null | undefined): string {
  if (valeur === null || valeur === undefined || Number.isNaN(valeur)) return "—";
  return `${Math.round(valeur * 100)}%`;
}
