// @vitest-environment node
// The inspection panel's list of redshifts ends with the photo-z, when there is one (#258).
import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { ObjectDetail } from '@/lib/types';
import { MemberSpectraTable } from './MemberSpectraTable';

function text(photo: Partial<ObjectDetail>): string {
  const object = {
    redshift_auto: 2.1234,
    member_targets: [{
      target_name: 't1', observation: 'obs1', program_slug: 'p1',
      spectra: [{ grating: 'PRISM', signal_to_noise: 5, redshift_auto: 2.1234, spectrum_id: 1 }],
    }],
    photo_z: null, photo_z_err_lo: null, photo_z_err_hi: null, photometry: null,
    ...photo,
  } as unknown as ObjectDetail;
  return renderToString(<MemberSpectraTable object={object} canEdit={false} />).replace(/<!-- -->/g, '').replace(/<[^>]+>/g, ' ');
}

describe('the photo-z of the inspected object', () => {
  it('is listed with its catalog and 68% range', () => {
    const t = text({
      photo_z: 2.31, photo_z_err_lo: 2.05, photo_z_err_hi: 2.6,
      photometry: { catalog_name: 'COSMOS2025' } as ObjectDetail['photometry'],
    });
    expect(t).toMatch(/2\.1234.*Photo-z\s+COSMOS2025\s+2\.3100\s+\(2\.05–2\.60\)/);
  });

  it('is listed without a range when the catalog gives none', () => {
    expect(text({ photo_z: 2.31 })).toMatch(/Photo-z\s+—\s+2\.3100\s*$/);
  });

  it('is left out when the object has none', () => {
    expect(text({})).not.toContain('Photo-z');
  });
});
