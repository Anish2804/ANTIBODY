import { fields, passage, percent } from "../format";
import type { Evidence } from "../types";

const words = (value: string) => value.replaceAll("_", " ");

/** The source with the words the model misread marked, when they appear literally. */
function Source({ text, misread }: { text: string; misread: string[] }) {
  const found = misread.map(words).find((phrase) => text.includes(phrase));
  if (!found) return <blockquote>{text}</blockquote>;
  const at = text.indexOf(found);
  return (
    <blockquote>
      {text.slice(0, at)}<mark>{found}</mark>{text.slice(at + found.length)}
    </blockquote>
  );
}

function Share({ name, value, strong }: { name: string; value: number; strong?: boolean }) {
  return (
    <tr className={strong ? "focus" : undefined}>
      <th scope="row">{name}</th>
      <td><span className="track"><span className="fill" style={{ width: `${value * 100}%` }} /></span></td>
      <td className="number">{percent(value)}</td>
    </tr>
  );
}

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
          <Source text={source!} misread={wrong.map(([, value]) => value)} />
          <p className="question"><span className="label">The customer asked</span>{question.join(" ")}</p>
        </div>
        <div className="answer">
          <h2>What it answered</h2>
          {wrong.map(([name, value]) => (
            <dl className="misread" key={name}>
              <div><dt>Answered</dt><dd>{words(observed.get(name) ?? "missing")}</dd></div>
              <div><dt>Correct</dt><dd>{words(value)}</dd></div>
            </dl>
          ))}
          <table>
            <caption className="hidden">Every field of the answer compared with the reviewed reference</caption>
            <thead>
              <tr><th scope="col">Field</th><th scope="col">Answered</th><th scope="col">Correct</th></tr>
            </thead>
            <tbody>
              {expected.map(([name, value]) => {
                const bad = observed.get(name) !== value;
                return (
                  <tr key={name} className={bad ? "bad" : undefined}>
                    <th scope="row">{name}</th>
                    <td><code>{observed.get(name) ?? "missing"}</code>{bad && <span className="flag">Wrong</span>}</td>
                    <td><code>{value}</code></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
      <section className="pair">
        <div>
          <h2>The error was learned</h2>
          <p>
            The passage states the right answer and the output is well formed, so neither the source
            nor the parser explains the error. The model misread the{" "}
            {wrong.map(([name]) => name).join(" and ")}. The next question is where it learned that.
          </p>
          <a className="onward" href="#/cause">See the training records behind it</a>
        </div>
        <div>
          <h2>Correcting labels helped</h2>
          <table className="chart">
            <caption>Affected question types answered right, {primary.cases} unseen cases, {primary.seeds} training seeds</caption>
            <tbody>
              <Share name="Before" value={primary.baseline_accuracy} />
              <Share name="After" value={primary.candidate_accuracy} strong />
            </tbody>
          </table>
          <p>
            {evidence.plan.review_budget} of {showcase.universe} training records were reviewed before
            retraining. The lower 95% bound of the gain {cleared ? "clears" : "does not clear"} the
            planned minimum of {percent(analysis.minimum_useful_gain, 0)}, but the release gate asks for more.
          </p>
          <a className="onward" href="#/repair">Check what else changed</a>
        </div>
      </section>
    </>
  );
}
