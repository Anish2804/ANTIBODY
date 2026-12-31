import type { Evidence } from "../types";

export function Method({ evidence }: { evidence: Evidence }) {
  const { analysis, provenance, plan } = evidence;
  return (
    <div className="prose">
      <section>
        <h2>The experiment</h2>
        <p>
          A generator writes support policies and customer requests from typed facts, so the correct
          answer is known. Labels in four groups of training records are then corrupted on purpose. A
          small language model ({provenance.base_model}) is adapted on that data with LoRA and makes
          real mistakes on product families it never saw.
        </p>
        <p>
          Each ranking method nominates {plan.review_budget} records for review. Wrong labels among them
          are corrected, and a new adapter is trained from the same base weights. The hidden list of
          corrupted records is used only for scoring.
        </p>
      </section>
      <section>
        <h2>What the score means</h2>
        <p>
          The harm score is a first-order estimate taken from TracIn and limited to LoRA weights. It sums, over
          saved checkpoints, the negative product of two gradients: one for the correct answer and one
          for the training record. Training used AdamW with clipping, which the estimate ignores.
        </p>
      </section>
      <section>
        <h2>Limits</h2>
        <ul>
          <li>All text is synthetic and has not been reviewed by people. Results may not carry over to real support data.</li>
          <li>The reviewer is simulated and never errs. The experiment measures where review effort goes, not how well people review.</li>
          <li>The corrupted labels follow patterns. Scattered, unrelated errors would be harder to find.</li>
          <li>
            {analysis.seeds.length} of {analysis.planned_seeds.length} planned seeds are included.
            Seeds are averaged per case before intervals are computed.
          </li>
          <li>The model has 135 million parameters. Nothing here shows how the method behaves on larger ones.</li>
        </ul>
      </section>
      <section>
        <h2>Prior work</h2>
        <p>
          <a href="https://arxiv.org/abs/2002.08484">TracIn</a> introduced checkpoint gradient tracing and{" "}
          <a href="https://arxiv.org/abs/2106.09685">LoRA</a> the adapter. This project combines them with
          controlled component diagnosis, a fixed review budget and a release gate.
        </p>
      </section>
    </div>
  );
}
