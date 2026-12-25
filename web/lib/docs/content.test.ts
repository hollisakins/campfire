import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';
import { docsNav } from './config';

// The docs are public pages and a Markdown line is rendered as written: an
// author's note left in a page is shown to every reader.
const ROOT = join(__dirname, 'content');

function pages(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return pages(path);
    return name.endsWith('.md') ? [path] : [];
  });
}

describe('docs content', () => {
  it('has no TODO left in a page', () => {
    const found = pages(ROOT).flatMap((path) =>
      readFileSync(path, 'utf8')
        .split('\n')
        .flatMap((line, i) => (/\bTODO\b/.test(line) ? [`${relative(ROOT, path)}:${i + 1}`] : [])),
    );
    expect(found).toEqual([]);
  });

  it('has a page behind every entry of the menu', () => {
    const route = readFileSync(join(__dirname, '../../app/docs/[[...slug]]/page.tsx'), 'utf8');
    const slugs = docsNav.flatMap((page) => [page.slug, ...(page.children ?? []).map((child) => child.slug)]);
    expect(slugs.filter((slug) => !route.includes(`  '${slug}': `))).toEqual([]);
  });
});
