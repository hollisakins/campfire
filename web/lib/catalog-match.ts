/**
 * Matching a user's catalog to CAMPFIRE objects (issue #468): reading the
 * pasted or chosen text, and deciding which object goes with which row. The
 * pairs within the radius come from the database
 * (match_objects_to_positions, POST /api/objects/match).
 */
import { parseCoordinates } from '@/lib/utils/coordinate-parser';

export const MAX_CATALOG_ROWS = 10_000;
export const DEFAULT_MATCH_RADIUS_ARCSEC = 0.5;
export const MAX_MATCH_RADIUS_ARCSEC = 10;

/** A source of the user's catalog. */
export interface CatalogRow {
  /** The user's own name for it, or `line N`. */
  id: string;
  ra: number;
  dec: number;
}

export interface ParsedCatalog {
  rows: CatalogRow[];
  /** 1-based numbers of the lines without a readable position. */
  skipped: number[];
}

/** An object within the radius of a row (match_objects_to_positions). */
export interface PositionMatch {
  /** Index into the positions sent. */
  row: number;
  object_name: string;
  ra: number;
  dec: number;
  /** Arcseconds. */
  separation: number;
  /** The object is on the list already. */
  tagged: boolean;
}

export interface ObjectMatch extends PositionMatch {
  /** Row and object are each other's only choice; see resolveMatches. */
  clear: boolean;
}

// ---------------------------------------------------------------------------
// Reading the text
// ---------------------------------------------------------------------------

const RA_NAMES = /^_?(ra|alpha|right_?ascension)(_?(deg|degrees|hms|j2000|icrs|gaia))*$/i;
const DEC_NAMES = /^_?(dec?|decl|delta|declination)(_?(deg|degrees|dms|j2000|icrs|gaia))*$/i;
const ID_NAMES = /^(id|name|(source|object|obj|src|gal|galaxy)_?(id|name)?|number|num|no)$/i;
const DECIMAL = /^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i;

/** The cells of a line; double quotes protect a delimiter (`""` is a quote). */
function cellsOf(line: string, delimiter: string | null): string[] {
  if (delimiter === null) return line.trim().split(/\s+/);
  const cells: string[] = [];
  let cell = '';
  let quoted = false;
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (quoted) {
      if (c !== '"') cell += c;
      else if (line[i + 1] === '"') { cell += '"'; i++; }
      else quoted = false;
    } else if (c === '"') quoted = true;
    else if (c === delimiter) { cells.push(cell.trim()); cell = ''; }
    else cell += c;
  }
  cells.push(cell.trim());
  return cells;
}

/** `10 02 30.5` and `10h 02m 30.5s` as one word; anything else unchanged. */
function joinSexagesimal(cell: string): string {
  if (/^[+-]?\d+\s+\d+\s+[\d.]+$/.test(cell)) return cell.replace(/\s+/g, ':');
  return cell.replace(/\s+/g, '');
}

/** The position in two cells, or null. Stricter than the search box: `150.1x` is no number. */
function positionOf(raCell: string | undefined, decCell: string | undefined) {
  if (!raCell || !decCell) return null;
  const [ra, dec] = [joinSexagesimal(raCell), joinSexagesimal(decCell)];
  if (!DECIMAL.test(ra) && !/^\d+[:h]/i.test(ra)) return null;
  if (!DECIMAL.test(dec) && !/^[+-]?\d+[:d°]/i.test(dec)) return null;
  return parseCoordinates(`${ra} ${dec}`);
}

/** Written like a coordinate, not like a running number. */
const looksLikeCoordinate = (cell: string | undefined) =>
  !!cell && (DECIMAL.test(cell) ? cell.includes('.') : /^[+-]?\d+\s*[:hd°\s]/i.test(cell));

interface Columns { id: number | null; ra: number; dec: number }

/** The columns a header line names, or null when it names no position. */
function columnsOfHeader(cells: string[]): Columns | null {
  // units and brackets are not part of the name: `RA (deg)`, `ra[deg]`
  const names = cells.map((c) => c.replace(/[([].*$/, '').trim().replace(/[\s.-]+/g, '_'));
  const ra = names.findIndex((n) => RA_NAMES.test(n));
  const dec = names.findIndex((n) => DEC_NAMES.test(n));
  if (ra < 0 || dec < 0) return null;
  const id = names.findIndex((n) => ID_NAMES.test(n));
  return { id: id >= 0 ? id : null, ra, dec };
}

/** Without a header: `RA Dec …` when the first two cells look like it, else `id RA Dec …`. */
function columnsOfRow(cells: string[]): Columns {
  return cells.length < 3 || (looksLikeCoordinate(cells[0]) && looksLikeCoordinate(cells[1]))
    ? { id: null, ra: 0, dec: 1 }
    : { id: 0, ra: 1, dec: 2 };
}

/**
 * Read a catalog: one source per line, separated by commas, tabs, semicolons
 * or spaces, with the columns named in a header (`# id ra dec` counts) or in
 * the order `id, RA, Dec` or `RA, Dec`. Positions are decimal degrees or
 * sexagesimal. A line without a readable position is reported, never guessed.
 */
export function parseCatalog(text: string): ParsedCatalog | { error: string } {
  if (text.startsWith('SIMPLE  =') || text.includes('\u0000')) {
    return { error: 'This is not a text file. Save the catalog as CSV first.' };
  }
  const lines = text.replace(/^\uFEFF/, '').split(/\r\n|\n|\r/);
  const rows: CatalogRow[] = [];
  const skipped: number[] = [];
  let delimiter: string | null | undefined;
  let columns: Columns | null = null;
  let named = false;

  for (let i = 0; i < lines.length; i++) {
    const comment = /^\s*#/.test(lines[i]);
    const line = comment ? lines[i].replace(/^\s*#+/, '') : lines[i];
    if (!line.trim()) continue;
    const lineDelimiter = [',', '\t', ';'].find((d) => line.includes(d)) ?? null;

    // The header: the last line before the data that names a position.
    if (rows.length === 0) {
      const header = columnsOfHeader(cellsOf(line, lineDelimiter));
      if (header) {
        columns = header;
        named = true;
        // a commented header may be written with other separators than the data
        delimiter = comment ? undefined : lineDelimiter;
        skipped.length = 0;
        continue;
      }
    }
    if (comment) continue;

    if (delimiter === undefined) delimiter = lineDelimiter;
    const cells = cellsOf(line, delimiter);
    const at: Columns = columns ?? columnsOfRow(cells);
    const position = positionOf(cells[at.ra], cells[at.dec]);
    if (!position) {
      skipped.push(i + 1);
      continue;
    }
    if (!named) columns = at; // the first source settles the order
    rows.push({ id: (at.id !== null && cells[at.id]) || `line ${i + 1}`, ...position });
    if (rows.length > MAX_CATALOG_ROWS) {
      return { error: `At most ${MAX_CATALOG_ROWS.toLocaleString('en-US')} sources at a time.` };
    }
  }
  if (rows.length === 0) return { error: 'No positions found. Expected columns: id, RA, Dec.' };
  return { rows, skipped };
}

// ---------------------------------------------------------------------------
// Which row goes with which object
// ---------------------------------------------------------------------------

/**
 * One match per object, with the closest row. A match is clear when the object
 * is the closest one to that row too and the row is not also the closest row
 * of another object: then neither side has a second candidate that is not
 * better explained otherwise. Two close sources that are both in the catalog
 * and both in CAMPFIRE are therefore two clear matches, while one catalog
 * source between two objects gives two unclear ones.
 */
export function resolveMatches(pairs: readonly PositionMatch[]): ObjectMatch[] {
  const rowOfObject = new Map<string, PositionMatch>();
  const objectOfRow = new Map<number, PositionMatch>();
  for (const p of pairs) {
    const row = rowOfObject.get(p.object_name);
    if (!row || p.separation < row.separation) rowOfObject.set(p.object_name, p);
    const object = objectOfRow.get(p.row);
    if (!object || p.separation < object.separation) objectOfRow.set(p.row, p);
  }
  const claims = new Map<number, number>();
  for (const p of rowOfObject.values()) claims.set(p.row, (claims.get(p.row) ?? 0) + 1);
  return [...rowOfObject.values()].map((p) => ({
    ...p,
    clear: claims.get(p.row) === 1 && objectOfRow.get(p.row)?.object_name === p.object_name,
  }));
}

const median = (values: number[]): number => {
  const v = [...values].sort((a, b) => a - b);
  const mid = v.length >> 1;
  return v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2;
};

/**
 * Median offset object − catalog of the clear matches, in arcseconds on the
 * sky; null below five of them.
 */
export function medianOffset(
  rows: readonly CatalogRow[],
  matches: readonly ObjectMatch[],
): { ra: number; dec: number } | null {
  const clear = matches.filter((m) => m.clear);
  if (clear.length < 5) return null;
  return {
    ra: median(clear.map((m) => (m.ra - rows[m.row].ra) * Math.cos((m.dec * Math.PI) / 180) * 3600)),
    dec: median(clear.map((m) => (m.dec - rows[m.row].dec) * 3600)),
  };
}
