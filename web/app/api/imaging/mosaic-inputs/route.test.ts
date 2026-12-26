// GET /api/imaging/mosaic-inputs: one mosaic's exposures as ECSV, read as the
// caller. Who may read what is the database's (supabase/tests/check_exposure_wcs.sql).
import { beforeEach, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

vi.mock('server-only', () => ({}));
let principal: { access: { canReadLive: boolean } } | null;
vi.mock('@/lib/auth/identity', () => ({ getRequestPrincipal: async () => principal }));
const runSql = vi.fn();
vi.mock('@/lib/server/sql', () => ({ runSql, SqlError: class extends Error {} }));
const { GET } = await import('./route');

const get = (q: Record<string, string>) =>
  GET(new NextRequest(`http://test/api/imaging/mosaic-inputs?${new URLSearchParams(q)}`));
const MOSAIC = { instrument: 'nircam', field: 'uds', tile: 'A1', filter: 'f444w', pixel_scale: '30mas' };

beforeEach(() => {
  principal = { access: { canReadLive: true } };
  runSql.mockReset();
  runSql.mockResolvedValueOnce({ rows: [
    ['exposure', 'string', null, 'File, "calibrated"'], ['crval1', 'float64', 'deg', 'RA'], ['a_order', 'int64', null, 'Order'],
    ['sip_a', 'list<float64>', null, 'SIP'], ['cpdis_tables', 'list', null, 'Tables']] });
});

it('writes the rows of one mosaic as ECSV', async () => {
  runSql.mockResolvedValueOnce({ rows: [['e1.fits', 34.4123456789012, 1, [0, 1.5e-7, -2], ['sha256:a', null]], ['e2.fits', null, null, null, null]] });
  const res = await get(MOSAIC);
  expect(res.headers.get('Content-Disposition')).toBe('attachment; filename="mosaic_nircam_f444w_uds_30mas_A1_exposures.ecsv"');
  expect((await res.text()).split('\n')).toEqual([
    '# %ECSV 1.0', '# ---', "# delimiter: ','", '# datatype:',
    '# - {"name":"exposure","datatype":"string","description":"File, \\"calibrated\\""}',
    '# - {"name":"crval1","unit":"deg","datatype":"float64","description":"RA"}',
    '# - {"name":"a_order","datatype":"int64","description":"Order"}',
    '# - {"name":"sip_a","datatype":"string","description":"SIP"}',
    '# - {"name":"cpdis_tables","datatype":"string","description":"Tables"}',
    '# meta: {"table":"mosaic_inputs","instrument":"nircam","field":"uds","tile":"A1","filter":"f444w","pixel_scale":"30mas"}',
    '# schema: astropy-2.0', 'exposure,crval1,a_order,sip_a,cpdis_tables',
    'e1.fits,34.4123456789012,1,"0,1.5e-7,-2","sha256:a,null"', 'e2.fits,,,,', '']);
  const sql = runSql.mock.calls[1][1];
  expect(sql).toContain("tile = 'A1' AND filter = 'f444w'");
  expect(sql).toContain('epoch IS NULL');
});

it('asks for the epoch by name', async () => {
  runSql.mockResolvedValueOnce({ rows: [['e1.fits', 1, 1, [], []]] });
  const res = await get({ ...MOSAIC, epoch: '2022nov' });
  expect(runSql.mock.calls[1][1]).toContain("epoch = '2022nov'");
  expect(res.headers.get('Content-Disposition')).toContain('_A1_2022nov_exposures.ecsv');
});

it('refuses a name that could leave its quotes, before any query', async () => {
  const bads: Record<string, string>[] = [{ tile: "A1' OR '1'='1" }, { field: '' }, { epoch: "x'--" }];
  for (const bad of bads) {
    expect((await get({ ...MOSAIC, ...bad })).status).toBe(400);
  }
  expect(runSql).not.toHaveBeenCalled();
});

it('is for accounts that read the live catalog, and 404s for a mosaic without a list', async () => {
  runSql.mockResolvedValueOnce({ rows: [] });
  expect((await get(MOSAIC)).status).toBe(404);
  principal = { access: { canReadLive: false } };
  expect((await get(MOSAIC)).status).toBe(404);
  principal = null;
  expect((await get(MOSAIC)).status).toBe(401);
  expect(runSql).toHaveBeenCalledTimes(2);
});
