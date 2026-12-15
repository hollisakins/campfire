// @vitest-environment node
import { describe, expect, it, vi } from 'vitest';

vi.mock('server-only', () => ({}));

import { liveChangesSince } from './field-releases';

const rows = [
  { id: 1, deployed_at: '2026-09-01T00:00:00Z', published_at: null, changelog: 'before the release' },
  { id: 2, deployed_at: '2026-10-02T00:00:00Z', published_at: null, changelog: ' F444W re-reduced ' },
  // a draft published later counts from its publication
  { id: 3, deployed_at: '2026-09-20T00:00:00Z', published_at: '2026-10-05T00:00:00Z', changelog: 'added F410M' },
  { id: 4, deployed_at: '2026-10-06T00:00:00Z', published_at: null, changelog: '  ' },
  { id: 5, deployed_at: '2026-10-07T00:00:00Z', published_at: null, changelog: null },
];

describe('liveChangesSince', () => {
  it('keeps the entries after the latest release, newest first', () => {
    expect(liveChangesSince(rows, '2026-10-01T00:00:00Z')).toEqual([
      { id: 3, at: '2026-10-05T00:00:00Z', text: 'added F410M' },
      { id: 2, at: '2026-10-02T00:00:00Z', text: 'F444W re-reduced' },
    ]);
  });
  it('keeps every entry for a field with no release', () => {
    expect(liveChangesSince(rows, null).map((e) => e.id)).toEqual([3, 2, 1]);
  });
  it('is empty once a release is cut after the last deploy', () => {
    expect(liveChangesSince(rows, '2026-11-01T00:00:00Z')).toEqual([]);
  });
});
