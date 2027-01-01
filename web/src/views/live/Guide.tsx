import { useEffect, useRef, type ReactNode } from "react";

/** One instruction of the guided example, shown inside the stage where it applies. */
export function Guide({ step, title, children, action, onAction, onLeave }: {
  step: number; title: string; children: ReactNode; action?: string; onAction?: () => void; onLeave: () => void;
}) {
  const box = useRef<HTMLElement>(null);
  useEffect(() => {
    // The first instruction is already in view. Later ones appear further down, where focus has to follow.
    if (step > 1) box.current?.focus({ preventScroll: true });
    if (step > 1) box.current?.scrollIntoView({ block: "center" });
  }, [step]);
  return (
    <section ref={box} className="guide" tabIndex={-1} aria-label={`Guided example, step ${step} of 6`}>
      <p className="label">Guided example, step {step} of 6</p>
      <h3>{title}</h3>
      {children}
      <div className="bar">
        {action && <button className="primary" onClick={onAction}>{action}</button>}
        <button className="link" onClick={onLeave}>{step === 6 ? "Finish the guide" : "Leave the guide"}</button>
      </div>
    </section>
  );
}
