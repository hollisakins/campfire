import 'server-only';

import { Socket } from 'node:net';
import { Client, DatabaseError, types, type QueryConfig } from 'pg';
import type { AccessContext } from '@/lib/auth/access-context';
import { createServiceClient } from '@/lib/supabase/service';

/**
 * One SELECT of a caller's own SQL (POST /api/v1/sql), over the catalog views
 * and the release tables.
 *
 * The SQL is arbitrary, so what it can reach is decided by the connection it
 * runs on, never by reading it:
 *
 * - Its own connection, as campfire_reader, opened for this query and closed
 *   after it. Never PostgREST: its sessions hold the JWT secret and the
 *   request's credentials as settings, and any SQL can read a setting.
 * - campfire_reader reads the views of schema catalog, the registry rows of
 *   published releases and the release schemas, and writes nothing.
 * - Which programs the views show is a row the service role writes for the
 *   connection (sql_session_open) before the caller's SQL is sent. The SQL
 *   can change any setting, so an identity held in one could be forged.
 * - One SELECT: it is sent as the query of a cursor, through the extended
 *   protocol, which takes a single statement.
 */

export const MAX_ROWS = 50_000;
/** What the database may send for one query, in bytes. Parsed and written out
 *  as JSON it takes several times that, and MAX_TOTAL of them at once have to
 *  fit in the web container (mem_limit in ops/docker-compose.dev.yml). */
export const MAX_BYTES = 16 * 1024 * 1024;
const TIMEOUT_S = 30;
const MAX_PER_USER = 2;
const MAX_TOTAL = 4;
const CONNECT_TIMEOUT_MS = 5_000;

export interface SqlResult {
  /** What an unqualified table name reads: 'live', a release's tag, or null for neither. */
  catalog: string | null;
  columns: { name: string; type: string }[];
  rows: unknown[][];
  /** More rows matched than MAX_ROWS. */
  truncated: boolean;
}

/** An answer for the caller: their SQL is wrong, too large, or has to wait. */
export class SqlError extends Error {
  constructor(message: string, readonly status: number, readonly detail: { code?: string; hint?: string; position?: number } = {}) {
    super(message);
  }
}

const running = new Map<string, number>();
let total = 0;

/** `signal`: the caller has gone, so the query stops and its place is free. */
export async function runSql(access: Pick<AccessContext, 'userId' | 'canReadLive' | 'accessibleSlugs'>, sql: string, signal?: AbortSignal): Promise<SqlResult> {
  const mine = running.get(access.userId) ?? 0;
  if (mine >= MAX_PER_USER || total >= MAX_TOTAL) {
    throw new SqlError(mine >= MAX_PER_USER ? `You have ${mine} queries running; wait for one to finish.` : 'The server is busy; try again in a moment.', 429);
  }
  running.set(access.userId, mine + 1);
  total += 1;
  try {
    return await query(access, sql, signal);
  } finally {
    total -= 1;
    const left = (running.get(access.userId) ?? 1) - 1;
    if (left > 0) running.set(access.userId, left);
    else running.delete(access.userId);
  }
}

const PREFIX = 'DECLARE result NO SCROLL CURSOR FOR ';

async function query(access: Pick<AccessContext, 'userId' | 'canReadLive' | 'accessibleSlugs'>, sql: string, signal?: AbortSignal): Promise<SqlResult> {
  const { client, received } = await connect(signal);
  const service = createServiceClient();
  let pid: number | null = null;
  try {
    pid = (await client.query<{ pid: number }>('SELECT pg_backend_pid() AS pid')).rows[0].pid;
    const { error } = await service.rpc('sql_session_open', {
      p_backend_pid: pid,
      p_user_id: access.userId,
      p_program_slugs: (access.canReadLive ? access.accessibleSlugs : null) as string[],
    });
    if (error) throw error;

    const catalog = access.canReadLive ? { name: 'live', schema: 'catalog' } : await newestRelease(client);
    await client.query('BEGIN READ ONLY');
    await client.query(`SET LOCAL statement_timeout = '${TIMEOUT_S}s';
      SET LOCAL client_connection_check_interval = '1s'; -- a query stops once its connection is closed
      SET LOCAL search_path = ${catalog ? `${client.escapeIdentifier(catalog.schema)}, ` : ''}public`);

    try {
      await client.query({ text: PREFIX + sql, queryMode: 'extended' } as QueryConfig); // queryMode: not in the driver's types
      // One FETCH: the statement timeout is armed when a statement starts, so
      // the SQL cannot lift it from inside.
      const res = await client.query({ text: `FETCH ${MAX_ROWS + 1} FROM result`, rowMode: 'array', types: { getTypeParser } });
      const names = await typeNames(client, res.fields.map((f) => f.dataTypeID));
      return {
        catalog: catalog?.name ?? null,
        columns: res.fields.map((f) => ({ name: f.name, type: names.get(f.dataTypeID) ?? 'text' })),
        rows: res.rows.slice(0, MAX_ROWS) as unknown[][],
        truncated: res.rows.length > MAX_ROWS,
      };
    } catch (err) {
      if (received() > MAX_BYTES) {
        throw new SqlError(`The result is larger than ${MAX_BYTES / 1024 / 1024} MB. Select fewer rows or columns.`, 413);
      }
      throw callerError(err);
    }
  } finally {
    await client.end().catch(() => {});
    if (pid !== null) {
      const { error } = await service.rpc('sql_session_close', { p_backend_pid: pid });
      if (error) console.error('sql_session_close:', error);
    }
  }
}

/** What the caller's SQL did wrong, or the error itself when it is the server's. */
function callerError(err: unknown): unknown {
  if (!(err instanceof DatabaseError) || !err.code) return err;
  if (err.code === '57014') return new SqlError(`The query took longer than ${TIMEOUT_S} seconds.`, 408, { code: err.code });
  if (/^(53|57|58|XX)/.test(err.code)) return err; // the server's: resources, shutdown, I/O, internal
  // A table the role cannot read is one the caller does not have.
  const denied = err.code === '42501' && /^permission denied for (?:table|view|relation) (\S+)$/.exec(err.message);
  if (denied) return new SqlError(`relation "${denied[1]}" does not exist`, 400, { code: '42P01' });
  const position = err.position ? Number(err.position) - PREFIX.length : 0;
  return new SqlError(err.message, 400, { code: err.code, hint: err.hint, position: position > 0 ? position : undefined });
}

/** The newest published NIRSpec release that can be queried. */
async function newestRelease(client: Client): Promise<{ name: string; schema: string } | null> {
  const { rows } = await client.query<{ name: string; schema: string }>(
    `SELECT tag AS name, schema_name AS schema FROM public.releases
     WHERE collection = 'spectroscopy' AND state = 'published' AND schema_name IS NOT NULL
     ORDER BY published_at DESC LIMIT 1`);
  return rows[0] ?? null;
}

// ---------------------------------------------------------------------------
// The connection
// ---------------------------------------------------------------------------

// The call, not its answer: each one sets a new password, so requests that
// arrive together must share one.
let password: Promise<string> | null = null;

/** SQL_DATABASE_URL names the database and the role, without a password. */
async function connect(signal?: AbortSignal): Promise<{ client: Client; received: () => number }> {
  const url = process.env.SQL_DATABASE_URL;
  if (!url) throw new SqlError('SQL access is not available on this server.', 503);
  for (let attempt = 0; ; attempt++) {
    const current = (password ??= newPassword());
    const forget = () => { if (password === current) password = null; };
    let received = 0;
    // The result is parsed whole, so a caller could fill the server's memory:
    // stop reading at the limit.
    const stream = new Socket();
    stream.on('data', (chunk: Buffer) => {
      received += chunk.length;
      if (received > MAX_BYTES) stream.destroy();
    });
    const target = new URL(url);
    target.password = await current.catch((err) => { forget(); throw err; });
    signal?.throwIfAborted();
    signal?.addEventListener('abort', () => stream.destroy(), { once: true });
    const client = new Client({
      connectionString: target.href, stream: () => stream, application_name: 'campfire-sql', connectionTimeoutMillis: CONNECT_TIMEOUT_MS,
      query_timeout: (TIMEOUT_S + 5) * 1000, // for a database that stopped answering
    });
    client.on('error', () => {}); // a lost connection rejects the query that was running
    try {
      await client.connect();
      return { client, received: () => received };
    } catch (err) {
      await client.end().catch(() => {});
      // another web server asked for a password since
      if (attempt > 0 || !(err instanceof DatabaseError) || !['28P01', '28000'].includes(err.code ?? '')) throw err;
      forget();
    }
  }
}

async function newPassword(): Promise<string> {
  const { data, error } = await createServiceClient().rpc('sql_reader_password');
  if (error) throw error;
  return data;
}

// ---------------------------------------------------------------------------
// Values, as JSON
// ---------------------------------------------------------------------------

const asNumber = (v: string) => (Number.isFinite(Number(v)) ? Number(v) : null); // JSON has no NaN
const asBigint = (v: string) => (Number.isSafeInteger(Number(v)) ? Number(v) : v);
const { builtins } = types;
const PARSERS = new Map<number, (v: string) => unknown>([
  [builtins.INT8, asBigint], [builtins.FLOAT4, asNumber], [builtins.FLOAT8, asNumber], [builtins.NUMERIC, asNumber],
]);
// The driver's own parsers for what JSON holds as it is; every other type (a
// date, bytes, a point) is the text Postgres writes.
const DRIVER_PARSED = new Set<number>([
  builtins.BOOL, builtins.INT2, builtins.INT4, builtins.OID, builtins.JSON, builtins.JSONB,
  1000, 1005, 1007, 1009, 1015, 1021, 1022, // arrays: bool, int2, int4, text, varchar, float4, float8
]);
const INT8_ARRAY = 1016;
const NUMERIC_ARRAY = 1231;

export function getTypeParser(oid: number): (v: string) => unknown {
  const own = PARSERS.get(oid);
  if (own) return own;
  if (oid === INT8_ARRAY || oid === NUMERIC_ARRAY) {
    const parse = types.getTypeParser(INT8_ARRAY as number) as (v: string) => unknown[];
    const item = oid === INT8_ARRAY ? asBigint : asNumber;
    const convert = (x: unknown): unknown => (Array.isArray(x) ? x.map(convert) : x === null ? null : item(String(x)));
    return (v) => convert(parse(v));
  }
  return DRIVER_PARSED.has(oid) ? types.getTypeParser(oid) : (v) => v;
}

async function typeNames(client: Client, oids: number[]): Promise<Map<number, string>> {
  const { rows } = await client.query<{ oid: string; name: string }>(
    'SELECT o::text AS oid, pg_catalog.format_type(o, NULL) AS name FROM pg_catalog.unnest($1::pg_catalog.oid[]) o', [[...new Set(oids)]]);
  return new Map(rows.map((r) => [Number(r.oid), r.name]));
}
