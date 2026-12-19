'use client';

/**
 * The cube viewer of an IFU spectrum: an image of the cube beside the
 * spectrum plot (SpectrumPlot), which draws what this panel hands it
 * (`CubeOverlay`).
 *
 * Before the cube is read the panel shows the white-light image, the target's
 * aperture and the deployed pseudo-slit from the spectrum JSON. "Load cube"
 * reads SCI and ERR out of the published spectrum file by range
 * (lib/cube/fits.ts), the values as they are in the file; then the image can
 * show one channel, a band, a band minus its continuum or a band's S/N; a
 * spaxel's spectrum follows the pointer and can be pinned; a circle drawn on
 * the image is summed into a spectrum; and a pseudo-slit can be laid at any
 * angle through any point, replacing the deployed one in the plot's 2-D
 * panel. Spectra summed here are display-grade (lib/cube/cube.ts).
 *
 * The image is in the cube's pixel frame (the compass shows north and east),
 * one canvas pixel per spaxel, scaled up without smoothing.
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Download, Pause, Play, ChevronLeft, ChevronRight, X } from 'lucide-react';
import type { SpectrumData } from '@/app/api/spectrum/route';
import { useCatalogSource } from '@/lib/sources/client';
import { sourceUrl } from '@/lib/sources/source';
import { fetchCube } from '@/lib/cube/fits';
import {
  bandMean, bandMinusContinuum, bandSnr, channelOf, circleWeights, makeCube, pseudo2d, sideBands,
  slitBins, spaxelSpectrum, weightedSpectrum, type Band, type Cube, type Spectrum1d,
} from '@/lib/cube/cube';
import { pixelDirection, pixToSky, positionAngle, skyToPix, spaxelScale, type CubeWcs } from '@/lib/cube/wcs';
import { apertureRegion, displayLimits, RANGE_MODES, regionEdges, slitOutline, spectrumCsv, type RangeMode } from '@/lib/cube/display';
import { paintToImageData } from '@/lib/fits/paint';
import { STRETCH_MODES, type StretchMode } from '@/lib/fits/stretch';
import { COLORMAP_NAMES, type ColormapName } from '@/lib/fits/colormaps';
import { shutterOutline } from '@/lib/utils/shutter-overlay';
import { formatDec, formatRA } from '@/lib/utils/wcs';
import { getVisibleEmissionLines } from '../plotting-utils';
import type { CubeOverlay, OverlaySpectrum } from './overlay';

type ImageMode = 'white' | 'channel' | 'band' | 'contsub' | 'snr';
type Tool = 'inspect' | 'aperture' | 'slit';

const MODES: Array<{ id: ImageMode; label: string; cube: boolean }> = [
  { id: 'white', label: 'White light', cube: false },
  { id: 'channel', label: 'Channel', cube: true },
  { id: 'band', label: 'Band', cube: true },
  { id: 'contsub', label: 'Band − continuum', cube: true },
  { id: 'snr', label: 'Band S/N', cube: true },
];
// clear of the extracted spectrum's accent blue and the aperture's amber
const PIN_COLORS = ['#ef4444', '#10b981', '#a855f7', '#ec4899', '#78716c'];
const HOVER_COLOR = '#9ca3af';
const APERTURE_COLOR = '#f59e0b';
const IMAGE_BOX = 328;
const PLAY_FPS = 12;

interface Props {
  fitsPath: string;
  grating: string;
  /** the full spectrum JSON (with `ifu`); null until it has loaded */
  payload: SpectrumData | null;
  /** the spectrum's wavelengths, µm: channel i of the cube */
  wave: number[];
  redshift: number;
  /** the last wavelength clicked on the spectrum */
  pickedWave: { um: number; at: number } | null;
  onOverlay: (overlay: CubeOverlay) => void;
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

export default function CubePanel({ fitsPath, grating, payload, wave, redshift, pickedWave, onOverlay }: Props) {
  const source = useCatalogSource();
  const ifu = payload?.ifu ?? null;
  const wcs = (ifu?.wcs ?? null) as CubeWcs | null;
  const [ny, nx] = ifu?.shape ?? [0, 0];
  const nw = wave.length;

  const [cube, setCube] = useState<Cube | null>(null);
  const [load, setLoad] = useState<LoadState>({ state: 'idle' });
  const abortRef = useRef<AbortController | null>(null);
  useEffect(() => () => abortRef.current?.abort(), []);

  const [mode, setMode] = useState<ImageMode>('white');
  const [channel, setChannel] = useState(() => Math.floor(nw / 2));
  const [halfBand, setHalfBand] = useState(2);
  const [gap, setGap] = useState(3);
  const [sideWidth, setSideWidth] = useState(10);
  const [stretch, setStretch] = useState<StretchMode>('asinh');
  const [colormap, setColormap] = useState<ColormapName>('viridis');
  const [range, setRange] = useState<RangeMode>('p99');
  const [tool, setTool] = useState<Tool>('inspect');
  const [hover, setHover] = useState<{ x: number; y: number } | null>(null);
  const [pins, setPins] = useState<Array<{ x: number; y: number; color: string }>>([]);
  const [aperture, setAperture] = useState<{ cx: number; cy: number; r: number } | null>(null);
  const [slit, setSlit] = useState<{ cx: number; cy: number; pa: number } | null>(null);
  const [slitHalfWidth, setSlitHalfWidth] = useState(() => Math.round((ifu?.slit.half_width ?? 0.25) * 1000) / 1000);
  const [playing, setPlaying] = useState(false);
  const drag = useRef<{ x0: number; y0: number } | null>(null);

  // the deployed slit's width, once the payload has come
  useEffect(() => { if (ifu) setSlitHalfWidth(Math.round(ifu.slit.half_width * 1000) / 1000); }, [ifu]);

  const band: Band = mode === 'channel' ? [channel, channel] : [channel - halfBand, channel + halfBand];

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
        if (mode === 'white') setMode('band');
        return;
      } catch (err) {
        if (ctl.signal.aborted) return;
        lastError = err;
      }
    }
    setLoad({ state: 'error', message: lastError instanceof Error ? lastError.message : 'Failed to read the cube' });
  }, [wcs, load.state, source, fitsPath, nx, ny, nw, wave, mode]);

  // the channel follows a click on the spectrum
  useEffect(() => {
    if (!pickedWave || !cube) return;
    setChannel(channelOf(wave, pickedWave.um));
    setMode((m) => (m === 'white' ? 'channel' : m));
  }, [pickedWave, cube, wave]);

  // play: step through the channels
  useEffect(() => {
    if (!playing || !cube) return;
    const id = window.setInterval(() => setChannel((c) => (c + 1) % nw), 1000 / PLAY_FPS);
    return () => window.clearInterval(id);
  }, [playing, cube, nw]);

  const image = useMemo((): Float32Array | null => {
    if (!ifu) return null;
    if (!cube || mode === 'white') return grid(ifu.white);
    if (mode === 'snr') return bandSnr(cube, band);
    if (mode === 'contsub') return bandMinusContinuum(cube, band, gap, sideWidth);
    return bandMean(cube, band);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ifu, cube, mode, band[0], band[1], gap, sideWidth]);

  const limits = useMemo(() => (image ? displayLimits(image, range) : null), [image, range]);
  // the band's S/N, for the readout under the pointer
  const snr = useMemo(
    () => (cube && mode !== 'white' ? (mode === 'snr' ? image : bandSnr(cube, band)) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [cube, mode, image, band[0], band[1]],
  );

  // paint
  const canvasRef = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !image || !limits) return;
    canvas.width = nx;
    canvas.height = ny;
    canvas.getContext('2d')?.putImageData(paintToImageData(image, nx, ny, limits[0], limits[1], stretch, colormap), 0, 0);
  }, [image, limits, nx, ny, stretch, colormap]);

  // geometry of the target's aperture, the slit and the compass, in pixels
  const apertureWeights = useMemo(() => (ifu ? grid(ifu.aperture) : null), [ifu]);
  const target = useMemo(() => {
    if (!ifu || !wcs) return null;
    const t = ifu.target;
    const outline = shutterOutline(t.ra, t.dec, t.pa, 2 * t.b, 2 * t.a, 'ellipse').map((p) => skyToPix(wcs, p.ra, p.dec));
    return { centre: skyToPix(wcs, t.ra, t.dec), outline };
  }, [ifu, wcs]);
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
  const [showMask, setShowMask] = useState(false);
  const slitShown = slit ?? (target && ifu ? { cx: target.centre[0], cy: target.centre[1], pa: ifu.slit.pa } : null);

  // spectra and marks for the plot
  const hoverSpectrum = useMemo(() => (cube && hover ? spaxelSpectrum(cube, hover.x, hover.y) : null), [cube, hover]);
  const pinSpectra = useMemo(() => (cube ? pins.map((p) => spaxelSpectrum(cube, p.x, p.y)) : []), [cube, pins]);
  const apertureSpectrum = useMemo(
    () => (cube && aperture ? weightedSpectrum(cube, circleWeights(nx, ny, aperture.cx, aperture.cy, aperture.r)) : null),
    [cube, aperture, nx, ny],
  );
  const slit2d = useMemo(() => {
    if (!cube || !slit) return null;
    const bins = slitBins(nx, ny, cube.wcs, slit.cx, slit.cy, slit.pa, slitHalfWidth);
    return { ...pseudo2d(cube, bins, apertureWeights), label: `y [spaxel], PA ${slit.pa.toFixed(0)}°` };
  }, [cube, slit, slitHalfWidth, nx, ny, apertureWeights]);
  useEffect(() => {
    const spectra: OverlaySpectrum[] = [];
    pins.forEach((p, i) => spectra.push(toOverlay(`pin-${p.x}-${p.y}`, `spaxel ${p.x},${p.y}`, p.color, wave, pinSpectra[i]!)));
    if (hover && hoverSpectrum && !pins.some((p) => p.x === hover.x && p.y === hover.y)) {
      spectra.push(toOverlay('hover', `spaxel ${hover.x},${hover.y}`, HOVER_COLOR, wave, hoverSpectrum));
    }
    if (aperture && apertureSpectrum && wcs) {
      const r = aperture.r * spaxelScale(wcs);
      spectra.push(toOverlay('aperture', `r = ${r.toFixed(2)}″ aperture (display)`, APERTURE_COLOR, wave, apertureSpectrum, 'dash'));
    }
    const showsBand = cube && mode !== 'white';
    const [b0, b1] = [Math.max(0, band[0]), Math.min(nw - 1, band[1])];
    onOverlay({
      spectra,
      cursor: showsBand ? wave[channel] ?? null : null,
      band: showsBand && mode !== 'channel' ? [wave[b0]!, wave[b1]!] : null,
      sides: showsBand && mode === 'contsub' && cube
        ? sideBands(cube, band, gap, sideWidth).filter(([a, b]) => b >= a && (b < b0 || a > b1)).map(([a, b]) => [wave[a]!, wave[b]!])
        : [],
      slit: slit2d,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pins, pinSpectra, hover, hoverSpectrum, aperture, apertureSpectrum, cube, mode, channel, band[0], band[1], gap, sideWidth, slit2d, wave, nw, onOverlay, wcs]);

  // pointer → spaxel coordinates (0-based, centre at the integer)
  const scale = nx && ny ? Math.min(IMAGE_BOX / nx, IMAGE_BOX / ny) : 1;
  const toPixel = (e: React.PointerEvent<SVGSVGElement>): [number, number] => {
    const r = e.currentTarget.getBoundingClientRect();
    return [(e.clientX - r.left) / scale - 0.5, ny - (e.clientY - r.top) / scale - 0.5];
  };
  const spaxelAt = (x: number, y: number) => {
    const ix = Math.round(x);
    const iy = Math.round(y);
    return ix >= 0 && iy >= 0 && ix < nx && iy < ny ? { x: ix, y: iy } : null;
  };
  const onPointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    if (!cube) return;
    const [x, y] = toPixel(e);
    if (tool === 'inspect') {
      const s = spaxelAt(x, y);
      if (!s) return;
      setPins((ps) => {
        if (ps.some((p) => p.x === s.x && p.y === s.y)) return ps.filter((p) => p.x !== s.x || p.y !== s.y);
        const used = new Set(ps.map((p) => p.color));
        const color = PIN_COLORS.find((c) => !used.has(c));
        return color ? [...ps, { ...s, color }] : ps;
      });
      return;
    }
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { x0: x, y0: y };
    if (tool === 'aperture') setAperture({ cx: x, cy: y, r: 0.5 });
  };
  const onPointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const [x, y] = toPixel(e);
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
  const onPointerUp = () => { drag.current = null; };

  // keys on the focused panel (a click on the image focuses it; its own
  // inputs and buttons keep theirs): ← → step (shift: 10), space plays
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!cube || e.target !== e.currentTarget) return;
    const step = e.shiftKey ? 10 : 1;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      e.stopPropagation();
      setChannel((c) => Math.min(nw - 1, Math.max(0, c + (e.key === 'ArrowRight' ? step : -step))));
      setMode((m) => (m === 'white' ? 'channel' : m));
    } else if (e.key === ' ') {
      e.preventDefault();
      setPlaying((p) => !p);
    }
  };

  const lines = useMemo(
    () => (nw ? getVisibleEmissionLines(redshift, wave[0]!, wave[nw - 1]!, grating) : []),
    [redshift, wave, nw, grating],
  );

  if (!ifu || !wcs || !target) {
    return <div className="flex h-full min-h-[200px] items-center justify-center text-sm text-text-secondary">Loading cube image…</div>;
  }

  // compass: north and east from the image's lower-right corner (svg y runs down)
  const compass = (pa: number) => {
    const [dx, dy] = pixelDirection(wcs, pa);
    return [dx, -dy] as const;
  };
  const [nX, nY] = compass(0);
  const [eX, eY] = compass(90);
  const svgPoint = ([x, y]: readonly [number, number] | number[]) => `${x! + 0.5},${ny - y! - 0.5}`;
  const value = hover && image ? image[hover.y * nx + hover.x] : undefined;
  const hoverSnr = hover && snr && mode !== 'snr' ? snr[hover.y * nx + hover.x] : undefined;
  const sky = hover ? pixToSky(wcs, hover.x, hover.y) : null;
  const unit = mode === 'snr' ? 'S/N' : 'MJy/sr';
  const mb = (nx * ny * nw * 8) / 1e6;
  const sel = 'rounded border border-border-strong bg-card px-1.5 py-0.5 text-xs text-text-primary focus:outline-none focus:ring-1 focus:ring-primary';
  const num = `${sel} w-12`;

  return (
    <div className="flex flex-col gap-2 p-3 text-xs outline-none" tabIndex={0} onKeyDown={onKeyDown} aria-label="IFU cube">
      <div className="flex flex-wrap items-center gap-1.5">
        <select className={sel} value={mode} onChange={(e) => setMode(e.target.value as ImageMode)} title="Image">
          {MODES.map((m) => (
            <option key={m.id} value={m.id} disabled={m.cube && !cube}>{m.label}</option>
          ))}
        </select>
        <select className={sel} value={stretch} onChange={(e) => setStretch(e.target.value as StretchMode)} title="Stretch">
          {STRETCH_MODES.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        <select className={sel} value={colormap} onChange={(e) => setColormap(e.target.value as ColormapName)} title="Colormap">
          {COLORMAP_NAMES.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
        <select className={sel} value={range} onChange={(e) => setRange(e.target.value as RangeMode)} title="Range">
          {RANGE_MODES.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
        </select>
        <label className="flex items-center gap-1" title="Source mask">
          <input type="checkbox" checked={showMask} onChange={(e) => setShowMask(e.target.checked)} /> mask
        </label>
      </div>

      <div className="relative self-center" style={{ width: nx * scale, height: ny * scale }}>
        <canvas
          ref={canvasRef}
          className="absolute inset-0 h-full w-full"
          style={{ imageRendering: 'pixelated' }}
        />
        <svg
          className={`absolute inset-0 h-full w-full ${cube ? (tool === 'inspect' ? 'cursor-crosshair' : 'cursor-cell') : ''}`}
          viewBox={`0 0 ${nx} ${ny}`}
          preserveAspectRatio="none"
          onPointerDown={(e) => { (e.currentTarget.closest('[tabindex]') as HTMLElement | null)?.focus(); onPointerDown(e); }}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerLeave={() => { if (!drag.current) setHover(null); }}
        >
          {outlines && (
            <path d={outlines.footprint} fill="none" stroke="#ffffff" strokeOpacity={0.35} strokeWidth={1} vectorEffect="non-scaling-stroke" />
          )}
          {outlines && showMask && (
            <path d={outlines.source} fill="none" stroke="#22d3ee" strokeWidth={1.2} vectorEffect="non-scaling-stroke" />
          )}
          {slitShown && (
            <polygon
              points={slitOutline(wcs, slitShown.cx, slitShown.cy, slitShown.pa, slit ? slitHalfWidth : ifu.slit.half_width, nx + ny).map(svgPoint).join(' ')}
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
          {hover && cube && (
            <rect x={hover.x} y={ny - hover.y - 1} width={1} height={1}
              fill="none" stroke="#ffffff" strokeWidth={1} vectorEffect="non-scaling-stroke" />
          )}
          <g transform={`translate(${nx - 4},${ny - 4})`} stroke="#ffffff" strokeWidth={1.2} vectorEffect="non-scaling-stroke">
            <line x1={0} y1={0} x2={nX * 3} y2={nY * 3} vectorEffect="non-scaling-stroke" />
            <line x1={0} y1={0} x2={eX * 2} y2={eY * 2} vectorEffect="non-scaling-stroke" />
            <text x={nX * 4} y={nY * 4} fill="#ffffff" stroke="none" fontSize={2} textAnchor="middle" dominantBaseline="middle">N</text>
            <text x={eX * 3} y={eY * 3} fill="#ffffff" stroke="none" fontSize={2} textAnchor="middle" dominantBaseline="middle">E</text>
          </g>
        </svg>
      </div>

      <div className="min-h-[2.5em] font-mono text-[11px] leading-tight text-text-secondary">
        {hover && sky ? (
          <>
            <div>{hover.x}, {hover.y} · {formatRA(sky.ra)} {formatDec(sky.dec)}</div>
            <div>
              {value !== undefined && Number.isFinite(value) ? `${value.toPrecision(3)} ${unit}` : 'no data'}
              {hoverSnr !== undefined && Number.isFinite(hoverSnr) ? ` · S/N ${hoverSnr.toFixed(1)}` : ''}
            </div>
          </>
        ) : limits ? (
          <div>{mode === 'white' ? 'white light' : `${wave[Math.max(0, band[0])]!.toFixed(4)}–${wave[Math.min(nw - 1, band[1])]!.toFixed(4)} μm`} · {limits[0].toPrecision(3)} to {limits[1].toPrecision(3)} {unit}</div>
        ) : null}
      </div>

      {!cube ? (
        load.state === 'loading' ? (
          <div className="flex flex-col gap-1">
            <div className="h-1.5 overflow-hidden rounded bg-surface-2">
              <div className="h-full bg-primary transition-[width]" style={{ width: `${(100 * load.loaded) / Math.max(1, load.total)}%` }} />
            </div>
            <div className="flex justify-between text-text-secondary">
              <span>{(load.loaded / 1e6).toFixed(1)} of {(load.total / 1e6).toFixed(1)} MB</span>
              <button type="button" className="underline" onClick={() => { abortRef.current?.abort(); setLoad({ state: 'idle' }); }}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-1">
            <button
              type="button"
              onClick={() => { void loadCube(); }}
              className="rounded border border-border-strong bg-card px-2 py-1 text-sm text-text-primary hover:bg-card-hover"
            >
              Load cube ({mb.toFixed(0)} MB)
            </button>
            {load.state === 'error' && <span className="text-red-500">{load.message}</span>}
          </div>
        )
      ) : (
        <>
          <div className="flex items-center gap-1.5">
            <button type="button" className={sel} onClick={() => setChannel((c) => Math.max(0, c - 1))} title="Previous channel (←)"><ChevronLeft className="h-3.5 w-3.5" /></button>
            <button type="button" className={sel} onClick={() => setPlaying((p) => !p)} title="Play (space)">
              {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            </button>
            <button type="button" className={sel} onClick={() => setChannel((c) => Math.min(nw - 1, c + 1))} title="Next channel (→)"><ChevronRight className="h-3.5 w-3.5" /></button>
            <input
              type="range" min={0} max={nw - 1} value={channel}
              onChange={(e) => { setChannel(Number(e.target.value)); setMode((m) => (m === 'white' ? 'channel' : m)); }}
              className="min-w-0 flex-1" aria-label="Channel"
            />
            <span className="w-16 text-right font-mono">{wave[channel]?.toFixed(4)}</span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <label className="flex items-center gap-1" title="Channels each side of the cursor">
              ± <input type="number" min={0} max={200} value={halfBand} onChange={(e) => setHalfBand(Math.max(0, Number(e.target.value) || 0))} className={num} /> ch
            </label>
            {mode === 'contsub' && (
              <label className="flex items-center gap-1" title="Continuum: gap and width of the side bands, channels">
                cont. <input type="number" min={0} value={gap} onChange={(e) => setGap(Math.max(0, Number(e.target.value) || 0))} className={num} />
                <input type="number" min={1} value={sideWidth} onChange={(e) => setSideWidth(Math.max(1, Number(e.target.value) || 1))} className={num} />
              </label>
            )}
            <select
              className={sel}
              value=""
              onChange={(e) => {
                const line = lines.find((l) => l.name === e.target.value);
                if (!line) return;
                setChannel(channelOf(wave, line.observedWave));
                setMode((m) => (m === 'white' || m === 'channel' ? 'contsub' : m));
              }}
              title={`Lines at z = ${redshift.toFixed(4)}`}
            >
              <option value="">Line…</option>
              {lines.map((l) => <option key={`${l.name}-${l.wave}`} value={l.name}>{l.name}</option>)}
            </select>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {(['inspect', 'aperture', 'slit'] as const).map((t) => (
              <button
                key={t} type="button" onClick={() => setTool(t)}
                className={`rounded border px-1.5 py-0.5 ${tool === t ? 'border-primary bg-primary/10 text-text-primary' : 'border-border-strong text-text-secondary hover:bg-card-hover'}`}
                title={t === 'inspect' ? 'Hover a spaxel; click to pin' : t === 'aperture' ? 'Drag a circle' : 'Drag from a point along the slit'}
              >
                {t === 'inspect' ? 'Spaxel' : t === 'aperture' ? 'Aperture' : 'Slit'}
              </button>
            ))}
            {tool === 'slit' && (
              <label className="flex items-center gap-1" title="Slit half-width, arcsec">
                ± <input type="number" min={0.05} step={0.05} value={slitHalfWidth}
                  onChange={(e) => setSlitHalfWidth(Math.max(0.05, Number(e.target.value) || 0.05))} className={num} />″
              </label>
            )}
          </div>

          {(pins.length > 0 || aperture || slit) && (
            <div className="flex flex-wrap items-center gap-1.5">
              {pins.map((p) => (
                <span key={`${p.x}-${p.y}`} className="flex items-center gap-0.5 rounded border border-border px-1" style={{ color: p.color }}>
                  {p.x},{p.y}
                  <button type="button" onClick={() => setPins((ps) => ps.filter((q) => q !== p))} aria-label="Unpin"><X className="h-3 w-3" /></button>
                </span>
              ))}
              {aperture && apertureSpectrum && (
                <>
                  <button type="button" className="flex items-center gap-0.5 underline" title="Aperture spectrum (CSV)"
                    onClick={() => download(spectrumCsv(wave, apertureSpectrum, [
                      `${fitsPath}: display-grade sum over a circle of r = ${(aperture.r * spaxelScale(wcs)).toFixed(3)} arcsec`,
                      'no missing-spaxel or aperture correction; errors without covariance',
                    ]), fitsPath.split('/').pop()!.replace(/\.fits$/, '_aperture.csv'), 'text/csv')}>
                    <Download className="h-3 w-3" />csv
                  </button>
                  <button type="button" className="flex items-center gap-0.5 underline" title="Aperture (DS9 region)"
                    onClick={() => download(apertureRegion(wcs, aperture.cx, aperture.cy, aperture.r), fitsPath.split('/').pop()!.replace(/\.fits$/, '_aperture.reg'), 'text/plain')}>
                    <Download className="h-3 w-3" />reg
                  </button>
                </>
              )}
              <button type="button" className="ml-auto underline text-text-secondary"
                onClick={() => { setPins([]); setAperture(null); setSlit(null); }}>
                Clear
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
