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
  onOpenAbandonModal: () => void;
  /** So the Resolve modal can return focus here on close (UX-SPEC §5.3). */
  resolveButtonRef?: Ref<HTMLButtonElement>;
  /** So the Abandon modal can return focus here on close (UX-SPEC §5.3). */
  abandonButtonRef?: Ref<HTMLButtonElement>;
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
  onOpenAbandonModal,
  resolveButtonRef,
  abandonButtonRef,
}: ActionBarProps) {
  const canAcknowledge = state === "open" || state === "diagnosing";
  const canApplyFix = state === "diagnosing" && hasDiagnosis;
  const canResolve = state === "diagnosing" || state === "mitigated";
  // Mirrors `memory/state_transitions.py::TERMINAL_STATES` exactly (H5, docs/COCKROACHDB_REVIEW.md
  // robustness review) — `stale` is reachable from every other state, so "abandon" is only
  // illegal once the incident already reached one of the three terminal states.
  const canAbandon = state !== "resolved" && state !== "failed" && state !== "stale";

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
      <div className="action-bar__right">
        <button
          type="button"
          ref={abandonButtonRef}
          className="action-button action-button--ghost-danger"
          disabled={!canAbandon || isSubmitting}
          onClick={onOpenAbandonModal}
          title={canAbandon ? undefined : "This incident already reached a terminal state."}
        >
          Abandon
        </button>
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
    </div>
  );
}
