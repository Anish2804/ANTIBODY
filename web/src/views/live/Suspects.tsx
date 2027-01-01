import { useState } from "react";
import { METHODS, type Method } from "../../lab/attribution";
import type { Doubt, Investigation, Suspect } from "../../lab/experiment";
import { METHOD_NAMES, METHOD_NOTES, label as readable, seconds, type Ranking } from "../../lab/words";
import { Agreement, Hint, Removal } from "./parts";

/** What the reviewer decided about one record: nothing, removal, or a label. */
export type Decisions = Record<string, { text: string; label: string; to: string | null }>;

function Decide({ id, text, label, suggestion, labels, decisions, onDecide }: {
  id: string; text: string; label: string; suggestion: string; labels: string[]; decisions: Decisions; onDecide: (next: Decisions) => void;
}) {
  const made = decisions[id];
  const change = (value: string) => {
    const { [id]: _, ...rest } = decisions;
    onDecide(value === "keep" ? rest : { ...rest, [id]: { text, label, to: value === "remove" ? null : value.slice(3) } });
  };
  const ordered = [suggestion, ...labels.filter((l) => l !== suggestion)].filter((l) => l !== label);
  return (
    <select aria-label={`Decision for ${id}`} value={!made ? "keep" : made.to === null ? "remove" : `to:${made.to}`} onChange={(e) => change(e.target.value)}>
      <option value="keep">Keep</option>
      <option value="remove">Remove</option>
      {ordered.map((l) => <option key={l} value={`to:${l}`}>Relabel: {readable(l)}</option>)}
    </select>
  );
}

export function Suspects({ found, labels, planted, decisions, onDecide }: {
  found: Investigation; labels: string[]; planted: string[]; decisions: Decisions; onDecide: (next: Decisions) => void;
}) {
  const widest = Math.max(...found.suspects.map((s) => Math.abs(s.score)), 1e-12);
  const hits = found.suspects.filter((s) => planted.includes(s.id)).length;
  return (
    <>
      <p>
        The {found.suspects.length} records out of {found.records.toLocaleString("en")} that pushed hardest towards the wrong {found.targets.length === 1 ? "answer" : "answers"}.
        A high place is a reason to read a record, not proof that it is wrong. You decide.
      </p>
      {planted.length > 0 && <p>{hits} of these {found.suspects.length} are among the {planted.length} planted errors ({((planted.length / found.records) * 100).toFixed(0)}% of all training records).</p>}
      <div className="scroll" tabIndex={0} role="region" aria-label="Suspected training records">
        <table className="suspects">
          <thead><tr><th scope="col">Rank</th><th scope="col">Training record</th><th scope="col">Label</th><th scope="col">Estimated harm</th><th scope="col">Your decision</th></tr></thead>
          <tbody>
            {found.suspects.map((s: Suspect) => (
              <tr key={s.id} className={decisions[s.id] ? "decided" : undefined}>
                <td className="rank number">{s.rank}</td>
                <td>{s.text}<span className="label">{s.id}{planted.includes(s.id) && <span className="flag">planted error</span>}</span></td>
                <td data-name="Label">{readable(s.label)}</td>
                <td data-name="Harm" className="number" title={(Object.entries(s.ranks) as [Ranking, number][]).map(([m, place]) => `${METHOD_NAMES[m]}: rank ${place}`).join("\n")}>
                  {s.score.toPrecision(2)}
                  <span className="track small-track"><span className="fill" style={{ width: `${Math.max(0, s.score / widest) * 100}%` }} /></span>
                </td>
                <td data-name="Decision"><Decide {...s} suggestion={s.best_label} labels={labels} decisions={decisions} onDecide={onDecide} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {found.verification && (
        <div className="pair checked">
          {found.verification.records && found.verification.agreement && <div><h3>Is the estimate right?</h3><Agreement records={found.verification.records} agreement={found.verification.agreement} /></div>}
          <div>
            <h3>Does it beat simpler methods?</h3>
            <Removal found={found.verification} />
            {found.methods.map((m) => <Hint key={m} term={METHOD_NAMES[m]}>{METHOD_NOTES[m]} Took {seconds(found.method_seconds[m] ?? 0)}.</Hint>)}
          </div>
        </div>
      )}
    </>
  );
}

export function Doubts({ found, language, labels, planted, decisions, onDecide }: {
  found: Doubt[]; language: boolean; labels: string[]; planted: string[]; decisions: Decisions; onDecide: (next: Decisions) => void;
}) {
  const [open, setOpen] = useState(true);
  return (
    <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Labels that the rest of the data does not support</summary>
      <p>{language ? "The model gave these labels the least chance while it was learning" : "Each label was checked by a model that had not seen it"}. These {found.length} look least likely, for any question.</p>
      <div className="scroll tall" tabIndex={0} role="region" aria-label="Doubtful labels">
        <table className="suspects">
          <thead><tr><th scope="col">Training record</th><th scope="col">Label</th><th scope="col">More likely</th><th scope="col">Your decision</th></tr></thead>
          <tbody>
            {found.map((d) => (
              <tr key={d.id} className={decisions[d.id] ? "decided" : undefined}>
                <td>{d.text}<span className="label">{d.id}{planted.includes(d.id) && <span className="flag">planted error</span>}</span></td>
                <td data-name="Label">{readable(d.label)}</td><td data-name="More likely">{readable(d.suggested)}</td>
                <td data-name="Decision"><Decide {...d} suggestion={d.suggested} labels={labels} decisions={decisions} onDecide={onDecide} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export const ALL_METHODS: Method[] = [...METHODS];
