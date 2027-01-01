import { useId, type ReactNode } from "react";
import type { Verification } from "../../lab/experiment";
import type { Step } from "../../lab/runtime";
import { METHOD_NAMES, stepText, type Ranking } from "../../lab/words";

export function Stage({ number, title, children, locked }: { number: number; title: string; children: ReactNode; locked?: string }) {
  return (
    <section className={locked ? "stage locked" : "stage"} aria-labelledby={`stage-${number}`}>
      <h2 id={`stage-${number}`}><span className="step">{number}</span> {title}</h2>
      {locked ? <p className="small">{locked}</p> : children}
    </section>
  );
}

export function Working({ step, onStop }: { step: Step | null; onStop: () => void }) {
  return (
    <div className="working" role="status">
      <p>{step ? stepText(step) : "Starting"}</p>
      <progress aria-label="Progress" {...(step?.total ? { value: step.done, max: step.total } : {})} />
      <button onClick={onStop}>Stop</button>
    </div>
  );
}

/** A term with its explanation one tap or key press away; hover alone would exclude touch. */
export function Hint({ term, children }: { term: string; children: ReactNode }) {
  return <details className="hint"><summary>{term}</summary><p>{children}</p></details>;
}

/** Predicted against measured change of the error, one dot per retrained record. */
export function Agreement(found: { records: NonNullable<Verification["records"]>; agreement: NonNullable<Verification["agreement"]> }) {
  const title = useId();
  const values = found.records.flatMap((r) => [r.predicted, r.actual]);
  const low = Math.min(0, ...values), high = Math.max(0, ...values);
  const pad = (high - low || 1) * 0.06;
  const size = 320, edge = 44;
  const at = (v: number) => ((v - low + pad) / (high - low + 2 * pad)) * (size - edge);
  const x = (v: number) => edge + at(v), y = (v: number) => size - edge - at(v);
  const tick = (v: number) => v.toPrecision(2);
  return (
    <figure className="agreement">
      <svg viewBox={`0 0 ${size} ${size}`} role="img" aria-labelledby={title}>
        <title id={title}>
          {`Predicted and measured change for ${found.records.length} records. Correlation ${found.agreement.pearson?.toFixed(2) ?? "undefined"}.`}
        </title>
        <line className="axis" x1={x(low)} x2={size} y1={y(0)} y2={y(0)} />
        <line className="axis" x1={x(0)} x2={x(0)} y1={0} y2={y(low)} />
        <line className="equal" x1={x(low)} y1={y(low)} x2={x(high)} y2={y(high)} />
        {found.records.map((r) => (
          <g key={r.id}>
            <title>{`${r.id}: predicted ${r.predicted.toPrecision(3)}, measured ${r.actual.toPrecision(3)}`}</title>
            <circle cx={x(r.predicted)} cy={y(r.actual)} r="12" fill="transparent" />
            <circle className="dot" cx={x(r.predicted)} cy={y(r.actual)} r="4.5" />
          </g>
        ))}
        <text x={x(low)} y={size - 24}>{tick(low)}</text>
        <text x={size} y={size - 24} textAnchor="end">{tick(high)}</text>
        <text x={(edge + size) / 2} y={size - 6} textAnchor="middle">predicted change</text>
        <text x={edge - 6} y={y(low)} textAnchor="end">{tick(low)}</text>
        <text x={edge - 6} y={y(high) + 4} textAnchor="end">{tick(high)}</text>
        <text transform={`translate(12 ${(size - edge) / 2}) rotate(-90)`} textAnchor="middle">measured change</text>
      </svg>
      <figcaption>
        Each dot is one record: the model was retrained without it. Dots on the line mean the prediction was exact.
        Correlation {found.agreement.pearson?.toFixed(2) ?? "undefined"}, by rank {found.agreement.spearman?.toFixed(2) ?? "undefined"}.
      </figcaption>
      <details>
        <summary>Show as a table</summary>
        <div className="scroll tall" tabIndex={0} role="region" aria-label="Predicted and measured changes">
          <table>
            <thead><tr><th scope="col">Record</th><th scope="col">Predicted</th><th scope="col">Measured</th></tr></thead>
            <tbody>{found.records.map((r) => <tr key={r.id}><td>{r.id}</td><td>{r.predicted.toPrecision(3)}</td><td>{r.actual.toPrecision(3)}</td></tr>)}</tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}

/** What removing each method's first records does to the error, after real retraining. */
export function Removal({ found }: { found: Verification }) {
  const rows = (Object.entries(found.removing_top) as [Ranking, number][]).sort((a, b) => a[1] - b[1]);
  const widest = Math.max(...rows.map(([, v]) => Math.abs(v)), 1e-12);
  return (
    <div>
      <table className="chart">
        <caption>
          Drop of the error after retraining without the first {found.group_size} records of each ranking. Longer is better.
        </caption>
        <tbody>
          {rows.map(([method, change]) => (
            <tr key={method} className={method === "influence" ? "focus" : undefined}>
              <th scope="row">{METHOD_NAMES[method]}</th>
              <td><span className="track"><span className="fill" style={{ width: `${Math.max(0, -change / widest) * 100}%` }} /></span></td>
              <td className="number">{change < 0 ? (-change).toFixed(3) : `worse by ${change.toFixed(3)}`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function download(name: string, value: unknown) {
  const url = URL.createObjectURL(value instanceof Blob ? value : new Blob([JSON.stringify(value, null, 1)], { type: "application/json" }));
  const link = Object.assign(document.createElement("a"), { href: url, download: name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
