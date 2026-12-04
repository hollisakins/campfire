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
}

const INFO: Record<ImagingInstrument, ImagingInstrumentInfo> = {
  nircam: { label: 'NIRCam', telescope: 'JWST' },
  miri: { label: 'MIRI', telescope: 'JWST' },
  acswfc: { label: 'ACS/WFC', telescope: 'HST', sciExtensions: 2 },
  wfc3ir: { label: 'WFC3/IR', telescope: 'HST' },
};

export function isImagingInstrument(token: unknown): token is ImagingInstrument {
  return typeof token === 'string' && (IMAGING_INSTRUMENTS as readonly string[]).includes(token);
}

/** Display name of an instrument token; an unknown token reads as itself. */
export function imagingInstrumentLabel(token: string): string {
  return isImagingInstrument(token) ? INFO[token].label : token;
}

/** The telescope an instrument is on, or null for an unknown token. */
export function imagingTelescope(token: string): 'JWST' | 'HST' | null {
  return isImagingInstrument(token) ? INFO[token].telescope : null;
}

/** SCI extensions of one exposure file of the instrument (1 unless listed). */
export function imagingSciExtensions(token: string): number {
  return (isImagingInstrument(token) ? INFO[token].sciExtensions : undefined) ?? 1;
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
