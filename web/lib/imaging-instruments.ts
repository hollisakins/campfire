// The imaging instruments: the one list the portal reads. Tokens are
// campfire_layout.Instrument's and the database's (the `instrument` CHECK of
// `exposures`, `mosaics` and `deployments`); the array order is the display
// order everywhere (filters, cards, tabs, "first instrument that has one").
//
// Everything that depends on the instrument is derived from this file: product
// types are `<instrument>_<product>` (imagingProductTypes) and a release's
// imaging components are `<instrument>/<field>` (parseImagingComponent). A new
// instrument is an entry here, plus its products in the layout registry
// (lib/layout-products.json, generated) so its storage keys resolve.

export const IMAGING_INSTRUMENTS = ['nircam', 'miri', 'acswfc', 'wfc3ir'] as const;
export type ImagingInstrument = typeof IMAGING_INSTRUMENTS[number];

interface ImagingInstrumentInfo {
  label: string;
  telescope: 'JWST' | 'HST';
  /** SCI extensions of one exposure file when the detector is several chips,
   *  stacked bottom to top in the preview and the mask frame. Default 1. */
  sciExtensions?: number;
  /** Nanometers per unit of the number in a filter name (F150W = 150 x 10 nm,
   *  ACS F814W = 814 x 1 nm). Default 10. */
  filterUnitNm?: number;
  /** The instrument's colour where instruments are told apart by one (its
   *  footprint on the coverage panel). Chosen for the dark plot wells. */
  color: string;
}

const INFO: Record<ImagingInstrument, ImagingInstrumentInfo> = {
  nircam: { label: 'NIRCam', telescope: 'JWST', color: '#14a6c4' },
  miri: { label: 'MIRI', telescope: 'JWST', color: '#e25fb3' },
  // one file per chip (<rootname>_wfc1.fits, _wfc2.fits), so one SCI extension
  acswfc: { label: 'ACS/WFC', telescope: 'HST', filterUnitNm: 1, color: '#8aaa1e' },
  wfc3ir: { label: 'WFC3/IR', telescope: 'HST', color: '#6b97fb' },
};

export function isImagingInstrument(token: unknown): token is ImagingInstrument {
  return typeof token === 'string' && (IMAGING_INSTRUMENTS as readonly string[]).includes(token);
}

/** Display name of an instrument token; an unknown token reads as itself. */
export function imagingInstrumentLabel(token: string): string {
  return isImagingInstrument(token) ? INFO[token].label : token;
}

/** The instrument's colour on a dark plot well; a neutral for an unknown token. */
export function imagingInstrumentColor(token: string): string {
  return isImagingInstrument(token) ? INFO[token].color : '#b8aec6';
}

/** The telescope an instrument is on, or null for an unknown token. */
export function imagingTelescope(token: string): 'JWST' | 'HST' | null {
  return isImagingInstrument(token) ? INFO[token].telescope : null;
}

/** SCI extensions of one exposure file of the instrument (1 unless listed). */
export function imagingSciExtensions(token: string): number {
  return (isImagingInstrument(token) ? INFO[token].sciExtensions : undefined) ?? 1;
}

/** Wavelength a filter name stands for, in nm (`f770w` -> 7700, `f1000w` ->
 *  10000), or null when the name carries no number. */
export function filterWavelengthNm(filter: string, instrument?: string): number | null {
  const m = /\d+/.exec(filter);
  if (!m) return null;
  const unit = (instrument && isImagingInstrument(instrument) ? INFO[instrument].filterUnitNm : undefined) ?? 10;
  return Number(m[0]) * unit;
}

/** Orders filter names blue to red (F770W before F1000W, which a string sort
 *  reverses); names without a number last, then by name. */
export function compareFilters(a: string, b: string, instrument?: string): number {
  const wa = filterWavelengthNm(a, instrument);
  const wb = filterWavelengthNm(b, instrument);
  if (wa != null && wb != null && wa !== wb) return wa - wb;
  if ((wa == null) !== (wb == null)) return wa == null ? 1 : -1;
  return a.localeCompare(b);
}

/** Position in the display order; an unknown token sorts last. */
export function imagingInstrumentRank(token: string): number {
  const i = (IMAGING_INSTRUMENTS as readonly string[]).indexOf(token);
  return i < 0 ? IMAGING_INSTRUMENTS.length : i;
}

/** The instruments of `tokens` that the portal knows, in display order. */
export function sortImagingInstruments(tokens: Iterable<string>): ImagingInstrument[] {
  const present = new Set(tokens);
  return IMAGING_INSTRUMENTS.filter((i) => present.has(i));
}

/** One product's type under every instrument (`expmap` -> `nircam_expmap`, `miri_expmap`, ...). */
export function imagingProductTypes(product: string): string[] {
  return IMAGING_INSTRUMENTS.map((i) => `${i}_${product}`);
}

/** The instrument a product type belongs to (`miri_expmap` -> `miri`). */
export function instrumentOfProductType(productType: string): string {
  return productType.split('_', 1)[0];
}

/** `<instrument>/<field>`, a release's imaging component, or null for anything else. */
export function parseImagingComponent(component: string): { instrument: ImagingInstrument; field: string } | null {
  const slash = component.indexOf('/');
  if (slash < 0) return null;
  const instrument = component.slice(0, slash);
  const field = component.slice(slash + 1);
  return isImagingInstrument(instrument) && field ? { instrument, field } : null;
}
