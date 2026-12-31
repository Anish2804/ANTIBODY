import { fields, passage, percent } from "../format";
import type { Evidence } from "../types";

export function Incident({ evidence }: { evidence: Evidence }) {
  const { showcase, analysis } = evidence;
  const observed = new Map(fields(showcase.observed));
  const expected = fields(showcase.expected);
  const wrong = expected.filter(([name, value]) => observed.get(name) !== value);
  const [source, ...question] = passage(showcase.prompt);
  const primary = analysis.primary;
  const cleared = primary.gain_ci95[0] >= analysis.minimum_useful_gain;

  return (
    <>
      <section className="exhibit" aria-label="Disputed answer">
        <div className="source">
          <h2>What the assistant was given</h2>
          <blockquote>{source}</blockquote>
          <p className="question">{question.join(" ")}</p>
        </div>
        <div>
          <h2>What it answered</h2>
          <table>
            <caption className="hidden">Answer compared with the reviewed reference</caption>
            <thead>
              <tr><th scope="col">Field</th><th scope="col">Answered</th><th scope="col">Correct</th></tr>
            </thead>
            <tbody>
              {expected.map(([name, value]) => {
                const bad = observed.get(name) !== value;
                return (
                  <tr key={name} className={bad ? "bad" : undefined}>
                    <th scope="row">{name}</th>
                    <td>{bad && <span className="flag">Wrong</span>} {observed.get(name) ?? "missing"}</td>
                    <td>{value}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
      <section className="findings">
        <div>
          <h2>What went wrong</h2>
          <p>
            The passage states the right answer and the output is well formed, so neither the source
            nor the parser explains the error. The model misread the{" "}
            {wrong.map(([name]) => name).join(" and ")}. The next question is where it learned that.
          </p>
          <a href="#/cause">See the training records behind it</a>
        </div>
        <div>
          <h2>What the repair changed</h2>
          <p>
            Reviewing {evidence.plan.review_budget} of {showcase.universe} training records and
            retraining moved accuracy on the affected question types from {percent(primary.baseline_accuracy)} to{" "}
            {percent(primary.candidate_accuracy)}, measured on {primary.cases} unseen cases with {primary.seeds} training seeds.
          </p>
          <p>
            The planned minimum gain was {percent(analysis.minimum_useful_gain, 0)}; the lower 95% bound{" "}
            {cleared ? "clears" : "does not clear"} it.
          </p>
          <a href="#/repair">Check what else changed</a>
        </div>
      </section>
    </>
  );
}
