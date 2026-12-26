// @vitest-environment node
// Nothing under the release and snapshot addresses reaches a live source.
// The server code behind them (the /api/catalog routes, the object page, the
// adapters) is walked through its imports, and no module it can reach may
// read a live catalog table or call a live catalog function. The client
// tree is shared with the live pages; there the read hooks are held to the
// source's own routes (lib/hooks/source-reads.test.tsx).
import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

const WEB = path.resolve(__dirname, '../../..');

/** Where the release and snapshot server code starts. */
const ENTRIES = [
  'app/api/catalog/[kind]/[tag]/[...path]/route.ts',
  'components/sources/SourceObjectPage.tsx',
  'lib/server/sources/imaging.ts',
  'app/releases/[tag]/browse/layout.tsx',
  'app/releases/[tag]/browse/page.tsx',
  'app/releases/[tag]/browse/mosaics/page.tsx',
  'app/releases/[tag]/browse/map/page.tsx',
  'app/snapshots/[tag]/layout.tsx',
  'lib/server/sources/index.ts',
];

/** The live catalog: its tables, the views over them, and the functions that read them. */
const LIVE_TABLES = ['objects', 'targets', 'spectra', 'line_fits', 'lines', 'photometry', 'catalog_matches', 'mosaics', 'fields', 'programs', 'observations', 'comments', 'object_lists', 'object_list_members'];
const LIVE_READ = new RegExp(`\\.from\\(\\s*['"\`](?:${LIVE_TABLES.join('|')}|mv_[a-z_]+)['"\`]`);
const LIVE_RPC = /\.rpc\(\s*['"`](?:get_filtered_|catalog_query_|catalog_match_ids|catalog_tree_sql|get_programs_overview|get_observation|get_database_overview|get_objects_near|get_nearby_shutters|get_field_|object_line_values|object_band_values)/;
/** Modules that are the live catalog's readers, whatever they contain. */
const LIVE_MODULES = ['lib/server/objects.ts', 'lib/server/programs.ts', 'lib/actions/spectra.ts', 'lib/server/catalog-query.ts'];

/**
 * Not a catalog read: who the viewer is. The access memo lists the programs
 * an account may read (every request resolves it), and reads nothing of them.
 */
const IDENTITY = ['lib/auth/access-context.ts'];

function resolve(from: string, spec: string): string | null {
  let base: string;
  if (spec.startsWith('@/')) base = path.join(WEB, spec.slice(2));
  else if (spec.startsWith('.')) base = path.resolve(path.dirname(from), spec);
  else return null; // a package
  for (const candidate of [base, `${base}.ts`, `${base}.tsx`, path.join(base, 'index.ts'), path.join(base, 'index.tsx')]) {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
  }
  return null;
}

/** Value imports of a module (type-only imports are erased, so they reach nothing). */
function importsOf(source: string): string[] {
  const out: string[] = [];
  const re = /^\s*(import|export)\s+(type\s+)?([^'"]*?from\s+)?['"]([^'"]+)['"]/gm;
  for (let m = re.exec(source); m; m = re.exec(source)) {
    if (m[2]) continue; // import type
    const names = m[3] ?? '';
    // `import { type A, type B } from`: nothing but types
    const braces = /\{([^}]*)\}/.exec(names);
    if (braces && !/^\s*\w+\s*,/.test(names) && braces[1].split(',').every((n) => n.trim() === '' || /^type\s/.test(n.trim()))) continue;
    out.push(m[4]);
  }
  return out;
}

function closure(): Map<string, string> {
  const seen = new Map<string, string>();
  const queue = ENTRIES.map((e) => path.join(WEB, e));
  while (queue.length > 0) {
    const file = queue.pop() as string;
    if (seen.has(file)) continue;
    const source = fs.readFileSync(file, 'utf8');
    seen.set(file, source);
    // a client module is the shared tree: its reads are the hooks' (see the header)
    if (/^\s*['"]use client['"]/.test(source)) continue;
    for (const spec of importsOf(source)) {
      const next = resolve(file, spec);
      if (next && !next.includes('node_modules') && !/\.test\.tsx?$/.test(next)) queue.push(next);
    }
  }
  return seen;
}

describe('the server code of a release or snapshot', () => {
  const modules = closure();
  const rel = (f: string) => path.relative(WEB, f);

  it('is found from every entry point', () => {
    for (const e of ENTRIES) expect(fs.existsSync(path.join(WEB, e)), e).toBe(true);
    expect(modules.size).toBeGreaterThan(ENTRIES.length);
    expect([...modules.keys()].map(rel)).toContain('lib/server/sources/reader.ts');
  });

  it('never imports a live catalog reader', () => {
    const reached = [...modules.keys()].map(rel);
    for (const live of LIVE_MODULES) expect(reached, `${live} is reachable`).not.toContain(live);
  });

  it('never reads a live catalog table or calls a live catalog function', () => {
    const offenders: string[] = [];
    for (const [file, source] of modules) {
      if (/^\s*['"]use client['"]/.test(source) || IDENTITY.includes(rel(file))) continue;
      const code = source.replace(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/g, '');
      const hit = LIVE_READ.exec(code) ?? LIVE_RPC.exec(code);
      if (hit) offenders.push(`${rel(file)}: ${hit[0]}`);
    }
    expect(offenders).toEqual([]);
  });

  it('reads a release through its query functions only', () => {
    const source = modules.get(path.join(WEB, 'lib/server/sources/reader.ts')) as string;
    const calls = [...source.matchAll(/'((?:release|snapshot)_[a-z_]+)'/g)].map((m) => m[1]);
    expect(new Set(calls)).toEqual(new Set(['release_query', 'snapshot_query', 'release_summary', 'snapshot_summary', 'release_neighbors', 'snapshot_neighbors']));
  });
});
