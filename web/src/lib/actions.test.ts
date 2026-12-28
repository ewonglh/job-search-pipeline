import { describe, expect, it } from 'vitest';
import {
  ActionError,
  formatActionError,
  formatConflictError,
  parseActionError,
} from '@/lib/actions';

describe('action error parsing', () => {
  it('falls back to a status message for non-JSON error bodies', () => {
    const error = parseActionError(400, null);
    expect(error.code).toBe('action_failed');
    expect(error.message).toBe('The request could not be accepted.');
    expect(formatActionError(error)).toBe('The request could not be accepted.');
  });

  it('formats a non-JSON 409 without repeating the conflict sentence', () => {
    const error = parseActionError(409, null);
    expect(error.message).toBe('This changed while you were working.');
    expect(formatConflictError(error)).toBe(
      'That changed while you were working. The page has been refreshed.',
    );
  });

  it('keeps a specific 409 server message and hint', () => {
    const error = parseActionError(409, {
      ok: false,
      code: 'state_changed',
      message: 'The queue row changed since this page loaded.',
      hint: 'Try again.',
    });
    expect(formatConflictError(error)).toBe(
      'That changed while you were working. The queue row changed since this page loaded. The page has been refreshed. Try again.',
    );
  });

  it('treats a caught non-ActionError as a network failure', () => {
    const error = ActionError.from(new TypeError('offline'));
    expect(error.network).toBe(true);
    expect(error.status).toBe(0);
  });
});
