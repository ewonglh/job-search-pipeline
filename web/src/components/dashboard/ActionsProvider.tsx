import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { StatusIcon as StatusIconView } from '@/components/StatusIcon';
import {
  ACTION_CAPABILITIES,
  ActionError,
  fetchCsrfToken,
  type ActionCapability,
} from '@/lib/actions';
import {
  ActionsContext,
  type ActionsContextValue,
  type ToastKind,
} from '@/lib/actions-context';
import type { V1MetaViewModel } from '@/types';

interface Toast {
  readonly id: number;
  readonly kind: ToastKind;
  readonly message: string;
}

const builtInCapabilities: Readonly<Record<ActionCapability, boolean>> = {
  drop: false,
  retry: false,
  reconcile: false,
  hold: false,
  unhold: false,
  run: false,
  approve_merge: false,
};

export function ActionsProvider({
  meta,
  onRefresh,
  children,
}: {
  readonly meta: V1MetaViewModel | null | undefined;
  readonly onRefresh: () => void;
  readonly children: ReactNode;
}) {
  const enabled = Boolean(meta?.actions_enabled);
  const capabilities = useMemo<
    Readonly<Record<ActionCapability, boolean>>
  >(() => {
    const next = { ...builtInCapabilities };
    const raw = meta?.capabilities;
    if (raw) {
      for (const key of ACTION_CAPABILITIES) next[key] = Boolean(raw[key]);
    }
    return next;
  }, [meta]);
  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const csrfRef = useRef<string | null>(null);
  const csrfPromise = useRef<Promise<string> | null>(null);
  const csrfGeneration = useRef(0);
  const [toasts, setToasts] = useState<readonly Toast[]>([]);
  const nextToastId = useRef(0);
  const timers = useRef(new Map<number, number>());

  const loadCsrfToken = useCallback(
    async (forceRefresh = false) => {
      if (!enabled) {
        throw new ActionError({
          status: 403,
          code: 'capability_disabled',
          message: 'Actions are disabled on this dashboard.',
        });
      }
      if (!forceRefresh && csrfRef.current) return csrfRef.current;
      if (forceRefresh) {
        csrfGeneration.current += 1;
        csrfRef.current = null;
        csrfPromise.current = null;
      }
      if (!csrfPromise.current) {
        const generation = csrfGeneration.current;
        const promise = fetchCsrfToken()
          .then((token) => {
            if (csrfGeneration.current === generation) {
              csrfRef.current = token;
              setCsrfToken(token);
            }
            return token;
          })
          .finally(() => {
            if (csrfPromise.current === promise) csrfPromise.current = null;
          });
        csrfPromise.current = promise;
      }
      return csrfPromise.current;
    },
    [enabled],
  );

  useEffect(() => {
    if (!enabled) {
      csrfGeneration.current += 1;
      csrfRef.current = null;
      csrfPromise.current = null;
      return;
    }
    void loadCsrfToken().catch(() => undefined);
  }, [enabled, loadCsrfToken]);

  useEffect(() => {
    const activeTimers = timers.current;
    return () => {
      for (const handle of activeTimers.values()) window.clearTimeout(handle);
      activeTimers.clear();
    };
  }, []);

  const notify = useCallback((kind: ToastKind, message: string) => {
    const id = (nextToastId.current += 1);
    setToasts((previous) => [...previous, { id, kind, message }]);
    const handle = window.setTimeout(() => {
      timers.current.delete(id);
      setToasts((previous) => previous.filter((toast) => toast.id !== id));
    }, 6000);
    timers.current.set(id, handle);
  }, []);

  const dismiss = useCallback((id: number) => {
    const handle = timers.current.get(id);
    if (handle !== undefined) {
      window.clearTimeout(handle);
      timers.current.delete(id);
    }
    setToasts((previous) => previous.filter((toast) => toast.id !== id));
  }, []);

  const ensureCsrfToken = useCallback(() => loadCsrfToken(), [loadCsrfToken]);
  const refreshCsrfToken = useCallback(
    () => loadCsrfToken(true),
    [loadCsrfToken],
  );

  const can = useCallback(
    (capability: ActionCapability) =>
      enabled && Boolean(capabilities[capability]),
    [capabilities, enabled],
  );

  const value = useMemo<ActionsContextValue>(
    () => ({
      enabled,
      capabilities,
      can,
      csrfToken: enabled ? csrfToken : null,
      ensureCsrfToken,
      refreshCsrfToken,
      refresh: onRefresh,
      notify,
    }),
    [
      enabled,
      capabilities,
      can,
      csrfToken,
      ensureCsrfToken,
      refreshCsrfToken,
      onRefresh,
      notify,
    ],
  );

  return (
    <ActionsContext.Provider value={value}>
      {children}
      {toasts.length ? (
        <div className="toast-region" aria-label="Notifications">
          {toasts.map((toast) => (
            <div
              key={toast.id}
              className="toast"
              data-kind={toast.kind}
              role={toast.kind === 'error' ? 'alert' : 'status'}
            >
              <StatusIconView
                name={toast.kind === 'error' ? 'circle-alert' : 'circle-check'}
              />
              <span className="toast-message">{toast.message}</span>
              <button
                type="button"
                className="toast-dismiss"
                aria-label="Dismiss notification"
                onClick={() => dismiss(toast.id)}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      ) : null}
    </ActionsContext.Provider>
  );
}
