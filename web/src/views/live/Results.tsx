import { useState, type FormEvent } from "react";
import { percent } from "../../format";
import type { Prediction, Target } from "../../lab/experiment";
import type { Opened, Runtime } from "../../lab/runtime";
import { label as readable, problemText, seconds } from "../../lab/words";
import { Hint } from "./parts";

export const MAX_TARGETS = 8;
const SHOWN = 8;

export function DataCheck({ opened }: { opened: Opened }) {
  const { summary, dataset, seenTests } = opened;
  const problems = Object.entries(dataset.problems);
  return (
    <details>
      <summary>About the data: {dataset.name}</summary>
      <dl className="trace">
        <div><dt>Source</dt><dd>{dataset.source}. Licence: {dataset.licence}</dd></div>
        <div><dt>Records</dt><dd>{summary.splits.train} to train, {summary.splits.dev} to investigate, {summary.splits.test} to judge</dd></div>
        <div><dt>Labels</dt><dd>{summary.labels.map(([name, n]) => `${readable(name)} ${n}`).join(", ")}</dd></div>
        <div><dt>Repeated texts</dt><dd>{summary.duplicates}{summary.conflicts.length > 0 && `; ${summary.conflicts.length} carry different labels`}</dd></div>
        {seenTests > 0 && <div><dt>Left out of the test</dt><dd>{seenTests} {seenTests === 1 ? "question" : "questions"} that also occur in the other parts</dd></div>}
        {problems.length > 0 && <div><dt>Problems</dt><dd>{problems.map(([code, n]) => problemText(code, n)).join("; ")}</dd></div>}
        <div><dt>Fingerprint</dt><dd><code>{summary.fingerprint}</code></dd></div>
      </dl>
      {summary.conflicts.length > 0 && (
        <ul>{summary.conflicts.slice(0, 5).map((g) => <li key={g[0]!.id}>“{g[0]!.text.slice(0, 120)}” is labelled {[...new Set(g.map((r) => readable(r.label)))].join(" and ")}</li>)}</ul>
      )}
    </details>
  );
}

export function Results({ opened, runtime, targets, onTargets, onProblem }: {
  opened: Opened; runtime: Runtime; targets: Target[]; onTargets: (targets: Target[]) => void; onProblem: (error: unknown) => void;
}) {
  const { overview, labels } = opened;
  const [text, setText] = useState("");
  const [answer, setAnswer] = useState<Prediction | null>(null);
  const [correct, setCorrect] = useState("");
  const [all, setAll] = useState(false);
  const full = targets.length >= MAX_TARGETS;
  const chosen = (id: string) => targets.some((t) => t.record_id === id);

  const ask = async (event: FormEvent) => {
    event.preventDefault();
    try {
      onProblem(null);
      setAnswer((await runtime.predict([text]))[0]!);
      setCorrect("");
    } catch (error) {
      onProblem(error);
    }
  };
  const failures = all ? overview.failures : overview.failures.slice(0, SHOWN);
  return (
    <>
      <p className="finding">{percent(overview.test.accuracy)} of {overview.test.cases.toLocaleString("en")} hidden questions answered correctly</p>
      <dl className="trace">
        <div><dt>Averaged by label</dt><dd>precision {percent(overview.test.precision)}, recall {percent(overview.test.recall)}, F1 {percent(overview.test.f1)}</dd></div>
        <div><dt>Confidence error</dt><dd>{percent(overview.test.calibration_error)}</dd></div>
        <div><dt>Trained</dt><dd>{overview.training.parameters.toLocaleString("en")} weights in {seconds(opened.seconds.training ?? 0)}, {overview.training.steps} {opened.features.kind === "language" ? "training steps" : "Newton steps"}</dd></div>
        {opened.encoding && <div><dt>Text vectors</dt><dd>shipped with the site; {opened.encoding.checked} recomputed here, lowest similarity {opened.encoding.lowestCosine.toFixed(4)}</dd></div>}
        {opened.planted.length > 0 && <div><dt>Planted errors</dt><dd>{opened.planted.length} training labels were falsified on purpose</dd></div>}
      </dl>
      <DataCheck opened={opened} />
      <Hint term="What is confidence error?">How far the stated confidence is from the share of right answers, on average. At 0%, answers given with 80% confidence are right 80% of the time.</Hint>

      <h3>Ask it yourself</h3>
      <form className="bar" onSubmit={(e) => void ask(e)}>
        <label className="wide">Your text <input value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} placeholder={opened.overview.failures[0]?.text.slice(0, 80) ?? "Type a text"} /></label>
        <button disabled={!text.trim()}>Ask the model</button>
      </form>
      {answer && (
        <div className="asked" aria-live="polite">
          <p><strong>{readable(answer.answer)}</strong>, {percent(answer.confidence)} confident</p>
          {!answer.read && <p className="problem">The model knows none of these words, so this is only its default answer.</p>}
          <table className="chart">
            <caption>Most likely answers</caption>
            <tbody>{Object.entries(answer.probabilities).map(([name, p], i) => (
              <tr key={name} className={i === 0 ? "focus" : undefined}><th scope="row">{readable(name)}</th><td><span className="track"><span className="fill" style={{ width: `${p * 100}%` }} /></span></td><td className="number">{percent(p)}</td></tr>
            ))}</tbody>
          </table>
          <div className="bar">
            <label>Wrong? The correct answer is{" "}
              <select value={correct} onChange={(e) => setCorrect(e.target.value)}>
                <option value="">Choose</option>
                {labels.filter((l) => l !== answer.answer).map((l) => <option key={l} value={l}>{readable(l)}</option>)}
              </select>
            </label>
            <button disabled={!correct || full} onClick={() => { onTargets([...targets, { text: answer.text, label: correct, record_id: null }]); setAnswer(null); setText(""); }}>Investigate this answer</button>
          </div>
        </div>
      )}

      <h3>Mistakes it makes</h3>
      <p>{overview.failures.length} of {overview.dev.cases} practice questions are answered wrongly. Tick up to {MAX_TARGETS} that you want to understand. Sometimes the model is right and the label is wrong.</p>
      {overview.failures.length === 0 && <p>There is no mistake to investigate here. Ask your own question above.</p>}
      <div className="scroll" tabIndex={0} role="region" aria-label="Wrong answers">
        <table className="failures">
          <thead><tr><th scope="col">Investigate</th><th scope="col">Question</th><th scope="col">Model answered</th><th scope="col">Labelled</th></tr></thead>
          <tbody>
            {failures.map((f) => (
              <tr key={f.id}>
                <td><input type="checkbox" aria-label={`Investigate: ${f.text.slice(0, 80)}`} checked={chosen(f.id)} disabled={full && !chosen(f.id)}
                  onChange={(e) => onTargets(e.target.checked ? [...targets, { text: f.text, label: f.label, record_id: f.id }] : targets.filter((t) => t.record_id !== f.id))} /></td>
                <td>{f.text}</td>
                <td>{readable(f.answer)} <span className="small">{percent(f.confidence, 0)}</span></td>
                <td>{readable(f.label)} <span className="small">{percent(f.label_probability, 0)}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {overview.failures.length > SHOWN && <p><button className="link" onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${overview.failures.length}`}</button></p>}
    </>
  );
}
