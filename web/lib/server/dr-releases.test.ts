// /releases pages, server side: the export files a release page lists are
// exactly the ones /api/v1/dr/<tag>/files hands out.
import { describe, expect, it, vi } from 'vitest';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({}) }));

import type { DrExportLedgerRow } from './dr-exports';
import { getReadableRelease, releaseViewer, visibleFiles } from './dr-releases';

function row(stream: DrExportLedgerRow['stream'], partition: string, state: DrExportLedgerRow['state'] = 'ready'): DrExportLedgerRow {
  return {
    tag: 'DR-t', stream, partition, state,
    storage_key: state === 'ready' ? `dr/DR-t/exports/${partition}/${stream}.jsonl.gz` : null,
    sha256: 'ab'.repeat(32), size_bytes: 100, rows: 3, built_at: null, error: null,
  };
}

describe('visibleFiles', () => {
  const components = ['nirspec', 'nircam/cosmos'];
  const ledger = [
    row('spectra', 'public'),
    row('spectra', 'priv'),
    row('objects', 'public', 'building'),
    row('manifest', 'nircam/cosmos'),
    row('spectra', 'nircam/cosmos'),
  ];

  it('keeps the ready public files and the open file lists, the same for every reader', () => {
    const files = visibleFiles(ledger, components);
    expect(files.map((f) => `${f.stream}:${f.scope}`)).toEqual(['spectra:public', 'manifest:nircam/cosmos']);
  });

  it('never exposes the storage key', () => {
    const [f] = visibleFiles(ledger, components);
    expect(Object.keys(f).sort()).toEqual(['rows', 'scope', 'sha256', 'size', 'stream']);
  });

  it('opens a component scope only when the release lists it', () => {
    expect(visibleFiles(ledger, ['nirspec']).map((f) => f.scope)).toEqual(['public']);
  });
});

describe('the signed-out read', () => {
  // a client whose dr_releases lookup returns one row, whatever its state: what the service client does
  const clientWith = (state: string) => ({
    from: () => ({ select: () => ({ eq: () => ({ maybeSingle: async () => ({ data: { tag: 'DR-t', state }, error: null }) }) }) }),
  }) as never;

  it('a visitor with no account reads through the service client, marked public-only', () => {
    expect(releaseViewer(null).publicOnly).toBe(true);
    const supabase = {} as never;
    expect(releaseViewer({ supabase } as never)).toEqual({ supabase, publicOnly: false });
  });

  it('shows a public-only viewer a published or retired release and no other state', async () => {
    for (const state of ['published', 'retired']) {
      expect((await getReadableRelease({ supabase: clientWith(state), publicOnly: true }, 'DR-t'))?.state).toBe(state);
    }
    for (const state of ['draft', 'freezing', 'frozen', 'failed', 'exporting', 'exported', 'copying', 'ready', 'purging', 'withdrawn']) {
      expect(await getReadableRelease({ supabase: clientWith(state), publicOnly: true }, 'DR-t')).toBeNull();
    }
  });

  it('leaves a signed-in viewer to the policies: whatever their client returns', async () => {
    expect((await getReadableRelease({ supabase: clientWith('ready'), publicOnly: false }, 'DR-t'))?.state).toBe('ready');
  });
});
