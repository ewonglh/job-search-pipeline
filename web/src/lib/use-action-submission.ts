import { useCallback, useRef, useState } from 'react';
import {
  ActionError,
  formatActionError,
  formatConflictError,
  newIdempotencyKey,
  postAction,
} from '@/lib/actions';
import { useActions } from '@/lib/actions-context';

export interface SubmissionRequest {
  readonly path: string;
  readonly body: Readonly<Record<string, unknown>>;
  readonly successMessage: string;
}

interface FailedRequest {
  readonly request: SubmissionRequest;
  readonly key: string;
}

export interface ActionSubmission {
  readonly submitting: boolean;
  readonly error: ActionError | null;
  readonly networkFailed: boolean;
  readonly submit: (
    request: SubmissionRequest,
    onDone?: (result: unknown) => void,
  ) => Promise<void>;
  readonly retry: () => Promise<void>;
  readonly reset: () => void;
}

/**
 * One in-flight action per dialog/form. A fresh Idempotency-Key is generated
 * for every new submission; only an explicit retry of a failed network call
 * reuses the same key and body.
 */
export function useActionSubmission(): ActionSubmission {
  const { ensureCsrfToken, refreshCsrfToken, notify, refresh } = useActions();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ActionError | null>(null);
  const [failed, setFailed] = useState<FailedRequest | null>(null);
  const busyRef = useRef(false);
  const latestDone = useRef<((result: unknown) => void) | undefined>(undefined);

  const execute = useCallback(
    async (request: SubmissionRequest, key: string) => {
      if (busyRef.current) return;
      busyRef.current = true;
      setSubmitting(true);
      setError(null);
      const post = (csrfToken: string) =>
        postAction<unknown>({
          path: request.path,
          body: request.body,
          csrfToken,
          idempotencyKey: key,
        });
      try {
        const csrfToken = await ensureCsrfToken();
        let result: unknown;
        try {
          result = await post(csrfToken);
        } catch (caught) {
          const firstError = ActionError.from(caught);
          if (firstError.status !== 403 || firstError.code !== 'csrf_failed') {
            throw firstError;
          }
          const freshToken = await refreshCsrfToken();
          result = await post(freshToken);
        }
        setFailed(null);
        notify('success', request.successMessage);
        refresh();
        latestDone.current?.(result);
      } catch (caught) {
        const actionError = ActionError.from(caught);
        setError(actionError);
        if (actionError.network) {
          setFailed({ request, key });
          notify('error', formatActionError(actionError));
        } else if (actionError.conflict) {
          setFailed(null);
          notify('error', formatConflictError(actionError));
          refresh();
        } else {
          setFailed(null);
          notify('error', formatActionError(actionError));
        }
      } finally {
        busyRef.current = false;
        setSubmitting(false);
      }
    },
    [ensureCsrfToken, refreshCsrfToken, notify, refresh],
  );

  const submit = useCallback(
    async (request: SubmissionRequest, onDone?: (result: unknown) => void) => {
      latestDone.current = onDone;
      await execute(request, newIdempotencyKey());
    },
    [execute],
  );

  const retry = useCallback(async () => {
    if (!failed) return;
    await execute(failed.request, failed.key);
  }, [execute, failed]);

  const reset = useCallback(() => {
    if (busyRef.current) return;
    setError(null);
    setFailed(null);
  }, []);

  return {
    submitting,
    error,
    networkFailed: failed !== null,
    submit,
    retry,
    reset,
  };
}
