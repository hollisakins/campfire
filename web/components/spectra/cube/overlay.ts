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

/**
 * The plot's one active tool, from its toolbar: it decides what a drag does,
 * on the plot and on the cube's image alike. Zoom and pan act on both; the
 * cube's tools act on the image only, and leave the plot without a drag.
 */
export type PlotTool = 'zoom' | 'pan' | 'spaxel' | 'aperture' | 'slit';
export const isCubeTool = (t: PlotTool) => t === 'spaxel' || t === 'aperture' || t === 'slit';

export const EMPTY_OVERLAY: CubeOverlay = { spectra: [], cursor: null, band: null, sides: [], slit: null };

/**
 * Where the cube viewer sits on the spectrum plot. The plot keeps a right
 * margin of `COLUMN` px for the cube: its image beside the 2-D panel, the
 * readout under it, then the plot's legend. The 2-D panel is the image's
 * height less the navigator, which runs under the 2-D panel across the
 * wavelength axis. Fixed pixels, so a legend that grows never moves the plot.
 */
export const CUBE_LAYOUT = {
  column: 232,
  /** the S/N scale bar at the column's left edge, against the 2-D panel */
  scaleBar: 14,
  image: 176,
  nav: 22,
  navGap: 6,
  /** the rest-frame axis's labels, between the navigator and the 1-D panel */
  restAxis: 34,
  readout: 48,
  margin: { l: 80, r: 232, t: 12, b: 62 },
} as const;

/** The plot's size and the wavelengths its 1-D panel shows, for laying the cube's pieces over it. */
export interface CubeFrame {
  width: number;
  height: number;
  /** µm */
  xRange: [number, number];
  /** the plot's left margin, px: it follows the tick labels */
  left: number;
}
