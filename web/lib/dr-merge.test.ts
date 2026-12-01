// The merge of a release's per-program export files into one table. Same
// cases as the Python client's merge (campfire/dr_store.py).
import { describe, expect, it } from 'vitest';
import { isMergeStream, mergeJsonLines, mergeStream, parseJsonLines, toJsonLines } from './dr-merge';

describe('mergeStream', () => {
  it('keeps one row per id for the tables whose rows belong to one program', () => {
    const rows = [{ spectrum_id: 'a', v: 1 }, { spectrum_id: 'b', v: 2 }, { spectrum_id: 'a', v: 3 }];
    expect(mergeStream('spectra', rows)).toEqual([{ spectrum_id: 'a', v: 3 }, { spectrum_id: 'b', v: 2 }]);
    expect(mergeStream('line_fits', rows)).toHaveLength(2);
    expect(mergeStream('manifest', [{ storage_key: 'k' }, { storage_key: 'k' }])).toHaveLength(1);
  });

  it('merges an object held in two programs and recomputes its aggregates from the spectra held', () => {
    // each program's file scopes the row to that program
    const glass = { id: 7, object_id: 'J1', programs: ['glass'], evidence_programs: ['glass'], reviewed_spectrum_ids: ['s1'],
      z_source_spectrum_id: null, n_targets: 1, n_spectra: 1, max_snr: 5, max_exposure_time: 100, gratings: ['PRISM'], observations: ['o1'] };
    const jades = { id: 7, object_id: 'J1', programs: ['jades'], evidence_programs: ['jades'], reviewed_spectrum_ids: ['s2'],
      z_source_spectrum_id: 's2', n_targets: 1, n_spectra: 2, max_snr: 9, max_exposure_time: 50, gratings: ['G395M'], observations: ['o2'] };
    const spectra = [
      { spectrum_id: 's1', object_db_id: 7, target_id: 't1', grating: 'PRISM', observation: 'o1', signal_to_noise: 5, exposure_time: 100 },
      { spectrum_id: 's2', object_db_id: 7, target_id: 't2', grating: 'G395M', observation: 'o2', signal_to_noise: 9, exposure_time: 50 },
      { spectrum_id: 's3', object_db_id: 7, target_id: 't2', grating: 'G395M', observation: 'o2', signal_to_noise: null, exposure_time: null },
      { spectrum_id: 's1', object_db_id: 7, target_id: 't1', grating: 'PRISM', observation: 'o1', signal_to_noise: 5, exposure_time: 100 },
    ];
    const [obj] = mergeStream('objects', [glass, jades], spectra);
    expect(obj.programs).toEqual(['glass', 'jades']);
    expect(obj.evidence_programs).toEqual(['glass', 'jades']);
    expect(obj.reviewed_spectrum_ids).toEqual(['s1', 's2']);
    expect(obj.z_source_spectrum_id).toBe('s2');                 // the anchor lives in the other program's file
    expect(obj.n_spectra).toBe(3);                               // s1 counted once
    expect(obj.n_targets).toBe(2);
    expect(obj.member_target_ids).toEqual(['t1', 't2']);
    expect(obj.gratings).toEqual(['G395M', 'PRISM']);
    expect(obj.observations).toEqual(['o1', 'o2']);
    expect(obj.max_snr).toBe(9);
    expect(obj.max_exposure_time).toBe(100);
  });

  it('falls back to the larger per-file aggregate for an object with no spectra held', () => {
    const [obj] = mergeStream('objects', [
      { id: 1, programs: ['a'], n_spectra: 2, max_snr: 3, gratings: ['PRISM'], reviewed_spectrum_ids: null },
      { id: 1, programs: ['b'], n_spectra: 4, max_snr: null, gratings: ['G140M'], reviewed_spectrum_ids: null },
    ]);
    expect(obj.n_spectra).toBe(4);
    expect(obj.max_snr).toBe(3);
    expect(obj.gratings).toEqual(['PRISM', 'G140M']);
    expect(obj.reviewed_spectrum_ids).toBeNull();
    expect(obj.member_target_ids).toEqual([]);
  });

  it('keeps one photometry row per id, with the programs of its copies', () => {
    const rows = [{ id: 1, object_id: 7, programs: ['glass'] }, { id: 1, object_id: 7, programs: ['jades'] }, { id: 2, programs: ['glass'] }];
    expect(mergeStream('photometry', rows)).toEqual([
      { id: 1, object_id: 7, programs: ['glass', 'jades'] }, { id: 2, programs: ['glass'] }]);
  });

  it('passes a row held once through byte for byte, and rewrites only merged rows', () => {
    // 0.0 and an integer past 2^53 would not survive JSON.parse + stringify
    const once = '{"id":1,"redshift":0.0,"source":90071992547409931234,"programs":["glass"]}';
    const glass = '{"id":2,"programs":["glass"],"n_spectra":1,"gratings":["PRISM"],"reviewed_spectrum_ids":null}';
    const jades = '{"id":2,"programs":["jades"],"n_spectra":1,"gratings":["G395M"],"reviewed_spectrum_ids":null}';
    const text = mergeJsonLines('objects', [`${once}\n${glass}\n`, `${jades}\n`]);
    const lines = text.trimEnd().split('\n');
    expect(lines[0]).toBe(once);
    expect(JSON.parse(lines[1]).programs).toEqual(['glass', 'jades']);
    expect('member_target_ids' in JSON.parse(lines[1])).toBe(false);     // same columns as an unmerged row
    expect(lines).toHaveLength(2);
    // tables whose rows belong to one program are never rewritten
    const s = '{"spectrum_id":"a","z":0.0}';
    expect(mergeJsonLines('spectra', [`${s}\n`, `${s}\n`])).toBe(`${s}\n`);
    expect(mergeJsonLines('manifest', [])).toBe('');
  });

  it('round-trips JSON Lines', () => {
    const rows = [{ id: 1, name: 'é' }, { id: 2, list: [1, 2] }];
    expect(parseJsonLines(toJsonLines(rows))).toEqual(rows);
    expect(parseJsonLines('{"a":1}\n\n{"a":2}\n')).toEqual([{ a: 1 }, { a: 2 }]);
    expect(toJsonLines([])).toBe('');
    expect(isMergeStream('objects')).toBe(true);
    expect(isMergeStream('nope')).toBe(false);
  });
});
