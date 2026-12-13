// @vitest-environment node
// The filter cards offer photometry (the Photometry table) by the source's
// capability: the live catalog has it, a release and its proprietary data do not.
import React from 'react';
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { hiddenFilterKeys, LIVE_SOURCE, releaseSource, snapshotSource, type CatalogSource } from '@/lib/sources/source';
import { readConditions } from '@/lib/catalog-query/vocabulary';
import type { TreeNode } from '@/lib/catalog-query/tree';
import { NounBody, type CardsContext } from './FilterCards';
import { buildChoices, valueLabelFor } from './filter-choices';

function render(source: CatalogSource, nodes: TreeNode[] = []): string {
  const choices = buildChoices({ bands: ['f444w', 'f150w'] });
  const ctx: CardsContext = {
    root: 'objects', nodes, onChange: () => undefined, choices, label: valueLabelFor(choices),
    hideKeys: hiddenFilterKeys(source.capabilities),
  };
  const items = readConditions(nodes, 'objects').items.filter((it) => it.noun === 'object');
  return renderToString(<NounBody noun="object" items={items} level={{ table: 'objects', path: [] }} ctx={ctx} />);
}

describe('the Photometry filter table', () => {
  const band: TreeNode = { exists: 'photometry', where: [{ col: 'band', op: 'eq', v: 'f444w' }, { col: 'mag', op: 'lte', v: 27 }] };

  it('is offered on the live catalog', () => {
    expect(render(LIVE_SOURCE)).toContain('Photometry');
    expect(render(LIVE_SOURCE, [band])).toContain('F444W');
  });

  it('is not offered on a release or its proprietary data, even with bands to pick or a band in the address', () => {
    for (const s of [releaseSource('t-1'), snapshotSource('t-1')]) {
      expect(render(s)).not.toContain('Photometry');
      expect(render(s, [band])).not.toContain('Photometry');
    }
  });
});
