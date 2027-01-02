import type { CaseFile, Run } from "../api";
import { lower } from "../console";

/** What happened at each stage, beside what should have happened once a person has judged it. */
export default function Trace({ run, reference }: { run: Pick<Run, "input" | "trace">; reference: CaseFile["incident"]["reference"] }) {
  const t = run.trace;
  const stages: [name: string, seen: string, expected?: string | null][] = [
    ["Question", run.input.text],
    ["Source used", t.retrieved.join(", ") || "none", reference?.parsed?.doc as string | undefined],
    ["Raw output", t.raw || "none"],
    ["Parsed", t.parsed ? JSON.stringify(t.parsed) : "could not be parsed", reference?.parsed && JSON.stringify(reference.parsed)],
    ["Deadline tool", t.deadline ?? "not called", reference?.deadline],
    ["Shown to user", t.answer ?? `nothing (${lower(t.error ?? "no answer")})`],
  ];
  const first = stages.find(([, seen, expected]) => expected && expected !== seen)?.[0];
  return (
    <section>
      <h2>Evidence</h2>
      <dl className="trace">
        {stages.map(([name, seen, expected]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>
              {seen}
              {expected && expected !== seen && <span className="expected">{name === first && "First difference. "}Should be {expected}</span>}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
