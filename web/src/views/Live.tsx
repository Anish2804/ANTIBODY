import { useEffect, useRef, useState } from "react";
import { save } from "../lab/history";
import type { Doubt, Edits, Investigation, Judged, Target } from "../lab/experiment";
import { LIMITS, type Limits } from "../lab/gate";
import { BrowserRuntime, type Opened, type Opening, type Runtime, type Step } from "../lab/runtime";
import { label as readable } from "../lab/words";
import { Setup } from "./live/Setup";
import { Results } from "./live/Results";
import { ALL_METHODS, Doubts, Suspects, type Decisions } from "./live/Suspects";
import { Verdict } from "./live/Verdict";
import { Stage, Working, download } from "./live/parts";

const SUSPECTS = 20;
const CHECKED = 12;

export function editsOf(decisions: Decisions, teach: Target[]): Edits {
  const chosen = Object.entries(decisions);
  return {
    remove: chosen.filter(([, d]) => d.to === null).map(([id]) => id),
    relabel: Object.fromEntries(chosen.flatMap(([id, d]) => (d.to === null ? [] : [[id, d.to]]))),
    weight: {}, add: teach.map((t) => [t.text, t.label]),
  };
}

const LIMIT_FIELDS = [
  ["max_broken", "Right answers that may break, percent", 100], ["max_accuracy_loss", "Accuracy that may be lost, points", 100],
  ["max_label_drop", "Loss allowed for one label, points", 100], ["min_cases", "Test questions needed", 1],
] as const;

type Work = "open" | "investigate" | "doubtful" | "compare";

export default function Live({ runtime: given }: { runtime?: Runtime }) {
  const runtime = useRef<Runtime>(given ?? null);
  runtime.current ??= new BrowserRuntime();
  const engine = runtime.current;
  const [work, setWork] = useState<Work | null>(null);
  const [step, setStep] = useState<Step | null>(null);
  const [problem, setProblem] = useState("");
  const [opened, setOpened] = useState<Opened | null>(null);
  const [targets, setTargets] = useState<Target[]>([]);
  const [found, setFound] = useState<Investigation | null>(null);
  const [doubts, setDoubts] = useState<Doubt[] | null>(null);
  const [decisions, setDecisions] = useState<Decisions>({});
  const [teach, setTeach] = useState(false);
  const [limits, setLimits] = useState<Limits>(LIMITS);
  const [results, setResults] = useState<Judged[] | null>(null);
  const [includeData, setIncludeData] = useState(false);

  useEffect(() => () => engine.leave(), [engine]);

  const fail = (error: unknown) => {
    if (error === null) return setProblem("");
    const message = error instanceof Error ? error.message : String(error);
    setProblem(`${message.charAt(0).toUpperCase()}${message.slice(1)}${/[.?!]$/.test(message) ? "" : "."}`);
  };
  const run = async (name: Work, task: () => Promise<void>) => {
    setWork(name);
    setStep(null);
    setProblem("");
    try {
      await task();
    } catch (error) {
      fail(error);
    } finally {
      setWork(null);
    }
  };
  const stop = () => {
    engine.cancel();
    setOpened(null);
    setFound(null);
    setResults(null);
  };

  const open = (opening: Opening) => run("open", async () => {
    setOpened(null); setTargets([]); setFound(null); setDoubts(null); setDecisions({}); setResults(null);
    setOpened(await engine.open(opening, setStep));
  });
  const choose = (next: Target[]) => { setTargets(next); setFound(null); setResults(null); };
  const decide = (next: Decisions) => { setDecisions(next); setResults(null); };
  const investigate = () => run("investigate", async () => {
    setResults(null);
    setFound(await engine.investigate(targets, ALL_METHODS, SUSPECTS, CHECKED, setStep));
  });
  const compare = () => run("compare", async () => {
    const judged = await engine.compare(editsOf(decisions, teach ? targets : []), targets, limits, setStep);
    setResults(judged);
    if (!engine.local) return; // the service keeps its own record
    const first = judged[0]!.verdict;
    const report = await engine.report(false);
    // Private browsing may refuse storage. The report can still be downloaded.
    await save({ id: crypto.randomUUID(), at: new Date().toISOString(), name: opened!.dataset.name, outcome: first.outcome, accuracy: [first.before.accuracy, first.after.accuracy], report }).catch(() => {});
  });

  const made = Object.entries(decisions);
  const working = (name: Work) => work === name && <Working step={step} onStop={stop} />;
  return (
    <div className="live">
      {problem && <p role="alert" className="problem notice">{problem}</p>}
      <Stage number={1} title="Choose data and a model">
        <Setup runtime={engine} busy={work === "open"} step={step} onOpen={(o) => void open(o)} onStop={stop} onProblem={fail} />
      </Stage>
      <Stage number={2} title="See what it gets wrong" locked={opened ? undefined : "Train a model first."}>
        {opened && <Results opened={opened} runtime={engine} targets={targets} onTargets={choose} onProblem={fail} />}
      </Stage>
      <Stage number={3} title="Find the training records behind it" locked={targets.length ? undefined : "Choose at least one wrong answer above."}>
        {opened && (
          <>
            <ul>{targets.map((t, i) => (
              <li key={i}>“{t.text.slice(0, 140)}” should be {readable(t.label)}{" "}<button className="link" disabled={work !== null} onClick={() => choose(targets.filter((_, j) => j !== i))}>Leave out</button></li>
            ))}</ul>
            {work === "investigate" ? working("investigate") : !found && <button className="primary" disabled={work !== null} onClick={() => void investigate()}>Find the records</button>}
            {found && <Suspects found={found} labels={opened.labels} planted={opened.planted} decisions={decisions} onDecide={decide} />}
            {found && !doubts && (work === "doubtful" ? working("doubtful") : <button disabled={work !== null} onClick={() => void run("doubtful", async () => setDoubts(await engine.doubtful(20, setStep)))}>Also check every label for likely mistakes</button>)}
            {found && <p className="small">The two lists answer different questions. The ranking says which records move this answer, right labels included. The label check looks for wrong labels: with 5% to 20% of labels falsified on purpose, 80 to 99 of its first 100 were falsified ones.</p>}
            {doubts && <Doubts found={doubts} labels={opened.labels} planted={opened.planted} decisions={decisions} onDecide={decide} />}
          </>
        )}
      </Stage>
      <Stage number={4} title="Repair and judge" locked={found ? undefined : "Find the suspected records first."}>
        {found && (
          <>
            {made.length === 0 ? <p>Decide about at least one record above, or teach the correct answer directly.</p> : (
              <ul>{made.map(([id, d]) => <li key={id}>{d.to === null ? "Remove" : `Relabel as ${readable(d.to)}`}: “{d.text.slice(0, 120)}” <span className="small">({readable(d.label)})</span></li>)}</ul>
            )}
            <label className="check"><input type="checkbox" checked={teach} onChange={(e) => { setTeach(e.target.checked); setResults(null); }} /> Also add the correct {targets.length === 1 ? "answer" : "answers"} to the training data</label>
            <details>
              <summary>Rules the repair has to meet</summary>
              <div className="act">
                {LIMIT_FIELDS.map(([key, name, scale]) => (
                  <label key={key}>{name} <input type="number" min="0" step="any" value={Number((limits[key] * scale).toFixed(6))} onChange={(e) => { setLimits({ ...limits, [key]: Number(e.target.value) / scale }); setResults(null); }} /></label>
                ))}
                <label>Label in which nothing may break{" "}
                  <select value={limits.protected_label ?? ""} onChange={(e) => { setLimits({ ...limits, protected_label: e.target.value || null }); setResults(null); }}>
                    <option value="">None</option>{opened!.labels.map((l) => <option key={l} value={l}>{readable(l)}</option>)}
                  </select>
                </label>
                <p className="small">Set these before you judge. The report names every limit you changed.</p>
              </div>
            </details>
            {work === "compare" ? working("compare") : !results && <button className="primary" disabled={work !== null || (made.length === 0 && !teach)} onClick={() => void compare()}>Retrain and judge</button>}
            {results && <Verdict key={results.length + results[0]!.verdict.fixed} results={results} />}
          </>
        )}
      </Stage>
      <Stage number={5} title="Keep the evidence" locked={results ? undefined : "Judge a repair first."}>
        {results && (
          <>
            <p>The report holds the settings, scores, timings, decisions and limits of this experiment. With the data included, <code>antibody lab replay</code> repeats it on another machine and compares every number.</p>
            <label className="check"><input type="checkbox" checked={includeData} onChange={(e) => setIncludeData(e.target.checked)} /> Include the data</label>
            <div className="bar">
              <button onClick={() => void engine.report(includeData).then((r) => download("antibody-report.json", r)).catch(fail)}>Download the report</button>
              <button onClick={() => void engine.model(results[0]!.name).then((m) => download("antibody-model.json", m)).catch(fail)}>Download the repaired model</button>
              {engine.local && <a href="#/history">See earlier experiments</a>}
            </div>
            <p className="small">What this does not show: causes inside the language model’s own pretraining, behaviour on other topics or languages, or whether your label decisions were right.</p>
          </>
        )}
      </Stage>
    </div>
  );
}
