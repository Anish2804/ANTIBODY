import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ApiError, get, post, rememberCsrf, remove, type Deployment, type IncidentRow, type Me, type Run } from "../api";

const EXPLAIN: Record<string, string> = {
  BAD_CREDENTIALS: "Tenant, account or password is not correct.",
  TOO_MANY_ATTEMPTS: "Too many failed attempts for this account. Wait 15 minutes.",
  UNEXPECTED_RESPONSE: "No ANTIBODY service answers at this address.",
  FORBIDDEN: "Your role does not allow this.",
  DEPLOYMENT_CHANGED: "The deployment changed since you loaded it. Review the new state and try again.",
  NOTHING_TO_ROLL_BACK: "There is no candidate to roll back.",
  DATABASE_UNAVAILABLE: "The service cannot reach its database.",
};
const explain = (error: unknown) =>
  error instanceof ApiError ? (EXPLAIN[error.code] ?? error.code) : "The service is not reachable.";

const time = (iso: string) => new Date(iso).toLocaleString();
const lower = (text: string) => text.toLowerCase().replaceAll("_", " ");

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

function Rollout({ state, canAct, onChange }: { state: Deployment; canAct: boolean; onChange: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const [problem, setProblem] = useState("");
  const rollback = async () => {
    try {
      await post("/v1/releases/rollback", { reason: "Operator request" }, { "If-Match": String(state.generation) });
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

export default function Console() {
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  const [incidents, setIncidents] = useState<IncidentRow[] | null>(null);
  const [deployment, setDeployment] = useState<Deployment | null>(null);
  const [run, setRun] = useState<Run | null>(null);
  const [connection, setConnection] = useState("connecting");
  const [problem, setProblem] = useState("");

  const refresh = useCallback(async () => {
    try {
      const who = await get<Me>("/v1/me");
      setMe(who);
      // Roles differ in what they may read. A refusal hides that panel and leaves the rest usable.
      const [list, deployed] = await Promise.allSettled([
        get<{ items: IncidentRow[] }>("/v1/incidents"),
        get<Deployment>("/v1/deployment"),
      ]);
      setIncidents(list.status === "fulfilled" ? list.value.items : null);
      setDeployment(deployed.status === "fulfilled" ? deployed.value : null);
      setProblem("");
    } catch (error) {
      setMe(null);
      if (!(error instanceof ApiError && error.status === 401)) setProblem(explain(error));
    } finally {
      setChecked(true);
    }
  }, []);

  useEffect(() => void refresh(), [refresh]);

  const readsIncidents = incidents !== null;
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
    events.onmessage = () => {
      window.clearTimeout(pending);
      pending = window.setTimeout(() => void refresh(), 300);
    };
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
    try {
      setRun(await get<Run>(`/v1/runs/${row.run_id}`));
    } catch (error) {
      setProblem(explain(error));
    }
  };
  return (
    <>
      <div className="bar">
        <span>{me.tenant}, {me.roles.map(lower).join(", ")}</span>
        {readsIncidents && <span role="status">Updates: {connection}</span>}
        <button onClick={() => void remove("/v1/session").finally(() => { setRun(null); void refresh(); })}>Sign out</button>
      </div>
      {problem && <p role="alert" className="problem">{problem}</p>}
      {incidents && (
        <section>
          <h2>Incidents</h2>
          {incidents.length === 0 ? <p>No reported answers yet.</p> : (
            <div className="scroll" tabIndex={0} role="region" aria-label="Incidents">
              <table>
                <thead><tr><th scope="col">Answer</th><th scope="col">Status</th><th scope="col">Severity</th><th scope="col">Reports</th><th scope="col">Opened</th></tr></thead>
                <tbody>
                  {incidents.map((i) => (
                    <tr key={i.incident_id}>
                      <td><button className="link" onClick={() => void open(i)}>{i.final_answer ?? "No answer shown"}</button></td>
                      <td>{lower(i.status)}</td><td>{i.severity}</td><td>{i.reports}</td><td>{time(i.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
      {run && <section aria-live="polite"><h2>Trace</h2><Trace run={run} /></section>}
      {deployment && <Rollout state={deployment} canAct={me.roles.includes("release_maintainer")} onChange={() => void refresh()} />}
      {!incidents && !deployment && <p>Your role submits questions and reports through the assistant. It has no console panels.</p>}
    </>
  );
}
