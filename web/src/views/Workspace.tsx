import { useCallback, useEffect, useState } from "react";
import { get, post, remove } from "../api";
import { explain, time } from "../console";
import { ServiceRuntime, modelFile } from "../lab/service";
import Live from "./Live";
import type { ModelComparison } from "../lab/models";
import { download } from "./live/parts";
import { Comparison } from "./live/Verdict";

interface StoredDataset { dataset_id: string; name: string; summary: { records: number; licence: string }; created_at: string }
interface StoredExperiment { experiment_id: string; dataset: string; settings: { features: string; l2: number }; planted: number; outcome: string | null; created_at: string }

interface StoredModel { model_id: string; name: string; version: number; fingerprint: string; summary: { origin: string }; dataset_id: string | null; created_at: string }

const MODELS: Record<string, string> = { words: "word statistics", encoder: "MiniLM", language: "language model with LoRA" };
const OUTCOME: Record<string, string> = { ELIGIBLE: "Accepted", HOLD: "Not enough evidence", REJECT: "Rejected" };

export default function Workspace({ canRun }: { canRun: boolean }) {
  const [datasets, setDatasets] = useState<StoredDataset[] | null>(null);
  const [experiments, setExperiments] = useState<StoredExperiment[]>([]);
  const [runtime, setRuntime] = useState<ServiceRuntime | null>(null);
  const [confirming, setConfirming] = useState("");
  const [problem, setProblem] = useState("");

  const attempt = async (work: () => Promise<void>) => {
    setProblem("");
    try {
      await work();
    } catch (error) {
      setProblem(explain(error));
    }
  };
  const load = () => attempt(async () => {
    const [stored, made] = await Promise.all([
      get<{ items: StoredDataset[] }>("/v1/lab/datasets"), get<{ items: StoredExperiment[] }>("/v1/lab/experiments"),
    ]);
    setDatasets(stored.items);
    setExperiments(made.items);
  });
  useEffect(() => void load(), []);

  if (runtime) {
    return (
      <section>
        <h2>New experiment</h2>
        <p>It runs on this server. You can close the page; finished stages stay in the workspace.</p>
        <p><button onClick={() => { setRuntime(null); void load(); }}>Back to all experiments</button></p>
        <Live runtime={runtime} />
      </section>
    );
  }
  return (
    <section>
      <h2>Experiments on your own data</h2>
      {problem && <p role="alert" className="problem">{problem}</p>}
      {canRun && <p><button className="primary" onClick={() => setRuntime(new ServiceRuntime())}>Start an experiment</button></p>}
      {experiments.length === 0 ? <p>No experiments yet.</p> : (
        <div className="scroll" tabIndex={0} role="region" aria-label="Experiments in this workspace">
          <table>
            <thead><tr><th scope="col">Time</th><th scope="col">Data</th><th scope="col">Model</th><th scope="col">Last verdict</th><th scope="col">Report</th></tr></thead>
            <tbody>{experiments.map((e) => (
              <tr key={e.experiment_id}>
                <td>{time(e.created_at)}</td>
                <td>{e.dataset}{e.planted > 0 && `, ${Math.round(e.planted * 100)}% of labels falsified`}</td>
                <td>{MODELS[e.settings.features]}</td>
                <td>{e.outcome === null ? "none yet" : (OUTCOME[e.outcome] ?? e.outcome)}</td>
                <td><button className="link" aria-label={`Download the report of ${time(e.created_at)}`} onClick={() => void attempt(async () => download(`antibody-${e.experiment_id}.json`, await get(`/v1/lab/experiments/${e.experiment_id}/report`)))}>Download</button></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {datasets && datasets.length > 0 && (
        <>
          <h3>Stored datasets</h3>
          <ul>{datasets.map((d) => (
            <li key={d.dataset_id}>
              {d.name}, {d.summary.records.toLocaleString("en")} records, licence {d.summary.licence}, added {time(d.created_at)}{" "}
              {canRun && (confirming === d.dataset_id
                ? <><button className="danger" onClick={() => void attempt(async () => { await remove(`/v1/lab/datasets/${d.dataset_id}`); setConfirming(""); await load(); })}>Delete it with its experiments and models</button>{" "}<button onClick={() => setConfirming("")}>Keep it</button></>
                : <button className="link" aria-label={`Delete ${d.name}`} onClick={() => setConfirming(d.dataset_id)}>Delete</button>)}
            </li>
          ))}</ul>
        </>
      )}
      <Versions datasets={datasets ?? []} canRun={canRun} attempt={attempt} />
    </section>
  );
}

/** Accepted repairs and imported models, and the gate between two of them. */
function Versions({ datasets, canRun, attempt }: { datasets: StoredDataset[]; canRun: boolean; attempt: (work: () => Promise<void>) => Promise<void> }) {
  const [models, setModels] = useState<StoredModel[]>([]);
  const [name, setName] = useState("");
  const [pair, setPair] = useState({ first: "", second: "", dataset_id: "" });
  const [found, setFound] = useState<ModelComparison | null>(null);
  const [waiting, setWaiting] = useState(false);
  const [confirming, setConfirming] = useState("");
  const load = useCallback(async () => setModels((await get<{ items: StoredModel[] }>("/v1/lab/models")).items), []);
  useEffect(() => void attempt(load), []);

  const called = (m: StoredModel) => `${m.name}, version ${m.version}`;
  const compare = () => attempt(async () => {
    setFound(null);
    setWaiting(true);
    try {
      const { job_id } = await post<{ job_id: string }>("/v1/lab/models/compare", pair);
      for (;;) {
        const job = await get<{ status: string; result: ModelComparison; error: string | null }>(`/v1/jobs/${job_id}`);
        if (job.status === "SUCCEEDED") return setFound(job.result);
        if (/^(FAILED_FINAL|QUARANTINED|CANCEL)/.test(job.status)) throw new Error(job.error ?? "the comparison failed");
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
    } finally {
      setWaiting(false);
    }
  });
  const choose = (side: keyof typeof pair, label: string, options: [value: string, text: string][]) => (
    <label>{label}{" "}
      <select value={pair[side]} disabled={waiting} onChange={(e) => { setPair({ ...pair, [side]: e.target.value }); setFound(null); }}>
        <option value="">Choose</option>{options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select>
    </label>
  );
  const options = models.map((m): [string, string] => [m.model_id, called(m)]);
  return (
    <>
      <h3>Model versions</h3>
      {models.length === 0 ? <p>None yet. An accepted repair can be kept as a version.</p> : (
        <div className="scroll" tabIndex={0} role="region" aria-label="Model versions">
          <table>
            <thead><tr><th scope="col">Name</th><th scope="col">Version</th><th scope="col">Added</th><th scope="col">Origin</th><th scope="col">Identity</th><th scope="col">Actions</th></tr></thead>
            <tbody>{models.map((m) => (
              <tr key={m.model_id}>
                <td>{m.name}</td><td>{m.version}</td><td>{time(m.created_at)}</td><td>{m.summary.origin === "import" ? "imported" : "accepted repair"}</td><td><code>{m.fingerprint.slice(0, 12)}</code></td>
                <td>
                  <button className="link" aria-label={`Download ${called(m)}`} onClick={() => void attempt(async () => {
                    const model = await modelFile(`/v1/lab/models/${m.model_id}`);
                    download(`${m.name}-${m.version}.${model.type === "application/zip" ? "zip" : "json"}`, model);
                  })}>Download</button>{" "}
                  {canRun && (confirming === m.model_id
                    ? <><button className="danger" onClick={() => void attempt(async () => { await remove(`/v1/lab/models/${m.model_id}`); setConfirming(""); await load(); })}>Delete this version</button>{" "}<button onClick={() => setConfirming("")}>Keep it</button></>
                    : <button className="link" aria-label={`Delete ${called(m)}`} onClick={() => setConfirming(m.model_id)}>Delete</button>)}
                </td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}
      {canRun && (
        <div className="bar">
          <label>Name for an imported model{" "}<input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} /></label>
          <label>Model file{" "}<input type="file" accept=".json" disabled={!name.trim()} onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void attempt(async () => { await post(`/v1/lab/models/import?${new URLSearchParams({ name: name.trim() })}`, file); await load(); });
          }} /></label>
        </div>
      )}
      {canRun && models.length > 1 && datasets.length > 0 && (
        <>
          <h3>May one version replace another?</h3>
          <div className="bar">
            {choose("first", "In use", options)}{choose("second", "Replacement", options)}{choose("dataset_id", "Judged on the test part of", datasets.map((d) => [d.dataset_id, d.name]))}
            <button disabled={waiting || !pair.first || !pair.second || !pair.dataset_id} onClick={() => void compare()}>Compare</button>
            {waiting && <span role="status">Comparing…</span>}
          </div>
          {found && <Comparison found={found} />}
        </>
      )}
    </>
  );
}
