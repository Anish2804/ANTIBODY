import { useEffect, useState } from "react";
import { list } from "../lab/history";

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
    return "available, needed for the MiniLM model only";
  }],
  ["Bank questions data", () => file("./lab/banking.json")],
  ["SMS data", () => file("./lab/sms.json")],
  ["MiniLM model file", () => file("./lab/minilm-q8.onnx")],
  ["Experiment history", async () => {
    return `available, ${(await list()).length} stored`;
  }],
];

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
    </>
  );
}
