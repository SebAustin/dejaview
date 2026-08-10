import type { Ref } from "react";
import type { IncidentState } from "../../lib/api/types";
import { ACKNOWLEDGEABLE_STATES, canTransitionTo } from "../../lib/utils/state";
import "./action-bar.css";

export interface ActionBarProps {
  state: IncidentState;
  /** True once the agent has posted BOTH a diagnosis and its `remediation_text` — matching
   * `api/actions.py::handle_apply_fix`'s actual 409 check (`diagnosis is None or not
   * diagnosis.get("remediation_text")`). A diagnosis can exist with no remediation yet (they're
   * separate agent_message events, `api/incidents.py::_extract_diagnosis`), so this is
   * deliberately narrower than "a diagnosis object is present". */
  hasRemediation: boolean;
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

/** The `title` shown on a disabled "Apply Suggested Fix" button — states the real blocking
 * reason instead of always claiming "no diagnosis yet" (that claim is false, and visibly so,
 * once a diagnosis is already rendered above the button). */
function applyFixDisabledReason(hasRemediation: boolean): string {
  if (!hasRemediation) {
    return "Available once the agent has produced a diagnosis with a suggested remediation.";
  }
  return "This incident's current state doesn't allow applying a fix.";
}

/** UX-SPEC §6.9: buttons are disabled, never hidden, for an illegal current state — the full
 * state machine stays visible. Disabled buttons still carry a `title` explaining why. */
export function ActionBar({
  state,
  hasRemediation,
  isSubmitting,
  onAcknowledge,
  onApplyFix,
  onOpenResolveModal,
  onOpenAbandonModal,
  resolveButtonRef,
  abandonButtonRef,
}: ActionBarProps) {
  const canAcknowledge = ACKNOWLEDGEABLE_STATES.includes(state);
  // `POST .../apply-fix` transitions the incident to `mitigated` (api/actions.py) and
  // separately 409s when no remediation has been proposed yet — both conditions gate the
  // button so it can never be enabled for a call the backend would reject.
  const canApplyFix = canTransitionTo(state, "mitigated") && hasRemediation;
  // `POST .../resolve` transitions the incident to `resolved` (api/actions.py). Reachable
  // from `awaiting_human` and `mitigated` only — NOT `diagnosing` directly, since the backend
  // requires the agent to hand off to `awaiting_human` first (memory/state_transitions.py).
  const canResolve = canTransitionTo(state, "resolved");
  // Mirrors `memory/state_transitions.py::ALLOWED_TRANSITIONS` exactly (H5, SECURITY.md §8
  // robustness review) — `stale` is reachable from every non-terminal state, so "abandon" is
  // only illegal once the incident already reached one of the three terminal states.
  const canAbandon = canTransitionTo(state, "stale");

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
          title={canApplyFix ? undefined : applyFixDisabledReason(hasRemediation)}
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
              : "Available once the agent's diagnosis is awaiting review, or a fix has been applied."
          }
        >
          Resolve with Notes →
        </button>
      </div>
    </div>
  );
}
