import { useEffect, useId, useRef, type ReactNode } from 'react';

export function ConfirmDialog({
  title,
  description,
  children,
  confirmLabel,
  busyLabel,
  confirmDisabled = false,
  busy = false,
  error = null,
  networkFailed = false,
  onRetry,
  onConfirm,
  onClose,
}: {
  readonly title: string;
  readonly description?: ReactNode;
  readonly children?: ReactNode;
  readonly confirmLabel: string;
  readonly busyLabel?: string;
  readonly confirmDisabled?: boolean;
  readonly busy?: boolean;
  readonly error?: string | null;
  readonly networkFailed?: boolean;
  readonly onRetry?: () => void;
  readonly onConfirm: () => void;
  readonly onClose: () => void;
}) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const node = dialogRef.current;
    if (!node) return;
    const focusable = node.querySelector<HTMLElement>(
      'textarea, input, select, button:not([disabled])',
    );
    (focusable ?? node).focus();
  }, []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) {
        event.preventDefault();
        onClose();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [busy, onClose]);

  return (
    <div className="confirm-overlay" role="presentation">
      <div
        className="confirm-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        ref={dialogRef}
        tabIndex={-1}
      >
        <h2 className="confirm-title" id={titleId}>
          {title}
        </h2>
        {description ? (
          <div className="confirm-description">{description}</div>
        ) : null}
        <form
          className="action-form"
          onSubmit={(event) => {
            event.preventDefault();
            if (!busy && !confirmDisabled) onConfirm();
          }}
        >
          {children}
          {error ? (
            <p className="form-error" role="alert">
              {error}
            </p>
          ) : null}
          {networkFailed && onRetry ? (
            <button
              type="button"
              className="action-button"
              disabled={busy}
              onClick={onRetry}
            >
              {busy ? 'Retrying…' : 'Retry request'}
            </button>
          ) : null}
          <div className="confirm-actions">
            <button
              type="button"
              className="action-button"
              disabled={busy}
              onClick={onClose}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="action-button action-button-primary"
              disabled={busy || confirmDisabled}
            >
              {busy ? (busyLabel ?? 'Working…') : confirmLabel}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
