import { useState } from "react";
import { MAX_BYTES, type Columns } from "../../lab/dataset";
import type { Settings } from "../../lab/experiment";
import { type Opening, type Runtime, type Source, type Step, type Table } from "../../lab/runtime";
import { Hint, Working } from "./parts";

const BUILT_IN = [
  { key: "banking", name: "Bank customer questions", note: "4,636 real questions about payments, transfers and top-ups, 25 topics. Its labels are known to contain mistakes. BANKING77, CC BY 4.0." },
  { key: "sms", name: "SMS spam", note: "5,574 real text messages, spam or not. Some are crude. SMS Spam Collection, CC BY 4.0." },
] as const;
type Choice = (typeof BUILT_IN)[number]["key"] | "file" | "hub";
const HUB_ROWS = 2000;

const show = (value: unknown) => (typeof value === "string" ? value : JSON.stringify(value) ?? "");

export function Setup({ runtime, busy, step, onOpen, onStop, onProblem }: {
  runtime: Runtime; busy: boolean; step: Step | null;
  onOpen: (opening: Opening) => void; onStop: () => void; onProblem: (error: unknown) => void;
}) {
  const [choice, setChoice] = useState<Choice>("banking");
  const [features, setFeatures] = useState<Settings["features"]>("words");
  const [l2, setL2] = useState(0.1);
  const [planted, setPlanted] = useState(0);
  const [recompute, setRecompute] = useState(false);
  const [table, setTable] = useState<Table | null>(null);
  const [columns, setColumns] = useState<Columns>({ text: null, label: null, split: null });
  const [hub, setHub] = useState("");
  const [reading, setReading] = useState<Step | "file" | null>(null);

  const accept = (found: Table) => { setTable(found); setColumns(found.guess); };
  const pick = (next: Choice) => { setChoice(next); setTable(null); };
  const attempt = async (work: () => Promise<Table>) => {
    setTable(null);
    onProblem(null);
    try {
      accept(await work());
    } catch (error) {
      onProblem(error);
    } finally {
      setReading(null);
    }
  };
  const readFile = (file: File) => attempt(async () => {
    setReading("file");
    if (file.size > MAX_BYTES) throw new Error("The file is larger than 32 MB.");
    return runtime.read(file.name.replace(/\.[^.]+$/, ""), file.name.split(".").pop()!.toLowerCase(), file);
  });
  const readHub = () => attempt(async () => {
    setReading({ stage: "read", done: 0, total: 0 });
    return runtime.fromHub(hub.trim(), HUB_ROWS, setReading);
  });

  const own = choice === "file" || choice === "hub";
  const ready = !own || (table !== null && columns.text !== null && columns.label !== null);
  const source: Source = own ? { kind: "table", columns } : { kind: "built-in", key: choice };
  const column = (role: keyof Columns, name: string) => (
    <label>{name}{" "}
      <select value={columns[role] ?? ""} onChange={(e) => setColumns({ ...columns, [role]: e.target.value || null })}>
        <option value="">{role === "split" ? "None: split by text, 60/20/20" : "Choose a column"}</option>
        {table!.columns.map((c) => <option key={c}>{c}</option>)}
      </select>
    </label>
  );

  return (
    <form className="setup" onSubmit={(e) => { e.preventDefault(); onOpen({ source, settings: { features, l2 }, planted: planted / 100, recompute }); }}>
      <fieldset disabled={busy} className="options">
        <legend>Data to learn from</legend>
        {BUILT_IN.map(({ key, name, note }) => (
          <label key={key}><input type="radio" name="data" checked={choice === key} onChange={() => pick(key)} /><span><strong>{name}</strong><span className="small">{note}</span></span></label>
        ))}
        <label><input type="radio" name="data" checked={choice === "file"} onChange={() => pick("file")} /><span><strong>Your own file</strong><span className="small">{runtime.local ? "CSV, TSV, JSON or JSONL with a text and a label column. It is read in this browser and is not uploaded." : "CSV, TSV, JSON, JSONL or Parquet with a text and a label column. It is stored in this workspace until you delete it."}</span></span></label>
        <label><input type="radio" name="data" checked={choice === "hub"} onChange={() => pick("hub")} /><span><strong>A Hugging Face dataset</strong><span className="small">Any public dataset with a text and a label column. {runtime.local ? `The first ${HUB_ROWS.toLocaleString("en")} rows are read. Hugging Face sees your request.` : "The server downloads it."}</span></span></label>
      </fieldset>
      {choice === "file" && <label className="field">File <input type="file" accept={runtime.local ? ".csv,.tsv,.json,.jsonl" : ".csv,.tsv,.json,.jsonl,.parquet"} disabled={busy} onChange={(e) => { const file = e.target.files?.[0]; if (file) void readFile(file); }} /></label>}
      {choice === "hub" && (
        <div className="bar">
          <label>Dataset name{" "}<input value={hub} placeholder="owner/dataset" onChange={(e) => setHub(e.target.value)} /></label>
          <button type="button" disabled={!hub.trim() || reading !== null} onClick={() => void readHub()}>Read it</button>
          {reading && reading !== "file" && <span role="status">{reading.done ? `${reading.done} rows read` : "Reading…"}</span>}
        </div>
      )}
      {own && table && (
        <div>
          <p>{table.rows.toLocaleString("en")} rows. Check which columns to use:</p>
          <div className="bar">{column("text", "Text")}{column("label", "Label")}{column("split", "Split")}</div>
          <div className="scroll" tabIndex={0} role="region" aria-label="First rows of the data">
            <table>
              <thead><tr>{table.columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
              <tbody>{table.sample.map((r, i) => <tr key={i}>{table.columns.map((c) => <td key={c}>{show(r[c]).slice(0, 160)}</td>)}</tr>)}</tbody>
            </table>
          </div>
        </div>
      )}
      <fieldset disabled={busy} className="options">
        <legend>Model</legend>
        <label><input type="radio" name="model" checked={features === "words"} onChange={() => setFeatures("words")} /><span><strong>Word statistics</strong><span className="small">Counts words and word pairs. Any language, no download, trains in about a second.</span></span></label>
        <label><input type="radio" name="model" checked={features === "encoder"} onChange={() => setFeatures("encoder")} /><span><strong>MiniLM language model</strong><span className="small">A pretrained English transformer with a trained classifier on top. More accurate. {runtime.local ? "Downloads about 38 MB, and training takes up to a minute." : "Reading every text takes a few minutes."}</span></span></label>
        {!runtime.local && <label><input type="radio" name="model" checked={features === "language"} onChange={() => setFeatures("language")} /><span><strong>Small language model with LoRA</strong><span className="small">Fine-tunes the SmolLM2 model of this installation to answer with a label. The slowest choice: several minutes for a thousand records without a GPU, and every repair trains it again.</span></span></label>}
      </fieldset>
      <details>
        <summary>More settings</summary>
        <div className="act">
          <label>Regularization <input type="number" min="0.001" max="100" step="any" value={l2} disabled={busy} onChange={(e) => setL2(Number(e.target.value))} /></label>
          <label>Labels to falsify on purpose, percent <input type="number" min="0" max="40" value={planted} disabled={busy} onChange={(e) => setPlanted(Number(e.target.value))} /></label>
          <p className="small">With errors planted in the training data, you can check whether the rankings find them. The report says that the data was changed.</p>
          {features === "encoder" && runtime.local && <label className="check"><input type="checkbox" checked={recompute} disabled={busy} onChange={(e) => setRecompute(e.target.checked)} /> Compute every text vector here instead of using the ones shipped with the site (a few minutes)</label>}
        </div>
      </details>
      <Hint term="What will happen">A classifier is trained on 60% of the data. You investigate its mistakes on a second part. A third part stays hidden and is used only to judge your repair.</Hint>
      {busy ? <Working step={step} onStop={onStop} /> : <button className="primary" disabled={!ready}>Train and test the model</button>}
    </form>
  );
}
