import { useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import { ApiError } from "../../lib/api/types";
import "../ui/modal.css";
import "./abandon-modal.css";

const REASON_MAX_LENGTH = 2_000;

export interface AbandonModalProps {
  onClose: () => void;
  /** `reason` is trimmed and passed as `undefined` (not `""`) when left blank, matching
   * `api/schemas.py::AbandonRequest.reason`'s optional-field semantics. */
  onConfirm: (reason?: string) => Promise<void>;
}

/** UX-SPEC §6.10/§5.3: focus trapped while open, `Escape` closes and returns focus to the
 * trigger (handled by the caller unmounting this and restoring focus), first focusable element
 * (the textarea) receives focus on open. Mirrors {@link ResolveModal}'s interaction pattern —
 * this is the escape-hatch counterpart, not a happy-path action, so the confirm button is
 * danger-styled rather than success-styled (H5, docs/COCKROACHDB_REVIEW.md robustness review). */
export function AbandonModal({ onClose, onConfirm }: AbandonModalProps) {
  const [reason, setReason] = useState("");
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    textareaRef.current?.focus();
  }, []);

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.stopPropagation();
      onClose();
      return;
    }
    if (event.key !== "Tab" || !dialogRef.current) return;

    const focusable = dialogRef.current.querySelectorAll<HTMLElement>(
      'button, [href], textarea, input, select, [tabindex]:not([tabindex="-1"])',
    );
    if (focusable.length === 0) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];

    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitError(null);
    setIsSubmitting(true);
    try {
      const trimmed = reason.trim();
      await onConfirm(trimmed.length > 0 ? trimmed : undefined);
    } catch (cause) {
      // Surface the backend's own 409 message (e.g. "incident is currently 'resolved'; it
      // cannot be transitioned to 'stale' from there") rather than a generic failure — the
      // human needs to know *why* the abandon didn't go through.
      setSubmitError(cause instanceof ApiError ? cause.message : "That didn't go through. Try again.");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop" onKeyDown={handleKeyDown}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="abandon-modal-title"
        ref={dialogRef}
      >
        <h2 id="abandon-modal-title" className="modal__title">
          Abandon this incident?
        </h2>
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
          <p className="abandon-modal__warning">
            This force-marks the incident <strong>stale</strong> and takes it out of the agent's
            hands — use it when a run is wedged and nobody's going to finish it. This bypasses the
            agent entirely and can't be undone from here.
          </p>
          <div>
            <label htmlFor="abandon-reason" className="visually-hidden">
              Reason (optional)
            </label>
            <textarea
              id="abandon-reason"
              ref={textareaRef}
              className="abandon-modal__textarea"
              placeholder="Optional — why is this being abandoned? (e.g. agent run wedged, triage no longer needed)"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
              maxLength={REASON_MAX_LENGTH}
            />
          </div>
          {submitError && <p className="modal__error">{submitError}</p>}
          <div className="modal__actions">
            <button
              type="button"
              className="action-button action-button--ghost"
              onClick={onClose}
              disabled={isSubmitting}
            >
              Cancel
            </button>
            <button type="submit" className="action-button action-button--danger" disabled={isSubmitting}>
              {isSubmitting ? "Abandoning…" : "Abandon Incident"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
