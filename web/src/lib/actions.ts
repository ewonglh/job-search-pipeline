export type RunLane =
  'discover' | 'rank' | 'tailor' | 'automerge' | 'enqueue' | 'shadow-diff';

export type ActionCapability =
  'drop' | 'retry' | 'reconcile' | 'hold' | 'unhold' | 'run' | 'approve_merge';

export const ACTION_CAPABILITIES: readonly ActionCapability[] = [
  'drop',
  'retry',
  'reconcile',
  'hold',
  'unhold',
  'run',
  'approve_merge',
];

export interface ApplicationActionFlags {
  readonly drop?: boolean;
  readonly retry?: boolean;
  readonly reconcile?: boolean;
  readonly approveMerge?: boolean;
}

export function renderableActionIds(
  flags: ApplicationActionFlags,
  can: (capability: ActionCapability) => boolean,
  hasPr: boolean,
): ReadonlySet<string> {
  const rendered = new Set<string>();
  if (!hasPr) return rendered;
  if (flags.drop && can('drop')) rendered.add('drop');
  if (flags.retry && can('retry')) rendered.add('retry');
  if (flags.reconcile && can('reconcile')) {
    rendered.add('mark_sent');
    rendered.add('mark_not_sent');
  }
  if (flags.approveMerge && can('approve_merge')) rendered.add('approve');
  return rendered;
}

const STATUS_MESSAGES: Readonly<Record<number, string>> = {
  400: 'The request could not be accepted.',
  403: 'This action was refused by the dashboard.',
  404: 'That record was not found. The page may be out of date.',
  409: 'This changed while you were working.',
  413: 'The note or request is too long.',
  415: 'The dashboard could not send the action.',
  429: 'Too many actions in a short time. Try again shortly.',
  500: 'The action failed.',
  503: 'The action service is unavailable right now.',
};

export interface ActionErrorInit {
  readonly status: number;
  readonly code: string;
  readonly message: string;
  readonly hint?: string | null;
  readonly conflict?: boolean;
  readonly network?: boolean;
}

/** A failed dashboard action with a stable code and plain-English message. */
export class ActionError extends Error {
  readonly status: number;
  readonly code: string;
  readonly hint: string | null;
  readonly conflict: boolean;
  readonly network: boolean;

  constructor(init: ActionErrorInit) {
    super(init.message);
    this.name = 'ActionError';
    this.status = init.status;
    this.code = init.code;
    this.hint = init.hint ?? null;
    this.conflict = init.conflict ?? init.status === 409;
    this.network = init.network ?? false;
  }

  static networkFailure(): ActionError {
    return new ActionError({
      status: 0,
      code: 'network_error',
      message:
        'The dashboard could not reach the server. Check your connection and try again.',
      network: true,
    });
  }

  static from(caught: unknown): ActionError {
    if (caught instanceof ActionError) return caught;
    return ActionError.networkFailure();
  }
}

function field(source: unknown, name: string): unknown {
  if (typeof source !== 'object' || source === null || Array.isArray(source)) {
    return undefined;
  }
  return (source as Record<string, unknown>)[name];
}

function nonEmptyString(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const text = value.trim();
  return text ? text : null;
}

function withSentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return '';
  return /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
}

/**
 * Parse both the flat server shape `{ok:false, code, message, hint}` and a
 * nested `{ok:false, error:{code, message, hint}}` shape.
 */
export function parseActionError(
  status: number,
  payload: unknown,
): ActionError {
  const nested = field(payload, 'error');
  const code =
    nonEmptyString(field(nested, 'code')) ??
    nonEmptyString(field(payload, 'code')) ??
    (status === 409 ? 'state_changed' : 'action_failed');
  const message =
    nonEmptyString(field(nested, 'message')) ??
    nonEmptyString(field(payload, 'message')) ??
    STATUS_MESSAGES[status] ??
    'The action failed.';
  const hint =
    nonEmptyString(field(nested, 'hint')) ??
    nonEmptyString(field(payload, 'hint'));
  return new ActionError({ status, code, message, hint });
}

export function formatActionError(error: ActionError): string {
  const message = withSentence(error.message);
  if (!error.hint) return message;
  const hint = withSentence(error.hint);
  if (!hint || message.includes(hint)) return message;
  return `${message} ${hint}`;
}

export function formatConflictError(error: ActionError): string {
  const message = withSentence(error.message);
  const lowered = message.toLowerCase();
  const generic =
    !message ||
    lowered === 'this changed while you were working.' ||
    lowered === 'that changed while you were working.' ||
    lowered === 'state changed.';
  const parts = ['That changed while you were working.'];
  if (!generic && !lowered.includes('changed while you were working')) {
    parts.push(message);
  }
  parts.push('The page has been refreshed.');
  if (error.hint) parts.push(withSentence(error.hint));
  return parts.join(' ');
}

/** Generate a fresh UUID v4 Idempotency-Key for one action submission. */
export function newIdempotencyKey(): string {
  const cryptoApi = globalThis.crypto;
  if (cryptoApi && typeof cryptoApi.randomUUID === 'function') {
    return cryptoApi.randomUUID();
  }
  const bytes = new Uint8Array(16);
  if (cryptoApi && typeof cryptoApi.getRandomValues === 'function') {
    cryptoApi.getRandomValues(bytes);
  } else {
    for (let index = 0; index < bytes.length; index += 1) {
      bytes[index] = Math.floor(Math.random() * 256);
    }
  }
  bytes[6] = (bytes[6]! & 0x0f) | 0x40;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, '0'));
  return [
    hex.slice(0, 4).join(''),
    hex.slice(4, 6).join(''),
    hex.slice(6, 8).join(''),
    hex.slice(8, 10).join(''),
    hex.slice(10, 16).join(''),
  ].join('-');
}

export async function fetchCsrfToken(): Promise<string> {
  let response: Response;
  try {
    response = await fetch('/jobs/api/v1/csrf', {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
    });
  } catch {
    throw ActionError.networkFailure();
  }
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) throw parseActionError(response.status, payload);
  const token = nonEmptyString(field(payload, 'csrf_token'));
  if (!token) {
    throw new ActionError({
      status: 500,
      code: 'csrf_failed',
      message: 'The dashboard could not get an action security token.',
    });
  }
  return token;
}

export interface PostActionInput {
  readonly path: string;
  readonly body: Readonly<Record<string, unknown>>;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
}

export async function postAction<T = unknown>(
  input: PostActionInput,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(input.path, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: {
        Accept: 'application/json',
        'Content-Type': 'application/json',
        'X-CSRF-Token': input.csrfToken,
        'Idempotency-Key': input.idempotencyKey,
      },
      body: JSON.stringify(input.body),
    });
  } catch {
    throw ActionError.networkFailure();
  }
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    throw parseActionError(response.status, payload);
  }
  if (field(payload, 'ok') === false) {
    throw parseActionError(response.status || 500, payload);
  }
  return payload as T;
}

const PR_URL_PATTERN = /\/pull\/(\d+)(?:[/?#]|$)/;

/** Extract the numeric pull-request number from a review PR link. */
export function prNumberFromUrl(
  value: string | null | undefined,
): number | null {
  if (typeof value !== 'string') return null;
  const match = PR_URL_PATTERN.exec(value.trim());
  if (!match) return null;
  const number = Number(match[1]);
  return Number.isSafeInteger(number) && number > 0 ? number : null;
}

export function isValidIsoDate(value: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (!year || month < 1 || month > 12 || day < 1 || day > 31) return false;
  const parsed = new Date(Date.UTC(year, month - 1, day));
  return (
    parsed.getUTCFullYear() === year &&
    parsed.getUTCMonth() === month - 1 &&
    parsed.getUTCDate() === day
  );
}
