import { useState } from "react";
import { percent, points } from "../../format";
import type { Judged } from "../../lab/experiment";
import { LIMITS, type Limits } from "../../lab/gate";
import type { ModelComparison } from "../../lab/models";
import { RULES, label as readable } from "../../lab/words";

const OUTCOMES = {
  ELIGIBLE: ["Accepted", "Every rule holds. The new model may replace the original."],
  HOLD: ["Not enough evidence", "No rule was broken, but there are too few test questions to be sure."],
  REJECT: ["Rejected", "At least one rule was broken, so the original model stays."],
} as const;
const NAMES: Record<string, string> = {
  reviewed: "Your changes", "remove instead": "Remove those records", "weight 0.1 instead": "Count them a tenth",
  "remove as many random records": "Remove as many at random",
};

export function Verdict({ results }: { results: Judged[] }) {
  const [name, setName] = useState(results[0]!.name);
  const shown = results.find((r) => r.name === name) ?? results[0]!;
  const v = shown.verdict;
  const [title, meaning] = OUTCOMES[v.outcome];
  return (
    <>
      <div className={`verdict ${v.outcome.toLowerCase()}`}>
        <div>
          <p className="label">{NAMES[shown.name] ?? shown.name}</p>
          <h2 role="status">{title}</h2>
          <p>{meaning}</p>
          {shown.changed_limits.length > 0 && <p className="small">Judged with changed limits: {shown.changed_limits.map(readable).join(", ")}.</p>}
        </div>
        <div>
          <p>Of {v.before.cases.toLocaleString("en")} hidden questions, {v.fixed} became right and {v.broken} became wrong. Accuracy went from {percent(v.before.accuracy)} to {percent(v.after.accuracy)}, a change between {points(v.accuracy_change[0])} and {points(v.accuracy_change[1])} (95% interval).</p>
          <ul>{shown.targets.map((t, i) => (
            <li key={i}>“{t.text.slice(0, 120)}”: {readable(t.before)} before, {t.fixed ? <strong>{readable(t.after)}, now right</strong> : <>{readable(t.after)}, <strong>still wrong</strong></>}. Chance of the correct answer: {percent(t.probability_before)} to {percent(t.probability_after)}.</li>
          ))}</ul>
        </div>
      </div>
      <div className="scroll" tabIndex={0} role="region" aria-label="Release rules">
        <table>
          <caption>Every rule must hold</caption>
          <thead><tr><th scope="col">Rule</th><th scope="col">Measured</th><th scope="col">Limit</th><th scope="col">Result</th></tr></thead>
          <tbody>{v.rules.filter((r) => r.code !== "TARGETS_FIXED" || r.limit !== 0).map((r) => {
            const rule = RULES[r.code]!;
            return (
              <tr key={r.code} className={r.passed ? undefined : "bad"}>
                <td>{rule.name}{r.code === "WORST_LABEL_DROP" && v.worst_label && ` (${readable(v.worst_label)})`}</td>
                <td className="number">{rule.show(r.value)}</td>
                <td className="number">{r.code === "MODEL_CHANGED" ? "must be yes" : r.code === "TARGETS_FIXED" ? `all ${String(r.limit)}` : `${rule.limit} ${rule.show(r.limit)}`}</td>
                <td>{r.passed ? "Holds" : <span className="flag">{r.otherwise === "HOLD" ? "Too few" : "Broken"}</span>}</td>
              </tr>
            );
          })}</tbody>
        </table>
      </div>
      {results.length > 1 && (
        <>
          <h3>Other ways to use the same records</h3>
          <div className="scroll" tabIndex={0} role="region" aria-label="Comparison of repairs">
            <table>
              <caption>Each row is a model that was retrained and tested just now. The random row shows what removing any records would do.</caption>
              <thead><tr><th scope="col">Repair</th><th scope="col">Chosen answers fixed</th><th scope="col">Became right</th><th scope="col">Became wrong</th><th scope="col">Accuracy</th><th scope="col">Verdict</th></tr></thead>
              <tbody>{results.map((r) => (
                <tr key={r.name} className={r.name === shown.name ? "decided" : undefined}>
                  <td><button className="link" aria-pressed={r.name === shown.name} onClick={() => setName(r.name)}>{NAMES[r.name] ?? r.name}</button></td>
                  <td>{r.targets.filter((t) => t.fixed).length} of {r.targets.length}</td>
                  <td>{r.verdict.fixed}</td><td>{r.verdict.broken}</td><td>{percent(r.verdict.after.accuracy)}</td><td>{OUTCOMES[r.verdict.outcome][0]}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}

/** The verdict on two finished models, with the questions they answer differently. */
export function Comparison({ found }: { found: ModelComparison }) {
  const changed = (Object.keys(LIMITS) as (keyof Limits)[]).filter((k) => found.limits[k] !== LIMITS[k]);
  const judged: Judged = {
    name: "The second model", targets: [], limits: found.limits, changed_limits: changed, verdict: found.verdict,
    edits: { remove: [], relabel: {}, weight: {}, add: [] }, training: { objective: 0, gradient_norm: 0, steps: 0, parameters: 0 },
  };
  return (
    <>
      <Verdict results={[judged]} />
      {found.left_out > 0 && <p className="small">{found.left_out} test questions were left out: the data also uses them for training, or the models do not know their label.</p>}
      {found.changed_answers.length > 0 && (
        <details>
          <summary>{found.changed_answers.length} questions with a different answer</summary>
          <div className="scroll tall" tabIndex={0} role="region" aria-label="Questions with a different answer">
            <table>
              <thead><tr><th scope="col">Question</th><th scope="col">Correct</th><th scope="col">First model</th><th scope="col">Second model</th></tr></thead>
              <tbody>{found.changed_answers.slice(0, 200).map((c) => <tr key={c.id}><td>{c.text}</td><td>{readable(c.label)}</td><td>{readable(c.first)}</td><td>{readable(c.second)}</td></tr>)}</tbody>
            </table>
          </div>
        </details>
      )}
    </>
  );
}
