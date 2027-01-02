import { useEffect, useState } from "react";
import { get, type IncidentRow } from "../api";
import { explain, lower, time } from "../console";

type Field = "status" | "severity" | "task";
type Counts = Record<Field, Record<string, number>>;
interface Page {
  items: IncidentRow[];
  next_cursor: string | null;
  counts?: Counts;
}

const FIELDS: Field[] = ["status", "severity", "task"];
const LABELS: Record<Field, string> = { status: "Status", severity: "Severity", task: "Task" };
const NONE: Record<Field, string> = { status: "", severity: "", task: "" };

/** Reported answers, newest first. Filters and older pages stay while events reload the newest page. */
export function Queue({ version, selected }: { version: number; selected?: string }) {
  const [filter, setFilter] = useState(NONE);
  const [counts, setCounts] = useState<Counts | null>(null);
  const [list, setList] = useState<{ of: string; rows: IncidentRow[]; cursor: string | null } | null>(null);
  const [problem, setProblem] = useState("");
  const chosen = FIELDS.filter((f) => filter[f]).map((f) => `&${f}=${encodeURIComponent(filter[f])}`).join("");

  useEffect(() => {
    let current = true;
    get<Page>(`/v1/incidents?counts=true${chosen}`).then(
      (found) => {
        if (!current) return;
        setCounts(found.counts ?? null);
        setList((old) => {
          const end = found.items.at(-1)?.created_at;
          const older = old?.of === chosen && end && found.next_cursor ? old.rows.filter((r) => r.created_at < end) : [];
          return { of: chosen, rows: [...found.items, ...older], cursor: older.length ? old!.cursor : found.next_cursor };
        });
        setProblem("");
      },
      (error: unknown) => current && setProblem(explain(error)),
    );
    return () => {
      current = false;
    };
  }, [chosen, version]);

  const more = async (cursor: string) => {
    try {
      const found = await get<Page>(`/v1/incidents?cursor=${encodeURIComponent(cursor)}${chosen}`);
      setList((old) => (old?.cursor === cursor ? { ...old, rows: [...old.rows, ...found.items], cursor: found.next_cursor } : old));
    } catch (error) {
      setProblem(explain(error));
    }
  };

  const rows = list?.rows ?? [];
  const cursor = list?.cursor;
  return (
    <section>
      <h2>Reported answers</h2>
      {counts && (
        <div className="filters">
          {FIELDS.map((field) => (
            <label key={field}>
              {LABELS[field]}
              <select value={filter[field]} onChange={(e) => setFilter({ ...filter, [field]: e.target.value })}>
                <option value="">All</option>
                {Object.entries(counts[field]).sort().map(([value, n]) => (
                  <option key={value} value={value}>{lower(value)} ({n})</option>
                ))}
              </select>
            </label>
          ))}
        </div>
      )}
      {problem && <p role="alert" className="problem">{problem}</p>}
      {list && rows.length === 0 && <p>{chosen ? "No reported answer matches." : "No reported answers yet."}</p>}
      {rows.length > 0 && (
        <ul className="queue">
          {rows.map((i) => (
            <li key={i.incident_id}>
              <a href={`#/console/cases/${i.incident_id}`} aria-current={selected === i.incident_id || undefined}>
                <strong>{i.final_answer ?? "No answer shown"}</strong>
                <span className="small">
                  {lower(i.status)}, <span className={i.severity}>{i.severity} severity</span>,{" "}
                  {i.reports} {i.reports === 1 ? "report" : "reports"}
                </span>
                <span className="small">
                  {i.evidence.length ? `On record: ${i.evidence.join(", ")}` : "Nothing on record yet"}
                </span>
                <span className="small">{time(i.created_at)}, version <code>{i.bundle_digest.slice(0, 8)}</code></span>
              </a>
            </li>
          ))}
        </ul>
      )}
      {cursor && <button onClick={() => void more(cursor)}>Show older</button>}
    </section>
  );
}
