const STEPS = [
  ["Train", "Pick real data and a model. It is trained and tested in front of you."],
  ["Investigate", "Choose an answer it got wrong. ANTIBODY ranks the training records that pushed it there."],
  ["Check", "The ranking is tested: the model is retrained without the records, and the change is measured."],
  ["Repair", "You relabel or remove records. A second model is trained; the first stays as it was."],
  ["Judge", "Both models answer questions nobody has seen. Fixed rules decide whether the repair may ship."],
] as const;

export function Overview() {
  return (
    <>
      <section className="exhibit start" aria-label="Start here">
        <div>
          <h2>Try it now</h2>
          <p className="finding">Run a real experiment in this browser</p>
          <p>It takes about two minutes. There is nothing to install and no account, and your texts stay on your device.</p>
          <p className="bar"><a className="button" href="#/live/guide">Follow a guided example</a> <a href="#/live">Start without the guide</a></p>
        </div>
        <div className="source">
          <h2>The problem</h2>
          <p>A model gives a wrong answer. The obvious fix is to add the right one to its training data and train again. That often leaves the cause in place and can break answers that were right.</p>
          <p>ANTIBODY shows which training records are behind the mistake, and refuses a repair that does more harm than good.</p>
        </div>
      </section>
      <section>
        <h2>How it works</h2>
        <ol className="route">{STEPS.map(([name, text]) => <li key={name}><strong>{name}</strong><span>{text}</span></li>)}</ol>
      </section>
      <section className="prose">
        <section>
          <h2>Who it is for</h2>
          <ul>
            <li><strong>ML engineers</strong> who have to explain a wrong answer, not only retrain and hope.</li>
            <li><strong>Data teams</strong> who can review fifty records but not fifty thousand.</li>
            <li><strong>Release owners</strong> who need a clear yes or no with the numbers behind it.</li>
          </ul>
        </section>
        <section>
          <h2>Three ways to use it</h2>
          <ul>
            <li><a href="#/live">Live experiment</a>: text classifiers, computed in your browser.</li>
            <li><a href="#/use">Your own pipeline</a>: the same engine from Python, the command line, a REST service or CI, for larger data and other encoders.</li>
            <li><a href="#/incident">Recorded evidence</a>: an earlier study on a 135-million-parameter language model. Those training runs took hours, so the results are recorded, not live.</li>
          </ul>
        </section>
      </section>
    </>
  );
}
