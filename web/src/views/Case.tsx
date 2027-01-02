import type { AdvanceRelease, CloseIncident, CreateAttribution, CreateDiagnosis, CreateEvaluation, CreatePatch, CreateTraining, JoinIncident, ReviewPatch, TruthReview } from "../requests";
import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { get, post, type Attribution, type CaseFile, type Deployment, type Diagnosis, type Job, type PatchPreview, type Report } from "../api";
import { duration, explain, lower, progressText, time } from "../console";
import { percent, points } from "../format";
import Trace from "./Trace";

type Act = (path: string, body?: unknown, headers?: Record<string, string>) => Promise<void>;
const text = (form: FormData, name: string) => String(form.get(name) ?? "").trim();
const ended = (status: string | null) => ["SUCCEEDED", "FAILED_FINAL", "QUARANTINED", "CANCELLED"].includes(status ?? "");

function Step({ name, state, children }: { name: string; state: string; children: ReactNode }) {
  return (
    <li>
      <h3>{name} <span className="state">{state}</span></h3>
      {children}
    </li>
  );
}

function JobLine({ job }: { job: Job }) {
  return (
    <p className="small">
      Job {lower(job.job_status)}{job.attempts > 1 && `, attempt ${job.attempts}`}, started {time(job.created_at)}
      {!ended(job.job_status) && progressText(job.progress) && `, ${progressText(job.progress)}`}
      {job.finished_at && `, finished ${time(job.finished_at)}`}
      {job.job_error && <>. <span className="problem">{job.job_error}</span></>}
    </p>
  );
}

function TruthForm({ file, act }: { file: CaseFile; act: Act }) {
  const { trace, task } = file.incident;
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const verdict = text(form, "verdict") as TruthReview["verdict"];
    let reference = null;
    if (verdict === "CONFIRMED") {
      try {
        reference = { parsed: JSON.parse(text(form, "parsed")), deadline: text(form, "deadline") || null };
      } catch {
        (event.currentTarget.elements.namedItem("parsed") as HTMLTextAreaElement).setCustomValidity("Not valid JSON");
        event.currentTarget.reportValidity();
        return;
      }
    }
    void act(`/v1/incidents/${file.incident.incident_id}/truth-reviews`, {
      verdict, reference, evidence_ref: text(form, "evidence_ref"), rationale: text(form, "rationale"),
    } satisfies TruthReview);
  };
  return (
    <form className="act" onSubmit={submit}>
      <label>Decision
        <select name="verdict">
          <option value="CONFIRMED">The answer is wrong</option>
          {["RECEIVED", "VALIDATING", "DISPUTED"].includes(file.incident.status) && <option value="INVALID_FEEDBACK">The answer is right</option>}
          {["RECEIVED", "VALIDATING"].includes(file.incident.status) && <option value="DISPUTED">Reviewers disagree</option>}
        </select>
      </label>
      <label>Correct fields
        <textarea name="parsed" rows={3} defaultValue={JSON.stringify(trace.parsed ?? {})} onInput={(e) => e.currentTarget.setCustomValidity("")} />
      </label>
      {task === "policy" && <label>Correct deadline <input name="deadline" type="date" defaultValue={trace.deadline ?? ""} /></label>}
      <label>Evidence <input name="evidence_ref" required maxLength={100} placeholder="Document and revision" /></label>
      <label>Reason <input name="rationale" required maxLength={1000} /></label>
      <button>Record decision</button>
    </form>
  );
}

const CAN_CLOSE = ["NOT_REPRODUCED", "INCONCLUSIVE", "VERIFIED_FIXED"];
const CAN_JOIN = ["RECEIVED", "VALIDATING"];

function EndForm({ file, act }: { file: CaseFile; act: Act }) {
  const { incident_id, status } = file.incident;
  const close = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void act(`/v1/incidents/${incident_id}/close`, { rationale: text(new FormData(event.currentTarget), "rationale") } satisfies CloseIncident);
  };
  const join = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void act(`/v1/incidents/${incident_id}/duplicate`, { canonical_id: text(new FormData(event.currentTarget), "canonical") } satisfies JoinIncident);
  };
  return (
    <>
      {CAN_CLOSE.includes(status) && (
        <form className="act" onSubmit={close}>
          <label>Reason for closing <input name="rationale" required maxLength={1000} /></label>
          <button>Close case</button>
        </form>
      )}
      {CAN_JOIN.includes(status) && (
        <form className="act" onSubmit={join}>
          <label>Same error as case <input name="canonical" required pattern="inc_[0-9a-f]{16}" placeholder="inc_…" /></label>
          <button>Join as duplicate</button>
        </form>
      )}
    </>
  );
}

function DiagnosisForm({ file, act }: { file: CaseFile; act: Act }) {
  const [controls, setControls] = useState<string[]>(file.control_choices.slice(0, 1).map((c) => c.run_id));
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void act("/v1/diagnoses", {
      incident_id: file.incident.incident_id, baseline_digest: file.incident.bundle_digest,
      trusted: { corpus_revision: text(new FormData(event.currentTarget), "corpus") }, control_runs: controls,
    } satisfies CreateDiagnosis);
  };
  const toggle = (id: string) => setControls((now) => (now.includes(id) ? now.filter((c) => c !== id) : [...now, id].slice(-4)));
  return (
    <form className="act" onSubmit={submit}>
      <label>Trusted documents
        <select name="corpus" defaultValue={file.corpora.at(-1)}>{file.corpora.map((c) => <option key={c}>{c}</option>)}</select>
      </label>
      {file.control_choices.length === 0 ? (
        <p>A diagnosis needs an undisputed answer of the same kind as a control. Ask the assistant another question first.</p>
      ) : (
        <div className="choices" role="group" aria-labelledby="control-group">
          <p id="control-group">Controls that must stay correct (1 to 4)</p>
          {file.control_choices.map((c) => (
            <label key={c.run_id}>
              <input type="checkbox" checked={controls.includes(c.run_id)} onChange={() => toggle(c.run_id)} /> {c.question}{" "}
              <span className="label">{c.final_answer}</span>
            </label>
          ))}
        </div>
      )}
      <button disabled={controls.length === 0}>Start diagnosis</button>
    </form>
  );
}

function Comparisons({ id }: { id: string }) {
  const [found, setFound] = useState<Diagnosis | null>(null);
  useEffect(() => void get<Diagnosis>(`/v1/diagnoses/${id}`).then(setFound, () => setFound(null)), [id]);
  if (!found) return null;
  const ranks = found.reproduction?.passage_rank;
  const place = (rank: number | null) => rank === null ? "left out" : rank === 1 ? "read first" : `in place ${rank}, too low to be read`;
  return (
    <>
    {found.reproduction && <p className="small">The error returned in {found.reproduction.failures} of {found.reproduction.attempts} repeats.</p>}
    {ranks && <p className="small">Passage <code>{found.reproduction!.passage}</code>: {place(ranks.recorded)} in the recorded search, {place(ranks.trusted)} with the trusted one.</p>}
    {found.comparisons.length > 0 && <div className="scroll" tabIndex={0} role="region" aria-label="Component comparisons">
      <table>
        <caption>One component at a time replaced by its trusted version</caption>
        <thead><tr><th scope="col">Replaced</th><th scope="col">Fixes the answer</th><th scope="col">Failure returns when undone</th><th scope="col">Controls kept</th><th scope="col">First difference</th></tr></thead>
        <tbody>
          {found.comparisons.map((c) => (
            <tr key={c.intervention}>
              <th scope="row">{c.intervention}</th><td>{c.target_recovered ? "yes" : "no"}</td>
              <td>{c.reverted_failure === null ? "not tested" : c.reverted_failure ? "yes" : "no"}</td>
              <td>{c.controls_passed} of {c.controls_total}</td><td>{c.detail.divergence ?? "none"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>}
    </>
  );
}

function RankForm({ diagnosis, file, act }: { diagnosis: string; file: CaseFile; act: Act }) {
  const [others, setOthers] = useState(() => file.poolable.map((p) => p.diagnosis_id));
  const toggle = (id: string) => setOthers((now) => (now.includes(id) ? now.filter((d) => d !== id) : [...now, id]));
  // A diagnosis picked here may have been repaired elsewhere since; only listed ones are sent.
  const pooled = file.poolable.map((p) => p.diagnosis_id).filter((d) => others.includes(d));
  return (
    <div className="act">
      {file.poolable.length > 0 && (
        <div className="choices" role="group" aria-labelledby="rank-group">
          <p id="rank-group">Repair together with other learned errors</p>
          {file.poolable.map((p) => (
            <label key={p.diagnosis_id}>
              <input type="checkbox" checked={others.includes(p.diagnosis_id)} onChange={() => toggle(p.diagnosis_id)} /> {p.question}
            </label>
          ))}
        </div>
      )}
      <button onClick={() => void act("/v1/attributions", { diagnosis_id: diagnosis, pooled_with: pooled, retrieval_budget: 500, top_k: pooled.length ? 120 : 50 } satisfies CreateAttribution)}>
        {pooled.length ? `Rank training records for ${pooled.length + 1} incidents` : "Rank training records"}
      </button>
    </div>
  );
}

function Suspects({ id, incidents, canPropose, act }: { id: string; incidents: string[]; canPropose: boolean; act: Act }) {
  const [found, setFound] = useState<Attribution | null>(null);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [teach, setTeach] = useState(incidents.length > 1);
  useEffect(() => void get<Attribution>(`/v1/attributions/${id}`).then(setFound, () => setFound(null)), [id]);
  if (!found) return null;
  const changed = found.candidates.filter((c) => (edits[c.example_id] ?? c.answer) !== c.answer);
  const propose = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const [incident, ...others] = incidents;
    if (!incident) return;
    const evidence = text(new FormData(event.currentTarget), "evidence");
    void act("/v1/patches", {
      incident_id: incident, pooled_with: others, teach_answers: teach, parent_revision: found.dataset_revision,
      // A correction covers the copies of a record too, or they would contradict it.
      items: changed.flatMap((c) => [c, ...c.copies].map((r) => ({
        operation: "REPLACE" as const, example_id: r.example_id, original_sha256: r.record_sha256, new_answer: edits[c.example_id], evidence,
      }))),
    } satisfies CreatePatch);
  };
  return (
    <form onSubmit={propose}>
      <div className="scroll tall" tabIndex={0} role="region" aria-label="Suspected training records">
        <table className="records">
          <caption>Most suspicious training records. A high rank is a reason to look, not proof.</caption>
          <thead><tr><th scope="col">Rank</th><th scope="col">Training text and its label</th><th scope="col">Harm score</th><th scope="col">Checkpoints that agree</th><th scope="col">Keyword rank</th><th scope="col">Embedding rank</th></tr></thead>
          <tbody>
            {found.candidates.map((c) => (
              <tr key={c.example_id}>
                <td>{c.harm_rank}</td>
                <td>
                  <span className="passage">{c.prompt}</span>
                  {c.copies.length > 0 && <span className="small">Also stored as {c.copies.length} {c.copies.length === 1 ? "copy" : "copies"}, ranked {c.copies.map((r) => r.harm_rank).join(", ")}</span>}
                  {canPropose ? (
                    <textarea rows={2} aria-label={`Label of record ranked ${c.harm_rank}`} value={edits[c.example_id] ?? c.answer}
                      onChange={(e) => setEdits({ ...edits, [c.example_id]: e.target.value })} />
                  ) : <code>{c.answer}</code>}
                </td>
                <td>{c.suspected_harm.toPrecision(3)}</td><td>{c.per_checkpoint.filter((v) => Math.sign(v) === Math.sign(c.suspected_harm)).length} of {c.per_checkpoint.length}</td><td>{c.lexical_rank}</td><td>{c.dense_rank}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canPropose && (
        <div className="act">
          <label>Reason for the changes <input name="evidence" required maxLength={500} /></label>
          <label className="check">
            <input type="checkbox" checked={teach} onChange={(e) => setTeach(e.target.checked)} /> Also add the confirmed{" "}
            {incidents.length === 1 ? "answer" : `answers of ${incidents.length} incidents`} as training records
          </label>
          <button disabled={changed.length === 0 && !teach}>{changed.length ? `Propose ${changed.length} corrected ${changed.length === 1 ? "label" : "labels"}` : "Propose the confirmed answers"}</button>
        </div>
      )}
    </form>
  );
}

const cost = ({ seconds, measured_runs }: NonNullable<PatchPreview["retraining"]>) =>
  seconds === null ? "No earlier training to estimate the time from." : `About ${duration(seconds)} to retrain, from ${measured_runs} earlier ${measured_runs === 1 ? "run" : "runs"}.`;

function Changes({ id }: { id: string }) {
  const [found, setFound] = useState<PatchPreview | null>(null);
  const [problem, setProblem] = useState("");
  useEffect(() => void get<PatchPreview>(`/v1/patches/${id}/preview`).then(setFound, (error: unknown) => setProblem(explain(error))), [id]);
  if (problem) return <p className="problem">{problem}</p>;
  if (!found) return <p role="status">Loading changes…</p>;
  if (found.after) {
    return <ul>{Object.entries(found.after).map(([name, value]) => <li key={name}>{lower(name)}: <del>{String(found.before?.[name] ?? "none")}</del> <ins>{String(value)}</ins></li>)}</ul>;
  }
  const { items = [], conflicts = [], also_changed_by: others = [], retraining } = found;
  return (
    <>
      {conflicts.length > 0 && (
        <p className="problem">{conflicts.length} other {conflicts.length === 1 ? "record asks" : "records ask"} the same and would keep a different label: {conflicts.slice(0, 5).map((c) => c.other).join(", ")}{conflicts.length > 5 && " and more"}.</p>
      )}
      {others.length > 0 && <p className="problem">Another open change touches the same records: {others.join(", ")}. Only one of them can be applied.</p>}
      {retraining && <p className="small">{items.length} of {found.records} records. {cost(retraining)}</p>}
      <details>
        <summary>Old and new label of {items.length} {items.length === 1 ? "record" : "records"}</summary>
        <ul className="diff">
          {items.map((i) => (
            <li key={i.example_id}>
              <span className="passage">{i.prompt}</span>
              {i.old_answer !== null && <del>{i.old_answer}</del>} {i.new_answer !== null ? <ins>{i.new_answer}</ins> : <strong>removed</strong>}
            </li>
          ))}
        </ul>
      </details>
    </>
  );
}

function Evaluated({ id }: { id: string }) {
  const [report, setReport] = useState<Report | null>(null);
  useEffect(() => void get<Report>(`/v1/reports/${id}`).then(setReport, () => setReport(null)), [id]);
  if (!report?.evidence) return null;
  const { evidence, transitions } = report;
  const count = (suite: string, before: boolean, after: boolean) =>
    transitions.filter((t) => t.suite === suite && t.baseline_pass === before && t.candidate_pass === after).reduce((n, t) => n + t.cases, 0);
  const worst = [...evidence.subgroups].sort((a, b) => a.delta - b.delta).slice(0, 3);
  const save = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 1)], { type: "application/json" }));
    const link = Object.assign(document.createElement("a"), { href: url, download: `${id}.json` });
    link.click();
    URL.revokeObjectURL(url);
  };
  return (
    <>
      <div className="scroll" tabIndex={0} role="region" aria-label="Answers before and after">
        <table>
          <caption>Hidden questions, answered by the released version and by the candidate</caption>
          <thead><tr><th scope="col">Questions</th><th scope="col">Right in both</th><th scope="col">Fixed</th><th scope="col">Broken</th><th scope="col">Wrong in both</th></tr></thead>
          <tbody>
            {[["lockbox", "New questions"], ["retention", "Other skills"]].map(([suite, label]) => (
              <tr key={suite}><th scope="row">{label}</th><td>{count(suite!, true, true)}</td><td>{count(suite!, false, true)}</td><td>{count(suite!, true, false)}</td><td>{count(suite!, false, false)}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>
        Gain at least {evidence.benefit_lower === null ? "unknown" : points(evidence.benefit_lower)}, breakage at most {evidence.retention_regression_upper === null ? "unknown" : percent(evidence.retention_regression_upper)} (95% bounds), {evidence.critical_failures ?? "unknown"} critical errors.
      </p>
      {worst.length > 0 && <p className="small">Weakest groups: {worst.map((g) => `${g.name} ${points(g.delta)} (${g.support} questions)`).join("; ")}.</p>}
      <button onClick={save}>Download this report</button>
    </>
  );
}

function PatchStep({ patch, file, may, act }: { patch: CaseFile["patches"][number]; file: CaseFile; may: (role: string) => boolean; act: Act }) {
  const trained = file.training.some((t) => t.patch_id === patch.patch_id);
  const review = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const pressed = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement;
    void act(`/v1/patches/${patch.patch_id}/reviews`, {
      digest: patch.digest, decision: pressed.value as ReviewPatch["decision"], statement: text(new FormData(event.currentTarget), "statement"),
    } satisfies ReviewPatch);
  };
  return (
    <Step name={patch.kind === "dataset" ? "Label changes" : "Configuration change"} state={lower(patch.status)}>
      <Changes id={patch.patch_id} />
      {may("patch_reviewer") && patch.status === "SUBMITTED" && (
        <form className="act" onSubmit={review}>
          <label>What you checked <input name="statement" required maxLength={1000} /></label>
          <button value="APPROVE">Approve</button> <button value="REJECT" className="danger">Reject</button>
        </form>
      )}
      {may("ml_operator") && patch.status === "APPROVED" && patch.kind === "configuration" && (
        <button onClick={() => void act(`/v1/patches/${patch.patch_id}/apply`)}>Build candidate</button>
      )}
      {may("ml_operator") && patch.kind === "dataset" && !trained && ["APPROVED", "APPLIED"].includes(patch.status) && (
        <div className="act">
          <button onClick={() => void act("/v1/training-runs", { patch_id: patch.patch_id } satisfies CreateTraining)}>Retrain from scratch</button>
          <button onClick={() => void act("/v1/training-runs", { patch_id: patch.patch_id, method: "continue" } satisfies CreateTraining)}>Update the deployed model</button>
          <p className="small">Updating disturbs other answers less, but learns little from a small review.</p>
        </div>
      )}
    </Step>
  );
}

const NEXT: Record<string, string> = { ELIGIBLE: "Start shadow stage", SHADOW: "Send to 5% of users", CANARY_05: "Send to 25% of users", CANARY_25: "Send to all users" };

export default function Case({ id, roles, version, deployment, onChange }: {
  id: string; roles: string[]; version: number; deployment: Deployment | null; onChange: () => void;
}) {
  const [file, setFile] = useState<CaseFile | null>(null);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    try {
      setFile(await get<CaseFile>(`/v1/incidents/${id}`));
    } catch (error) {
      setProblem(explain(error));
    }
  }, [id]);
  useEffect(() => void load(), [load, version]);

  const act: Act = async (path, body, headers) => {
    setBusy(true);
    try {
      await post(path, body, headers);
      setProblem("");
    } catch (error) {
      setProblem(explain(error));
    }
    await load();
    setBusy(false);
    onChange();
  };
  if (!file) return problem ? <p role="alert" className="problem">{problem}</p> : <p role="status">Loading case…</p>;
  const may = (role: string) => roles.includes(role);
  const { incident } = file;
  const latest = file.diagnoses.at(-1);
  const repairable = latest?.causes?.filter((c) => c === "source") ?? [];
  // A reopened case gets a new diagnosis, and its earlier ranking and patches are history.
  const ranked = file.attributions.some((a) => latest && a.created_at >= latest.created_at);
  const patched = incident.status !== "DIAGNOSED" && file.patches.some((p) => !["REJECTED", "STALE", "EXPIRED", "SUPERSEDED"].includes(p.status));
  return (
    <>
    <section aria-label="Case">
      <a className="back" href="#/console/cases">All reported answers</a>
      <h2>Case: {incident.input.text}</h2>
      {incident.text_removed_at && <p>The question was deleted on {time(incident.text_removed_at)} because it held personal data. This case can no longer be repeated.</p>}
      {problem && <p role="alert" className="problem">{problem}</p>}
      <fieldset disabled={busy} className="steps">
        <ol>
          <Step name="Correct answer" state={file.reviews.length ? lower(file.reviews.at(-1)!.verdict) : "waiting for an adjudicator"}>
            {file.reviews.map((r) => <p key={r.created_at}>{r.rationale} <span className="small">Evidence: {r.evidence_ref}, {time(r.created_at)}</span></p>)}
            {may("adjudicator") && ["RECEIVED", "VALIDATING", "DISPUTED", "NOT_REPRODUCED", "INCONCLUSIVE", "VERIFIED_FIXED", "CLOSED"].includes(incident.status) && <TruthForm file={file} act={act} />}
          </Step>
          {(file.diagnoses.length > 0 || incident.status === "CONFIRMED") && (
            <Step name="Diagnosis" state={latest?.verdict ? lower(latest.verdict) : latest ? lower(latest.job_status) : "not started"}>
              {file.diagnoses.map((d) => (
                <div key={d.diagnosis_id}>
                  {d.causes?.length ? <p>Cause: <strong>{d.causes.join(" and ")}</strong>. {d.reason}</p> : d.reason && <p>{d.reason}</p>}
                  <JobLine job={d} />
                  {ended(d.job_status) && <Comparisons id={d.diagnosis_id} />}
                </div>
              ))}
              {may("ml_operator") && incident.status === "CONFIRMED" && (!latest || ended(latest.job_status)) && <DiagnosisForm file={file} act={act} />}
              {may("ml_operator") && latest?.verdict === "COMPONENT" && repairable.length > 0 && !patched && deployment && (
                <button onClick={() => void act("/v1/patches", { incident_id: id, parent_revision: deployment.stable_digest, changes: latest.plan.trusted } satisfies CreatePatch)}>
                  Propose the trusted version
                </button>
              )}
            </Step>
          )}
          {latest?.verdict === "LEARNED" && (
            <Step name="Training records" state={file.attributions.length ? lower(file.attributions.at(-1)!.job_status) : "not ranked"}>
              {file.attributions.map((a) => (
                <div key={a.attribution_id}>
                  <JobLine job={a} />
                  {a.incidents.length > 1 && <p>Ranked for {a.incidents.length} incidents together.</p>}
                  {a.job_status === "SUCCEEDED" && <Suspects id={a.attribution_id} incidents={[id, ...a.incidents.filter((i) => i !== id)]} canPropose={may("ml_operator") && !patched} act={act} />}
                </div>
              ))}
              {may("ml_operator") && !ranked && (
                <RankForm diagnosis={latest.diagnosis_id} file={file} act={act} />
              )}
            </Step>
          )}
          {file.patches.map((p) => <PatchStep key={p.patch_id} patch={p} file={file} may={may} act={act} />)}
          {file.training.map((t) => (
            <Step key={t.train_run_id} name="Retraining" state={lower(t.job_status)}>
              <JobLine job={t} />
              {t.result && <p>{t.result.steps} steps, final loss {t.result.final_loss.toFixed(3)}{t.result.resumed_from_step ? `, resumed from step ${t.result.resumed_from_step}` : ""}</p>}
              {may("ml_operator") && !ended(t.job_status) && <button onClick={() => void act(`/v1/jobs/${t.job_id}/cancel`)}>Cancel training</button>}
            </Step>
          ))}
          {file.candidates.map((c) => (
            <Step key={c.candidate_id} name="Release check" state={c.decision ? lower(c.decision.outcome) : lower(c.job_status ?? c.status)}>
              {c.job_error && <p className="problem">{c.job_error}</p>}
              {c.decision && c.decision.reasons.length > 0 && <ul>{c.decision.reasons.map((r) => <li key={r}>{lower(r)}</li>)}</ul>}
              {c.decision && c.evaluation_id && ["ml_operator", "evaluator", "release_maintainer", "auditor"].some(may) && <Evaluated id={c.evaluation_id} />}
              {may("ml_operator") && ["BUILT", "HELD"].includes(c.status) && (
                <button onClick={() => void act("/v1/evaluations", { candidate_id: c.candidate_id } satisfies CreateEvaluation)}>Test on hidden cases</button>
              )}
              {may("release_maintainer") && NEXT[c.status] && deployment && c.evaluation_id && (
                <button onClick={() => void act("/v1/releases", { candidate_id: c.candidate_id, evaluation_id: c.evaluation_id! } satisfies AdvanceRelease, { "If-Match": String(deployment.generation) })}>
                  {NEXT[c.status]}
                </button>
              )}
              <p className="small">Candidate is {lower(c.status)}.</p>
            </Step>
          ))}
          {(["CLOSED", "VERIFIED_FIXED", "DUPLICATE"].includes(incident.status) || (may("adjudicator") && [...CAN_CLOSE, ...CAN_JOIN].includes(incident.status))) && (
            <Step name="Outcome" state={lower(incident.status)}>
              {incident.canonical_id && <p>Handled with case <code>{incident.canonical_id}</code>.</p>}
              {may("adjudicator") && <EndForm file={file} act={act} />}
            </Step>
          )}
        </ol>
      </fieldset>
    </section>
    <aside aria-label="Evidence"><Trace run={incident} reference={incident.reference} /></aside>
    </>
  );
}
