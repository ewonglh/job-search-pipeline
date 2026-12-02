import { describe, expect, it } from 'vitest';
import {
  formatIsoDateForDisplay,
  parseDisplayDate,
} from '@/lib/date-input';

describe('DD/MM/YYYY date inputs', () => {
  it('formats ISO values without relying on the browser locale', () => {
    expect(formatIsoDateForDisplay('2026-11-16')).toBe('16/11/2026');
    expect(formatIsoDateForDisplay(null)).toBe('');
  });

  it('accepts valid dates and preserves ISO GET values', () => {
    expect(parseDisplayDate('16/11/2026')).toBe('2026-11-16');
    expect(parseDisplayDate('29/02/2024')).toBe('2024-02-29');
  });

  it.each(['31/04/2026', '29/02/2025', '1/11/2026', '00/12/2026'])(
    'rejects invalid date %s',
    (value) => {
      expect(parseDisplayDate(value)).toBeNull();
    },
  );
});
