import type { IncidentState } from "../../lib/api/types";
import { STATE_LABEL, STEPPER_STATES } from "../../lib/utils/state";
import "./state-stepper.css";

export interface StateStepperProps {
  state: IncidentState;
}

/** 4-node happy-path stepper (open → diagnosing → mitigated → resolved). `failed`/`stale` are
 * rendered as a distinct terminal note rather than inserted into the spine (UX-SPEC §2.3). */
export function StateStepper({ state }: StateStepperProps) {
  if (state === "failed" || state === "stale") {
    return (
      <div className="state-stepper" role="status">
        <span className="state-stepper__terminal">Incident {STATE_LABEL[state]}</span>
      </div>
    );
  }

  const effectiveState = state === "awaiting_human" ? "diagnosing" : state;
  const currentIndex = STEPPER_STATES.indexOf(effectiveState);

  return (
    <div className="state-stepper" role="status" aria-label={`Incident state: ${STATE_LABEL[state]}`}>
      {STEPPER_STATES.map((stepState, index) => {
        const isDone = index < currentIndex;
        const isCurrent = index === currentIndex;
        return (
          <span key={stepState} style={{ display: "contents" }}>
            {index > 0 && (
              <span className={`state-stepper__connector${isDone || isCurrent ? " state-stepper__connector--done" : ""}`} aria-hidden="true" />
            )}
            <span
              className={`state-stepper__node${isDone ? " state-stepper__node--done" : ""}${isCurrent ? " state-stepper__node--current" : ""}`}
            >
              <span className="state-stepper__dot" aria-hidden="true" />
              {STATE_LABEL[stepState]}
            </span>
          </span>
        );
      })}
    </div>
  );
}
