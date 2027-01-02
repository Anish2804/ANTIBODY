import type { Rollback } from "../requests";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { duration, explain, lower, progressText, time } from "../console";
import Case from "./Case";
import { Queue } from "./Queue";
import Workspace from "./Workspace";
import {
  ApiError, get, post, rememberCsrf, remove,
  type Conduct, type Deployment, type Health, type IncidentRow, type Me, type OwnReport, type Regression, type Run, type Shadow, type TrainingRun,
} from "../api";
import { OwnReports, Regressions, ShadowDifferences, StandingOut, TrainingRuns } from "./Listings";

function SignIn({ onDone, notice }: { onDone: () => void; notice: string }) {
  const [problem, setProblem] = useState(notice);
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    try {
      const { csrf_token } = await post<{ csrf_token: string }>("/v1/session", Object.fromEntries(form));
      rememberCsrf(csrf_token);
      onDone();
    } catch (error) {
      setProblem(explain(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="signin" onSubmit={submit}>
      <p>
        The console works against a running ANTIBODY service. The four investigation pages need no
        account.
      </p>
      <label>Tenant <input name="tenant" required autoComplete="organization" /></label>
      <label>Account <input name="login" required autoComplete="username" /></label>
      <label>Password <input name="password" type="password" required autoComplete="current-password" /></label>
      {problem && <p role="alert" className="problem">{problem}</p>}
      <button disabled={busy}>Sign in</button>
    </form>
  );
}

function Trace({ run }: { run: Run }) {
  const t = run.trace;
  const stages: [string, string][] = [
    ["Question", run.input.text],
    ["Source used", t.retrieved.join(", ") || "none"],
    ["Raw output", t.raw || "none"],
    ["Parsed", t.parsed ? JSON.stringify(t.parsed) : "could not be parsed"],
    ["Deadline tool", t.deadline ?? "not called"],
    ["Shown to user", t.answer ?? `nothing (${lower(t.error ?? "no answer")})`],
  ];
  return (
    <dl className="trace">
      {stages.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
    </dl>
  );
}

function Rollout({ state, shadow, canAct, onChange }: { state: Deployment; shadow: Shadow | null; canAct: boolean; onChange: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [problem, setProblem] = useState("");
  const rollback = async () => {
    try {
      await post("/v1/releases/rollback", { reason: "Operator request" } satisfies Rollback, { "If-Match": String(state.generation) });
      setProblem("");
    } catch (error) {
      setProblem(explain(error));
    }
    setConfirming(false);
    onChange();
  };
  const unverified = state.recoveries.find((r) => r.verified_at === null);
  const retry = async (id: string) => {
    try {
      await post(`/v1/recoveries/${id}/retry`);
      setProblem("");
    } catch (error) {
      setProblem(explain(error));
    }
    onChange();
  };
  const stage = state.candidate_id
    ? state.shadow ? "in shadow, serving nobody" : `serving ${Math.round(state.share * 100)}% of users`
    : "none";
  return (
    <section>
      <h2>Deployment</h2>
      {!state.available && (
        <div role="alert">
          <p className="problem">Service is closed: the last recovery has not been verified.</p>
          {canAct && unverified && <button onClick={() => void retry(unverified.recovery_id)}>Verify again</button>}
        </div>
      )}
      <dl className="trace">
        <div><dt>Generation</dt><dd>{state.generation}</dd></div>
        <div><dt>Stable bundle</dt><dd><code>{state.stable_digest.slice(0, 12)}</code></dd></div>
        <div><dt>Candidate</dt><dd>{stage}</dd></div>
        {state.window && (
          <div><dt>This stage</dt><dd>{state.window.events} answers, {state.window.errors + state.window.invalid} failed, {state.window.critical} critical</dd></div>
        )}
      </dl>
      {canAct && (confirming ? (
        <p>
          Return all users to the previous bundle?{" "}
          <button className="danger" onClick={() => void rollback()}>Roll back</button>{" "}
          <button onClick={() => setConfirming(false)}>Keep current</button>
        </p>
      ) : (
        <button onClick={() => setConfirming(true)}>Roll back…</button>
      ))}
      {problem && <p role="alert" className="problem">{problem}</p>}
      {shadow && (state.shadow || (shadow.control && shadow.compared > 0)) && <ShadowDifferences shadow={shadow} />}
      {state.candidate_id && !state.shadow && state.assignment.length > 0 && (
        <div className="scroll" tabIndex={0} role="region" aria-label="Who received which version">
          <table>
            <caption>Who received which version in this stage</caption>
            <thead><tr><th scope="col">Version</th><th scope="col">People</th><th scope="col">Answers</th><th scope="col">Policy questions</th><th scope="col">Requests</th><th scope="col">Confirmed errors</th><th scope="col">Reports without a verdict</th></tr></thead>
            <tbody>
              {state.assignment.map((a) => (
                <tr key={a.cohort}><th scope="row">{lower(a.cohort)}</th><td>{a.people}</td><td>{a.answers}</td><td>{a.policy}</td><td>{a.extract}</td><td>{a.confirmed_errors}</td><td>{a.undecided}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h3>History</h3>
      <div className="scroll" tabIndex={0} role="region" aria-label="Deployment history">
        <table>
          <thead><tr><th scope="col">Generation</th><th scope="col">Stage</th><th scope="col">Reason</th><th scope="col">Time</th></tr></thead>
          <tbody>
            {state.history.map((h) => (
              <tr key={h.generation}><td>{h.generation}</td><td>{lower(h.stage)}</td><td>{lower(h.reason)}</td><td>{time(h.occurred_at)}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function SystemHealth({ state }: { state: Health }) {
  return (
    <section>
      <h2>Background work</h2>
      <dl className="trace">
        <div><dt>Waiting jobs</dt><dd>{state.waiting.jobs}{state.waiting.jobs > 0 && `, oldest ${Math.round(state.waiting.oldest_seconds)} s`}</dd></div>
        {state.running.map((job) => (
          <div key={job.job_id}>
            <dt>Running</dt>
            <dd>
              {lower(job.kind)}{progressText(job.progress) && `: ${progressText(job.progress)}`}
              {job.progress.total && <progress aria-label={`${lower(job.kind)} progress`} value={job.progress.done} max={job.progress.total} />}
              {job.lease_seconds < 0 && <span className="problem"> The worker stopped responding. Another one will take over.</span>}
            </dd>
          </div>
        ))}
        <div><dt>Traffic</dt><dd>{!state.traffic ? "not checked yet" : `${state.traffic.shifted.length ? `shifted: ${state.traffic.shifted.map(lower).join(", ")}` : "no shift found"} (${time(state.traffic.checked_at)})`}</dd></div>
        <div><dt>Model in use</dt><dd>{!state.model ? "loads with the first question" : <><code title={state.model.bundle}>{state.model.bundle.slice(0, 12)}</code>, loaded in {state.model.seconds.toFixed(1)} s ({time(state.model.at)})</>}</dd></div>
      </dl>
      <h3>Reports, last {state.reports.days} days</h3>
      <dl className="trace">
        <div><dt>Reported</dt><dd>{state.reports.reported} of {state.reports.answers} answers</dd></div>
        <div><dt>Judged</dt><dd>{state.reports.confirmed} real errors, {state.reports.not_an_error} not errors, {state.reports.disputed} disputed, {state.reports.waiting} waiting</dd></div>
        <div><dt>Time to a verdict</dt><dd>{state.reports.median_seconds_to_verdict === null ? "none judged yet" : `${duration(state.reports.median_seconds_to_verdict)} after the answer (median)`}</dd></div>
      </dl>
      <p>People choose what to report, so fewer reports do not prove better answers.</p>
      {state.failed.length > 0 && (
        <>
          <h3>Failed jobs</h3>
          <ul>{state.failed.map((job) => <li key={job.job_id}>{lower(job.kind)}, {lower(job.status)} after {job.attempts} {job.attempts === 1 ? "attempt" : "attempts"}: {job.error}</li>)}</ul>
        </>
      )}
    </section>
  );
}

const LAB_READERS = new Set(["ml_operator", "patch_reviewer", "auditor"]);

export default function Console() {
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  const [readsIncidents, setReadsIncidents] = useState(false);
  const [deployment, setDeployment] = useState<Deployment | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [reports, setReports] = useState<OwnReport[] | null>(null);
  const [regressions, setRegressions] = useState<Regression[] | null>(null);
  const [trainings, setTrainings] = useState<TrainingRun[] | null>(null);
  const [shadow, setShadow] = useState<Shadow | null>(null);
  const [conduct, setConduct] = useState<Conduct | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [selected, setSelected] = useState<IncidentRow | null>(null);
  const [version, setVersion] = useState(0);
  const [connection, setConnection] = useState("connecting");
  const [problem, setProblem] = useState("");

  const refresh = useCallback(async () => {
    try {
      const who = await get<Me>("/v1/me");
      setMe(who);
      // Roles differ in what they may read. A refusal hides that panel and leaves the rest usable.
      const [list, deployed, work, own, kept, trained, compared, reviewed] = await Promise.allSettled([
        get("/v1/incidents?limit=1"),
        get<Deployment>("/v1/deployment"),
        get<Health>("/v1/health"),
        get<{ items: OwnReport[] }>("/v1/my-reports"),
        get<{ items: Regression[] }>("/v1/regressions"),
        get<{ items: TrainingRun[] }>("/v1/training-runs"),
        get<Shadow>("/v1/deployment/shadow"),
        get<Conduct>("/v1/conduct"),
      ]);
      setReadsIncidents(list.status === "fulfilled");
      setDeployment(deployed.status === "fulfilled" ? deployed.value : null);
      setHealth(work.status === "fulfilled" ? work.value : null);
      setReports(own.status === "fulfilled" ? own.value.items : null);
      setRegressions(kept.status === "fulfilled" ? kept.value.items : null);
      setTrainings(trained.status === "fulfilled" ? trained.value.items : null);
      setShadow(compared.status === "fulfilled" ? compared.value : null);
      setConduct(reviewed.status === "fulfilled" ? reviewed.value : null);
      setProblem("");
      setVersion((v) => v + 1);
    } catch (error) {
      setMe(null);
      if (!(error instanceof ApiError && error.status === 401)) setProblem(explain(error));
    } finally {
      setChecked(true);
    }
  }, []);

  useEffect(() => void refresh(), [refresh]);

  useEffect(() => {
    if (!me || !readsIncidents) return;
    const events = new EventSource("/v1/events");
    let pending = 0;
    events.onopen = () => setConnection("live");
    events.onerror = () => setConnection("reconnecting");
    events.addEventListener("closed", () => {
      events.close();
      void refresh();
    });
    // A job can emit bursts of events; one reload per burst is enough.
    const changed = () => {
      window.clearTimeout(pending);
      pending = window.setTimeout(() => void refresh(), 300);
    };
    events.onmessage = changed;
    events.addEventListener("resync", changed);
    return () => {
      window.clearTimeout(pending);
      events.close();
    };
  }, [me?.tenant, readsIncidents, refresh]);

  if (!checked) return <p role="status">Checking session…</p>;
  if (!me) {
    return <SignIn notice={problem} onDone={() => void refresh()} />;
  }
  const open = async (row: IncidentRow) => {
    setSelected(row);
    // Some roles may read a case but not the original run.
    setRun(await get<Run>(`/v1/runs/${row.run_id}`).catch(() => null));
  };
  return (
    <>
      <div className="session">
        <span>{me.tenant}, {me.roles.map(lower).join(", ")}</span>
        {readsIncidents && <span role="status">Updates: {connection}</span>}
        <button onClick={() => void remove("/v1/session").finally(() => { setRun(null); setSelected(null); void refresh(); })}>Sign out</button>
      </div>
      {problem && <p role="alert" className="problem">{problem}</p>}
      <div className={selected ? "console open" : "console"}>
      {readsIncidents && <Queue version={version} selected={selected?.incident_id} onOpen={(row) => void open(row)} />}
      {selected && <Case key={selected.incident_id} id={selected.incident_id} roles={me.roles} version={version} deployment={deployment} onChange={() => void refresh()} />}
      </div>
      {me.roles.some((r) => LAB_READERS.has(r)) && <Workspace canRun={me.roles.includes("ml_operator")} />}
      {run && <section aria-live="polite"><h2>Trace</h2><Trace run={run} /></section>}
      {reports && <OwnReports items={reports} />}
      {deployment && <Rollout state={deployment} shadow={shadow} canAct={me.roles.includes("release_maintainer")} onChange={() => void refresh()} />}
      {trainings && <TrainingRuns items={trainings} />}
      {regressions && <Regressions items={regressions} />}
      {conduct && <StandingOut state={conduct} />}
      {health && <SystemHealth state={health} />}
      {!readsIncidents && !deployment && !reports && <p>Your role has no console panels.</p>}
    </>
  );
}
