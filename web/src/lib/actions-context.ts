import { createContext, useContext } from 'react';
import type { ActionCapability } from '@/lib/actions';

export type ToastKind = 'success' | 'error';

export interface ActionsContextValue {
  readonly enabled: boolean;
  readonly capabilities: Readonly<Record<ActionCapability, boolean>>;
  readonly can: (capability: ActionCapability) => boolean;
  readonly csrfToken: string | null;
  readonly ensureCsrfToken: () => Promise<string>;
  readonly refreshCsrfToken: () => Promise<string>;
  readonly refresh: () => void;
  readonly notify: (kind: ToastKind, message: string) => void;
}

const disabledCapabilities: Readonly<Record<ActionCapability, boolean>> = {
  drop: false,
  retry: false,
  reconcile: false,
  hold: false,
  unhold: false,
  run: false,
  approve_merge: false,
};

export const defaultActionsContext: ActionsContextValue = {
  enabled: false,
  capabilities: disabledCapabilities,
  can: () => false,
  csrfToken: null,
  ensureCsrfToken: () =>
    Promise.reject(new Error('Dashboard actions are disabled.')),
  refreshCsrfToken: () =>
    Promise.reject(new Error('Dashboard actions are disabled.')),
  refresh: () => undefined,
  notify: () => undefined,
};

export const ActionsContext = createContext<ActionsContextValue>(
  defaultActionsContext,
);

export function useActions(): ActionsContextValue {
  return useContext(ActionsContext);
}
