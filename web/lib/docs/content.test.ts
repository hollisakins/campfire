import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';
import { getAllUpdates } from '@/lib/updates/loader';
import { docsNav } from './config';
import { docParts } from './live';
import { extractHeadings } from './toc';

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

// A reader who may not read the live catalog is shown neither the live parts
// of the docs and the Updates feed nor a sign that they are missing.
describe('what everybody is shown', () => {
  const flat = docsNav.flatMap((page) => [page, ...(page.children ?? [])]);
  const isLive = (slug: string) => flat.some((page) => page.slug === slug && page.live);
  const slugOf = (path: string) => relative(ROOT, path).replace(/\.md$/, '').replace(/\/index$/, '');
  const everybody = (markdown: string) => docParts(markdown).filter((part) => !part.live).map((part) => part.text).join('\n');
  const docs = new Map(pages(ROOT).map((path) => [slugOf(path), readFileSync(path, 'utf8')]));
  const shown: [string, string][] = [
    ...[...docs].filter(([slug]) => !isLive(slug)).map(([slug, text]): [string, string] => [`docs/${slug}`, everybody(text)]),
    ...getAllUpdates().filter((u) => !u.live && u.programs.length === 0).map((u): [string, string] => [`updates/${u.slug}`, `${u.summary}\n${u.body}`]),
  ];

  it.each(shown)('%s does not name the live catalog', (_, text) => {
    expect(text.split('\n').filter((line) => /\blive\b|campfire sync|\.sync\(/i.test(line))).toEqual([]);
  });

  it.each(shown)('%s links to nothing hidden', (name, text) => {
    const links = [...text.matchAll(/\]\(([/#][^)\s]*)\)/g)].map((m) => m[1]);
    const broken = links.filter((link) => {
      const [path, anchor] = link.split('#');
      if (/^\/(nirspec(?!\/etc)|imaging|inspect|spectra|profile\/tags)\b/.test(path)) return true;
      const slug = path === '' ? name.replace(/^docs\//, '') : path.match(/^\/docs\/(.+)$/)?.[1];
      if (!slug || slug.endsWith('.png')) return false;
      const target = docs.get(slug);
      if (target === undefined || isLive(slug)) return true;
      return anchor !== undefined && !extractHeadings(everybody(target)).some((h) => h.id === anchor);
    });
    expect(broken).toEqual([]);
  });
});
