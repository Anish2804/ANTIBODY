import type { OwnReport, Regression, Shadow, TrainingRun } from "../api";
import { lower, time } from "../console";
import { fields, percent, points } from "../format";

export function OwnReports({ items }: { items: OwnReport[] }) {
  return (
    <section>
      <h2>Your reports</h2>
      {items.length === 0 ? <p>You have not reported an answer yet.</p> : (
        <div className="scroll" tabIndex={0} role="region" aria-label="Your reports">
          <table>
            <thead><tr><th scope="col">Question</th><th scope="col">Answer you reported</th><th scope="col">State</th><th scope="col">Sent</th></tr></thead>
            <tbody>
              {items.map((r) => (
                <tr key={r.feedback_id}><td>{r.question}</td><td>{r.final_answer ?? "No answer shown"}</td><td>{lower(r.status)}</td><td>{time(r.created_at)}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** The candidate answers in the background and nobody sees it, so differences are the only signal. */
export function ShadowDifferences({ shadow }: { shadow: Shadow }) {
  return (
    <>
      <h3>Shadow comparison</h3>
      <p>The candidate answered {shadow.different} of {shadow.compared} questions differently from the released model.</p>
      {shadow.cases.length > 0 && (
        <div className="scroll" tabIndex={0} role="region" aria-label="Different answers in shadow">
          <table>
            <thead><tr><th scope="col">Question</th><th scope="col">Users saw</th><th scope="col">Candidate</th></tr></thead>
            <tbody>
              {shadow.cases.map((c) => (
                <tr key={c.run_id}><td>{c.question}</td><td>{c.served ?? "No answer"}</td><td>{c.candidate ?? `No answer (${lower(c.candidate_error ?? "unknown")})`}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

export function TrainingRuns({ items }: { items: TrainingRun[] }) {
  return (
    <section>
      <h2>Repairs compared</h2>
      {items.length === 0 ? <p>No repair has been trained yet.</p> : (
        <div className="scroll" tabIndex={0} role="region" aria-label="Repairs compared">
          <table>
            <caption>Bounds are the ones the release gate uses: worst case for the gain, worst case for breakage</caption>
            <thead>
              <tr>
                <th scope="col">Started</th><th scope="col">Method</th><th scope="col">Incidents</th><th scope="col">Final loss</th><th scope="col">Speed and memory</th>
                <th scope="col">Gain, lower bound</th><th scope="col">Breakage, upper bound</th><th scope="col">Critical</th><th scope="col">Gate</th>
              </tr>
            </thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.train_run_id}>
                  <td>{time(t.created_at)}</td>
                  <td>{t.method === "retrain" ? "Retrained" : "Updated"}</td>
                  <td>{t.incidents}</td>
                  <td>{t.final_loss === null ? lower(t.status) : `${t.final_loss.toFixed(3)} after ${t.steps} steps`}</td>
                  <td>{t.tokens_per_second === null ? "not recorded" : `${Math.round(t.tokens_per_second)} tokens/s, ${t.worker_peak_mib} MiB`}</td>
                  <td>{t.benefit_lower === null ? "not tested" : points(t.benefit_lower)}</td>
                  <td>{t.breakage_upper === null ? "not tested" : percent(t.breakage_upper)}</td>
                  <td>{t.critical ?? "not tested"}</td>
                  <td>{t.outcome ? lower(t.outcome) : "not tested"}{t.reasons?.length ? <span className="label">{t.reasons.map(lower).join(", ")}</span> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function Regressions({ items }: { items: Regression[] }) {
  return (
    <section>
      <h2>Permanent regression cases</h2>
      {items.length === 0 ? <p>A diagnosed failure is kept here and every later release must pass it.</p> : (
        <div className="scroll" tabIndex={0} role="region" aria-label="Permanent regression cases">
          <table>
            <thead><tr><th scope="col">Question</th><th scope="col">Answer that must hold</th><th scope="col">Rule</th><th scope="col">Incident</th><th scope="col">Since</th></tr></thead>
            <tbody>
              {items.map((r) => (
                <tr key={r.case_id}>
                  <td>{r.question}</td>
                  <td>{fields(JSON.stringify(r.reference.parsed)).map(([k, v]) => `${k}: ${v}`).join(", ")}</td>
                  <td>{lower(r.status)}</td><td>{lower(r.incident_status)}</td><td>{time(r.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
