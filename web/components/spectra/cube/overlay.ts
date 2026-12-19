/**
 * What the cube panel (CubePanel, a lazy chunk) hands the spectrum plot
 * (SpectrumPlot) to draw: spectra over the published one, the channel and band
 * it is showing, and a pseudo-slit to show in the 2-D panel instead of the
 * deployed one. Kept out of the panel's chunk: the plot imports only this.
 */

import type { Pseudo2d } from '@/lib/cube/cube';

export interface OverlaySpectrum {
  /** Plotly uid: keeps a legend choice across redraws */
  id: string;
  name: string;
  color: string;
  /** µm */
  wave: number[];
  /** µJy, null for no value */
  fnu: (number | null)[];
  dash?: 'solid' | 'dash' | 'dot';
}

export interface CubeOverlay {
  spectra: OverlaySpectrum[];
  /** The channel shown, µm */
  cursor: number | null;
  /** The band shown, µm, and the continuum's side bands */
  band: [number, number] | null;
  sides: Array<[number, number]>;
  /** A pseudo-slit drawn on the cube, replacing the deployed one in the 2-D panel */
  slit: (Pseudo2d & { label: string }) | null;
}

export const EMPTY_OVERLAY: CubeOverlay = { spectra: [], cursor: null, band: null, sides: [], slit: null };
