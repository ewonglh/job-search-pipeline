/// <reference types="node" />
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const css = readFileSync(resolve(process.cwd(), 'src/tokens.css'), 'utf8');

// The light roles sit in the first :root block; the dark roles follow it.
const [lightCss = '', darkCss = ''] = css.split(/:root\[data-theme=.dark.\]/);
const schemes = { light: lightCss, dark: darkCss } as const;
type Scheme = keyof typeof schemes;

function tokenFor(scheme: Scheme, name: string): string {
  const match = new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})\\s*;`).exec(
    schemes[scheme],
  );
  if (!match?.[1])
    throw new Error(
      `Token --${name} is not a 6-digit hex colour in ${scheme}.`,
    );
  return match[1];
}

function luminance(hex: string): number {
  const channels = [1, 3, 5].map((start) => {
    const value = parseInt(hex.slice(start, start + 2), 16) / 255;
    return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
  });
  const [r = 0, g = 0, b = 0] = channels;
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(foreground: string, background: string): number {
  const [light, dark] = [luminance(foreground), luminance(background)].sort(
    (a, b) => b - a,
  ) as [number, number];
  return (light + 0.05) / (dark + 0.05);
}

// Text pairs the interface actually uses. WCAG AA for body text is 4.5:1.
const pairs: [string, string][] = [
  ['ink', 'surface'],
  ['ink', 'paper'],
  ['ink', 'hover'],
  ['muted', 'surface'],
  ['muted', 'paper'],
  ['accent', 'surface'],
  ['on-accent', 'accent'],
  ['danger', 'surface'],
  ['caution', 'surface'],
  ['on-banner', 'banner-1'],
  ['on-banner', 'banner-2'],
  ['on-banner', 'banner-3'],
  ['on-banner', 'banner-4'],
];

describe.each(['light', 'dark'] as const)('%s scheme contrast', (scheme) => {
  const token = (name: string) => tokenFor(scheme, name);

  it.each(pairs)('%s on %s meets 4.5:1', (foreground, background) => {
    expect(
      contrast(token(foreground), token(background)),
    ).toBeGreaterThanOrEqual(4.5);
  });

  it('keeps the line colour visible against the page without being text', () => {
    expect(contrast(token('line'), token('surface'))).toBeGreaterThan(1.1);
  });

  it.each(['surface', 'paper'])(
    'keeps the strong line at 3:1 against %s',
    (background) => {
      expect(
        contrast(token('line-strong'), token(background)),
      ).toBeGreaterThanOrEqual(3);
    },
  );

  it('keeps the marker underline visible against the page', () => {
    expect(contrast(token('marker'), token('surface'))).toBeGreaterThan(1.5);
  });
});
