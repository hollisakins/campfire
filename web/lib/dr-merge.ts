/**
 * Merging a release's per-program export files into one table.
 *
 * A release exports one file per table and program, so that a reader gets
 * exactly the programs they may read. That split is an access mechanism, not
 * something a reader should have to deal with: the release page offers one
 * download per table, merged here from the files the viewer may read.
 *
 * The rules are those of the Python client (`campfire/dr_store.py`,
 * `_merge_object` / `_aggregate_from_spectra` / `_load_into_store`), which
 * merges the same files after `campfire pull --dr`; keep the two in step
 * (`python/dr-format-v1.md` is the contract, `dr-merge.test.ts` pins the
 * cases). Rows of spectra, line fits and the file list belong to one program
 * each, so their files only concatenate (one row per id). An object, or a
 * photometry row, that belongs to several programs appears in each program's
 * file, with aggregates scoped to that program: those are merged by id and the
 * object's aggregates recomputed from the spectra the viewer holds.
 */

export type Row = Record<string, unknown>;

export type MergeStream = 'objects' | 'spectra' | 'line_fits' | 'photometry' | 'manifest';

/** The column that identifies a row of each table. */
const ID_OF: Record<MergeStream, string> = {
  objects: 'id', spectra: 'spectrum_id', line_fits: 'spectrum_id', photometry: 'id', manifest: 'storage_key',
};

function union(...lists: unknown[]): unknown[] {
  const seen = new Set<unknown>();
  const out: unknown[] = [];
  for (const list of lists) {
    if (!Array.isArray(list)) continue;
    for (const v of list) {
      if (!seen.has(v)) {
        seen.add(v);
        out.push(v);
      }
    }
  }
  return out;
}

/** One row per id; a later file's copy replaces an earlier one. */
function dedupe(rows: Row[], key: string): Row[] {
  const byId = new Map<unknown, Row>();
  for (const r of rows) byId.set(r[key], r);
  return [...byId.values()];
}

const larger = (a: unknown, b: unknown): unknown =>
  a == null ? b : b != null && (b as number) > (a as number) ? b : a;

/** Fold another program's copy of an object into the accumulated row. */
function mergeObject(acc: Row | undefined, row: Row): Row {
  if (!acc) {
    return {
      ...row,
      programs: [...((row.programs as unknown[]) ?? [])],
      evidence_programs: [...((row.evidence_programs as unknown[]) ?? [])],
      reviewed_spectrum_ids: row.reviewed_spectrum_ids != null ? [...(row.reviewed_spectrum_ids as unknown[])] : null,
    };
  }
  acc.programs = union(acc.programs, row.programs);
  acc.evidence_programs = union(acc.evidence_programs, row.evidence_programs);
  if (row.reviewed_spectrum_ids != null) {
    acc.reviewed_spectrum_ids = union(acc.reviewed_spectrum_ids, row.reviewed_spectrum_ids);
  }
  if (acc.z_source_spectrum_id == null && row.z_source_spectrum_id != null) {
    acc.z_source_spectrum_id = row.z_source_spectrum_id;
  }
  // replaced by the recomputation from spectra; the larger is the fallback
  // for an object none of whose spectra are held
  for (const k of ['n_targets', 'n_spectra', 'max_snr', 'max_exposure_time']) acc[k] = larger(acc[k], row[k]);
  for (const k of ['gratings', 'observations']) acc[k] = union(acc[k], row[k]);
  return acc;
}

const sorted = (values: unknown[]): unknown[] => [...values].sort((a, b) => (String(a) < String(b) ? -1 : String(a) > String(b) ? 1 : 0));

/** An object's aggregates, over the spectra the viewer holds. */
function aggregateFromSpectra(obj: Row, spectra: Row[]): void {
  if (spectra.length === 0) return;
  obj.n_spectra = spectra.length;
  const targets = union(spectra.map((s) => s.target_id).filter((t) => !!t));
  obj.n_targets = targets.length;
  obj.member_target_ids = sorted(targets);
  obj.gratings = sorted(union(spectra.map((s) => s.grating).filter((g) => !!g)));
  obj.observations = sorted(union(spectra.map((s) => s.observation).filter((o) => !!o)));
  const snr = spectra.map((s) => s.signal_to_noise).filter((v): v is number => typeof v === 'number');
  const exp = spectra.map((s) => s.exposure_time).filter((v): v is number => typeof v === 'number');
  obj.max_snr = snr.length > 0 ? Math.max(...snr) : obj.max_snr;
  obj.max_exposure_time = exp.length > 0 ? Math.max(...exp) : obj.max_exposure_time;
}

/**
 * The rows of every held file of *stream*, merged into one table. `spectra`
 * (the rows of the held spectra files) is needed for `objects` only.
 */
export function mergeStream(stream: MergeStream, rows: Row[], spectra: Row[] = []): Row[] {
  if (stream === 'objects') {
    const byObject = new Map<unknown, Row[]>();
    for (const s of dedupe(spectra, ID_OF.spectra)) {
      if (s.object_db_id == null) continue;
      byObject.set(s.object_db_id, [...(byObject.get(s.object_db_id) ?? []), s]);
    }
    const objects = new Map<unknown, Row>();
    for (const r of rows) objects.set(r.id, mergeObject(objects.get(r.id), r));
    for (const [id, obj] of objects) {
      aggregateFromSpectra(obj, byObject.get(id) ?? []);
      if (!('member_target_ids' in obj)) obj.member_target_ids = [];
    }
    return [...objects.values()];
  }
  if (stream === 'photometry') {
    // the same catalog row in each of its object's programs: one row, the
    // programs of its copies together
    const byId = new Map<unknown, Row>();
    for (const r of rows) {
      const prev = byId.get(r.id);
      byId.set(r.id, prev ? { ...r, programs: union(prev.programs, r.programs) } : r);
    }
    return [...byId.values()];
  }
  return dedupe(rows, ID_OF[stream]);
}

export function isMergeStream(stream: string): stream is MergeStream {
  return stream in ID_OF;
}

/** JSON Lines text → rows (blank lines skipped). */
export function parseJsonLines(text: string): Row[] {
  const rows: Row[] = [];
  for (const line of text.split('\n')) {
    if (line.trim()) rows.push(JSON.parse(line) as Row);
  }
  return rows;
}

/** Rows → JSON Lines text, one compact object per line. */
export function toJsonLines(rows: Row[]): string {
  return rows.map((r) => JSON.stringify(r)).join('\n') + (rows.length > 0 ? '\n' : '');
}

/**
 * The files of *stream* (their JSON Lines texts), merged into one text.
 * A row that appears once is passed through byte for byte: only a row held in
 * several programs' files is parsed, merged and written again, so numbers the
 * merge does not touch keep their exact text (JSON.parse would round an
 * integer past 2^53 and rewrite 0.0 as 0). `spectraTexts` is needed for
 * `objects` only.
 */
export function mergeJsonLines(stream: MergeStream, texts: string[], spectraTexts: string[] = []): string {
  const key = ID_OF[stream];
  const copies = new Map<unknown, { raw: string; row: Row }[]>();
  for (const text of texts) {
    for (const raw of text.split('\n')) {
      if (!raw.trim()) continue;
      const row = JSON.parse(raw) as Row;
      copies.set(row[key], [...(copies.get(row[key]) ?? []), { raw, row }]);
    }
  }
  const mergesCopies = stream === 'objects' || stream === 'photometry';
  const spectra = stream === 'objects' ? spectraTexts.flatMap(parseJsonLines) : [];
  const out: string[] = [];
  for (const group of copies.values()) {
    if (group.length === 1 || !mergesCopies) {
      out.push(group[group.length - 1].raw);          // one copy, or the last of identical ones
    } else {
      const merged = mergeStream(stream, group.map((g) => g.row), spectra)[0];
      // a column of the Python client's local store, not of the export: left
      // out so every row of the file has the same columns
      delete merged.member_target_ids;
      out.push(JSON.stringify(merged));
    }
  }
  return out.join('\n') + (out.length > 0 ? '\n' : '');
}
