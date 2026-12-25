import { describe, it, expect } from 'vitest';
import {
  MAX_CATALOG_ROWS,
  medianOffset,
  parseCatalog,
  resolveMatches,
  type ParsedCatalog,
  type PositionMatch,
} from './catalog-match';

function parsed(text: string): ParsedCatalog {
  const result = parseCatalog(text);
  if ('error' in result) throw new Error(result.error);
  return result;
}

const A = { id: 'a', ra: 150.1, dec: 2.2 };
const B = { id: 'b', ra: 150.2, dec: -2.3 };

describe('parseCatalog', () => {
  it.each([
    ['commas, header', 'ID,RA,Dec\na,150.1,2.2\nb,150.2,-2.3'],
    ['commas, no header', 'a, 150.1, 2.2\nb, 150.2, -2.3'],
    ['spaces, no header', '  a  150.1   2.2\n  b  150.2  -2.3\n'],
    ['tabs, Windows line ends', 'name\tra\tdec\r\na\t150.1\t2.2\r\nb\t150.2\t-2.3\r\n'],
    ['semicolons', 'id;ra;dec\na;150.1;2.2\nb;150.2;-2.3'],
    ['commented header, comments between', '# a catalog\n# id ra dec\na 150.1 2.2\n# a comment\nb 150.2 -2.3'],
    ['commented header with commas over spaces', '#id, ra, dec\na 150.1 2.2\nb 150.2 -2.3'],
    ['other order and columns', 'mag,DEC_J2000,ALPHA_J2000,NUMBER\n24,2.2,150.1,a\n25,-2.3,150.2,b'],
    ['units in the header', 'Source ID,RA (deg),Dec [deg]\na,150.1,2.2\nb,150.2,-2.3'],
    ['VizieR names', 'Name,RAJ2000,DEJ2000\na,150.1,2.2\nb,150.2,-2.3'],
    ['byte order mark', '\uFEFFid,ra,dec\na,150.1,2.2\nb,150.2,-2.3'],
    ['a quoted delimiter', 'note,id,ra,dec\n"x, ""y""",a,150.1,2.2\n,b,150.2,-2.3'],
  ])('reads %s', (_, text) => {
    expect(parsed(text)).toEqual({ rows: [A, B], skipped: [] });
  });

  it('names a source by its line when it has no id', () => {
    expect(parsed('150.1 2.2\n\n150.2 -2.3').rows.map((r) => r.id)).toEqual(['line 1', 'line 3']);
    expect(parsed('id,ra,dec\n,150.1,2.2').rows[0].id).toBe('line 2');
  });

  it('takes a leading position as the position, a leading number as the id', () => {
    expect(parsed('150.1 2.2 24.5').rows).toEqual([{ ...A, id: 'line 1' }]);
    expect(parsed('7 150.1 2.2 24.5').rows).toEqual([{ ...A, id: '7' }]);
  });

  it.each([
    ['a 10:00:24 +02:12:00'],
    ['a,10h00m24s,02d12m00s'],
    ['a,10 00 24.0,+02 12 00.0'],
    ['id,ra,dec\na,10h 00m 24s,2d 12m 00s'],
  ])('reads sexagesimal positions: %s', (text) => {
    const [row] = parsed(text).rows;
    expect(row.id).toBe('a');
    expect(row.ra).toBeCloseTo(150.1, 9);
    expect(row.dec).toBeCloseTo(2.2, 9);
  });

  it('keeps the sign of a declination between 0 and −1 degrees', () => {
    expect(parsed('a 10:00:24 -00:30:00').rows[0].dec).toBeCloseTo(-0.5, 9);
  });

  it('reports the lines without a position and never guesses one', () => {
    const { rows, skipped } = parsed(
      'id,ra,dec\ndeg,deg,deg\na,150.1,2.2\nc,,2.2\nd,150.1x,2.2\ne,400,2.2\nf,150.1,95\ng,nan,nan\nh,150d30m00s,2.2\nb,150.2,-2.3',
    );
    expect(rows).toEqual([A, B]);
    expect(skipped).toEqual([2, 4, 5, 6, 7, 8, 9]);
  });

  it('refuses what it cannot read', () => {
    expect(parseCatalog('')).toHaveProperty('error');
    expect(parseCatalog('hello world')).toHaveProperty('error');
    expect(parseCatalog('SIMPLE  =                    T')).toHaveProperty('error');
    const line = 'a,150.1,2.2\n';
    expect(parseCatalog(line.repeat(MAX_CATALOG_ROWS))).toHaveProperty('rows');
    expect(parseCatalog(line.repeat(MAX_CATALOG_ROWS + 1))).toHaveProperty('error');
  });
});

const pair = (row: number, object_name: string, separation: number): PositionMatch =>
  ({ row, object_name, separation, ra: 150, dec: 2, tagged: false });
const summary = (pairs: PositionMatch[]) =>
  Object.fromEntries(resolveMatches(pairs).map((m) => [m.object_name, `${m.row} ${m.clear ? 'clear' : 'unclear'}`]));

describe('resolveMatches', () => {
  it('one source, one object', () => {
    expect(summary([pair(0, 'A', 0.1)])).toEqual({ A: '0 clear' });
  });

  it('a close pair that is in both catalogs gives two clear matches', () => {
    expect(summary([pair(0, 'A', 0.05), pair(0, 'B', 0.4), pair(1, 'B', 0.05), pair(1, 'A', 0.4)]))
      .toEqual({ A: '0 clear', B: '1 clear' });
  });

  it('one source between two objects is unclear for both', () => {
    expect(summary([pair(0, 'A', 0.1), pair(0, 'B', 0.4)])).toEqual({ A: '0 unclear', B: '0 unclear' });
  });

  it('two sources at one object give one match, with the closer source', () => {
    expect(summary([pair(0, 'A', 0.3), pair(1, 'A', 0.1)])).toEqual({ A: '1 clear' });
  });

  it('an object is unclear when its only source lies closer to another object', () => {
    // source 0 is A's neighbor, but source 1 is closer to A
    expect(summary([pair(1, 'A', 0.05), pair(0, 'A', 0.2), pair(0, 'B', 0.4)]))
      .toEqual({ A: '1 clear', B: '0 unclear' });
  });
});

describe('medianOffset', () => {
  // sources at dec 60, objects 0.2" east and 0.1" south of them
  const rows = Array.from({ length: 6 }, (_, i) => ({ id: `${i}`, ra: 200 + i, dec: 60 }));
  const matches = rows.map((r, i) => ({
    ...pair(i, `O${i}`, 0.22), ra: r.ra + 0.4 / 3600, dec: r.dec - 0.1 / 3600, clear: true,
  }));

  it('is measured on the sky, object minus source, from the clear matches', () => {
    const outlier = { ...matches[0], object_name: 'X', dec: 60.1, clear: false };
    const offset = medianOffset(rows, [...matches, outlier])!;
    expect(offset.ra).toBeCloseTo(0.2, 4);
    expect(offset.dec).toBeCloseTo(-0.1, 4);
  });

  it('needs five matches', () => {
    expect(medianOffset(rows, matches.slice(0, 4))).toBeNull();
  });
});
