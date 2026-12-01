// /releases pages, server side: the export files a release page lists are
// exactly the ones /api/v1/dr/<tag>/files hands out.
import { describe, expect, it, vi } from 'vitest';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({}) }));

import type { DrExportLedgerRow } from './dr-exports';
import { visibleFiles } from './dr-releases';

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
