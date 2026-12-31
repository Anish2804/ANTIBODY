import { useState } from "react";
import { ARM_NAMES, percent, points } from "../format";
import { decide } from "../metrics";
import type { Evidence } from "../types";
import { useComputation } from "../useComputation";

const REASONS: Record<string, string> = {
  RETENTION_REGRESSION: "Too many previously right answers may break.",
  RETENTION_SAMPLE_INSUFFICIENT: "Too few independent cases to rule out breakage.",
  BENEFIT_BELOW_MINIMUM: "The improvement is not reliably above the minimum.",
};
const HEADLINES = {
  ELIGIBLE: "May enter shadow testing",
  HOLD: "Held: the evidence is not sufficient",
  REJECT: "Rejected",
};
const DEFAULTS = { minBenefit: 0.1, maxRegression: 0.01, minSupport: 299 };

export function Release({ evidence }: { evidence: Evidence }) {
  const [candidate, setCandidate] = useState("repair-gradient");
  const [seed, setSeed] = useState(String(evidence.analysis.seeds[0]));
  const [policy, setPolicy] = useState(DEFAULTS);
  const { result } = useComputation(evidence, {
    baseline: "faulty", candidate, seeds: [seed], targetOnly: false,
  });
  const arms = Object.keys(evidence.runs[seed]!).filter((arm) => arm !== "faulty");
  const gate = result && decide({
    benefitLower: result.benefit.interval[0],
    retentionFailures: result.retentionFailures,
    retentionSupport: result.retentionSupport,
    ...policy,
  });
  const changed = JSON.stringify(policy) !== JSON.stringify(DEFAULTS);

  return (
    <>
      <p className="lead">
        One adapter is released, not an average, so the gate judges a single seed. Fixing the
        reported answer is not enough: the gate also asks what the fix might break.
      </p>
      <section>
        <div className="bar">
          <label>
            Candidate{" "}
            <select value={candidate} onChange={(e) => setCandidate(e.target.value)}>
              {arms.map((arm) => <option key={arm} value={arm}>{ARM_NAMES[arm]}</option>)}
            </select>
          </label>
          <label>
            Seed{" "}
            <select value={seed} onChange={(e) => setSeed(e.target.value)}>
              {evidence.analysis.seeds.map((s) => <option key={s}>{s}</option>)}
            </select>
          </label>
        </div>
        <div aria-live="polite">
          {!(gate && result) ? <p>Computing…</p> : (
            <div className={`verdict ${gate.outcome.toLowerCase()}`}>
              <h2>{HEADLINES[gate.outcome]}</h2>
              {gate.reasons.length > 0 && <ul>{gate.reasons.map((r) => <li key={r}>{REASONS[r]}</li>)}</ul>}
              <div className="scroll" tabIndex={0} role="region" aria-label="Gate checks">
                <table>
                  <thead>
                    <tr><th scope="col">Check</th><th scope="col">Measured</th><th scope="col">Required</th></tr>
                  </thead>
                  <tbody>
                    <tr>
                      <th scope="row">Improvement over all hidden cases, lower 95% bound</th>
                      <td>{points(result.benefit.interval[0])}</td>
                      <td>at least {points(policy.minBenefit, 0)}</td>
                    </tr>
                    <tr>
                      <th scope="row">Breakage, upper 95% bound</th>
                      <td>{percent(gate.upperBound, 2)} ({result.retentionFailures} of {result.retentionSupport})</td>
                      <td>at most {percent(policy.maxRegression, 1)}</td>
                    </tr>
                    <tr>
                      <th scope="row">Independent cases for breakage</th>
                      <td>{result.retentionSupport}</td>
                      <td>at least {policy.minSupport}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </section>
      {/* Shown together with the verdict: arriving earlier, it would jump when the verdict appears. */}
      {result && <section>
        <h2>Try another policy</h2>
        <div className="sliders">
          <label>
            Minimum improvement <strong>{points(policy.minBenefit, 0)}</strong>
            <input type="range" min="0" max="0.6" step="0.01" value={policy.minBenefit}
              onChange={(e) => setPolicy({ ...policy, minBenefit: Number(e.target.value) })} />
          </label>
          <label>
            Allowed breakage <strong>{percent(policy.maxRegression, 1)}</strong>
            <input type="range" min="0.005" max="0.2" step="0.005" value={policy.maxRegression}
              onChange={(e) => setPolicy({ ...policy, maxRegression: Number(e.target.value) })} />
          </label>
          <label>
            Cases required <strong>{policy.minSupport}</strong>
            <input type="range" min="50" max="600" step="1" value={policy.minSupport}
              onChange={(e) => setPolicy({ ...policy, minSupport: Number(e.target.value) })} />
          </label>
          <button onClick={() => setPolicy(DEFAULTS)} disabled={!changed}>Restore release policy</button>
        </div>
        <p className="caveat">
          Moving a control recalculates the decision here only. It releases nothing, and the real
          policy was fixed before the results were read. The full gate also checks safety cases,
          past incidents, subgroups, latency and memory.
        </p>
      </section>}
    </>
  );
}
