import { describe, expect, it } from 'vitest';
import {
  IMAGING_INSTRUMENTS, imagingInstrumentLabel, imagingInstrumentRank, imagingProductTypes,
  imagingSciExtensions, imagingTelescope, instrumentOfProductType, parseImagingComponent,
  sortImagingInstruments,
} from './imaging-instruments';
import { storageKey } from './layout';
import products from './layout-products.json';

describe('imaging instruments', () => {
  it('lists the database tokens in display order, each with a label', () => {
    // the `instrument` CHECK of exposures / mosaics / deployments
    expect([...IMAGING_INSTRUMENTS]).toEqual(['nircam', 'miri', 'acswfc', 'wfc3ir']);
    expect(IMAGING_INSTRUMENTS.map(imagingInstrumentLabel)).toEqual(['NIRCam', 'MIRI', 'ACS/WFC', 'WFC3/IR']);
    expect(IMAGING_INSTRUMENTS.map(imagingTelescope)).toEqual(['JWST', 'JWST', 'HST', 'HST']);
  });

  it('reads an unknown token as itself, last in order', () => {
    expect(imagingInstrumentLabel('niriss')).toBe('niriss');
    expect(imagingTelescope('niriss')).toBeNull();
    expect(imagingInstrumentRank('niriss')).toBe(IMAGING_INSTRUMENTS.length);
    expect(imagingSciExtensions('niriss')).toBe(1);
    expect(sortImagingInstruments(['wfc3ir', 'niriss', 'miri', 'nircam', 'miri'])).toEqual(['nircam', 'miri', 'wfc3ir']);
  });

  it('derives product types and components per instrument', () => {
    expect(imagingProductTypes('expmap')).toEqual(['nircam_expmap', 'miri_expmap', 'acswfc_expmap', 'wfc3ir_expmap']);
    expect(instrumentOfProductType('miri_mosaic_thumbnail')).toBe('miri');
    expect(parseImagingComponent('miri/cosmos')).toEqual({ instrument: 'miri', field: 'cosmos' });
    expect(parseImagingComponent('nirspec')).toBeNull();
    expect(parseImagingComponent('photometry/cosmos/CAT v1')).toBeNull();
    expect(parseImagingComponent('miri/')).toBeNull();
  });

  it('stacks SCI extensions only where the detector is several chips', () => {
    expect(IMAGING_INSTRUMENTS.map(imagingSciExtensions)).toEqual([1, 1, 1, 1]);
  });

  it('an exposure key resolves once the layout registry holds the product in a bucket, and throws until then', () => {
    // a product registered without a bucket is local only: it has no key
    const registered = new Set((products.products as { name: string; bucket: string | null }[])
      .filter((p) => p.bucket).map((p) => p.name));
    const key = (type: string) =>
      storageKey(type as 'nircam_exposure', { field: 'cosmos', filt: 'f000w' }, 'x.fits', 'canonical');
    expect(key('nircam_exposure')).toContain('/nircam/cosmos/');
    for (const type of imagingProductTypes('exposure')) {
      if (registered.has(type)) expect(key(type)).toContain('cosmos');
      else expect(() => key(type)).toThrow();
    }
  });
});

describe('filter order', () => {
  it('is by wavelength, not by name', async () => {
    const { compareFilters, filterWavelengthNm } = await import('./imaging-instruments');
    expect(['f1000w', 'f1800w', 'f770w', 'f1500w'].sort((a, b) => compareFilters(a, b, 'miri')))
      .toEqual(['f770w', 'f1000w', 'f1500w', 'f1800w']);
    expect(['f444w', 'f090w', 'f115w', 'f410m'].sort((a, b) => compareFilters(a, b, 'nircam')))
      .toEqual(['f090w', 'f115w', 'f410m', 'f444w']);
    expect(filterWavelengthNm('f814w', 'acswfc')).toBe(814);
    expect(filterWavelengthNm('f160w', 'wfc3ir')).toBe(1600);
    expect(['clear', 'f770w'].sort((a, b) => compareFilters(a, b))).toEqual(['f770w', 'clear']);
  });
});
