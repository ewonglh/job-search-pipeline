/// <reference types="node" />
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const files = ['tokens.css', 'theme.css', 'styles.css'].map((name) =>
  readFileSync(resolve(import.meta.dirname, name), 'utf8'),
);

describe('CSS custom properties', () => {
  it('only uses variables that a stylesheet defines', () => {
    const defined = new Set(
      files.flatMap((css) =>
        [...css.matchAll(/(--[\w-]+)\s*:/g)].map((match) => match[1]),
      ),
    );
    const used = new Set(
      files.flatMap((css) =>
        [...css.matchAll(/var\(\s*(--[\w-]+)/g)].map((match) => match[1]),
      ),
    );
    const undefinedVariables = [...used].filter((name) => !defined.has(name));
    expect(undefinedVariables).toEqual([]);
  });
});
