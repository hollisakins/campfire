import { NextRequest, NextResponse } from 'next/server';
import { authenticateApiRequest } from '@/lib/api-auth';
import { runSql, SqlError } from '@/lib/server/sql';

/**
 * POST /api/v1/sql   (bearer; `campfire sql`, `Campfire.sql()`)
 *
 * Runs one SELECT as the caller: the live catalog's public programs and the
 * caller's own proprietary ones, and the data releases. An account that reads
 * releases only gets the newest one under the same table names. How it is
 * kept to that: lib/server/sql.ts.
 *
 * Body:     { sql: string }
 * Response: { catalog, columns: [{ name, type }], rows: [[...]], truncated }
 * Error:    { error, code?, hint?, position? }  (`position`: 1-based, in `sql`)
 */
export const maxDuration = 60;

const MAX_SQL_LENGTH = 100_000;

export async function POST(request: NextRequest) {
  const headers = { 'Cache-Control': 'private, no-store' };
  const principal = await authenticateApiRequest(request);
  if (!principal) return NextResponse.json({ error: 'Invalid or missing authentication' }, { status: 401, headers });

  const body = (await request.json().catch(() => null)) as { sql?: unknown } | null;
  const sql = typeof body?.sql === 'string' ? body.sql : '';
  if (!sql.trim()) return NextResponse.json({ error: 'Body must be JSON with the query in "sql"' }, { status: 400, headers });
  if (sql.length > MAX_SQL_LENGTH) return NextResponse.json({ error: 'The query is too long' }, { status: 400, headers });

  try {
    return NextResponse.json(await runSql(principal.access, sql, request.signal), { headers });
  } catch (err) {
    if (request.signal.aborted) return new NextResponse(null, { status: 499, headers }); // nobody is waiting
    if (err instanceof SqlError) {
      return NextResponse.json({ error: err.message, ...err.detail }, {
        status: err.status, headers: err.status === 429 ? { ...headers, 'Retry-After': '5' } : headers,
      });
    }
    console.error('Error in POST /api/v1/sql:', err);
    return NextResponse.json({ error: 'Internal server error' }, { status: 500, headers });
  }
}
