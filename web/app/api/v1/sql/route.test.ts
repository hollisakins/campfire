// POST /api/v1/sql: the caller's SQL runs only on a connection the service
// role has recorded for that caller, inside a read-only transaction, and a
// mistake in it is answered as one. What the role can reach is
// supabase/tests/check_reader_role.sql.
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Socket } from 'node:net';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));

let access = { userId: 'user-1', canReadLive: true, accessibleSlugs: ['pa', 'pb'] };
vi.mock('@/lib/api-auth', () => ({
  authenticateApiRequest: async (req: NextRequest) =>
    req.headers.get('authorization') === 'Bearer sk_test' ? { userId: access.userId, access } : null,
}));

const log: string[] = []; // what happened, in order
let openError: unknown = null;
const rpc = vi.fn(async (name: string, args?: Record<string, unknown>) => {
  log.push(`rpc ${name}`);
  if (name === 'sql_reader_password') return { data: 'pw', error: null };
  return { data: null, error: name === 'sql_session_open' ? openError : null, args };
});
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({ rpc }) }));

interface Answer { rows: unknown[]; fields: { name: string; dataTypeID: number }[] }
let fetchRows: () => Promise<Answer>;
let declare: () => Promise<void>;
let connect: () => Promise<void>;
vi.mock('pg', async (original) => {
  const real = await original<typeof import('pg')>();
  class Client {
    constructor(private config: { stream: () => Socket }) {}
    on() {}
    async connect() { log.push('connect'); await connect(); }
    async end() { log.push('end'); }
    escapeIdentifier(s: string) { return `"${s}"`; }
    async query(q: string | { text: string; queryMode?: string }) {
      const text = typeof q === 'string' ? q : q.text;
      log.push(typeof q === 'object' && q.queryMode === 'extended' ? `extended ${text}` : text);
      if (text.includes('pg_backend_pid')) return { rows: [{ pid: 42 }] };
      if (text.includes('public.releases')) return { rows: [{ name: 'nirspec-1', schema: 'rel_nirspec_1' }] };
      if (text.startsWith('DECLARE')) return declare();
      if (text.startsWith('FETCH')) {
        // as the driver: a closed connection rejects the query that was running
        return Promise.race([fetchRows(), new Promise((_, reject) => this.config.stream().once('close', () => reject(new Error('Connection terminated'))))]);
      }
      if (text.includes('format_type')) return { rows: [{ oid: '20', name: 'bigint' }] };
      return { rows: [] };
    }
  }
  return { ...real, Client };
});

import { DatabaseError } from 'pg';
import { POST } from './route';

const run = (body: unknown, token = 'sk_test', signal?: AbortSignal) => POST(new NextRequest('http://localhost/api/v1/sql', {
  method: 'POST', headers: { authorization: `Bearer ${token}` }, body: JSON.stringify(body), signal,
}));
const dbError = (code: string, message = 'no', extra = {}) => Object.assign(new DatabaseError(message, 0, 'error'), { code, ...extra });
const count = async (): Promise<Answer> => ({ rows: [[7]], fields: [{ name: 'count', dataTypeID: 20 }] });

beforeEach(() => {
  vi.stubEnv('SQL_DATABASE_URL', 'postgresql://campfire_reader@db/postgres');
  vi.spyOn(console, 'error').mockImplementation(() => {});
  access = { userId: 'user-1', canReadLive: true, accessibleSlugs: ['pa', 'pb'] };
  log.length = 0;
  openError = null;
  rpc.mockClear();
  connect = declare = async () => {};
  fetchRows = count;
});

describe('POST /api/v1/sql', () => {
  it('refuses a missing credential and an empty query without opening a connection', async () => {
    expect((await run({ sql: 'SELECT 1' }, 'nope')).status).toBe(401);
    for (const body of [{}, { sql: ' ' }, { sql: 3 }, null, { sql: 'x'.repeat(100_001) }]) expect((await run(body)).status).toBe(400);
    expect(log).toEqual([]);
  });

  it('records the caller for the connection before the SQL is sent, and forgets it after', async () => {
    const res = await run({ sql: 'SELECT count(*) FROM objects' });
    expect(await res.json()).toEqual({ catalog: 'live', columns: [{ name: 'count', type: 'bigint' }], rows: [[7]], truncated: false });
    expect(res.headers.get('cache-control')).toBe('private, no-store');
    expect(rpc).toHaveBeenCalledWith('sql_session_open', { p_backend_pid: 42, p_user_id: 'user-1', p_program_slugs: ['pa', 'pb'] });
    const at = (s: string) => log.findIndex((l) => l.startsWith(s));
    const order = ['rpc sql_session_open', 'BEGIN READ ONLY', 'SET LOCAL statement_timeout',
      'extended DECLARE result NO SCROLL CURSOR FOR SELECT count(*) FROM objects', 'FETCH', 'end', 'rpc sql_session_close'].map(at);
    expect(order).not.toContain(-1);
    expect(order).toEqual([...order].sort((a, b) => a - b));
  });

  it('never sends the SQL when the caller could not be recorded', async () => {
    openError = { message: 'down' };
    expect((await run({ sql: 'SELECT 1' })).status).toBe(500);
    expect(log.some((l) => l.includes('DECLARE'))).toBe(false);
    expect(log.at(-2)).toBe('end');
  });

  it('gives an account without the live catalog the newest release, and no program', async () => {
    access = { ...access, canReadLive: false };
    expect((await (await run({ sql: 'SELECT 1' })).json()).catalog).toBe('nirspec-1');
    expect(rpc).toHaveBeenCalledWith('sql_session_open', expect.objectContaining({ p_program_slugs: null }));
    expect(log.some((l) => l.includes('search_path = "rel_nirspec_1", public'))).toBe(true);
  });

  it('cuts at the row limit and says so', async () => {
    fetchRows = async () => ({ ...(await count()), rows: Array.from({ length: 50_001 }, (_, i) => [i]) });
    const body = await (await run({ sql: 'SELECT 1' })).json();
    expect([body.rows.length, body.truncated]).toEqual([50_000, true]);
  });

  it.each([
    ['a mistake', dbError('42703', 'column "z" does not exist', { hint: 'x', position: '44' }), 400, { error: 'column "z" does not exist', code: '42703', hint: 'x', position: 8 }],
    ['a table it cannot read', dbError('42501', 'permission denied for table photometry'), 400, { error: 'relation "photometry" does not exist', code: '42P01' }],
    ['a slow query', dbError('57014'), 408, { code: '57014' }],
    ["the server's own trouble", dbError('53200', 'out of memory at 10.0.0.1'), 500, { error: 'Internal server error' }],
  ])('answers %s', async (_, error, status, body) => {
    declare = async () => { throw error; };
    const res = await run({ sql: 'SELECT z' });
    expect(res.status).toBe(status);
    expect(await res.json()).toMatchObject(body);
    expect(log.slice(-2)).toEqual(['end', 'rpc sql_session_close']);
  });

  it('asks for a new password once when the one it holds is refused', async () => {
    await run({ sql: 'SELECT 1' }); // holds one now
    rpc.mockClear();
    let refused = false;
    connect = async () => { if (!refused) { refused = true; throw dbError('28P01'); } };
    expect((await run({ sql: 'SELECT 1' })).status).toBe(200);
    expect(rpc.mock.calls.filter(([n]) => n === 'sql_reader_password')).toHaveLength(1);
    connect = async () => { throw dbError('28P01'); };
    expect((await run({ sql: 'SELECT 1' })).status).toBe(500);
  });

  it('runs two queries at a time for one account, and frees the place after', async () => {
    let finish = () => {};
    const gate = new Promise<void>((r) => { finish = r; });
    fetchRows = async () => { await gate; return count(); };
    const both = [run({ sql: 'SELECT 1' }), run({ sql: 'SELECT 1' })];
    await vi.waitFor(() => expect(log.filter((l) => l.startsWith('FETCH'))).toHaveLength(2));
    const third = await run({ sql: 'SELECT 1' });
    expect([third.status, third.headers.get('retry-after')]).toEqual([429, '5']);
    finish();
    expect((await Promise.all(both)).map((r) => r.status)).toEqual([200, 200]);
    expect((await run({ sql: 'SELECT 1' })).status).toBe(200);
  });

  it('stops a query whose caller has gone, and frees its place', async () => {
    fetchRows = () => new Promise(() => {});
    const gone = [new AbortController(), new AbortController()];
    const both = gone.map((c) => run({ sql: 'SELECT 1' }, 'sk_test', c.signal));
    await vi.waitFor(() => expect(log.filter((l) => l.startsWith('FETCH'))).toHaveLength(2));
    gone.forEach((c) => c.abort());
    await Promise.all(both);
    expect(log.filter((l) => l === 'rpc sql_session_close')).toHaveLength(2);
    expect(log.some((l) => l.includes("client_connection_check_interval = '1s'"))).toBe(true);
    fetchRows = count;
    expect((await run({ sql: 'SELECT 1' })).status).toBe(200);
  });

  it('is off without a database address', async () => {
    vi.stubEnv('SQL_DATABASE_URL', '');
    expect((await run({ sql: 'SELECT 1' })).status).toBe(503);
  });
});
