/// <reference types="node" />
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const css = readFileSync(resolve(import.meta.dirname, 'styles.css'), 'utf8');
const mobileControls = css.slice(
  css.lastIndexOf('@media (max-width: 639px) {'),
);

describe('mobile dashboard controls', () => {
  it('keeps the listed controls at least 44px in both dimensions', () => {
    for (const selector of [
      ".applications-filters input[type='search']",
      ".applications-filters [data-slot='select-trigger']",
      '.application-view-toggle a',
      '.application-pagination a',
      '.info-trigger',
      '.applications-board-controls button',
      '.theme-toggle',
      '.sync-trigger',
      '.analytics-range-options a',
      '.analytics-custom-dates input',
      '.analytics-custom-dates button',
      'details > summary',
    ]) {
      expect(mobileControls).toContain(selector);
    }
    expect(mobileControls).toMatch(/min-width:\s*44px/);
    expect(mobileControls).toMatch(/min-height:\s*44px/);
  });

  it('underlines inline links in prose, popovers, disclosures, and load-more controls', () => {
    for (const selector of [
      '.page-content p a',
      '.page-content details:not(.analytics-custom-dates) a',
      "[data-slot='popover-content'] a",
      '.application-next-check a',
      '.lane-load-more',
    ]) {
      expect(css).toContain(selector);
    }
    expect(css).toMatch(/text-decoration-line:\s*underline/);
  });
});
