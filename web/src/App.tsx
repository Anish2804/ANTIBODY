import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Cause } from "./views/Cause";
import { History } from "./views/History";
import { Incident } from "./views/Incident";
import Live from "./views/Live";
import { Language } from "./views/Language";
import { Models } from "./views/Models";
import { Method } from "./views/Method";
import { Overview } from "./views/Overview";
import { Release } from "./views/Release";
import { Repair } from "./views/Repair";
import { Status } from "./views/Status";
import { Use } from "./views/Use";
import type { Evidence } from "./types";

// The public site has no service behind it, so it must not show a sign-in form.
const HAS_CONSOLE = import.meta.env.MODE !== "public";
const Console = HAS_CONSOLE ? lazy(() => import("./views/Console")) : null;

const STEPS = [
  ["incident", "Wrong answer"],
  ["cause", "Cause"],
  ["repair", "Repair"],
  ["release", "Release"],
] as const;

const PAGES = [["overview", "Overview"], ["live", "Live experiment"], ["language", "Language model"], ["models", "Models"], ["history", "History"], ["use", "Use it"], ["status", "Status"]] as const;

const OPENINGS: Record<string, [headline: string, lead: string]> = {
  overview: ["Find out why a model is wrong, and fix it safely", "ANTIBODY traces a wrong answer to the training records behind it, retrains on your corrections and checks what else changed."],
  live: ["Live experiment", "Every result on this page is computed now, on your device."],
  language: ["Ask a repaired language model", "Two versions of one model, before and after a repair, answer in this browser. Nothing you type leaves it."],
  models: ["Use and compare saved models", "Ask a model you kept, or let the gate decide whether one may replace another."],
  history: ["Your experiments", "Kept in this browser only."],
  use: ["Use it in your own work", "The same engine as a Python package, a command, a service and a CI step."],
  status: ["Status", "What works in this browser right now."],
  incident: ["What the assistant got wrong", "A customer asked about a policy. The assistant had the right document in front of it and still gave the wrong answer."],
  cause: ["Which training records taught it that", "Every training record is scored by how training on it would move the loss of the correct answer. A positive score means the record pushed the model away from it."],
  repair: ["What the repair fixed and what it broke", "Every arm starts from the same base weights and the same initial adapter, and trains for the same number of steps. Only the labels differ."],
  release: ["Whether the repair may be released", "One adapter is released, not an average, so the gate judges a single seed. Fixing the reported answer is not enough: the gate also asks what the fix might break."],
  method: ["How this was measured, and its limits", "What was built, what the score means, and where the results stop applying."],
  console: ["Operator console", "Reported answers, their investigation and the current deployment."],
};

const TITLES: Record<string, string> = {
  ...Object.fromEntries(PAGES),
  ...Object.fromEntries(STEPS),
  method: "Method and limits",
  ...(HAS_CONSOLE && { console: "Operator console" }),
};

/** Pages that show results recorded earlier, as opposed to those that compute. */
const RECORDED = new Set<string>([...STEPS.map(([name]) => name), "method"]);

const currentView = () => {
  const name = window.location.hash.replace(/^#\/?/, "").split("/")[0] ?? "";
  return name in TITLES ? name : "overview";
};

export function App() {
  const [view, setView] = useState(currentView);
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const heading = useRef<HTMLHeadingElement>(null);
  const navigated = useRef(false);

  useEffect(() => {
    const update = () => {
      navigated.current = true;
      setView(currentView());
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);

  useEffect(() => {
    document.title = `${TITLES[view]} · ANTIBODY`;
    if (navigated.current) {
      heading.current?.focus();
      window.scrollTo(0, 0);
    }
  }, [view]);

  const recorded = RECORDED.has(view);
  useEffect(() => {
    if (!recorded || evidence) return;
    const abort = new AbortController();
    setFailed(false);
    fetch("./evidence.json", { signal: abort.signal })
      .then((r) => (r.ok ? (r.json() as Promise<Evidence>) : Promise.reject(new Error(String(r.status)))))
      .then(setEvidence)
      .catch(() => {
        if (!abort.signal.aborted) setFailed(true);
      });
    return () => abort.abort();
  }, [attempt, recorded, evidence]);

  const body = () => {
    switch (view) {
      case "overview": return <Overview />;
      case "live": return <Live />;
      case "language": return <Language />;
      case "models": return <Models />;
      case "history": return <History />;
      case "use": return <Use />;
      case "status": return <Status />;
    }
    if (Console && view === "console") return <Console />;
    if (failed) {
      return (
        <div role="alert" className="notice">
          <p>The recorded results could not be loaded.</p>
          <button onClick={() => setAttempt((n) => n + 1)}>Try again</button>
        </div>
      );
    }
    if (!evidence) return <p role="status">Loading recorded results…</p>;
    switch (view) {
      case "cause":
        return <Cause evidence={evidence} />;
      case "repair":
        return <Repair evidence={evidence} />;
      case "release":
        return <Release evidence={evidence} />;
      case "method":
        return <Method evidence={evidence} />;
      default:
        return <Incident evidence={evidence} />;
    }
  };

  const link = (name: string, label: string, number?: number) => (
    <li key={name}>
      <a href={`#/${name}`} aria-current={view === name ? "page" : undefined}>
        {number !== undefined && <span className="step">{number}</span>}
        <span>{label}</span>
      </a>
    </li>
  );

  return (
    <>
      <a className="skip" href="#content" onClick={(e) => { e.preventDefault(); heading.current?.focus(); }}>
        Skip to content
      </a>
      <header>
        <a className="brand" href="#/overview">
          <svg viewBox="0 0 32 32" aria-hidden="true"><path d="M7 5l9 11v11M25 5l-9 11" /></svg>
          ANTIBODY
        </a>
        <nav aria-label="Main">
          <ul>
            {PAGES.map(([name, label]) => link(name, label))}
            <li><a href="#/incident" aria-current={recorded ? "true" : undefined}><span>Recorded evidence</span></a></li>
            {HAS_CONSOLE && link("console", "Console")}
          </ul>
        </nav>
      </header>
      <main id="content">
        {recorded && (
          <nav className="recorded" aria-label="Recorded evidence">
            <p>Recorded study: these models were trained earlier, on generated data</p>
            <ol>{STEPS.map(([name, label], i) => link(name, label, i + 1))}</ol>
            <ul>{link("method", "Method")}</ul>
          </nav>
        )}
        <div className={`opening ${view}`}>
          <h1 ref={heading} tabIndex={-1}>{OPENINGS[view]![0]}</h1>
          <p>{OPENINGS[view]![1]}</p>
        </div>
        <div className="page">
          <Suspense fallback={<p role="status">Loading…</p>}>{body()}</Suspense>
        </div>
      </main>
      {evidence && recorded && (
        <footer>
          <dl>
            <div><dt>Data</dt><dd>{evidence.provenance.data_origin}, generated text and labels</dd></div>
            <div><dt>Model runs</dt><dd>recorded, {evidence.provenance.host}</dd></div>
            <div><dt>Statistics</dt><dd>computed now, in this browser</dd></div>
            <div><dt>Code</dt><dd><code>{evidence.provenance.code}</code></dd></div>
          </dl>
        </footer>
      )}
    </>
  );
}
