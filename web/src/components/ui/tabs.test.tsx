// @vitest-environment jsdom
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it } from 'vitest';

import { Tabs, TabsContent, TabsList, TabsTrigger } from './tabs';

(
  globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;

describe('tabs', () => {
  let root: ReturnType<typeof createRoot> | null = null;

  afterEach(() => {
    act(() => root?.unmount());
    root = null;
    document.body.innerHTML = '';
  });

  it('stacks the panel under the list by styling the attribute the root really carries', () => {
    const host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
    act(() => {
      root?.render(
        <Tabs defaultValue="one">
          <TabsList>
            <TabsTrigger value="one">One</TabsTrigger>
          </TabsList>
          <TabsContent value="one">Panel</TabsContent>
        </Tabs>,
      );
    });

    const tabsRoot = host.querySelector('[data-slot="tabs"]');
    const orientation = tabsRoot?.getAttribute('data-orientation');
    expect(orientation).toBe('horizontal');
    // A `data-horizontal:` variant never matched, so the root stayed a row and
    // the panel sat beside the tabs, widening the page on a phone.
    expect(tabsRoot?.className).toContain(
      `data-[orientation=${String(orientation)}]:flex-col`,
    );
  });
});
