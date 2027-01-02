import { useState, type FormEvent } from "react";
import { get, post, type Run } from "../api";
import { explain, lower } from "../console";
import type { CreateFeedback, CreateRun } from "../requests";

const TODAY = () => new Date().toLocaleDateString("sv");
const REASONS: [CreateFeedback["reason"], string][] = [
  ["WRONG_FIELD", "A detail in the answer is wrong"],
  ["WRONG_DEADLINE", "The date is wrong"],
  ["FORBIDDEN_ACTION", "It does something I did not ask for"],
  ["UNCLEAR", "I cannot tell what it means"],
];

function Report({ run, onDone }: { run: string; onDone: () => void }) {
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const send = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setProblem("");
    try {
      await post("/v1/feedback", {
        run_id: run, reason: form.get("reason") as CreateFeedback["reason"],
        evidence_ref: String(form.get("evidence")).trim() || null, personal: form.get("personal") === "on",
      } satisfies CreateFeedback);
      setSent(true);
      onDone();
    } catch (error) {
      setProblem(explain(error));
    } finally {
      setBusy(false);
    }
  };
  if (sent) return <p role="status">Reported. A person will check it; its state is under Your reports.</p>;
  return (
    <form className="signin" onSubmit={(e) => void send(e)}>
      <label>What is wrong <select name="reason">{REASONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label>Where the right answer stands <input name="evidence" maxLength={100} placeholder="for example KB-117@2" /></label>
      <label className="check"><input type="checkbox" name="personal" /> The question holds personal data. Delete its text after 30 days.</label>
      {problem && <p role="alert" className="problem">{problem}</p>}
      <button disabled={busy}>Report this answer</button>
    </form>
  );
}

/** Ask the released assistant a question and report the answer if it is wrong. */
export default function Ask({ canReport, onChange }: { canReport: boolean; onChange: () => void }) {
  const [task, setTask] = useState<CreateRun["input"]["task"]>("policy");
  const [answer, setAnswer] = useState<{ run_id: string; answer: string | null; error: string | null } | null>(null);
  const [sources, setSources] = useState<string[]>([]);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const ask = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setProblem("");
    setAnswer(null);
    try {
      const found = await post<NonNullable<typeof answer>>("/v1/runs", {
        input: { task, text: String(form.get("text")), start_date: task === "policy" ? String(form.get("start")) : null }, task_time: TODAY(),
      } satisfies CreateRun);
      const run = await get<Run>(`/v1/runs/${found.run_id}`);
      setSources(run.trace.retrieved);
      setAnswer(found);
    } catch (error) {
      setProblem(explain(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section>
      <h2>Ask the assistant</h2>
      <form className="signin" onSubmit={(e) => void ask(e)}>
        <label>
          Kind of question
          <select value={task} onChange={(e) => setTask(e.target.value as typeof task)}>
            <option value="policy">A deadline in a shop policy</option>
            <option value="extract">An order to read</option>
          </select>
        </label>
        <label>Question <textarea name="text" rows={3} required maxLength={500} placeholder={task === "policy" ? "How long do I have to return my kettle?" : "Please order 12 mugs."} /></label>
        {task === "policy" && <label>Delivered on <input type="date" name="start" required defaultValue={TODAY()} /></label>}
        {problem && <p role="alert" className="problem">{problem}</p>}
        <button disabled={busy}>{busy ? "Answering…" : "Ask"}</button>
      </form>
      <div aria-live="polite">
        {answer && (
          <>
            <h3>Answer</h3>
            <p className="asked">{answer.answer ?? `The assistant gave no answer: ${lower(answer.error ?? "unknown reason")}.`}</p>
            {sources.length > 0 && <p className="small">Source: {sources.join(", ")}</p>}
          </>
        )}
      </div>
      {answer && canReport && <Report key={answer.run_id} run={answer.run_id} onDone={onChange} />}
    </section>
  );
}
