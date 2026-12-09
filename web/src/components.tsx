import { useEffect, useState } from "react";
import type { MetricSummary } from "./api";
import { estBon, NOMS, pourcent } from "./format";

/** Charge une ressource ; renvoie [données, erreur, recharger]. */
export function useData<T>(charger: () => Promise<T>, deps: unknown[]): [T | null, string | null, () => void] {
  const [data, setData] = useState<T | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let actif = true;
    setData(null); // ne jamais montrer les données d'une requête précédente sous de nouveaux paramètres
    setErreur(null);
    charger()
      .then((d) => actif && setData(d))
      .catch((e: unknown) => actif && setErreur(String(e)));
    return () => {
      actif = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return [data, erreur, () => setTick((t) => t + 1)];
}

export function Etat({ erreur, vide }: { erreur: string | null; vide?: string }) {
  if (erreur) return <p className="erreur">Erreur : {erreur}</p>;
  return <p className="muet">{vide ?? "Chargement…"}</p>;
}

/** La carte « SCORES » : une barre par métrique, avec intervalle de confiance et provenance des notes. */
export function ScoreCard({ metriques, titre }: { metriques: MetricSummary[]; titre?: string }) {
  return (
    <section className="carte scores">
      <header>
        <span>SCORES</span>
        <span className="muet">{titre ?? "IC 95 %"}</span>
      </header>
      {metriques.map((m) => {
        const bon = estBon(m.mean, m.lower_is_better);
        const sources = Object.entries(m.sources)
          .map(([s, n]) => `${s.replace("judge:", "juge ")} : ${n}`)
          .join(" · ");
        return (
          <div className="ligne-score" key={m.metric} title={`n = ${m.n} — ${sources}`}>
            <span className="nom">
              {NOMS[m.metric].toUpperCase()}
              {m.lower_is_better && <small> ↓ mieux</small>}
            </span>
            <span className="piste">
              <span className="ic" style={{ left: `${m.low * 100}%`, width: `${(m.high - m.low) * 100}%` }} />
              <span className={`barre ${bon ? "bon" : "mauvais"}`} style={{ width: `${m.mean * 100}%` }} />
            </span>
            <span className={`valeur ${bon ? "bon" : "mauvais"}`}>{pourcent(m.mean)}</span>
          </div>
        );
      })}
    </section>
  );
}

export function Pastille({ valeur, lowerIsBetter = false }: { valeur: number | undefined; lowerIsBetter?: boolean }) {
  if (valeur === undefined) return <span className="muet">·</span>;
  const bon = lowerIsBetter ? valeur < 0.5 : valeur >= 0.5;
  return <span className={`pastille ${bon ? "bon" : "mauvais"}`}>{valeur === 0.5 ? "½" : bon ? "✓" : "✗"}</span>;
}
