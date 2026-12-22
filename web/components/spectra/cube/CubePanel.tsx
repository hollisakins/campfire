'use client';

/**
 * The cube viewer of an IFU spectrum, laid over the spectrum plot
 * (SpectrumPlot), which draws what this panel hands it (`CubeOverlay`) and
 * keeps room for it (`CUBE_LAYOUT`): the image in the plot's right column
 * beside the 2-D panel, and a navigator under the 2-D panel that spans the
 * wavelengths the 1-D panel shows.
 *
 * Before the cube is read the image is the white-light S/N from the spectrum
 * JSON, with the target's aperture and the deployed pseudo-slit. "Load cube"
 * reads SCI and ERR out of the published spectrum file by range
 * (lib/cube/fits.ts). Then the navigator picks what the image shows: one
 * channel (a click), a band (a drag, or an edge pulled), or white light
 * again (Σ); −c subtracts the continuum of side bands. The image is always
 * S/N, linear, on the plot's 2-D scale and colormap, so one control sets both.
 * A spaxel's spectrum follows the pointer and can be pinned; a circle drawn on
 * the image is summed into a spectrum, with the point-source aperture
 * correction if asked (from the start when the published spectrum has it); a pseudo-slit drawn at any angle
 * through any point replaces the deployed one in the 2-D panel. Spectra summed
 * here are display-grade (lib/cube/cube.ts).
 *
 * The image is in the cube's pixel frame (the compass shows north and east),
 * one canvas pixel per spaxel, scaled up without smoothing.
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Download, Eraser, Layers, Pause, Play, Target, X } from 'lucide-react';
import type { SpectrumData } from '@/app/api/spectrum/route';
import type { Colorscale2D } from '@/lib/types';
import { useCatalogSource } from '@/lib/sources/client';
import { sourceUrl } from '@/lib/sources/source';
import { fetchCube } from '@/lib/cube/fits';
import {
  bandMinusContinuumSnr, bandSnr, channelOf, channelWidths, circleWeights, makeCube, pseudo2d, sideBands,
  slitBins, spaxelSpectrum, weightedSpectrum, type Band, type Cube, type Spectrum1d,
} from '@/lib/cube/cube';
import { corrected, hasApcorr } from '@/lib/cube/apcorr';
import { pixelDirection, pixToSky, positionAngle, skyToPix, spaxelScale, type CubeWcs } from '@/lib/cube/wcs';
import { apertureRegion, paintLinear, pinColors, regionEdges, slitOutline, spectrumCsv } from '@/lib/cube/display';
import { colorscaleLut } from '@/lib/utils/colorscale2d';
import { shutterOutline } from '@/lib/utils/shutter-overlay';
import { formatDec, formatRA } from '@/lib/utils/wcs';
import { CUBE_LAYOUT, isCubeTool, type CubeFrame, type CubeOverlay, type OverlaySpectrum, type PlotTool } from './overlay';


const HOVER_COLOR = '#9ca3af';
const APERTURE_COLOR = '#f59e0b';
const BAND_COLOR = '#f59e0b';
const PLAY_FPS = 12;
/** the continuum's side bands: this many channels each side, this far from the band */
const SIDE_GAP = 3;
const SIDE_WIDTH = 10;
const TOOL_STRIP = 24;
/** The image: as tall as the 2-D panel, as wide as the column leaves. */
const IMAGE_H = CUBE_LAYOUT.image - CUBE_LAYOUT.nav - CUBE_LAYOUT.navGap;
const IMAGE_W = CUBE_LAYOUT.column - CUBE_LAYOUT.scaleBar - 2 - TOOL_STRIP - 4;
/** The default view: centred on the target, ±10 spaxels high like the 2-D panel. */
const DEFAULT_HALF = 10;
const MIN_HALF = 1.5;

interface View { cx: number; cy: number; half: number }

interface Props {
  fitsPath: string;
  /** the full spectrum JSON (with `ifu`); null until it has loaded */
  payload: SpectrumData | null;
  /** the spectrum's wavelengths, µm: channel i of the cube */
  wave: number[];
  /** the color the spectrum is drawn in */
  accent: string;
  /** the plot's 2-D scale (S/N) and colormap */
  snrRange: [number, number];
  colorscale: Colorscale2D;
  frame: CubeFrame;
  /** the last wavelength clicked on the spectrum */
  pickedWave: { um: number; at: number } | null;
  onOverlay: (overlay: CubeOverlay) => void;
  /** the plot's active tool (toolbar), and a way back to zoom (Escape) */
  tool: PlotTool;
  onTool: (tool: PlotTool) => void;
  /** whether the cube is loaded: the cube's tools need it */
  onCubeReady: (ready: boolean) => void;
  /** bumped by the toolbar's Home: the image goes back to its default view */
  home: number;
}

type LoadState =
  | { state: 'idle' }
  | { state: 'loading'; loaded: number; total: number }
  | { state: 'error'; message: string };

function grid(values: (number | null)[][]): Float32Array {
  const ny = values.length;
  const nx = values[0]?.length ?? 0;
  const out = new Float32Array(nx * ny);
  for (let y = 0; y < ny; y++) for (let x = 0; x < nx; x++) out[y * nx + x] = values[y]![x] ?? NaN;
  return out;
}

function toOverlay(id: string, name: string, color: string, wave: number[], s: Spectrum1d, dash?: OverlaySpectrum['dash']): OverlaySpectrum {
  return {
    id, name, color, wave, dash,
    fnu: Array.from(s.fnu, (f) => (Number.isFinite(f) ? f : null)),
  };
}

function download(text: string, filename: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

/** Where the cube's bytes are read from: the delivery front when it answers, else the app route. */
async function cubeUrls(fitsPath: string, route: string): Promise<string[]> {
  try {
    const res = await fetch(`${route}${route.includes('?') ? '&' : '?'}resolve=1`);
    if (res.ok) {
      const { url } = (await res.json()) as { url?: string | null };
      if (url) return [url, route];
    }
  } catch {
    // the route itself is the fallback
  }
  return [route];
}

function IconButton({ active, title, onClick, children, disabled }: {
  active?: boolean; title: string; onClick: () => void; children: React.ReactNode; disabled?: boolean;
}) {
  return (
    <button
      type="button" title={title} aria-label={title} aria-pressed={active} disabled={disabled} onClick={onClick}
      style={{ width: 24, height: 24 }}
      className={`inline-flex shrink-0 items-center justify-center rounded transition-colors disabled:pointer-events-none disabled:opacity-30 ${active
        ? 'bg-primary/15 text-primary'
        : 'text-text-secondary hover:bg-card-hover hover:text-text-primary'}`}
    >
      {children}
    </button>
  );
}

/**
 * The channel navigator: a track across the 1-D panel's wavelengths. A click
 * shows one channel, a drag a band; a band's edges and body can be dragged,
 * and its × clears it, back to white light.
 */
function Navigator({ wave, dw, xRange, band, onBand, onClear, enabled, onKeyDown }: {
  wave: number[]; dw: Float64Array; xRange: [number, number]; band: Band | null;
  onBand: (band: Band) => void; onClear: () => void; enabled: boolean; onKeyDown: (e: React.KeyboardEvent) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const drag = useRef<{ kind: 'edge' | 'move' | 'new'; anchor: number } | null>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const nw = wave.length;
  const [x0, x1] = xRange;
  const toPx = (um: number) => ((um - x0) / (x1 - x0)) * width;
  const channelAt = (clientX: number) => {
    const r = ref.current!.getBoundingClientRect();
    return channelOf(wave, x0 + ((clientX - r.left) / r.width) * (x1 - x0));
  };
  const edges = (b: Band) => [toPx(wave[b[0]]! - dw[b[0]]! / 2), toPx(wave[b[1]]! + dw[b[1]]! / 2)] as const;

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!enabled) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    e.currentTarget.focus();
    const c = channelAt(e.clientX);
    const px = e.clientX - e.currentTarget.getBoundingClientRect().left;
    if (band) {
      const [b0, b1] = edges(band);
      // an edge is grabbed within a few pixels; a narrow band's middle third still moves it
      const grab = Math.max(2, Math.min(5, (b1 - b0) / 3));
      if (Math.abs(px - b0) <= grab && b1 - b0 > 6) { drag.current = { kind: 'edge', anchor: band[1] }; return; }
      if (Math.abs(px - b1) <= grab && b1 - b0 > 6) { drag.current = { kind: 'edge', anchor: band[0] }; return; }
      if (px >= b0 - 1 && px <= b1 + 1) { drag.current = { kind: 'move', anchor: c - band[0] }; return; }
    }
    drag.current = { kind: 'new', anchor: c };
    onBand([c, c]);
  };
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d || !band) return;
    const c = channelAt(e.clientX);
    if (d.kind === 'move') {
      const w = band[1] - band[0];
      const lo = Math.min(nw - 1 - w, Math.max(0, c - d.anchor));
      if (lo !== band[0]) onBand([lo, lo + w]);
    } else {
      const next: Band = [Math.min(c, d.anchor), Math.max(c, d.anchor)];
      if (next[0] !== band[0] || next[1] !== band[1]) onBand(next);
    }
  };

  const shown = band && width ? edges(band) : null;
  return (
    <div
      ref={ref}
      role="slider" aria-label="Channel" tabIndex={enabled ? 0 : -1}
      aria-valuemin={0} aria-valuemax={nw - 1} aria-valuenow={band ? band[0] : undefined}
      aria-valuetext={band ? `${wave[band[0]]!.toFixed(4)}–${wave[band[1]]!.toFixed(4)} µm` : 'white light'}
      className={`relative h-full touch-none select-none overflow-hidden rounded outline-none focus-visible:ring-1 focus-visible:ring-primary ${enabled ? 'cursor-ew-resize' : 'opacity-40'}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={() => { drag.current = null; }}
      onKeyDown={onKeyDown}
    >
      <div className="absolute inset-x-0 top-1/2 h-1 -translate-y-1/2 rounded-full bg-border" />
      {shown && (
        <div
          className="absolute inset-y-[3px] rounded-sm"
          style={{
            left: shown[0], width: Math.max(3, shown[1] - shown[0]),
            background: `${BAND_COLOR}40`, border: `1.5px solid ${BAND_COLOR}`,
          }}
        />
      )}
      {shown && (
        <button
          type="button" title="White light (Esc)" aria-label="Clear the band"
          onPointerDown={(e) => e.stopPropagation()}
          onClick={onClear}
          className="absolute top-1/2 flex h-3.5 w-3.5 -translate-y-1/2 items-center justify-center rounded-full border border-border-strong bg-card text-text-secondary hover:text-text-primary"
          style={{ left: shown[1] + 18 <= width ? shown[1] + 3 : Math.max(0, shown[0] - 17) }}
        >
          <X size={9} strokeWidth={2.5} />
        </button>
      )}
    </div>
  );
}

export default function CubePanel({ fitsPath, payload, wave, accent, snrRange, colorscale, frame, pickedWave, onOverlay, tool, onTool, onCubeReady, home }: Props) {
  const PIN_COLORS = useMemo(() => pinColors(accent), [accent]);
  const source = useCatalogSource();
  const ifu = payload?.ifu ?? null;
  const wcs = (ifu?.wcs ?? null) as CubeWcs | null;
  const [ny, nx] = ifu?.shape ?? [0, 0];
  const nw = wave.length;
  const dw = useMemo(() => channelWidths(wave), [wave]);

  const [cube, setCube] = useState<Cube | null>(null);
  const [load, setLoad] = useState<LoadState>({ state: 'idle' });
  const abortRef = useRef<AbortController | null>(null);
  useEffect(() => () => abortRef.current?.abort(), []);

  /** what the image shows: a band of channels, or null for white light */
  const [band, setBand] = useState<Band | null>(null);
  const [contsub, setContsub] = useState(false);
  const [hover, setHover] = useState<{ x: number; y: number } | null>(null);
  const [pins, setPins] = useState<Array<{ x: number; y: number; color: string }>>([]);
  const [aperture, setAperture] = useState<{ cx: number; cy: number; r: number } | null>(null);
  /** correct the drawn circle; null = as the published spectrum is */
  const [apcorrSet, setApcorr] = useState<boolean | null>(null);
  const [slit, setSlit] = useState<{ cx: number; cy: number; pa: number } | null>(null);
  const [showMask, setShowMask] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const drag = useRef<{ x0: number; y0: number } | null>(null);
  /** a pan (pan tool) or a press that may stay a click (spaxel tool) */
  const pan = useRef<{ px: number; py: number; view: View; moved: boolean } | null>(null);
  /** the zoom tool's box, spaxels */
  const [zoomBox, setZoomBox] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const slitHalfWidth = ifu?.slit.half_width ?? 0.25;

  const loadCube = useCallback(async () => {
    if (!wcs || load.state === 'loading') return;
    abortRef.current?.abort();
    const ctl = new AbortController();
    abortRef.current = ctl;
    const route = sourceUrl(source, `/api/spectrum/fits?path=${encodeURIComponent(fitsPath)}`);
    setLoad({ state: 'loading', loaded: 0, total: nx * ny * nw * 8 });
    let lastError: unknown = null;
    for (const url of await cubeUrls(fitsPath, route)) {
      try {
        const arrays = await fetchCube(url, {
          signal: ctl.signal,
          onProgress: (loaded, total) => setLoad({ state: 'loading', loaded, total }),
        });
        setCube(makeCube(arrays, wave, wcs));
        setLoad({ state: 'idle' });
        return;
      } catch (err) {
        if (ctl.signal.aborted) return;
        lastError = err;
      }
    }
    setLoad({ state: 'error', message: lastError instanceof Error ? lastError.message : 'Failed to read the cube' });
  }, [wcs, load.state, source, fitsPath, nx, ny, nw, wave]);

  useEffect(() => { onCubeReady(cube !== null); }, [cube, onCubeReady]);

  // a band moved to a channel keeps its width
  const centreOn = useCallback((c: number) => {
    setBand((b) => {
      const w = b ? b[1] - b[0] : 0;
      const lo = Math.min(nw - 1 - w, Math.max(0, c - Math.floor(w / 2)));
      return [lo, lo + w];
    });
  }, [nw]);
  const shift = useCallback((n: number) => {
    setBand((b) => {
      if (!b) return [Math.floor(nw / 2), Math.floor(nw / 2)];
      const w = b[1] - b[0];
      const lo = Math.min(nw - 1 - w, Math.max(0, b[0] + n));
      return [lo, lo + w];
    });
  }, [nw]);

  // the band follows a click on the spectrum
  useEffect(() => {
    if (pickedWave && cube) centreOn(channelOf(wave, pickedWave.um));
  }, [pickedWave, cube, wave, centreOn]);

  // play: step the band through the channels
  useEffect(() => {
    if (!playing || !cube) return;
    const id = window.setInterval(() => setBand((b) => {
      const [lo, hi] = b ?? [0, 0];
      return hi + 1 >= nw ? [0, hi - lo] : [lo + 1, hi + 1];
    }), 1000 / PLAY_FPS);
    return () => window.clearInterval(id);
  }, [playing, cube, nw]);

  const white = useMemo(() => (ifu ? grid(ifu.white_snr) : null), [ifu]);
  const image = useMemo((): Float32Array | null => {
    if (!cube || !band) return white;
    return contsub ? bandMinusContinuumSnr(cube, band, SIDE_GAP, SIDE_WIDTH) : bandSnr(cube, band);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [white, cube, band?.[0], band?.[1], contsub]);

  // paint: linear S/N on the plot's 2-D scale and colormap
  const lut = useMemo(() => colorscaleLut(colorscale), [colorscale]);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [vmin, vmax] = snrRange;
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !image || !nx || !ny) return;
    canvas.width = nx;
    canvas.height = ny;
    canvas.getContext('2d')?.putImageData(new ImageData(paintLinear(image, nx, ny, vmin, vmax, lut), nx, ny), 0, 0);
  }, [image, nx, ny, vmin, vmax, lut]);

  // geometry of the target's aperture, the slit and the compass, in pixels
  const apertureWeights = useMemo(() => (ifu ? grid(ifu.aperture) : null), [ifu]);
  const target = useMemo(() => {
    if (!ifu || !wcs) return null;
    const t = ifu.target;
    const outline = shutterOutline(t.ra, t.dec, t.pa, 2 * t.b, 2 * t.a, 'ellipse').map((p) => skyToPix(wcs, p.ra, p.dec));
    return { centre: skyToPix(wcs, t.ra, t.dec), outline };
  }, [ifu, wcs]);

  // the image's view: centre (spaxels) and half-height; null = the default
  const [viewSet, setView] = useState<View | null>(null);
  const maxHalf = Math.max(nx, ny) / 2 + 2;
  const view: View = viewSet ?? { cx: target?.centre[0] ?? nx / 2, cy: target?.centre[1] ?? ny / 2, half: Math.min(DEFAULT_HALF, maxHalf) };
  useEffect(() => { setView(null); }, [home]);
  const viewRef = useRef(view);
  viewRef.current = view;
  /** zoom by `f` about a point (px from the image's centre) that stays put */
  const zoomAbout = useCallback((f: number, mx = 0, my = 0) => {
    const v = viewRef.current;
    const half = Math.min(maxHalf, Math.max(MIN_HALF, v.half * f));
    const s0 = IMAGE_H / (2 * v.half);
    const s1 = IMAGE_H / (2 * half);
    setView({ cx: v.cx + mx / s0 - mx / s1, cy: v.cy - my / s0 + my / s1, half });
  }, [maxHalf]);
  const imageRef = useRef<HTMLDivElement>(null);
  const hasImage = ifu !== undefined && ifu !== null && wcs !== null && target !== null;
  // the wheel zooms the image, not the page (a passive React listener can't stop the scroll)
  useEffect(() => {
    const el = imageRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      zoomAbout(Math.exp(e.deltaY * 0.002), e.clientX - r.left - IMAGE_W / 2, e.clientY - r.top - IMAGE_H / 2);
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [hasImage, zoomAbout]);
  // the footprint (spaxels with data) and the source mask, as outlines
  const outlines = useMemo(() => {
    if (!ifu) return null;
    const mask = ifu.srcmask.flat();
    const path = (edges: Array<[number, number, number, number]>) =>
      edges.map(([x0, y0, x1, y1]) => `M${x0 + 0.5},${ifu.shape[0] - y0 - 0.5}L${x1 + 0.5},${ifu.shape[0] - y1 - 0.5}`).join('');
    return {
      footprint: path(regionEdges(ifu.shape[1], ifu.shape[0], (p) => mask[p] !== 255)),
      source: path(regionEdges(ifu.shape[1], ifu.shape[0], (p) => mask[p] !== 255 && mask[p] !== 0)),
    };
  }, [ifu]);
  const slitShown = slit ?? (target && ifu ? { cx: target.centre[0], cy: target.centre[1], pa: ifu.slit.pa } : null);

  // spectra and marks for the plot
  const hoverSpectrum = useMemo(() => (cube && hover ? spaxelSpectrum(cube, hover.x, hover.y) : null), [cube, hover]);
  const pinSpectra = useMemo(() => (cube ? pins.map((p) => spaxelSpectrum(cube, p.x, p.y)) : []), [cube, pins]);
  const apertureRadius = aperture && wcs ? aperture.r * spaxelScale(wcs) : 0;
  const canCorrect = hasApcorr(apertureRadius);
  const isCorrected = canCorrect && (apcorrSet ?? ifu?.aperture_corrected ?? false);
  const apertureSum = useMemo(
    () => (cube && aperture ? weightedSpectrum(cube, circleWeights(nx, ny, aperture.cx, aperture.cy, aperture.r)) : null),
    [cube, aperture, nx, ny],
  );
  const apertureSpectrum = useMemo(
    () => (apertureSum && isCorrected ? corrected(apertureSum, wave, apertureRadius) : apertureSum),
    [apertureSum, isCorrected, wave, apertureRadius],
  );
  const slit2d = useMemo(() => {
    if (!cube || !slit) return null;
    const bins = slitBins(nx, ny, cube.wcs, slit.cx, slit.cy, slit.pa, slitHalfWidth);
    return { ...pseudo2d(cube, bins, apertureWeights), label: `y [spaxel], PA ${slit.pa.toFixed(0)}°` };
  }, [cube, slit, slitHalfWidth, nx, ny, apertureWeights]);
  const shownBand = cube && band ? band : null;
  useEffect(() => {
    const spectra: OverlaySpectrum[] = [];
    pins.forEach((p, i) => spectra.push(toOverlay(`pin-${p.x}-${p.y}`, `spaxel ${p.x},${p.y}`, p.color, wave, pinSpectra[i]!)));
    if (hover && hoverSpectrum && !pins.some((p) => p.x === hover.x && p.y === hover.y)) {
      spectra.push(toOverlay('hover', `spaxel ${hover.x},${hover.y}`, HOVER_COLOR, wave, hoverSpectrum));
    }
    if (apertureSpectrum) {
      spectra.push(toOverlay('aperture', `aperture r = ${apertureRadius.toFixed(2)}″${isCorrected ? ', corrected' : ''}`, APERTURE_COLOR, wave, apertureSpectrum, 'dash'));
    }
    const b = shownBand;
    const edgeLo = (i: number) => wave[i]! - dw[i]! / 2;
    const edgeHi = (i: number) => wave[i]! + dw[i]! / 2;
    onOverlay({
      spectra,
      cursor: b && b[0] === b[1] ? wave[b[0]] ?? null : null,
      band: b && b[0] !== b[1] ? [edgeLo(b[0]), edgeHi(b[1])] : null,
      sides: b && contsub && cube
        ? sideBands(cube, b, SIDE_GAP, SIDE_WIDTH)
          .filter(([lo, hi]) => hi >= lo && (hi < b[0] || lo > b[1]))
          .map(([lo, hi]) => [edgeLo(lo), edgeHi(hi)])
        : [],
      slit: slit2d,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pins, pinSpectra, hover, hoverSpectrum, apertureSpectrum, apertureRadius, isCorrected, cube, shownBand?.[0], shownBand?.[1], contsub, slit2d, wave, dw, onOverlay]);

  // pointer → spaxel coordinates (0-based, centre at the integer)
  const scale = IMAGE_H / (2 * view.half);
  const toPixel = (e: React.PointerEvent<SVGSVGElement>): [number, number] => {
    const r = e.currentTarget.getBoundingClientRect();
    return [(e.clientX - r.left) / scale - 0.5, ny - (e.clientY - r.top) / scale - 0.5];
  };
  const spaxelAt = (x: number, y: number) => {
    const ix = Math.round(x);
    const iy = Math.round(y);
    return ix >= 0 && iy >= 0 && ix < nx && iy < ny ? { x: ix, y: iy } : null;
  };
  const togglePin = (x: number, y: number) => {
    const s = spaxelAt(x, y);
    if (!s) return;
    setPins((ps) => {
      if (ps.some((p) => p.x === s.x && p.y === s.y)) return ps.filter((p) => p.x !== s.x || p.y !== s.y);
      const used = new Set(ps.map((p) => p.color));
      const color = PIN_COLORS.find((c) => !used.has(c));
      return color ? [...ps, { ...s, color }] : ps;
    });
  };
  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    e.currentTarget.setPointerCapture(e.pointerId);
    const [x, y] = toPixel(e);
    if (tool === 'zoom') {
      setZoomBox({ x0: x, y0: y, x1: x, y1: y });
      return;
    }
    if (tool === 'pan' || tool === 'spaxel' || !cube) {
      pan.current = { px: e.clientX, py: e.clientY, view, moved: false };
      return;
    }
    drag.current = { x0: x, y0: y };
    if (tool === 'aperture') setAperture({ cx: x, cy: y, r: 0.5 });
  };
  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const p = pan.current;
    if (p) {
      const dx = e.clientX - p.px;
      const dy = e.clientY - p.py;
      if (p.moved || Math.hypot(dx, dy) > 3) {
        p.moved = true;
        if (tool !== 'pan') return; // a spaxel press that moved: not a click, and no drag
        setHover(null);
        setView({ ...p.view, cx: p.view.cx - dx / scale, cy: p.view.cy + dy / scale });
        return;
      }
    }
    const [x, y] = toPixel(e);
    if (zoomBox) {
      setZoomBox({ ...zoomBox, x1: x, y1: y });
      return;
    }
    if (drag.current && wcs) {
      const { x0, y0 } = drag.current;
      if (tool === 'aperture') setAperture({ cx: x0, cy: y0, r: Math.max(0.5, Math.hypot(x - x0, y - y0)) });
      else if (tool === 'slit' && Math.hypot(x - x0, y - y0) > 0.5) {
        setSlit({ cx: x0, cy: y0, pa: positionAngle(wcs, x - x0, y - y0) % 180 });
      }
      return;
    }
    const s = spaxelAt(x, y);
    setHover((h) => (s && h && h.x === s.x && h.y === s.y ? h : s));
  };
  const onPointerUp = (e: React.PointerEvent<SVGSVGElement>) => {
    drag.current = null;
    const p = pan.current;
    pan.current = null;
    if (p && !p.moved && cube && tool === 'spaxel') togglePin(...toPixel(e));
    if (zoomBox) {
      // a box at least a spaxel across zooms to it; a click does nothing
      const w = Math.abs(zoomBox.x1 - zoomBox.x0);
      const h = Math.abs(zoomBox.y1 - zoomBox.y0);
      if (w >= 1 || h >= 1) {
        setView({
          cx: (zoomBox.x0 + zoomBox.x1) / 2,
          cy: (zoomBox.y0 + zoomBox.y1) / 2,
          half: Math.min(maxHalf, Math.max(MIN_HALF, h / 2, (w / 2) * (IMAGE_H / IMAGE_W))),
        });
      }
      setZoomBox(null);
    }
  };

  // keys on the image or the navigator: ← → move the band (shift: 10),
  // space plays, Escape goes back to white light
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.target !== e.currentTarget) return;
    if (e.key === '0' || e.key === '+' || e.key === '=' || e.key === '-') {
      e.preventDefault();
      if (e.key === '0') setView(null);
      else zoomAbout(e.key === '-' ? 1.25 : 0.8);
      return;
    }
    if (!cube) return;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      e.stopPropagation();
      shift((e.key === 'ArrowRight' ? 1 : -1) * (e.shiftKey ? 10 : 1));
    } else if (e.key === ' ') {
      e.preventDefault();
      if (!band) shift(0);
      setPlaying((p) => !p);
    } else if (e.key === 'Escape' && isCubeTool(tool)) {
      e.stopPropagation();
      onTool('zoom');
    } else if (e.key === 'Escape' && band) {
      e.stopPropagation();
      setPlaying(false);
      setBand(null);
    }
  };

  if (!ifu || !wcs || !target) return null;

  const { margin, column, nav, navGap, image: imageBox } = CUBE_LAYOUT;
  const twoD = imageBox - nav - navGap;
  // compass: north and east from the image's lower-right corner (svg y runs down)
  const compass = (pa: number) => {
    const [dx, dy] = pixelDirection(wcs, pa);
    return [dx, -dy] as const;
  };
  const [nX, nY] = compass(0);
  const [eX, eY] = compass(90);
  const svgPoint = ([x, y]: readonly [number, number] | number[]) => `${x! + 0.5},${ny - y! - 0.5}`;
  const value = hover && image ? image[hover.y * nx + hover.x] : undefined;
  const sky = hover ? pixToSky(wcs, hover.x, hover.y) : null;
  const mb = (nx * ny * nw * 8) / 1e6;
  const bandText = shownBand
    ? shownBand[0] === shownBand[1]
      ? `${wave[shownBand[0]]!.toFixed(4)} µm`
      : `${wave[shownBand[0]]!.toFixed(4)}–${wave[shownBand[1]]!.toFixed(4)} µm`
    : 'white light';
  const stem = fitsPath.split('/').pop()!.replace(/\.fits$/, '');
  const marked = pins.length > 0 || aperture !== null || slit !== null;
  const navTop = margin.t + twoD + navGap;
  const ml = frame.left;

  return (
    <>
      {/* the image column, in the plot's right margin */}
      <div
        className="absolute flex flex-col gap-1 outline-none" tabIndex={-1} onKeyDown={onKeyDown} aria-label="IFU cube"
        style={{ position: 'absolute', top: margin.t, right: 0, width: column }}
      >
        <div className="flex gap-1" style={{ paddingLeft: CUBE_LAYOUT.scaleBar + 2 }}>
          <div className="flex flex-col items-center gap-0.5" style={{ width: TOOL_STRIP }}>
            <IconButton title="Source mask" active={showMask} onClick={() => setShowMask((m) => !m)}>
              <Layers size={14} />
            </IconButton>
            {apertureSpectrum && (
              <IconButton
                title="Point-source aperture correction" active={isCorrected} disabled={!canCorrect}
                onClick={() => setApcorr(!isCorrected)}
              >
                <Target size={14} />
              </IconButton>
            )}
            {aperture && apertureSpectrum && (
              <div className="relative">
                <IconButton title="Export the aperture" active={exportOpen} onClick={() => setExportOpen((o) => !o)}>
                  <Download size={14} />
                </IconButton>
                {exportOpen && (
                  <div className="absolute left-full top-0 z-10 ml-1 flex flex-col whitespace-nowrap rounded border border-border bg-card py-0.5 text-xs shadow-sm">
                    <button type="button" className="px-2 py-0.5 text-left hover:bg-card-hover" onClick={() => {
                      download(spectrumCsv(wave, apertureSpectrum, [
                        `${fitsPath}: display-grade sum over a circle of r = ${apertureRadius.toFixed(3)} arcsec`,
                        `${isCorrected ? 'point-source aperture correction applied' : 'no aperture correction'}; no missing-spaxel correction; errors without covariance`,
                      ]), `${stem}_aperture.csv`, 'text/csv');
                      setExportOpen(false);
                    }}>Spectrum (CSV)</button>
                    <button type="button" className="px-2 py-0.5 text-left hover:bg-card-hover" onClick={() => {
                      download(apertureRegion(wcs, aperture.cx, aperture.cy, aperture.r), `${stem}_aperture.reg`, 'text/plain');
                      setExportOpen(false);
                    }}>Region (DS9)</button>
                  </div>
                )}
              </div>
            )}
            {marked && (
              <IconButton title="Clear" onClick={() => { setPins([]); setAperture(null); setSlit(null); setExportOpen(false); }}>
                <Eraser size={14} />
              </IconButton>
            )}
          </div>

          <div ref={imageRef} className="relative overflow-hidden rounded-sm" style={{ width: IMAGE_W, height: IMAGE_H }}>
            <div className="absolute" style={{
              left: IMAGE_W / 2 - (view.cx + 0.5) * scale, top: IMAGE_H / 2 - (ny - view.cy - 0.5) * scale,
              width: nx * scale, height: ny * scale,
            }}>
              <canvas ref={canvasRef} className="absolute inset-0 h-full w-full" style={{ imageRendering: 'pixelated' }} />
              <svg
                className={`absolute inset-0 h-full w-full touch-none overflow-visible ${tool === 'zoom' ? 'cursor-zoom-in' : tool === 'pan' ? 'cursor-grab' : tool === 'spaxel' ? 'cursor-crosshair' : 'cursor-cell'}`}
                viewBox={`0 0 ${nx} ${ny}`}
                preserveAspectRatio="none"
                onPointerDown={(e) => { (e.currentTarget.closest('[aria-label="IFU cube"]') as HTMLElement | null)?.focus(); onPointerDown(e); }}
                onPointerMove={onPointerMove}
                onPointerUp={onPointerUp}
                onPointerLeave={() => { if (!drag.current && !pan.current) setHover(null); }}
                onDoubleClick={() => { if (!isCubeTool(tool)) setView(null); }}
              >
                {outlines && (
                  <path d={outlines.footprint} fill="none" stroke="currentColor" className="text-text-secondary" strokeOpacity={0.6} strokeWidth={1} vectorEffect="non-scaling-stroke" />
                )}
                {outlines && showMask && (
                  <path d={outlines.source} fill="none" stroke="#22d3ee" strokeWidth={1.2} vectorEffect="non-scaling-stroke" />
                )}
                {slitShown && (
                  <polygon
                    points={slitOutline(wcs, slitShown.cx, slitShown.cy, slitShown.pa, slitHalfWidth, nx + ny).map(svgPoint).join(' ')}
                    fill="none" stroke="#ffffff" strokeOpacity={slit ? 0.9 : 0.5} strokeDasharray={slit ? undefined : '0.6 0.4'}
                    strokeWidth={1.2} vectorEffect="non-scaling-stroke"
                  />
                )}
                <polygon
                  points={target.outline.map(svgPoint).join(' ')}
                  fill="none" stroke="#00ff00" strokeWidth={1.5} vectorEffect="non-scaling-stroke"
                />
                {aperture && (
                  <circle
                    cx={aperture.cx + 0.5} cy={ny - aperture.cy - 0.5} r={aperture.r}
                    fill="none" stroke={APERTURE_COLOR} strokeWidth={1.5} strokeDasharray="0.5 0.3" vectorEffect="non-scaling-stroke"
                  />
                )}
                {pins.map((p) => (
                  <rect key={`${p.x}-${p.y}`} x={p.x} y={ny - p.y - 1} width={1} height={1}
                    fill="none" stroke={p.color} strokeWidth={2} vectorEffect="non-scaling-stroke" />
                ))}
                {zoomBox && (
                  <rect
                    x={Math.min(zoomBox.x0, zoomBox.x1) + 0.5} y={ny - Math.max(zoomBox.y0, zoomBox.y1) - 0.5}
                    width={Math.abs(zoomBox.x1 - zoomBox.x0)} height={Math.abs(zoomBox.y1 - zoomBox.y0)}
                    fill="#ffffff" fillOpacity={0.1} stroke="#ffffff" strokeWidth={1} strokeDasharray="3 2" vectorEffect="non-scaling-stroke"
                  />
                )}
                {hover && cube && (
                  <rect x={hover.x} y={ny - hover.y - 1} width={1} height={1}
                    fill="none" stroke="#ffffff" strokeWidth={1} vectorEffect="non-scaling-stroke" />
                )}
              </svg>
            </div>
            <svg className="pointer-events-none absolute bottom-0.5 right-0.5 text-white" width={32} height={32} viewBox="-16 -16 32 32" style={{ filter: 'drop-shadow(0 0 1px rgba(0,0,0,0.9))' }}>
              <g stroke="currentColor" strokeWidth={1.2}>
                <line x1={0} y1={0} x2={nX * 9} y2={nY * 9} />
                <line x1={0} y1={0} x2={eX * 6} y2={eY * 6} />
              </g>
              <text x={nX * 13} y={nY * 13} fill="currentColor" fontSize={7} textAnchor="middle" dominantBaseline="central">N</text>
              <text x={eX * 10.5} y={eY * 10.5} fill="currentColor" fontSize={7} textAnchor="middle" dominantBaseline="central">E</text>
            </svg>
          </div>
        </div>

        <div className="font-mono text-[10.5px] leading-tight text-text-secondary" style={{ paddingLeft: CUBE_LAYOUT.scaleBar + 2 + TOOL_STRIP + 4, paddingRight: 8, height: CUBE_LAYOUT.readout - 4 }}>
          {!cube ? (
            load.state === 'loading' ? (
              <div className="flex items-center gap-1.5 py-1">
                <div className="h-1 flex-1 overflow-hidden rounded bg-surface-2">
                  <div className="h-full bg-primary transition-[width]" style={{ width: `${(100 * load.loaded) / Math.max(1, load.total)}%` }} />
                </div>
                <span>{(load.loaded / 1e6).toFixed(0)}/{(load.total / 1e6).toFixed(0)} MB</span>
                <button type="button" aria-label="Cancel" className="hover:text-text-primary" onClick={() => { abortRef.current?.abort(); setLoad({ state: 'idle' }); }}>
                  <X className="h-3 w-3" />
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => { void loadCube(); }}
                title={load.state === 'error' ? load.message : undefined}
                className="w-full rounded border border-border-strong bg-card px-2 py-1 font-sans text-xs text-text-primary hover:bg-card-hover"
              >
                {load.state === 'error' ? 'Retry loading cube' : `Load cube · ${mb.toFixed(0)} MB`}
              </button>
            )
          ) : (
            <>
              <div className="flex items-center gap-1.5">
                <span>{bandText}</span>
                {shownBand && (
                  <button
                    type="button" aria-pressed={contsub} title="Subtract the continuum, from the grey side bands"
                    onClick={() => setContsub((c) => !c)}
                    className={`rounded border px-1 font-sans text-[10px] leading-[14px] transition-colors ${contsub
                      ? 'border-primary/40 bg-primary/15 text-primary'
                      : 'border-border-strong text-text-secondary hover:text-text-primary'}`}
                  >
                    − cont
                  </button>
                )}
              </div>
              {hover && sky && (
                <>
                  <div>{formatRA(sky.ra)} {formatDec(sky.dec)}</div>
                  <div>{hover.x},{hover.y} · {value !== undefined && Number.isFinite(value) ? `S/N ${value.toFixed(1)}` : 'no data'}</div>
                </>
              )}
            </>
          )}
        </div>
      </div>

      {/* the navigator, under the 2-D panel, across the 1-D panel's wavelengths */}
      <div className="absolute flex items-center justify-end gap-0.5 pr-1" style={{ position: 'absolute', top: navTop, height: nav, left: 0, width: ml }}>
        <IconButton title="Play (space)" active={playing} disabled={!cube} onClick={() => { if (!band) shift(0); setPlaying((p) => !p); }}>
          {playing ? <Pause size={14} /> : <Play size={14} />}
        </IconButton>
      </div>
      <div className="absolute" style={{ position: 'absolute', top: navTop, height: nav, left: ml, width: Math.max(0, frame.width - ml - margin.r) }}>
        <Navigator
          wave={wave} dw={dw} xRange={frame.xRange} band={shownBand}
          onBand={setBand} onClear={() => { setPlaying(false); setBand(null); }} enabled={cube !== null} onKeyDown={onKeyDown}
        />
      </div>
    </>
  );
}
