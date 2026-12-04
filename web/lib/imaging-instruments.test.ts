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
    expect(IMAGING_INSTRUMENTS.map(imagingSciExtensions)).toEqual([1, 1, 2, 1]);
  });

  it('an exposure key resolves once the layout registry holds the product, and throws until then', () => {
    const registered = new Set((products.products as { name: string }[]).map((p) => p.name));
    const key = (type: string) =>
      storageKey(type as 'nircam_exposure', { field: 'cosmos', filt: 'f000w' }, 'x.fits', 'canonical');
    expect(key('nircam_exposure')).toContain('/nircam/cosmos/');
    for (const type of imagingProductTypes('exposure')) {
      if (registered.has(type)) expect(key(type)).toContain('cosmos');
      else expect(() => key(type)).toThrow();
    }
  });
});
