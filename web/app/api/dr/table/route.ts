import { NextRequest, NextResponse } from 'next/server';
import { gunzipSync, gzipSync } from 'node:zlib';
import { GetObjectCommand } from '@aws-sdk/client-s3';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { drPagesAccess, drPagesMode } from '@/lib/dr-pages';
import { parseDrTag } from '@/lib/dr/tag';
import { isMergeStream, mergeJsonLines } from '@/lib/dr-merge';
import { fetchLedger, fileVisible, openComponentScopes, type DrExportLedgerRow } from '@/lib/server/dr-exports';
import { getRelease } from '@/lib/server/dr-releases';
import { createServiceClient } from '@/lib/supabase/service';
import { getBucketNameForBackend, getS3ClientForBackend } from '@/lib/storage';

export const runtime = 'nodejs';

// A table of the catalog, not bulk bytes: tens of MB at most. Past this the
// viewer is sent to the per-program files (and the Python client).
const MAX_BYTES = 200 * 1024 * 1024;

/** The JSON Lines text of each file. */
async function readTexts(keys: string[]): Promise<string[]> {
  const client = getS3ClientForBackend('osn');
  const bucket = getBucketNameForBackend('osn');
  return Promise.all(keys.map(async (Key) => {
    const res = await client.send(new GetObjectCommand({ Bucket: bucket, Key }));
    const body = await res.Body?.transformToByteArray();
    return body ? gunzipSync(Buffer.from(body)).toString('utf-8') : '';
  }));
}

/**
 * GET /api/dr/table?tag=<tag>&stream=<table>
 *
 * One table of a release as a single gzip JSON Lines file, for a signed-in
 * browser. A release exports one file per table and program so that each
 * reader gets exactly the programs they may read; that split is not the
 * reader's concern, so this merges the files the viewer may read
 * (`lib/dr-merge.ts`, the Python client's rules) and serves the result.
 * Visibility is the bearer files route's (`fileVisible` over the ledger, the
 * release row read as the viewer). Unlike product files this does pass
 * through the app: it is a catalog table, bounded by MAX_BYTES.
 */
export async function GET(request: NextRequest) {
  const notFound = () => NextResponse.json({ error: 'Not found' }, { status: 404 });
  const principal = await getRequestPrincipal();
  const access = drPagesAccess(drPagesMode(), {
    signedIn: principal !== null,
    isAdmin: principal?.access.isAdmin ?? false,
    isLinkAccount: principal?.access.isLinkAccount ?? false,
  });
  if (!principal || access !== 'show') return notFound();

  const tag = parseDrTag(request.nextUrl.searchParams.get('tag'));
  const stream = request.nextUrl.searchParams.get('stream') ?? '';
  if (!tag || !isMergeStream(stream)) return notFound();

  try {
    const release = await getRelease(principal.supabase, tag);
    if (!release) return notFound();
    const accessible = new Set(principal.access.accessibleSlugs);
    const open = openComponentScopes(release.components);
    const ledger = await fetchLedger(createServiceClient(), tag);
    const held = (s: string): DrExportLedgerRow[] => ledger.filter(
      (r) => r.stream === s && r.state === 'ready' && r.storage_key && fileVisible(r.stream, r.partition, accessible, open),
    );
    const files = held(stream);
    if (files.length === 0) return notFound();
    // an object's aggregates are recomputed over the spectra the viewer holds
    const spectraFiles = stream === 'objects' ? held('spectra') : [];
    const total = [...files, ...spectraFiles].reduce((a, r) => a + (r.size_bytes ?? 0), 0);
    if (total > MAX_BYTES) {
      return NextResponse.json({ error: 'This table is too large to merge here; download its files, or use the Python client.' }, { status: 413 });
    }
    const [texts, spectra] = await Promise.all([
      readTexts(files.map((r) => r.storage_key as string)),
      readTexts(spectraFiles.map((r) => r.storage_key as string)),
    ]);
    const body = gzipSync(Buffer.from(mergeJsonLines(stream, texts, spectra), 'utf-8'));
    const name = `${tag.replace(/[^A-Za-z0-9._-]+/g, '-')}_${stream}.jsonl.gz`;
    return new NextResponse(new Uint8Array(body), {
      status: 200,
      headers: {
        'Content-Type': 'application/gzip',
        'Content-Disposition': `attachment; filename="${name}"`,
        'Content-Length': String(body.length),
        'Cache-Control': 'private, no-store',
        Vary: 'Cookie',
      },
    });
  } catch (err) {
    console.error('release table error:', err);
    return NextResponse.json({ error: 'Failed to build the table' }, { status: 500 });
  }
}
