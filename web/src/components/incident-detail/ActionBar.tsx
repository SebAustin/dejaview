import type { Ref } from "react";
import type { IncidentState } from "../../lib/api/types";
import "./action-bar.css";

export interface ActionBarProps {
  state: IncidentState;
  hasDiagnosis: boolean;
  isSubmitting: boolean;
  onAcknowledge: () => void;
  onApplyFix: () => void;
  onOpenResolveModal: () => void;
  /** So the Resolve modal can return focus here on close (UX-SPEC §5.3). */
  resolveButtonRef?: Ref<HTMLButtonElement>;
}

/** UX-SPEC §6.9: buttons are disabled, never hidden, for an illegal current state — the full
 * state machine stays visible. Disabled buttons still carry a `title` explaining why. */
export function ActionBar({
  state,
  hasDiagnosis,
  isSubmitting,
  onAcknowledge,
  onApplyFix,
  onOpenResolveModal,
  resolveButtonRef,
}: ActionBarProps) {
  const canAcknowledge = state === "open" || state === "diagnosing";
  const canApplyFix = state === "diagnosing" && hasDiagnosis;
  const canResolve = state === "diagnosing" || state === "mitigated";

  return (
    <div className="action-bar">
      <div className="action-bar__left">
        <button
          type="button"
          className="action-button action-button--ghost"
          disabled={!canAcknowledge || isSubmitting}
          onClick={onAcknowledge}
        >
          Acknowledge
        </button>
        <button
          type="button"
          className="action-button action-button--primary"
          disabled={!canApplyFix || isSubmitting}
          onClick={onApplyFix}
          title={canApplyFix ? undefined : "Available once the agent has produced a diagnosis."}
        >
          Apply Suggested Fix
        </button>
      </div>
      <button
        type="button"
        ref={resolveButtonRef}
        className="action-button action-button--success"
        disabled={!canResolve || isSubmitting}
        onClick={onOpenResolveModal}
        title={
          canResolve
            ? undefined
            : "Available once a fix has been applied, or resolve directly with notes."
        }
      >
        Resolve with Notes →
      </button>
    </div>
  );
}
