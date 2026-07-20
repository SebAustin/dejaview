import { useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import "./resolve-modal.css";

const MIN_NOTE_LENGTH = 10;

export interface ResolveModalProps {
  onClose: () => void;
  onSubmit: (resolutionText: string) => Promise<void>;
}

/** UX-SPEC §6.10/§5.3: focus trapped while open, `Escape` closes and returns focus to the
 * trigger (handled by the caller unmounting this and restoring focus), first focusable element
 * (the textarea) receives focus on open. */
export function ResolveModal({ onClose, onSubmit }: ResolveModalProps) {
  const [notes, setNotes] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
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
    const trimmed = notes.trim();
    if (trimmed.length < MIN_NOTE_LENGTH) {
      setValidationError("Add a bit more detail — this note is what future incidents will recall.");
      return;
    }
    setValidationError(null);
    setSubmitError(null);
    setIsSubmitting(true);
    try {
      await onSubmit(trimmed);
    } catch {
      setSubmitError("That didn't go through. Try again.");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <div className="resolve-modal-backdrop" onKeyDown={handleKeyDown}>
      <div
        className="resolve-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="resolve-modal-title"
        ref={dialogRef}
      >
        <h2 id="resolve-modal-title" className="resolve-modal__title">
          Resolve with notes
        </h2>
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
          <div>
            <label htmlFor="resolve-notes" className="visually-hidden">
              Resolution notes
            </label>
            <textarea
              id="resolve-notes"
              ref={textareaRef}
              className="resolve-modal__textarea"
              placeholder="What fixed it? Be specific — this becomes searchable memory for the next incident like this one."
              value={notes}
              onChange={(event) => setNotes(event.target.value)}
              required
              minLength={MIN_NOTE_LENGTH}
            />
            {validationError && <p className="resolve-modal__error">{validationError}</p>}
          </div>
          <p className="resolve-modal__confirmation">
            This resolution will be saved as a new memory — future similar incidents will be able
            to recall it.
          </p>
          {submitError && <p className="resolve-modal__error">{submitError}</p>}
          <div className="resolve-modal__actions">
            <button
              type="button"
              className="action-button action-button--ghost"
              onClick={onClose}
              disabled={isSubmitting}
            >
              Cancel
            </button>
            <button type="submit" className="action-button action-button--success" disabled={isSubmitting}>
              {isSubmitting ? "Resolving…" : "Resolve & Save Memory"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
