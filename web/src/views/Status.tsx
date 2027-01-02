import { useEffect, useState } from "react";
import { list } from "../lab/history";
import { browserName, measured } from "../vitals";

interface Check { name: string; state: "checking" | "works" | "missing"; detail: string }

async function file(path: string): Promise<string> {
  const response = await fetch(path, { method: "HEAD" });
  if (!response.ok) throw new Error(`answered ${response.status}`);
  const size = Number(response.headers.get("content-length"));
  return size ? `reachable, ${(size / 1e6).toFixed(1)} MB` : "reachable";
}

const CHECKS: [string, () => Promise<string>][] = [
  ["Background computation", async () => {
    if (typeof Worker === "undefined") throw new Error("this browser has no Web Workers");
    return `available, ${navigator.hardwareConcurrency} processor threads reported`;
  }],
  ["WebAssembly", async () => {
    // The smallest valid module: its magic number and version.
    await WebAssembly.compile(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0]));
    return "available, needed for MiniLM and the language model";
  }],
  ["Bank questions data", () => file("./lab/banking.json")],
  ["SMS data", () => file("./lab/sms.json")],
  ["MiniLM model file", () => file("./lab/minilm-q8.onnx")],
  ["Language model files", () => file("./lab/language/model-1.bin")],
  ["Experiment history", async () => {
    return `available, ${(await list()).length} stored`;
  }],
];

const LIMITS = { paint: 2500, interaction: 200, shift: 0.1 };
const ISSUES = "https://github.com/Anish2804/ANTIBODY/issues/new";

function Speed() {
  const [vitals, setVitals] = useState(measured);
  useEffect(() => {
    const timer = setInterval(() => setVitals(measured()), 1000);
    return () => clearInterval(timer);
  }, []);
  const ms = (v?: number) => (v === undefined ? "not measured" : `${Math.round(v)} ms`);
  const rows = [
    ["Main content visible after", ms(vitals.paint), `${LIMITS.paint} ms`],
    ["Slowest reaction to a click or key", ms(vitals.interaction), `${LIMITS.interaction} ms`],
    ["Content that moved by itself", vitals.shift?.toFixed(3) ?? "not measured", String(LIMITS.shift)],
  ];
  const report = JSON.stringify({
    paint_ms: vitals.paint === undefined ? null : Math.round(vitals.paint),
    interaction_ms: vitals.interaction === undefined ? null : Math.round(vitals.interaction),
    shift: vitals.shift === undefined ? null : +vitals.shift.toFixed(4),
    browser: browserName(navigator.userAgent),
  });
  return (
    <>
      <h2>Speed of your visit</h2>
      <p>Measured here since you opened the site. Nothing was sent.</p>
      <div className="scroll" tabIndex={0} role="region" aria-label="Speed of your visit">
        <table>
          <thead><tr><th scope="col">Measure</th><th scope="col">Yours</th><th scope="col">Good up to</th></tr></thead>
          <tbody>{rows.map(([name, yours, limit]) => <tr key={name}><th scope="row">{name}</th><td>{yours}</td><td>{limit}</td></tr>)}</tbody>
        </table>
      </div>
      <p>
        Figures from real visits help, because the project has only laboratory ones.{" "}
        <a href={`${ISSUES}?${new URLSearchParams({ title: "Speed report", body: report })}`} target="_blank" rel="noreferrer">Send them as a public GitHub issue</a>.
        GitHub shows the text before you send it and publishes it under your account name.
      </p>
      <details><summary>What the report contains</summary><pre className="wrap">{report}</pre></details>
    </>
  );
}

export function Status() {
  const [checks, setChecks] = useState<Check[]>(CHECKS.map(([name]) => ({ name, state: "checking", detail: "" })));
  useEffect(() => {
    let gone = false;
    CHECKS.forEach(([name, run], i) => {
      const done = (state: Check["state"], detail: string) => {
        if (!gone) setChecks((all) => all.map((c, j) => (j === i ? { name, state, detail } : c)));
      };
      run().then((detail) => done("works", detail), (error: unknown) => done("missing", error instanceof Error ? error.message : "failed"));
    });
    return () => { gone = true; };
  }, []);
  return (
    <>
      <p>Live experiments run in your browser, so there is no server that can be down. These parts were checked just now.</p>
      <dl className="trace" aria-live="polite">
        {checks.map((c) => <div key={c.name}><dt>{c.name}</dt><dd>{c.state === "checking" ? "checking…" : c.state === "works" ? c.detail : <span className="problem">not available: {c.detail}</span>}</dd></div>)}
      </dl>
      <p className="small">Without the MiniLM model, experiments with word statistics still work.</p>
      <Speed />
    </>
  );
}
