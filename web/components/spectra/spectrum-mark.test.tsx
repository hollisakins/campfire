// @vitest-environment node
// A spectrum's do-not-use mark and its reduction details: who sees what, and
// that a spectrum without the details (an older release) shows none.
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { Spectrum } from '@/lib/types';
import { DoNotUseControl } from './DoNotUseControl';
import { SpectrumDetailsList } from './SpectrumDetails';

const text = (el: React.ReactElement) => renderToString(el).replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();

describe('the do-not-use mark', () => {
  const control = (marked: boolean, canEdit: boolean) =>
    renderToString(<DoNotUseControl spectrumId={1} mark={{ do_not_use: marked, do_not_use_note: marked ? 'Overlap' : null }} canEdit={canEdit} />);

  it('shows to everyone when set, with its note', () => {
    for (const canEdit of [true, false]) {
      expect(control(true, canEdit)).toContain('Do not use');
      expect(control(true, canEdit)).toContain('title="Overlap"');
    }
  });

  it('offers setting it to inspectors only', () => {
    expect(control(false, true)).toContain('Mark as do not use');
    expect(control(false, false)).toBe('');
  });
});

describe('the reduction details', () => {
  const base = { spectrum_id: 1, fits_path: 'spectra/o/a_spec.fits', cfpipe_version: 'v0.9' } as unknown as Spectrum;

  it('lists the range, the gap, the extraction and each exposure', () => {
    const t = text(<SpectrumDetailsList spectrum={{
      ...base, wave_min: 2.87, wave_max: 5.27, gap_min: 3.69, gap_max: 3.79, extraction: 'boxcar-3px', has_stuck_shutter: true, has_bkg_override: true,
      exposures: [
        { name: 'e1_nrs1', exptime: 3600, bkg: [2, 3], bkg_override: true, stuck: [] },
        { name: 'e2_nrs1', exptime: 3600, bkg: [], bkg_override: true, stuck: [1, 3] },
        { name: 'e3_nrs1', exptime: null, bkg: null, bkg_override: false, stuck: [] },
      ],
    }} />);
    expect(t).toContain('Wavelength 2.870–5.270 µm');
    expect(t).toContain('Detector gap 3.690–3.790 µm');
    expect(t).toContain('Extraction boxcar-3px');
    expect(t).toContain('e1_nrs1 1.0hr 2, 3 override —');
    expect(t).toContain('e2_nrs1 1.0hr excluded override 1, 3');
    expect(t).toContain('e3_nrs1 — — —');
  });

  it('keeps the two summaries when the exposures are not there, and nothing when nothing is', () => {
    expect(text(<SpectrumDetailsList spectrum={{ ...base, has_stuck_shutter: true, has_bkg_override: true }} />))
      .toBe('File a_spec.fits cfpipe v0.9 Stuck shutter yes Background override yes');
    expect(text(<SpectrumDetailsList spectrum={base} />)).toBe('File a_spec.fits cfpipe v0.9');
  });
});
