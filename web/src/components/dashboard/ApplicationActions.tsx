import { useMemo, useState } from 'react';
import { ConfirmDialog } from '@/components/dashboard/ConfirmDialog';
import {
  formatActionError,
  isValidIsoDate,
  type ApplicationActionFlags,
  type RunLane,
} from '@/lib/actions';
import { useActions } from '@/lib/actions-context';
import { useActionSubmission } from '@/lib/use-action-submission';

function companyLabel(company: string, role?: string): string {
  return role ? `${company} · ${role}` : company;
}

type DialogKind = 'drop' | 'retry' | 'sent' | 'not_sent' | 'merge';

export function ApplicationActions({
  company,
  role,
  prNumber,
  flags,
}: {
  readonly company: string;
  readonly role?: string;
  readonly prNumber: number | null;
  readonly flags: ApplicationActionFlags;
}) {
  const { enabled, can } = useActions();
  const [dialog, setDialog] = useState<DialogKind | null>(null);

  const showDrop = enabled && can('drop') && Boolean(flags.drop);
  const showRetry = enabled && can('retry') && Boolean(flags.retry);
  const showReconcile = enabled && can('reconcile') && Boolean(flags.reconcile);
  const showMerge =
    enabled && can('approve_merge') && Boolean(flags.approveMerge);
  const hasPr = prNumber !== null;
  if (!hasPr || (!showDrop && !showRetry && !showReconcile && !showMerge)) {
    return null;
  }

  return (
    <>
      <div className="action-controls" role="group" aria-label="Actions">
        {showDrop ? (
          <button
            type="button"
            className="action-button action-button-danger"
            onClick={() => setDialog('drop')}
          >
            Drop
          </button>
        ) : null}
        {showRetry ? (
          <button
            type="button"
            className="action-button"
            onClick={() => setDialog('retry')}
          >
            Retry
          </button>
        ) : null}
        {showReconcile ? (
          <>
            <button
              type="button"
              className="action-button"
              onClick={() => setDialog('sent')}
            >
              Mark sent
            </button>
            <button
              type="button"
              className="action-button action-button-danger"
              onClick={() => setDialog('not_sent')}
            >
              Mark not sent
            </button>
          </>
        ) : null}
        {showMerge ? (
          <button
            type="button"
            className="action-button action-button-primary"
            onClick={() => setDialog('merge')}
          >
            Approve and merge PR
          </button>
        ) : null}
      </div>
      {dialog ? (
        <ApplicationActionDialog
          kind={dialog}
          company={company}
          role={role}
          prNumber={prNumber}
          onClose={() => setDialog(null)}
        />
      ) : null}
    </>
  );
}

function ApplicationActionDialog({
  kind,
  company,
  role,
  prNumber,
  onClose,
}: {
  readonly kind: DialogKind;
  readonly company: string;
  readonly role?: string;
  readonly prNumber: number;
  readonly onClose: () => void;
}) {
  const [note, setNote] = useState('');
  const submission = useActionSubmission();
  const noteText = note.trim();
  const copy = useMemo(
    () => dialogCopy(kind, company, role),
    [kind, company, role],
  );
  const body: Record<string, unknown> = useMemo(() => {
    if (kind === 'drop') return { note: noteText };
    if (kind === 'retry') return noteText ? { note: noteText } : {};
    if (kind === 'sent') {
      return noteText
        ? { outcome: 'sent', note: noteText }
        : { outcome: 'sent' };
    }
    if (kind === 'not_sent') {
      return noteText
        ? { outcome: 'not_sent', note: noteText }
        : { outcome: 'not_sent' };
    }
    return { lane: 'automerge', apply: true };
  }, [kind, noteText]);

  const path =
    kind === 'merge'
      ? '/jobs/api/v1/pipeline/run'
      : `/jobs/api/v1/applications/${prNumber}/${kind === 'sent' || kind === 'not_sent' ? 'reconcile' : kind}`;
  const confirmDisabled = kind === 'drop' && !noteText;
  const errorText = submission.error
    ? formatActionError(submission.error)
    : null;

  return (
    <ConfirmDialog
      title={copy.title}
      description={<p>{copy.description}</p>}
      confirmLabel={copy.confirm}
      busyLabel="Working…"
      confirmDisabled={confirmDisabled}
      busy={submission.submitting}
      error={errorText}
      networkFailed={submission.networkFailed}
      onRetry={() => {
        void submission.retry();
      }}
      onClose={onClose}
      onConfirm={() => {
        void submission.submit(
          { path, body, successMessage: copy.success },
          () => onClose(),
        );
      }}
    >
      {copy.fieldLabel ? (
        <label className="action-field">
          <span>{copy.fieldLabel}</span>
          <textarea
            className="action-input"
            aria-label={copy.fieldLabel ?? undefined}
            value={note}
            rows={3}
            onChange={(event) => {
              setNote(event.currentTarget.value);
              submission.reset();
            }}
            placeholder={copy.placeholder}
          />
          {kind === 'drop' ? (
            <span className="action-field-hint">
              A short note is required, for {companyLabel(company, role)}.
            </span>
          ) : null}
        </label>
      ) : null}
    </ConfirmDialog>
  );
}

function dialogCopy(
  kind: DialogKind,
  company: string,
  role?: string,
): {
  readonly title: string;
  readonly description: string;
  readonly confirm: string;
  readonly success: string;
  readonly fieldLabel: string | null;
  readonly placeholder?: string;
} {
  const label = companyLabel(company, role);
  if (kind === 'drop') {
    return {
      title: `Drop ${company}`,
      description: `Drop the application for ${label}? It will leave the active queue and the Needs You list.`,
      confirm: 'Drop application',
      success: `Dropped ${company} application.`,
      fieldLabel: 'Why are you dropping it?',
      placeholder: 'For example: role closed or not a fit',
    };
  }
  if (kind === 'retry') {
    return {
      title: `Retry ${company}`,
      description: `Return the application for ${label} to the submission queue. Add an optional note about what changed.`,
      confirm: 'Retry application',
      success: `Retrying ${company} application.`,
      fieldLabel: 'Note (optional)',
      placeholder: 'For example: fixed the form or rechecked the posting',
    };
  }
  if (kind === 'sent') {
    return {
      title: `Mark ${company} as sent`,
      description: `Confirm the application for ${label} was submitted. Add an optional note about what you observed.`,
      confirm: 'Mark as sent',
      success: `Marked ${company} application as sent.`,
      fieldLabel: 'Observation note (optional)',
      placeholder:
        'For example: confirmation number showed on the employer site',
    };
  }
  if (kind === 'not_sent') {
    return {
      title: `Mark ${company} as not sent`,
      description: `Confirm the application for ${label} was not submitted. It will return to the queue.`,
      confirm: 'Mark as not sent',
      success: `Marked ${company} application as not sent.`,
      fieldLabel: 'Observation note (optional)',
      placeholder: 'For example: the employer portal shows a draft only',
    };
  }
  return {
    title: 'Approve and merge ready pull requests',
    description:
      'Run the automerge lane with apply enabled. Pull requests whose checks and reviews are cleared will be merged.',
    confirm: 'Approve and merge',
    success: 'Automerge finished. Ready pull requests were merged.',
    fieldLabel: null,
  };
}

export function RunLaneDialog({
  lane,
  onClose,
}: {
  readonly lane: RunLane;
  readonly onClose: () => void;
}) {
  const submission = useActionSubmission();
  const errorText = submission.error
    ? formatActionError(submission.error)
    : null;
  return (
    <ConfirmDialog
      title={`Run ${lane} now?`}
      description={
        <p>
          This starts the {lane} pipeline lane. You can keep using the dashboard
          while it runs.
        </p>
      }
      confirmLabel="Run now"
      busyLabel="Running…"
      busy={submission.submitting}
      error={errorText}
      networkFailed={submission.networkFailed}
      onRetry={() => {
        void submission.retry();
      }}
      onClose={onClose}
      onConfirm={() => {
        void submission.submit(
          {
            path: '/jobs/api/v1/pipeline/run',
            body: { lane },
            successMessage: `The ${lane} lane finished.`,
          },
          () => onClose(),
        );
      }}
    />
  );
}

export function HoldCompanyForm() {
  const { enabled, can } = useActions();
  const [company, setCompany] = useState('');
  const [until, setUntil] = useState('');
  const [reason, setReason] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);
  const submission = useActionSubmission();

  if (!enabled || !can('hold')) return null;

  const submitHold = () => {
    const trimmedCompany = company.trim();
    if (!trimmedCompany) {
      setLocalError('Enter a company name.');
      return;
    }
    const trimmedUntil = until.trim();
    if (trimmedUntil && !isValidIsoDate(trimmedUntil)) {
      setLocalError('Use a valid date in YYYY-MM-DD form.');
      return;
    }
    setLocalError(null);
    const body: Record<string, unknown> = { company: trimmedCompany };
    if (trimmedUntil) body.until = trimmedUntil;
    const trimmedReason = reason.trim();
    if (trimmedReason) body.reason = trimmedReason;
    void submission.submit(
      {
        path: '/jobs/api/v1/companies/hold',
        body,
        successMessage: `Put ${trimmedCompany} on hold.`,
      },
      (result) => {
        if (!result) return;
        setCompany('');
        setUntil('');
        setReason('');
      },
    );
  };
  const errorText = localError
    ? localError
    : submission.error
      ? formatActionError(submission.error)
      : null;

  return (
    <section className="companies-section" aria-labelledby="hold-form-heading">
      <h2 className="section-title" id="hold-form-heading">
        Hold a company
      </h2>
      <form
        className="action-form"
        aria-label="Hold a company"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (!submission.submitting) submitHold();
        }}
      >
        <label className="action-field">
          <span>Company</span>
          <input
            className="action-input"
            type="text"
            value={company}
            onChange={(event) => {
              setCompany(event.currentTarget.value);
              setLocalError(null);
              submission.reset();
            }}
            placeholder="Company name"
            required
          />
        </label>
        <label className="action-field">
          <span>Hold until (optional)</span>
          <input
            className="action-input"
            type="date"
            value={until}
            onChange={(event) => {
              setUntil(event.currentTarget.value);
              setLocalError(null);
              submission.reset();
            }}
          />
        </label>
        <label className="action-field">
          <span>Reason (optional)</span>
          <input
            className="action-input"
            type="text"
            value={reason}
            onChange={(event) => {
              setReason(event.currentTarget.value);
              setLocalError(null);
              submission.reset();
            }}
            placeholder="For example: waiting for a referral"
          />
        </label>
        {errorText ? (
          <p className="form-error" role="alert">
            {errorText}
          </p>
        ) : null}
        {submission.networkFailed ? (
          <button
            type="button"
            className="action-button"
            disabled={submission.submitting}
            onClick={() => {
              void submission.retry();
            }}
          >
            {submission.submitting ? 'Retrying…' : 'Retry request'}
          </button>
        ) : null}
        <div className="action-form-actions">
          <button
            type="submit"
            className="action-button action-button-primary"
            disabled={submission.submitting}
          >
            {submission.submitting ? 'Holding…' : 'Hold company'}
          </button>
        </div>
      </form>
    </section>
  );
}

export function ReleaseHoldButton({ company }: { readonly company: string }) {
  const { enabled, can } = useActions();
  const [open, setOpen] = useState(false);
  if (!enabled || !can('unhold')) return null;
  return (
    <>
      <button
        type="button"
        className="action-button"
        onClick={() => setOpen(true)}
      >
        Release hold
      </button>
      {open ? (
        <ReleaseHoldDialog company={company} onClose={() => setOpen(false)} />
      ) : null}
    </>
  );
}

function ReleaseHoldDialog({
  company,
  onClose,
}: {
  readonly company: string;
  readonly onClose: () => void;
}) {
  const submission = useActionSubmission();
  const errorText = submission.error
    ? formatActionError(submission.error)
    : null;
  return (
    <ConfirmDialog
      title={`Release hold on ${company}?`}
      description={
        <p>New applications for {company} can be prepared and sent again.</p>
      }
      confirmLabel="Release hold"
      busyLabel="Releasing…"
      busy={submission.submitting}
      error={errorText}
      networkFailed={submission.networkFailed}
      onRetry={() => {
        void submission.retry();
      }}
      onClose={onClose}
      onConfirm={() => {
        void submission.submit(
          {
            path: '/jobs/api/v1/companies/unhold',
            body: { company },
            successMessage: `Released hold on ${company}.`,
          },
          () => onClose(),
        );
      }}
    />
  );
}

export function RunLaneButtons() {
  const { enabled, can } = useActions();
  const [dialogLane, setDialogLane] = useState<RunLane | null>(null);
  if (!enabled || !can('run')) return null;
  const lanes: readonly RunLane[] = [
    'discover',
    'rank',
    'tailor',
    'automerge',
    'enqueue',
    'shadow-diff',
  ];
  return (
    <section className="setup-group" aria-labelledby="run-lane-heading">
      <h2 className="section-title" id="run-lane-heading">
        Run a lane now
      </h2>
      <div className="run-lane-list">
        {lanes.map((lane) => (
          <div key={lane} className="run-lane-row">
            <span className="run-lane-name">{lane}</span>
            <button
              type="button"
              className="action-button"
              aria-label={`Run now: ${lane}`}
              onClick={() => setDialogLane(lane)}
            >
              Run now
            </button>
          </div>
        ))}
      </div>
      {dialogLane ? (
        <RunLaneDialog lane={dialogLane} onClose={() => setDialogLane(null)} />
      ) : null}
    </section>
  );
}
