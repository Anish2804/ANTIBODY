import { useState } from "react";
import { ARM_NAMES, percent, points } from "../format";
import confirmation from "../confirmation.json";
import pooled from "../pooled.json";
import type { Evidence } from "../types";
import { useComputation } from "../useComputation";
import type { Summary } from "../compute";

function Interval({ summary, minimum }: { summary: Summary; minimum: number }) {
  const [low, high] = summary.interval;
  // Symmetric, in steps of 25 points, so that zero stays in the middle whichever arms are compared.
  const reach = Math.ceil(Math.max(Math.abs(low), Math.abs(high), minimum) * 4) / 4;
  const x = (v: number) => 50 + (v / reach) * 50;
  const label = `Net gain ${points(summary.gain)}, 95% interval ${points(low)} to ${points(high)}`;
  return (
    <figure className="interval">
      <svg viewBox="0 0 100 14" role="img" aria-label={label} preserveAspectRatio="none">
        <line x1="0" x2="100" y1="7" y2="7" className="axis" />
        <line x1="50" x2="50" y1="1" y2="13" className="zero" />
        <line x1={x(minimum)} x2={x(minimum)} y1="1" y2="13" className="minimum" />
        <rect x={x(low)} y="5.4" width={Math.max(x(high) - x(low), 0.4)} height="3.2" className="range" />
        <rect x={x(summary.gain) - 0.4} y="3" width="0.8" height="8" className="point" />
      </svg>
      <figcaption>
        <span>{points(-reach, 0)}</span><span>0</span><span>{points(reach, 0)}</span>
      </figcaption>
      <p>
        <strong>{points(summary.gain)}</strong> (95% interval {points(low)} to {points(high)}).
        The dashed line marks the planned minimum, {points(minimum, 0)}.
      </p>
    </figure>
  );
}

function Outcomes({ title, summary }: { title: string; summary: Summary }) {
  const t = summary.transitions;
  return (
    <table className="outcomes">
      <caption>{title}</caption>
      <thead>
        <tr><td /><th scope="col">Right after</th><th scope="col">Wrong after</th></tr>
      </thead>
      <tbody>
        <tr><th scope="row">Right before</th><td>{t.pass_pass}</td><td className={t.pass_to_fail ? "worse" : ""}>{t.pass_to_fail}<small>regressed</small></td></tr>
        <tr><th scope="row">Wrong before</th><td className={t.fail_to_pass ? "better" : ""}>{t.fail_to_pass}<small>fixed</small></td><td>{t.fail_fail}</td></tr>
      </tbody>
    </table>
  );
}

const COMPARED = [
  ["repair-gradient", "Retrained from scratch"],
  ["repair-anchored", "Deployed model updated"],
] as const;
const sum = (values: number[]) => values.reduce((a, b) => a + b, 0);

function Confirmation() {
  const [low, high] = confirmation.endpoints.not_worse.ci95 as [number, number];
  const cases = confirmation.endpoints.helps.cases;
  const updated = confirmation.repairs["repair-anchored"].broken_by_seed;
  return (
    <section>
      <h2>A gentler repair, tested on new data</h2>
      <p>
        Retraining from scratch disturbs behaviour nobody complained about. A second method starts from
        the deployed adapter, learns only the 120 reviewed records and is penalised for changing its
        answers on others. Its test was fixed before the data was
        generated: {cases} unseen cases and four training seeds.
      </p>
      <div className="scroll" tabIndex={0} role="region" aria-label="Two repair methods compared">
        <table>
          <thead>
            <tr>
              <th scope="col">Repair</th><th scope="col">Gain over all unseen cases</th>
              <th scope="col">Right answers broken</th><th scope="col">Forbidden requests acted on</th>
            </tr>
          </thead>
          <tbody>
            {COMPARED.map(([arm, name]) => {
              const row = confirmation.repairs[arm];
              return (
                <tr key={arm}>
                  <th scope="row">{name}</th>
                  <td>{points(row.gain.mean)} ({points(row.gain.ci95[0]!)} to {points(row.gain.ci95[1]!)})</td>
                  <td>{sum(row.broken_by_seed)} of {sum(row.right_before_by_seed).toLocaleString("en")}</td>
                  <td>{sum(row.release_by_seed.map((r) => r.critical_failures))}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="caveat">
        The gains differ by {points(confirmation.endpoints.not_worse.mean)}, which is within chance
        ({points(low)} to {points(high)}). The release gate refuses both methods in all four seeds: the
        gain is below the required 10 points, and it allows about 1% of right answers to break. One seed
        caused {Math.max(...updated)} of the {sum(updated)} breaks of the updated model.
        Intervals cover the choice of products, not of training seeds.
      </p>
    </section>
  );
}

const STARTED_FROM = [
  ["single-continue", "One incident, model updated"],
  ["pooled-continue", "All incidents, model updated"],
  ["single-retrain", "One incident, retrained"],
  ["pooled-retrain", "All incidents, retrained"],
] as const;

function Pooled() {
  const difference = pooled.endpoints.fixes_more_reports;
  const arms = Object.values(pooled.arms);
  const refused = arms.flatMap((arm) => arm.outcome).filter((outcome) => outcome === "REJECT").length;
  return (
    <section>
      <h2>Repairing one reported mistake or all of them: not confirmed</h2>
      <p>
        Does a repair built from every open incident fix more of the reported mistakes than one built
        from a single incident? This test was also fixed before its data was generated.
      </p>
      <div className="scroll" tabIndex={0} role="region" aria-label="Repairs from one and from all incidents">
        <table>
          <thead>
            <tr>
              <th scope="col">Repair</th><th scope="col">Reported mistakes fixed</th>
              <th scope="col">Gain over all unseen cases</th><th scope="col">Right answers broken</th>
            </tr>
          </thead>
          <tbody>
            {STARTED_FROM.map(([arm, name]) => {
              const { reported_fixed: fixed, hidden_gain: gain, ...row } = pooled.arms[arm];
              return (
                <tr key={arm}>
                  <th scope="row">{name}</th>
                  <td>{Math.round(fixed.mean * fixed.cases)} of {fixed.cases}</td>
                  <td>{points(gain.mean)} ({points(gain.ci95[0]!)} to {points(gain.ci95[1]!)})</td>
                  <td>{sum(row.broken_by_seed)} of {sum(row.right_before_by_seed).toLocaleString("en")}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="caveat">
        For the updated model the difference in fixed mistakes is {points(difference.mean)} ({points(difference.ci95[0]!)} to{" "}
        {points(difference.ci95[1]!)}), so chance is not ruled out. The other two planned conditions held: it
        helped unseen questions and broke no more answers. Most reported mistakes stayed, and the
        release gate refused {refused} of {arms.length * pooled.seeds.length} repairs.
      </p>
    </section>
  );
}

export function Repair({ evidence }: { evidence: Evidence }) {
  const arms = Object.keys(evidence.runs[String(evidence.analysis.seeds[0])]!);
  const seeds = evidence.analysis.seeds.map(String);
  const initial = { baseline: "faulty", candidate: "repair-gradient", seeds, targetOnly: true };
  const [request, setRequest] = useState(initial);
  const { result, where } = useComputation(evidence, request);

  const choose = (name: "baseline" | "candidate", label: string) => (
    <label>
      {label}{" "}
      <select value={request[name]} onChange={(e) => setRequest({ ...request, [name]: e.target.value })}>
        {arms.map((arm) => <option key={arm} value={arm}>{ARM_NAMES[arm]}</option>)}
      </select>
    </label>
  );
  const toggleSeed = (seed: string) => {
    const next = request.seeds.includes(seed)
      ? request.seeds.filter((s) => s !== seed)
      : [...request.seeds, seed].sort();
    if (next.length) setRequest({ ...request, seeds: next });
  };
  const slices = Object.entries(evidence.analysis.slices);

  return (
    <>
      <section>
        <div className="bar">
          {choose("baseline", "Before")}
          {choose("candidate", "After")}
          <label>
            Cases{" "}
            <select value={String(request.targetOnly)} onChange={(e) => setRequest({ ...request, targetOnly: e.target.value === "true" })}>
              <option value="true">Question types with bad labels</option>
              <option value="false">All unseen cases</option>
            </select>
          </label>
          <fieldset>
            <legend>Seeds</legend>
            {seeds.map((seed) => (
              <label key={seed}>
                <input type="checkbox" checked={request.seeds.includes(seed)} onChange={() => toggleSeed(seed)} />
                {seed}
              </label>
            ))}
          </fieldset>
          <button onClick={() => setRequest(initial)}>Reset</button>
        </div>
        <div aria-live="polite" aria-busy={!result}>
          {!result ? <p>Computing…</p> : (
            <>
              <h2 className="finding">
                {percent(result.benefit.baselineAccuracy)} right before,{" "}
                {percent(result.benefit.candidateAccuracy)} after
              </h2>
              <Interval summary={result.benefit} minimum={evidence.analysis.minimum_useful_gain} />
              <div className="pair">
                <Outcomes title={`Unseen cases (${result.benefit.cases} × ${request.seeds.length} seeds)`} summary={result.benefit} />
                <Outcomes title={`Unrelated behaviour (${result.retention.cases} × ${request.seeds.length} seeds)`} summary={result.retention} />
              </div>
              <p className="small">
                Fix rate {percent(result.benefit.fixRate)}, regression rate on unrelated behaviour{" "}
                {percent(result.retention.regressionRate)}. Computed in the {where}; intervals resample
                whole question families.
              </p>
            </>
          )}
        </div>
      </section>
      <section>
        <h2>By question type</h2>
        <div className="scroll" tabIndex={0} role="region" aria-label="Accuracy by question type">
          <table className="slices">
            <caption>Share of unseen cases answered exactly right, mean over seeds</caption>
            <thead>
              <tr>
                <th scope="col">Type</th><th scope="col">Cases</th>
                {arms.map((arm) => <th scope="col" key={arm} className={arm === request.candidate ? "chosen" : undefined}>{ARM_NAMES[arm]}</th>)}
              </tr>
            </thead>
            <tbody>
              {slices.map(([name, row]) => (
                <tr key={name}>
                  <th scope="row">{name.replaceAll("/", ", ").replaceAll("_", " ")}</th>
                  <td className="number">{row.cases}</td>
                  {arms.map((arm) => (
                    <td className={arm === request.candidate ? "number chosen" : "number"} key={arm}>
                      {percent(row[arm]!, 0)}
                      <span className="track"><span className="fill" style={{ width: `${row[arm]! * 100}%` }} /></span>
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <Confirmation />
      <Pooled />
    </>
  );
}
