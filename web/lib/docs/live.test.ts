import { describe, expect, it } from 'vitest';
import { docsNavFor, getAdjacentPages } from './config';
import { docParts } from './live';
import { extractHeadings } from './toc';

const PAGE = '# Page\n\n## One\n\n<!-- live -->\n\n## Two\n\n<!-- /live -->\n\n## Three\n';

describe('the live parts of a docs page', () => {
  it('are cut out at their markers', () => {
    expect(docParts(PAGE).map((p) => [p.text.trim(), p.live])).toEqual([
      ['# Page\n\n## One', false],
      ['## Two', true],
      ['## Three', false],
    ]);
  });

  it('are marked in the table of contents', () => {
    expect(extractHeadings(PAGE).map((h) => [h.id, h.live ?? false])).toEqual([['one', false], ['two', true], ['three', false]]);
  });

  it.each(['<!-- live -->\ntext', 'text\n<!-- /live -->', '<!-- live -->\n<!-- live -->\n<!-- /live -->'])('must be well formed: %j', (text) => {
    expect(() => docParts(text)).toThrow();
  });
});

describe('the menu', () => {
  const slugs = (live: boolean) => docsNavFor(live).flatMap((p) => [p.slug, ...(p.children ?? []).map((c) => c.slug)]);

  it('leaves the live pages out for a reader who may not read them', () => {
    expect(slugs(true).filter((s) => !slugs(false).includes(s))).toEqual(['api/getting-started', 'api/recipes']);
  });

  it('skips them in the previous and next links', () => {
    expect(getAdjacentPages('api', true).next?.slug).toBe('api/getting-started');
    expect(getAdjacentPages('api', false).next?.slug).toBe('api/python-client');
  });
});
