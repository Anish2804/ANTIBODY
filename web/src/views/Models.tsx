import { useEffect, useRef, useState } from "react";
import { BrowserRuntime, type OpenedModel, type Source, type Step } from "../lab/runtime";
import type { ModelComparison } from "../lab/models";
import { label as readable } from "../lab/words";
import { percent } from "../format";
import { Working, download } from "./live/parts";
import { Comparison } from "./live/Verdict";

type Side = "first" | "second";
type Answer = { label: string; chance: number };
const SIDES: [Side, string][] = [["first", "Model in use"], ["second", "Model that may replace it"]];

export function Models() {
  const runtime = useRef<BrowserRuntime>(null);
  runtime.current ??= new BrowserRuntime();
  const engine = runtime.current;
  const [loaded, setLoaded] = useState<Partial<Record<Side, OpenedModel & { file: string }>>>({});
  const [text, setText] = useState("");
  const [answers, setAnswers] = useState<Partial<Record<Side, Answer>> | null>(null);
  const [choice, setChoice] = useState<"banking" | "sms" | "file">("banking");
  const [table, setTable] = useState("");
  const [source, setSource] = useState<Source>({ kind: "built-in", key: "banking" });
  const [found, setFound] = useState<ModelComparison | null>(null);
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState<Step | null>(null);
  const [problem, setProblem] = useState("");
  useEffect(() => () => engine.leave(), [engine]);

  const attempt = async (work: () => Promise<void>) => {
    setProblem("");
    setBusy(true);
    setStep(null);
    try {
      await work();
    } catch (error) {
      setProblem(error instanceof Error ? error.message : String(error));
    } finally {
      setBusy(false);
    }
  };
  const load = (side: Side, file: File) => attempt(async () => {
    setFound(null);
    setAnswers(null);
    const opened = await engine.loadModel(side, await file.text(), setStep);
    setLoaded((l) => ({ ...l, [side]: { ...opened, file: file.name } }));
  });
  const readTable = (file: File) => attempt(async () => {
    setFound(null);
    setTable("");
    const { guess, rows } = await engine.read(file.name.replace(/\.[^.]+$/, ""), file.name.split(".").pop()!.toLowerCase(), file);
    if (!guess.text || !guess.label) throw new Error("The file needs a text and a label column, for example “text” and “label”.");
    setSource({ kind: "table", columns: guess });
    setTable(`${rows.toLocaleString("en")} rows, text in “${guess.text}”, label in “${guess.label}”${guess.split ? "" : ". There is no split column, so a fifth of the rows is used as the test"}`);
  });
  const stop = () => {
    engine.cancel();
    setLoaded({});
    setTable("");
  };
  const pick = (next: typeof choice) => {
    setChoice(next);
    setFound(null);
    if (next !== "file") setSource({ kind: "built-in", key: next });
  };
  const both = loaded.first && loaded.second;
  return (
    <>
      {problem && <p role="alert" className="problem notice">{problem}</p>}
      <h2>Open a model</h2>
      <p>The live experiment and <code>antibody lab judge --model-out</code> write these files. They are read here and not uploaded.</p>
      <div className="pair">
        {SIDES.map(([side, name]) => (
          <div key={side}>
            <label className="field">{name} <input type="file" accept=".json" disabled={busy} onChange={(e) => { const file = e.target.files?.[0]; if (file) void load(side, file); }} /></label>
            {loaded[side] && (
              <p className="small" role="status">
                {loaded[side].labels.length} labels, {loaded[side].features === "words" ? "word statistics" : "MiniLM encoder"}, identity <code>{loaded[side].fingerprint.slice(0, 12)}</code>
              </p>
            )}
          </div>
        ))}
      </div>
      {(loaded.first || loaded.second) && (
        <>
          <h2>Ask</h2>
          <form className="bar" onSubmit={(e) => { e.preventDefault(); void attempt(async () => setAnswers(await engine.askModels(text))); }}>
            <label>Your text <input value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} /></label>
            <button disabled={busy || !text.trim()}>Ask</button>
          </form>
          {answers && <div role="status"><ul>{SIDES.filter(([s]) => answers[s]).map(([s, name]) => <li key={s}>{name}: <strong>{readable(answers[s]!.label)}</strong>, {percent(answers[s]!.chance)} sure</li>)}</ul></div>}
        </>
      )}
      {both && (
        <>
          <h2>May the second replace the first?</h2>
          <p>Both answer the test part of a labelled dataset. Use questions that neither model was trained on; this page cannot know which ones they have seen.</p>
          <fieldset className="options" disabled={busy}>
            <legend>Labelled questions</legend>
            <label><input type="radio" name="cases" checked={choice === "banking"} onChange={() => pick("banking")} /><span>Bank customer questions</span></label>
            <label><input type="radio" name="cases" checked={choice === "sms"} onChange={() => pick("sms")} /><span>SMS spam</span></label>
            <label><input type="radio" name="cases" checked={choice === "file"} onChange={() => pick("file")} /><span>Your own file</span></label>
          </fieldset>
          {choice === "file" && <label className="field">File with labels <input type="file" accept=".csv,.tsv,.json,.jsonl" disabled={busy} onChange={(e) => { const file = e.target.files?.[0]; if (file) void readTable(file); }} /></label>}
          {choice === "file" && table && <p className="small">{table}.</p>}
          {!busy && <p><button className="primary" disabled={choice === "file" && !table} onClick={() => void attempt(async () => setFound(await engine.compareModels(source, setStep)))}>Compare them</button></p>}
        </>
      )}
      {busy && <Working step={step} onStop={stop} />}
      {found && (
        <>
          <Comparison found={found} />
          <p><button onClick={() => download("antibody-comparison.json", found)}>Download the comparison</button></p>
        </>
      )}
    </>
  );
}
