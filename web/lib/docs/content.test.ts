import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { describe, expect, it } from 'vitest';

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
});
