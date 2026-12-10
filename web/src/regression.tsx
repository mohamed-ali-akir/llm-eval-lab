import { useState } from "react";
import { api, apiRegression, type Comparison, type Metric } from "./api";
import { Etat, useData } from "./components";
import { NOMS, points, pourcent } from "./format";

const REFERENCE = "reference";

function TableComparaison({ cmp }: { cmp: Comparison }) {
  return (
    <>
      <p className="muet">
        A = {cmp.a} → B = {cmp.b} · {cmp.cases} cas communs
        {cmp.missing > 0 && <> · <b className="mauvais">{cmp.missing} note(s) de A absentes de B</b></>}
      </p>
      {cmp.warnings && cmp.warnings.length > 0 && (
        <p className="mauvais">Attention : {cmp.warnings.join(" ; ")}</p>
      )}
      <table>
        <thead>
          <tr>
            <th>Métrique</th>
            <th className="nombre">n</th>
            <th className="nombre">A</th>
            <th className="nombre">B</th>
            <th className="nombre">Gain</th>
            <th>IC 95 % du gain</th>
            <th className="nombre">réussi → raté</th>
            <th className="nombre">raté → réussi</th>
            <th className="nombre">p McNemar</th>
            <th className="nombre">p Holm</th>
          </tr>
        </thead>
        <tbody>
          {cmp.metrics.map((m) => (
            <tr key={m.metric} className={cmp.decision?.regressed.includes(m.metric) ? "regression" : ""}>
              <td>
                {NOMS[m.metric]} {m.lower_is_better && <small className="muet">(plus bas = mieux)</small>}
              </td>
              <td className="nombre">{m.n}</td>
              <td className="nombre">{pourcent(m.a)}</td>
              <td className="nombre">{pourcent(m.b)}</td>
              <td className={`nombre ${m.gain < 0 ? "mauvais" : m.gain > 0 ? "bon" : ""}`}>{points(m.gain)}</td>
              <td className="ic">
                [{points(m.gain_low)} ; {points(m.gain_high)}]
              </td>
              <td className="nombre">{m.lost}</td>
              <td className="nombre">{m.gained}</td>
              <td className="nombre">{m.p_value < 0.001 ? "< 0,001" : m.p_value.toFixed(3).replace(".", ",")}</td>
              <td className="nombre">
                {(m.p_adjusted ?? m.p_value) < 0.001
                  ? "< 0,001"
                  : (m.p_adjusted ?? m.p_value).toFixed(3).replace(".", ",")}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muet">
        Gain en points, positif = mieux. Une baisse ne compte comme régression que si elle dépasse le seuil
        <i> et</i> qu'elle est significative (McNemar ou intervalle entièrement négatif).
      </p>
      {cmp.flips.length > 0 && (
        <>
          <h3>Cas qui changent de verdict ({cmp.flips.length})</h3>
          <table>
            <thead>
              <tr>
                <th>Cas</th>
                <th>Suite</th>
                <th>Métrique</th>
                <th className="nombre">A</th>
                <th className="nombre">B</th>
                <th>Sens</th>
              </tr>
            </thead>
            <tbody>
              {cmp.flips.map((f) => (
                <tr key={`${f.case_id}-${f.metric}`}>
                  <td>{f.case_id}</td>
                  <td>{f.suite}</td>
                  <td>{NOMS[f.metric]}</td>
                  <td className="nombre">{f.before}</td>
                  <td className="nombre">{f.after}</td>
                  <td className={f.regression ? "mauvais" : "bon"}>{f.regression ? "réussi → raté" : "raté → réussi"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}

function Verdict({ cmp }: { cmp: Comparison }) {
  if (!cmp.decision) return null;
  return (
    <div className={`verdict ${cmp.decision.passed ? "ok" : "ko"}`}>
      <b>{cmp.decision.passed ? "Barrière : OK, aucune régression au-delà des seuils" : "Barrière : RÉGRESSION"}</b>
      {cmp.decision.reasons.length > 0 && (
        <ul>
          {cmp.decision.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ChoixCampagne({ valeur, changer, avecReference }: { valeur: string; changer: (v: string) => void; avecReference?: boolean }) {
  const [runs] = useData(api.runs, []);
  return (
    <select value={valeur} onChange={(e) => changer(e.target.value)}>
      <option value="">— choisir —</option>
      {avecReference && <option value={REFERENCE}>Référence de la barrière (baselines/)</option>}
      {runs?.map((r) => (
        <option key={r.id} value={r.id}>
          {r.label || r.id} · {r.provider}:{r.model} · {r.prompt_id}
        </option>
      ))}
    </select>
  );
}

function Resultat({ a, b }: { a: string; b: string }) {
  const [force, setForce] = useState(false);
  const [cmp, erreur] = useData(() => apiRegression.compare(a, b, force), [a, b, force]);
  if (!cmp) {
    const est409 = erreur?.includes("409") && a !== REFERENCE && !force;
    return (
      <>
        <Etat erreur={erreur} />
        {est409 && <button onClick={() => setForce(true)}>Comparer quand même (force)</button>}
      </>
    );
  }
  return (
    <>
      <Verdict cmp={cmp} />
      <TableComparaison cmp={cmp} />
    </>
  );
}

export function Comparer() {
  const [a, setA] = useState("");
  const [b, setB] = useState("");
  return (
    <>
      <h2>Comparer deux campagnes</h2>
      <p className="muet">
        Comparaison appariée sur les cas communs : même question, deux réponses. On mesure le gain moyen avec un
        intervalle bootstrap et on compte les cas qui basculent.
      </p>
      <div className="choix">
        <label>
          A (référence) <ChoixCampagne valeur={a} changer={setA} avecReference />
        </label>
        <label>
          B (candidate) <ChoixCampagne valeur={b} changer={setB} />
        </label>
      </div>
      {a && b ? <Resultat a={a} b={b} /> : <Etat erreur={null} vide="Choisis deux campagnes." />}
    </>
  );
}

export function Regressions() {
  const [gate, erreur] = useData(apiRegression.gate, []);
  const [b, setB] = useState("");
  if (!gate) return <Etat erreur={erreur} />;
  const t = gate.thresholds;
  return (
    <>
      <h2>Barrière de régression</h2>
      <div className="carte">
        <div>
          Référence <b>{gate.baseline}</b> : {gate.config.target} + {gate.config.prompt}{" "}
          <small className="muet">{gate.config.prompt_version}</small>, {gate.cases} cas, juge{" "}
          {gate.config.judge.replace("judge:", "").split("@")[0]}
        </div>
        <div className="muet">
          Jeu de données {gate.dataset.name} ({gate.dataset.hash.slice(0, 12)}) · baisse tolérée {pourcent(t.max_drop)}
          {Object.entries(t.max_drop_by_metric).map(([m, v]) => (
            <span key={m}>
              {" "}({NOMS[m as Metric] ?? m} : {pourcent(v)})
            </span>
          ))} · p
          max {t.max_p_value} · suites critiques (aucune bascule tolérée) : {t.critical_suites.join(", ") || "aucune"}
        </div>
        <div className="muet">
          En CI : <code>evalab gate --cache replay</code> rejoue les cassettes et renvoie 0 (OK), 1 (régression) ou 2
          (impossible de conclure).
        </div>
      </div>
      <label className="choix">
        Campagne à confronter à la référence <ChoixCampagne valeur={b} changer={setB} />
      </label>
      {b ? <Resultat a={REFERENCE} b={b} /> : <Etat erreur={null} vide="Choisis une campagne." />}
    </>
  );
}
