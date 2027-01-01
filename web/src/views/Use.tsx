const PYTHON = `from antibody.workbench import Experiment, datasets
from antibody.workbench.experiment import Edits, targets_from

run = Experiment(datasets.load_file("tickets.csv"))
overview = run.fit()
targets = targets_from(overview["failures"][:1])

suspects = run.investigate(targets)["suspects"]
# Read the suspects, then state what you decided:
edits = Edits(relabel={suspects[0]["id"]: "refund"})

result = run.judge(run.repair("reviewed", edits), targets)
print(result["verdict"]["outcome"], result["verdict"]["reasons"])`;

const SHELL = `antibody lab check tickets.csv                 # data problems and doubtful labels
antibody lab run tickets.csv --out report.json # train, rank, verify
antibody lab judge tickets.csv --edits edits.json --out report.json
antibody lab compare old.json new.json tickets.csv # may the new model replace the old one?
antibody lab replay report.json                # repeat a report, compare every number
antibody lab track report.json                 # copy a report into a local MLflow store`;

const CI = `- uses: Anish2804/ANTIBODY@main
  with:
    data: data/tickets.csv
    edits: data/edits.json   # the reviewed change
# The job fails when the repair is rejected.`;

const Sample = ({ name, text }: { name: string; text: string }) => <pre tabIndex={0} aria-label={name}><code>{text}</code></pre>;

export function Use() {
  return (
    <>
      <p>The browser version and the Python package are two implementations of the same methods, held to one set of expected results. Use Python for larger data, Parquet files, other encoders and automation.</p>
      <p className="notice">Get it from the <a href="https://github.com/Anish2804/ANTIBODY">source repository</a>. The browser version needs nothing.</p>
      <section className="prose">
        <section><h2>From Python</h2><Sample name="Python example" text={PYTHON} /></section>
        <section><h2>From the command line</h2><Sample name="Shell example" text={SHELL} /><p>Exit codes: 0 accepted, 1 rejected, 2 not enough evidence, 3 bad input.</p></section>
        <section><h2>In CI</h2><Sample name="Workflow example" text={CI} /></section>
        <section>
          <h2>What is supported</h2>
          <div className="scroll" tabIndex={0} role="region" aria-label="Supported models">
            <table>
              <thead><tr><th scope="col">Model</th><th scope="col">Browser</th><th scope="col">Python</th><th scope="col">Ranking and repair</th></tr></thead>
              <tbody>
                <tr><td>Word statistics with a classifier</td><td>yes</td><td>yes</td><td>exact curvature</td></tr>
                <tr><td>MiniLM encoder with a classifier</td><td>yes</td><td>yes</td><td>classifier only; the encoder is frozen</td></tr>
                <tr><td>Other BERT-style encoders, ONNX or safetensors</td><td>no</td><td>yes</td><td>classifier only; the encoder is frozen</td></tr>
                <tr><td>Causal language model with LoRA</td><td>recorded results</td><td>yes, on your own data; minutes to hours</td><td>adapter only, by gradient alignment</td></tr>
              </tbody>
            </table>
          </div>
          <p className="small">Pickle files and remote model code are refused. Models whose training data is not available cannot be attributed by any method here.</p>
        </section>
      </section>
    </>
  );
}
