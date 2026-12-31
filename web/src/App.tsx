import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { Cause } from "./views/Cause";
import { Incident } from "./views/Incident";
import { Method } from "./views/Method";
import { Release } from "./views/Release";
import { Repair } from "./views/Repair";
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

const TITLES: Record<string, string> = {
  ...Object.fromEntries(STEPS),
  method: "Method and limits",
  ...(HAS_CONSOLE && { console: "Operator console" }),
};

const currentView = () => {
  const name = window.location.hash.replace(/^#\/?/, "").split("/")[0] ?? "";
  return name in TITLES ? name : "incident";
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

  useEffect(() => {
    const abort = new AbortController();
    setFailed(false);
    fetch("./evidence.json", { signal: abort.signal })
      .then((r) => (r.ok ? (r.json() as Promise<Evidence>) : Promise.reject(new Error(String(r.status)))))
      .then(setEvidence)
      .catch(() => {
        if (!abort.signal.aborted) setFailed(true);
      });
    return () => abort.abort();
  }, [attempt]);

  const body = () => {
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
        {label}
      </a>
    </li>
  );

  return (
    <>
      <a className="skip" href="#content" onClick={(e) => { e.preventDefault(); heading.current?.focus(); }}>
        Skip to content
      </a>
      <header>
        <a className="brand" href="#/incident">ANTIBODY</a>
        <nav aria-label="Investigation">
          <ol>{STEPS.map(([name, label], i) => link(name, label, i + 1))}</ol>
          <ul>
            {link("method", "Method")}
            {HAS_CONSOLE && link("console", "Console")}
          </ul>
        </nav>
      </header>
      <main id="content">
        <h1 ref={heading} tabIndex={-1}>{TITLES[view]}</h1>
        <Suspense fallback={<p role="status">Loading…</p>}>{body()}</Suspense>
      </main>
      {evidence && view !== "console" && (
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
