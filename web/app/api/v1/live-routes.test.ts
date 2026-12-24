import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

// The routes that serve no live catalog row, or only to admins. Any other
// /api/v1 route must refuse an account that may not read the live catalog.
const OPEN = [/^auth\//, /^deploy\//, /^dr\//, /^storage\/budget\//, /^version\//];

const ROOT = __dirname;
const routes = (readdirSync(ROOT, { recursive: true }) as string[]).filter((p) => p.endsWith('route.ts'));

describe('every live /api/v1 route checks canReadLive', () => {
  it.each(routes.filter((p) => !OPEN.some((re) => re.test(p))))('%s', (path) => {
    expect(readFileSync(join(ROOT, path), 'utf8')).toMatch(
      /await refuseNonInternal\(request\)|await refuseNonInternalUser\(userId\)|if \(!principal\.access\.canReadLive\) return/,
    );
  });
  it('finds the routes', () => expect(routes.length).toBeGreaterThan(30));
});
