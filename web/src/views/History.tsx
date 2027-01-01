import { useEffect, useState } from "react";
import { percent } from "../format";
import { forget, forgetAll, list, type Saved } from "../lab/history";
import { download } from "./live/parts";

const OUTCOME: Record<string, string> = { ELIGIBLE: "Accepted", HOLD: "Not enough evidence", REJECT: "Rejected" };

export function History() {
  const [items, setItems] = useState<Saved[] | null>(null);
  const [failed, setFailed] = useState(false);
  const load = () => void list().then(setItems, () => setFailed(true));
  useEffect(load, []);
  if (failed) return <p role="alert">This browser does not allow the site to store anything, so there is no history.</p>;
  if (!items) return <p role="status">Loading…</p>;
  if (!items.length) return <p>No finished experiment yet. <a href="#/live">Start one</a>; it appears here once a repair has been judged.</p>;
  return (
    <>
      <div className="scroll" tabIndex={0} role="region" aria-label="Earlier experiments">
        <table>
          <caption>Experiments run in this browser, newest first. The last 50 are kept, without the data.</caption>
          <thead><tr><th scope="col">Time</th><th scope="col">Data</th><th scope="col">Accuracy before and after</th><th scope="col">Verdict</th><th scope="col">Report</th><th scope="col"><span className="hidden">Delete</span></th></tr></thead>
          <tbody>{items.map((i) => (
            <tr key={i.id}>
              <td>{new Date(i.at).toLocaleString()}</td><td>{i.name}</td><td>{percent(i.accuracy[0])}, {percent(i.accuracy[1])}</td><td>{OUTCOME[i.outcome] ?? i.outcome}</td>
              <td><button className="link" onClick={() => download(`antibody-${i.at.slice(0, 10)}.json`, i.report)}>Download</button></td>
              <td><button className="link" aria-label={`Delete the experiment of ${new Date(i.at).toLocaleString()}`} onClick={() => void forget(i.id).then(load)}>Delete</button></td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      <p><button className="danger" onClick={() => void forgetAll().then(load)}>Delete all</button></p>
    </>
  );
}
