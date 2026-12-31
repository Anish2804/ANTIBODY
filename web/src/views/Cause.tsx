import { useState } from "react";
import { fields, mean, passage, percent, SELECTOR_NAMES } from "../format";
import type { Evidence, Selector, ShownRecord } from "../types";

const ORDERS = { gradient: "Gradient", bm25: "Keywords", dense: "Embeddings" } as const;
type Order = keyof typeof ORDERS;
const DEPTHS = [1, 5, 10, 20];

function Harm({ values, scale }: { values: number[]; scale: number }) {
  const total = values.reduce((a, b) => a + b, 0);
  const width = (Math.abs(total) / scale) * 50;
  return (
    <svg className="harm" viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true">
      <rect x={total >= 0 ? 50 : 50 - width} y="2" width={width} height="6" className={total >= 0 ? "pushes" : "helps"} />
      <line x1="50" x2="50" y1="0" y2="10" />
    </svg>
  );
}

export function Cause({ evidence }: { evidence: Evidence }) {
  const { showcase, analysis, plan } = evidence;
  const [order, setOrder] = useState<Order>("gradient");
  const [depth, setDepth] = useState(10);
  const [onlyWrong, setOnlyWrong] = useState(false);

  const total = (r: ShownRecord) => r.harm_by_checkpoint.reduce((a, b) => a + b, 0);
  const scale = Math.max(...showcase.records.map((r) => Math.abs(total(r))));
  const rows = showcase.records
    .filter((r) => r.rank[order] <= 12 && (!onlyWrong || !r.label_correct))
    .sort((a, b) => a.rank[order] - b.rank[order]);

  const selectors = (Object.keys(analysis.ranking_by_seed) as Selector[])
    .map((name) => ({ name, value: mean(analysis.ranking_by_seed[name][`precision@${depth}`]!) }))
    .sort((a, b) => b.value - a.value);

  return (
    <>
      <p className="lead">
        Each of the {showcase.universe} training records is scored by how training on it would move
        the loss of the correct answer. A positive score means the record pushed the model away from it.
      </p>
      <p className="caveat">
        The example is the first failure in which only the unit was wrong, not the best-looking one.
        Averages over every incident are below.
      </p>
      <section>
        <div className="bar">
          <fieldset>
            <legend>Rank by</legend>
            {(Object.keys(ORDERS) as Order[]).map((key) => (
              <label key={key}>
                <input type="radio" name="order" checked={order === key} onChange={() => setOrder(key)} />
                {ORDERS[key]}
              </label>
            ))}
          </fieldset>
          <label>
            <input type="checkbox" checked={onlyWrong} onChange={(e) => setOnlyWrong(e.target.checked)} />
            Mislabelled records only
          </label>
        </div>
        <div className="scroll" tabIndex={0} role="region" aria-label="Ranked training records">
          <table className="records">
            <thead>
              <tr>
                <th scope="col">Rank</th>
                <th scope="col">Training text and its label</th>
                <th scope="col">Label check</th>
                <th scope="col">Harm score</th>
                <th scope="col">Other ranks</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td className="number rank">{r.rank[order]}</td>
                  <td>
                    {passage(r.prompt)[0]}
                    <span className="label">{fields(r.label).map(([k, v]) => `${k}: ${v}`).join(", ")}</span>
                  </td>
                  <td>{r.label_correct ? "Correct" : <span className="flag">Mislabelled</span>}</td>
                  <td className="number">
                    <Harm values={r.harm_by_checkpoint} scale={scale} />
                    {total(r).toPrecision(2)}
                  </td>
                  <td className="number small others">
                    {(Object.keys(ORDERS) as Order[]).filter((k) => k !== order).map((k) => (
                      <div key={k}>{ORDERS[k]} {r.rank[k]}</div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length === 0 && <p>No mislabelled record in the top 12 of this ranking.</p>}
        </div>
      </section>

      <section>
        <h2>Which ranking finds the bad records?</h2>
        <div className="bar">
          <label>
            Records inspected per incident{" "}
            <select value={depth} onChange={(e) => setDepth(Number(e.target.value))}>
              {DEPTHS.map((k) => <option key={k}>{k}</option>)}
            </select>
          </label>
        </div>
        <table className="chart">
          <caption>
            Share of the top {depth} that are planted faults of the matching kind, mean over{" "}
            {analysis.seeds.length} seeds
          </caption>
          <tbody>
            {selectors.map(({ name, value }) => (
              <tr key={name} className={name === "gradient" ? "focus" : undefined}
                title={analysis.ranking_by_seed[name][`precision@${depth}`]!.map((v, i) => `seed ${analysis.seeds[i]}: ${percent(v)}`).join("\n")}>
                <th scope="row">{SELECTOR_NAMES[name]}</th>
                <td><span className="track"><span className="fill" style={{ width: `${value * 100}%` }} /></span></td>
                <td className="number">{percent(value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <h2>What a review budget of {plan.review_budget} records buys</h2>
        <table className="chart">
          <caption>Mislabelled records corrected, of {analysis.planted} planted, mean over seeds</caption>
          <tbody>
            {(Object.keys(analysis.review_yield) as Selector[])
              .map((name) => ({ name, value: mean(analysis.review_yield[name].relabelled) }))
              .sort((a, b) => b.value - a.value)
              .map(({ name, value }) => (
                <tr key={name} className={name === "gradient" ? "focus" : undefined}
                  title={analysis.review_yield[name].relabelled.map((v, i) => `seed ${analysis.seeds[i]}: ${v}`).join("\n")}>
                  <th scope="row">{SELECTOR_NAMES[name]}</th>
                  <td><span className="track"><span className="fill" style={{ width: `${(value / plan.review_budget) * 100}%` }} /></span></td>
                  <td className="number">{value.toFixed(0)}</td>
                </tr>
              ))}
          </tbody>
        </table>
        <p className="caveat">
          A high score is a reason to inspect a record, not proof that it caused the answer. The
          evidence for cause is the retraining on the next page.
        </p>
      </section>
    </>
  );
}
