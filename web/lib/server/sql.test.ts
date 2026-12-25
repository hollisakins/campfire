import { beforeEach, describe, expect, it, vi } from 'vitest';

const { rpc, server } = vi.hoisted(() => ({ rpc: vi.fn(), server: { password: 'none', pid: 0 } }));

vi.mock('server-only', () => ({}));
vi.mock('@/lib/supabase/service', () => ({ createServiceClient: () => ({ rpc }) }));
vi.mock('pg', async (original) => {
  const pg = await original<typeof import('pg')>();
  class Client {
    constructor(private config: { connectionString: string }) {}
    on() {}
    async connect() {
      if (new URL(this.config.connectionString).password === server.password) return;
      throw Object.assign(new pg.DatabaseError('password authentication failed', 0, 'error'), { code: '28P01' });
    }
    async query(q: string | { text: string }) {
      const text = typeof q === 'string' ? q : q.text;
      if (text.includes('pg_backend_pid')) return { rows: [{ pid: ++server.pid }] };
      return text.startsWith('FETCH') ? { rows: [[1]], fields: [{ name: 'n', dataTypeID: 23 }] } : { rows: [], fields: [] };
    }
    escapeIdentifier = (s: string) => s;
    async end() {}
  }
  return { ...pg, Client };
});

import { getTypeParser, runSql } from './sql';

const caller = (userId: string) => ({ userId, canReadLive: true, accessibleSlugs: [] as string[] });

beforeEach(() => {
  process.env.SQL_DATABASE_URL = 'postgresql://campfire_reader@db/postgres';
  let calls = 0;
  rpc.mockReset().mockImplementation(async (name: string) => {
    if (name !== 'sql_reader_password') return { data: null, error: null };
    const data = `p${++calls}-${Math.random()}`;
    server.password = data; // each call replaces the role's password
    await Promise.resolve();
    return { data, error: null };
  });
});

const passwords = () => rpc.mock.calls.filter(([name]) => name === 'sql_reader_password').length;

describe('the reader password', () => {
  it('is asked for once by queries that arrive together, at first and after another server replaced it', async () => {
    const together = () => Promise.all(['a', 'b', 'c', 'd'].map((u) => runSql(caller(u), 'SELECT 1')));
    expect((await together()).map((r) => r.rows)).toEqual(Array(4).fill([[1]]));
    expect(passwords()).toBe(1);
    server.password = 'replaced';
    await together();
    expect(passwords()).toBe(2);
  });
});

describe('values', () => {
  it('keeps the dimensions of a numeric array', () => {
    expect(getTypeParser(1231)('{{1.5,2},{3,NULL}}')).toEqual([[1.5, 2], [3, null]]);
    expect(getTypeParser(1016)('{{1},{9007199254740993}}')).toEqual([[1], ['9007199254740993']]);
  });
});
