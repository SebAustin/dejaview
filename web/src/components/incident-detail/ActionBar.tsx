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

const SUBMITTING_REASON = "A previous action is still submitting.";

/** The reason surfaced (via `title` + `aria-describedby`) when a button is disabled — the
 * state-illegal reason takes priority, since "wait for the in-flight submit" is transient and
 * less useful than "here's why this action doesn't apply right now". Returns `undefined` when
 * the button is fully enabled, matching the "no reason to show" case. */
function disabledReason(isLegal: boolean, isSubmitting: boolean, illegalReason: string): string | undefined {
  if (!isLegal) return illegalReason;
  if (isSubmitting) return SUBMITTING_REASON;
  return undefined;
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

interface ActionButtonProps {
  className: string;
  label: string;
  isDisabled: boolean;
  reason: string | undefined;
  reasonId: string;
  onActivate: () => void;
  buttonRef?: Ref<HTMLButtonElement>;
}

/** UX-SPEC §6.9: illegal-for-current-state buttons stay visible and disabled rather than
 * hidden — but "disabled" here means `aria-disabled`, not the native `disabled` attribute.
 * The native attribute removes an element from the tab order entirely, which would make a
 * keyboard-only user silently skip past the button with no way to discover *why* it doesn't
 * work — the exact opposite of "still present and still labeled" the spec asks for. Native
 * `disabled` also blocks all input by construction, so the click handler explicitly no-ops
 * while `isDisabled` is true instead of relying on the browser to swallow the event. The
 * reason is exposed twice: as `title` (mouse hover) and via `aria-describedby` pointing at a
 * visually-hidden span carrying the same text (reliably announced by screen readers on focus,
 * which `title` alone is not). */
function ActionButton({ className, label, isDisabled, reason, reasonId, onActivate, buttonRef }: ActionButtonProps) {
  return (
    <>
      <button
        type="button"
        ref={buttonRef}
        className={className}
        aria-disabled={isDisabled}
        aria-describedby={reason ? reasonId : undefined}
        onClick={() => {
          if (isDisabled) return;
          onActivate();
        }}
        title={reason}
      >
        {label}
      </button>
      <span id={reasonId} className="visually-hidden">
        {reason ?? ""}
      </span>
    </>
  );
}

/** UX-SPEC §6.9: buttons are disabled, never hidden, for an illegal current state — the full
 * state machine stays visible. Disabled buttons still carry a `title` (and `aria-describedby`)
 * explaining why, and stay reachable by keyboard (see {@link ActionButton}). */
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
        <ActionButton
          className="action-button action-button--ghost"
          label="Acknowledge"
          isDisabled={!canAcknowledge || isSubmitting}
          reason={disabledReason(
            canAcknowledge,
            isSubmitting,
            "Acknowledge is only available while the incident is open or being diagnosed.",
          )}
          reasonId="action-bar-acknowledge-reason"
          onActivate={onAcknowledge}
        />
        <ActionButton
          className="action-button action-button--primary"
          label="Apply Suggested Fix"
          isDisabled={!canApplyFix || isSubmitting}
          reason={disabledReason(canApplyFix, isSubmitting, applyFixDisabledReason(hasRemediation))}
          reasonId="action-bar-apply-fix-reason"
          onActivate={onApplyFix}
        />
      </div>
      <div className="action-bar__right">
        <ActionButton
          className="action-button action-button--ghost-danger"
          label="Abandon"
          isDisabled={!canAbandon || isSubmitting}
          reason={disabledReason(canAbandon, isSubmitting, "This incident already reached a terminal state.")}
          reasonId="action-bar-abandon-reason"
          onActivate={onOpenAbandonModal}
          buttonRef={abandonButtonRef}
        />
        <ActionButton
          className="action-button action-button--success"
          label="Resolve with Notes →"
          isDisabled={!canResolve || isSubmitting}
          reason={disabledReason(
            canResolve,
            isSubmitting,
            "Available once the agent's diagnosis is awaiting review, or a fix has been applied.",
          )}
          reasonId="action-bar-resolve-reason"
          onActivate={onOpenResolveModal}
          buttonRef={resolveButtonRef}
        />
      </div>
    </div>
  );
}
