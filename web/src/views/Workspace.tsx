import { useEffect, useState } from "react";
import { get, remove } from "../api";
import { explain, time } from "../console";
import { ServiceRuntime } from "../lab/service";
import Live from "./Live";
import { download } from "./live/parts";

interface StoredDataset { dataset_id: string; name: string; summary: { records: number; licence: string }; created_at: string }
interface StoredExperiment { experiment_id: string; dataset: string; settings: { features: string; l2: number }; planted: number; outcome: string | null; created_at: string }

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
                <td>{e.settings.features === "words" ? "word statistics" : "MiniLM"}</td>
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
                ? <><button className="danger" onClick={() => void attempt(async () => { await remove(`/v1/lab/datasets/${d.dataset_id}`); setConfirming(""); await load(); })}>Delete it and its experiments</button>{" "}<button onClick={() => setConfirming("")}>Keep it</button></>
                : <button className="link" aria-label={`Delete ${d.name}`} onClick={() => setConfirming(d.dataset_id)}>Delete</button>)}
            </li>
          ))}</ul>
        </>
      )}
    </section>
  );
}
