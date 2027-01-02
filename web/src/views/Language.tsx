import { useEffect, useRef, useState } from "react";
import { forget, isKept, type Answer, type Example, type ModelFile, type Name } from "../lab/language";
import { BrowserRuntime, type Step } from "../lab/runtime";
import { Working } from "./live/parts";

type Task = "policy" | "extract";
const SIDES: [Name, string][] = [["faulty", "Before the repair"], ["repaired", "After the repair"]];
const KINDS: Record<string, string> = {
  "policy/other": "Policy, plain", "policy/business_days": "Policy with business days", "policy/opened_item": "Policy that excludes opened items",
  plain: "plain request", negated: "request not to do something", unquantified: "request without a number",
};
const LANGUAGES: Record<string, string> = { en: "English", hi: "Hindi", hinglish: "Hinglish" };
const FIELDS: Record<string, string> = {
  doc: "Document", value: "Number", unit: "Unit", exception: "Exception",
  intent: "Action", item: "Item", quantity: "Quantity", negated: "Must not be done", clarify: "Must ask back",
};

function kindName(kind: string): string {
  if (KINDS[kind]) return KINDS[kind];
  const [, language = "", form = ""] = kind.split("/");
  return `${LANGUAGES[language] ?? language}, ${KINDS[form] ?? form}`;
}

const shown = (value: unknown) =>
  value === null || value === undefined ? "none" : typeof value === "boolean" ? (value ? "yes" : "no") : String(value as string | number).replaceAll("_", " ");

function parse(text: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(text);
    return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : null;
  } catch {
    return null;
  }
}

/** The parts of a prompt that a visitor may change. The rest is the fixed form the model was trained on. */
function split(prompt: string): { task: Task; policy: string; question: string } {
  const [head = "", ...lines] = prompt.split("\n");
  return {
    task: head.endsWith("policy") ? "policy" : "extract",
    policy: lines.filter((l) => l.startsWith("[")).join("\n"),
    question: lines.find((l) => l.startsWith("User: "))?.slice(6) ?? "",
  };
}
const join = (task: Task, policy: string, question: string) =>
  `Task: ${task}\n${task === "policy" ? `${policy}\n` : ""}User: ${question}\nJSON:`;

export function Language() {
  const runtime = useRef<BrowserRuntime>(null);
  runtime.current ??= new BrowserRuntime();
  const engine = runtime.current;
  const [about, setAbout] = useState<ModelFile | null>(null);
  const [kept, setKept] = useState(false);
  const [ready, setReady] = useState(false);
  const [example, setExample] = useState<Example | null>(null);
  const [asked, setAsked] = useState(split(""));
  const [answers, setAnswers] = useState<Partial<Record<Name, Answer>>>({});
  const [answered, setAnswered] = useState("");
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState<Step | null>(null);
  const [problem, setProblem] = useState("");

  const choose = (next: Example) => {
    setExample(next);
    setAsked(split(next.prompt));
    setAnswers({});
  };
  useEffect(() => {
    const abort = new AbortController();
    fetch("./lab/language/model.json", { signal: abort.signal })
      .then((r) => (r.ok ? (r.json() as Promise<ModelFile>) : Promise.reject(new Error(String(r.status)))))
      .then((found) => {
        setAbout(found);
        choose(found.examples[0]!);
      })
      .catch(() => { if (!abort.signal.aborted) setProblem("The language model is not part of this copy of the site."); });
    void isKept().then(setKept);
    return () => abort.abort();
  }, []);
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
  const load = () => attempt(async () => {
    await engine.openLanguage(setStep);
    setReady(true);
    setKept(await isKept());
  });
  const prompt = join(asked.task, asked.policy.trim(), asked.question.trim());
  const ask = () => attempt(async () => {
    setAnswers({});
    setAnswered(prompt);
    for (const [name] of SIDES) {
      const answer = await engine.askLanguage(prompt, name, setStep);
      setAnswers((a) => ({ ...a, [name]: answer }));
    }
  });
  const stop = () => {
    engine.cancel();
    setReady(false);
  };
  if (!about) return problem ? <p role="alert" className="notice">{problem}</p> : <p role="status">Loading…</p>;

  const size = Object.values(about.files).reduce((sum, f) => sum + f.bytes, 0);
  const expected = example && answered === example.prompt ? parse(example.answer) : null;
  const parsed = SIDES.map(([name]) => parse(answers[name]?.text ?? ""));
  const edit = (change: Partial<typeof asked>) => setAsked((a) => ({ ...a, ...change }));
  return (
    <>
      <p>
        SmolLM2-135M learned from generated customer messages, some of them labelled wrongly on purpose. The repaired version was trained again after the
        records that misled it were found and corrected. It gets more answers right, not all: a repair can also break an answer.
      </p>
      {!ready && !busy && (
        <p>
          <button className="primary" onClick={() => void load()}>{kept ? "Start the model" : `Load the model, ${(size / 1e6).toFixed(0)} MB`}</button>{" "}
          <span className="small">{kept ? "Its files are stored in this browser." : "It is stored in this browser for the next visit."} It needs about 2 GB of free memory, so use a computer.</span>
        </p>
      )}
      <h2>Your question</h2>
      <form className="asking" onSubmit={(e) => { e.preventDefault(); void ask(); }}>
        <label className="field">Start from an example
          <select value={example?.kind} disabled={busy} onChange={(e) => choose(about.examples.find((x) => x.kind === e.target.value)!)}>
            {about.examples.map((x) => <option key={x.kind} value={x.kind}>{kindName(x.kind)}</option>)}
          </select>
        </label>
        {asked.task === "policy" && (
          <label className="field">Policy text, beginning with its number in brackets
            <textarea rows={3} maxLength={600} value={asked.policy} disabled={busy} onChange={(e) => edit({ policy: e.target.value })} />
          </label>
        )}
        <label className="field">{asked.task === "policy" ? "Customer question" : "Customer message"}
          <textarea rows={2} maxLength={300} value={asked.question} disabled={busy} onChange={(e) => edit({ question: e.target.value.replaceAll("\n", " ") })} />
        </label>
        <p><button className="primary" disabled={!ready || busy || !asked.question.trim() || (asked.task === "policy" && !asked.policy.trim())}>Ask both versions</button></p>
      </form>
      {busy && <Working step={step} onStop={stop} />}
      {problem && <p role="alert" className="problem notice">{problem}</p>}
      {answers.faulty && (
        <section aria-labelledby="answers">
          <h2 id="answers">Answers</h2>
          <div className="scroll" tabIndex={0} role="region" aria-label="Answers of both versions">
            <table>
              <thead><tr><th scope="col">Field</th>{SIDES.map(([name, title]) => <th key={name} scope="col">{title}</th>)}{expected && <th scope="col">Correct</th>}</tr></thead>
              <tbody>
                {Object.keys(expected ?? parsed[0] ?? parsed[1] ?? {}).map((field) => (
                  <tr key={field}>
                    <th scope="row">{FIELDS[field] ?? field}</th>
                    {SIDES.map(([name], i) => {
                      if (!answers[name]) return <td key={name}>…</td>;
                      const value = parsed[i]?.[field];
                      const wrong = expected && value !== expected[field];
                      return <td key={name}>{wrong ? <span className="problem">{shown(value)} (wrong)</span> : shown(value)}</td>;
                    })}
                    {expected && <td>{shown(expected[field])}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!expected && <p className="small">This is your own wording, so the page does not know the correct answer.</p>}
          <details>
            <summary>Exact text and time</summary>
            <p className="small">Asked:</p>
            <pre className="wrap">{answered}</pre>
            {SIDES.map(([name, title]) => answers[name] && (
              <div key={name}>
                <p className="small">{title}: {(answers[name].milliseconds / 1000).toFixed(1)} s for reading {answers[name].read} and writing {answers[name].tokens} tokens</p>
                <pre className="wrap">{answers[name].text || "(nothing)"}</pre>
              </div>
            ))}
          </details>
        </section>
      )}
      <p className="small">
        Examples are the first development question of every kind, not picked by result. The model was trained in 32-bit numbers and is stored here in 8 bits, which changes a few answers.
        How the repair did on hidden questions is in the <a href="#/repair">recorded study</a>.
      </p>
      {kept && !busy && !ready && <p><button onClick={() => void forget().then(() => setKept(false))}>Delete the stored model</button></p>}
    </>
  );
}
