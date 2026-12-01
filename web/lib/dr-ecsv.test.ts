import { describe, expect, it } from 'vitest';
import fixture from './dr-ecsv.fixture.json';
import { flatten, formatNumber, tableName, toEcsv, type Row } from './dr-ecsv';

const cases = fixture as unknown as Record<string, { rows: Row[]; ecsv: string }>;

describe('release tables as ECSV', () => {
  // the fixture's text was written by python/campfire/dr_ecsv.py: the two
  // writers give the same file for the same rows
  for (const [stream, c] of Object.entries(cases)) {
    it(`writes ${stream} exactly as the Python writer does`, () => {
      expect(toEcsv(stream, c.rows, { release: 'nirspec-v1.0', table: tableName(stream) })).toBe(c.ecsv);
    });
  }
  it('spreads line fits per line in order of rest wavelength, and photometry per band', () => {
    const lines = flatten('line_fits', cases.line_fits.rows).columns.map((c) => c.name).filter((n) => n.endsWith('_flux'));
    expect(lines).toEqual(['NeV3426_flux', 'OIII5007_flux', 'Ha_flux', 'unplaced_flux']);
    const bands = flatten('photometry', cases.photometry.rows).columns.map((c) => c.name).filter((n) => n.endsWith('_flux'));
    expect(bands).toEqual(['f090w_flux', 'f150w_flux', 'f444w_flux']);
  });
  it('keeps a column it does not know and leaves out the client-only one', () => {
    const names = flatten('objects', cases.objects.rows).columns.map((c) => c.name);
    expect(names).toContain('a_new_column');
    expect(names).not.toContain('member_target_ids');
  });
  it('names the file list "files" and writes non-finite numbers as astropy reads them', () => {
    expect(tableName('manifest')).toBe('files');
    expect([NaN, Infinity, -Infinity, -0].map(formatNumber)).toEqual(['nan', 'inf', '-inf', '0']);
  });
});
