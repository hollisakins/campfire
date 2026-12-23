'use client';

import React, { useCallback, useState, useEffect, useMemo } from 'react';
import dynamic from 'next/dynamic';
import { AlertCircle, CircleDashed, Home, Loader2, Move, Square, ZoomIn } from 'lucide-react';
import { usePreferences } from '@/lib/contexts/PreferencesContext';
import { useSpectrumJson, useSpectrum1d, useRedshiftFit, useLineFit, useSpectrumSidecarUrls, fullPayloadIsSeparate } from '@/lib/hooks/useSpectrumJson';
import { useObjectLinesQuery } from '@/lib/hooks/useObjectLinesQuery';
import type { SpectrumData } from '@/app/api/spectrum/route';
import { useTheme } from '@/lib/contexts/ThemeContext';
import type { Colorscale2D, FluxUnit } from '@/lib/types';
import { COLORSCALE_STOPS } from '@/lib/utils/colorscale2d';
import {
  bandOutline,
  getPlotColors,
  axisTicks,
  logAxis,
  logRange,
  panelFrame,
  convertToFlambda,
  getHoverLabel,
  flambdaExponent,
  fluxAxisLabel,
  computeYRange,
  EDGE_TRIM,
  buildRestFrameAxis,
  buildRestFrameAxisActivationTrace,
  buildEmissionLineTraces,
  buildEmissionLineOverlayAxis,
} from './plotting-utils';
import { RedshiftSliderControl } from './PlottingControls';
import { AXIS_BUTTON, BinMenu, FitsMenu, FluxAxisMenu, inToolbar, ScaleBar, SlitIcon, TICK_GAP, ToggleChip, ToolButton, useTickWidths } from './SpectrumChrome';
import { binSpectrum, type BinSize } from './binning';
import { FullscreenPlot, ResizablePlot as Plot } from '@/components/plot/FullscreenPlot';
import { usePlotView } from '@/components/plot/usePlotView';
import { CUBE_LAYOUT, EMPTY_OVERLAY, type CubeOverlay, type PlotTool } from './cube/overlay';

/** Longer than Plotly's double-click window (300 ms). */
const DOUBLE_CLICK_MS = 350;

// The cube viewer of an IFU spectrum: its own chunk, loaded only for one.
const CubePanel = dynamic(() => import('./cube/CubePanel'), {
  ssr: false,
  loading: () => null,
});

// Module constants: a new config identity makes react-plotly re-run Plotly.react.
// No modebar: zoom, pan and home are in the plot's own toolbar.
const SPECTRUM_PLOT_CONFIG = { responsive: true, displayModeBar: false, displaylogo: false };

/** The MSA plot's geometry (an IFU plot's is CUBE_LAYOUT): margins, the 1-D and
 *  2-D panels' vertical domains, and the 2-D panel's width beside the profile. */
const MSA_LAYOUT = {
  margin: { l: 80, r: 20, t: 12, b: 62 },
  y: [0, 0.72] as [number, number],
  y2: [0.8, 1] as [number, number],
  x: [0, 0.9] as [number, number],
  x2: [0.92, 1] as [number, number],
};
const CHI2_PLOT_CONFIG = { responsive: true, displayModeBar: false, displaylogo: false };

interface SpectrumPlotProps {
  fitsPath: string;
  grating: string;
  /** The spectrum's integer key (`spectra.spectrum_id`). Lets the "Lines" overlay ask
   *  the fit's status (`/api/objects/lines`: stale against the live
   *  inspection state or not) so an obsolete model is drawn as such. Without
   *  it the overlay still draws, unlabelled. */
  spectrumId?: number;
  initialRedshift?: number | null;
  inspectionMode?: boolean;
  onRedshiftChange?: (value: number) => void;
  /** When true, drop the outer rounded-card wrapper so the plot can be embedded
   *  directly inside another container (e.g. SpectrumDetailCard). */
  bare?: boolean;
}

export const SpectrumPlot: React.FC<SpectrumPlotProps> = ({
  fitsPath,
  grating,
  spectrumId,
  initialRedshift,
  inspectionMode = false,
  onRedshiftChange,
  bare = false,
}) => {
  const { spectrumPreferences, accentColorHex } = usePreferences();
  const { resolvedTheme } = useTheme();

  // Sidecars come from the shared TanStack cache (lib/hooks/useSpectrumJson):
  // the inspection prefetch, RedshiftFitSummary and this plot all read the
  // same entries, so a path is fetched once per page (#500).
  //
  // 1-D before 2-D (perf T2-D2, #508): the 1-D sidecar paints the spectrum
  // and profile as soon as it lands; the heatmap joins when the full JSON
  // (the 2-D S/N array, 80–95 % of the bytes) arrives. A spectrum deployed
  // before the sidecar existed answers the 1-D query with its full payload,
  // which then serves the heatmap too.
  const oneDQuery = useSpectrum1d(fitsPath);
  // The full query waits for the url resolve (which the 1-D fetch awaits
  // anyway, so this costs no latency) and is skipped when the 1-D query
  // already delivers the full payload (pre-backfill spectra).
  // A failed resolve settles too: the payload fetchers then stream from the
  // app routes, and the full query must still run for the heatmap. Should
  // the resolve have been wrong (a 1-D answer without the 2-D array), the
  // landed 1-D payload re-enables it.
  const sidecarUrls = useSpectrumSidecarUrls(fitsPath);
  const data = oneDQuery.data ?? null;
  const fullQuery = useSpectrumJson(
    fitsPath,
    !sidecarUrls.isPending &&
      (fullPayloadIsSeparate(sidecarUrls.data) || (data !== null && !('snr_2d' in data))),
  );
  const heat: SpectrumData | null =
    fullQuery.data ?? (data && 'snr_2d' in data ? (data as SpectrumData) : null);
  const loading = oneDQuery.isPending;
  const error = oneDQuery.error ? oneDQuery.error.message : null;
  const heatError = fullQuery.error
    ? (fullQuery.error instanceof Error ? fullQuery.error.message : 'Failed to load 2-D spectrum')
    : null;
  const [fluxUnit, setFluxUnit] = useState<FluxUnit>(spectrumPreferences.fluxUnit);
  const [colorscale, setColorscale] = useState<Colorscale2D>(spectrumPreferences.colorscale2D);
  const [showEmissionLines, setShowEmissionLines] = useState(inspectionMode);
  // Show best-fit model overlay + χ²(z) panel. Defaults on in inspection mode.
  const [showModel, setShowModel] = useState(inspectionMode);
  // The zfit sidecar feeds only the model overlay and the χ²(z) panel, so it
  // is fetched once they are shown (the fit summary reads its scalars from
  // the spectra row, #508). An entry the inspection prefetch or the summary
  // already put in the shared cache serves immediately either way.
  const fitQuery = useRedshiftFit(fitsPath, showModel);
  const fitData = fitQuery.data ?? null;
  // The toggle is greyed out only once absence is definitive: the resolve said
  // no zfit sidecar is registered, or the fetch answered 404. It must NOT key
  // on `fitData`, which is null until the toggle is on — the fetch follows
  // showModel, so a disabled-until-fetched toggle can never be switched on.
  const noFit = sidecarUrls.data?.has_zfit === false || (showModel && fitQuery.isSuccess && fitData === null);
  // A fit that exists but could not be loaded (CDN front and streaming route
  // both failed) is neither "no fit" nor a drawn overlay, so say so and offer
  // a retry rather than leaving the toggle on over an empty plot. Scoped to
  // showModel: a disabled query keeps its last error in the cache.
  const fitError = showModel && fitQuery.error
    ? (fitQuery.error instanceof Error ? fitQuery.error.message : 'Failed to load the redshift fit')
    : null;
  // Emission-line fit overlay (the `_lines.json` sidecar: the linefit model +
  // continuum on the spectrum grid). Off by default and fetched only once
  // toggled on — most spectra have no line fit until they are inspected —
  // so it never costs a request on a page that does not ask for it.
  const [showLines, setShowLines] = useState(false);
  const lineFitQuery = useLineFit(fitsPath, showLines);
  const lineFitData = lineFitQuery.data ?? null;
  // The toggle is greyed out only once absence is definitive: the resolve
  // said no sidecar is registered, or the fetch answered 404.
  const noLineFit = sidecarUrls.data?.has_lines === false || (showLines && lineFitQuery.isSuccess && lineFitData === null);
  // Whether the fit is stale against the live inspection state (the inspected
  // redshift moved, or the spectrum was re-reduced, since `linefit` ran) is
  // the status view's single definition, read through /api/objects/lines —
  // the same answer the object page's Emission Lines table shows. Asked only
  // while the overlay is on, and only when the caller knows the spectrum id.
  const lineStatusIds = useMemo(() => (spectrumId !== undefined ? [spectrumId] : []), [spectrumId]);
  const lineStatus = useObjectLinesQuery(lineStatusIds, showLines && lineFitData !== null);
  const lineFitStale = useMemo(() => {
    const fit = lineStatus.data?.fits.find((f) => f.spectrum_id === spectrumId);
    if (!fit) return null;
    if (fit.stale_redshift) return 'redshift' as const;
    if (fit.stale_spectrum) return 'spectrum' as const;
    return false as const;
  }, [lineStatus.data, spectrumId]);
  const [redshift, setRedshift] = useState(initialRedshift ?? 0);
  const [colorMin, setColorMin] = useState(spectrumPreferences.snrMin);
  const [colorMax, setColorMax] = useState(spectrumPreferences.snrMax);
  const snrRange = useMemo((): [number, number] => [colorMin, colorMax], [colorMin, colorMax]);
  // Auto-scale the 1D y-axis to real spectral features (computeYRange). On by
  // default; toggling it off falls back to Plotly's full autorange so noise
  // spikes and the full flux range are visible. The 'y' key toggles it in
  // inspection mode (issue #245).
  const [autoStretch, setAutoStretch] = useState(true);
  const [logY, setLogY] = useState(false);
  // Pixels per bin of the drawn 1-D spectrum. Kept from one spectrum to the
  // next, like the axis settings; a zoom survives a change of it.
  const [bin, setBin] = useState<BinSize>(1);
  // An IFU spectrum: what its cube panel draws over the plot, and the last
  // wavelength clicked on the spectrum (the panel moves its channel there).
  const isIfu = data?.mode === 'ifu';
  const [cubeOverlay, setCubeOverlay] = useState<CubeOverlay>(EMPTY_OVERLAY);
  const [pickedWave, setPickedWave] = useState<{ um: number; at: number } | null>(null);
  useEffect(() => { setCubeOverlay(EMPTY_OVERLAY); setPickedWave(null); }, [fitsPath]);
  // A click picks a wavelength once it is clearly not half of a double-click
  // (which resets the view). Plotly reports a double-click's second click
  // after the double-click itself.
  const pickTimer = React.useRef<number | undefined>(undefined);
  const doubleClickAt = React.useRef(0);
  useEffect(() => () => window.clearTimeout(pickTimer.current), []);
  const onSpectrumClick = React.useCallback((e: Readonly<Plotly.PlotMouseEvent>) => {
    const x = e.points?.[0]?.x;
    window.clearTimeout(pickTimer.current);
    if (typeof x === 'number' && performance.now() - doubleClickAt.current > 100) {
      pickTimer.current = window.setTimeout(() => setPickedWave({ um: x, at: Date.now() }), DOUBLE_CLICK_MS);
    }
  }, []);
  const cancelPick = React.useCallback(() => {
    window.clearTimeout(pickTimer.current);
    doubleClickAt.current = performance.now();
  }, []);

  // The user's zoom (components/plot/usePlotView). The layout below always
  // describes the home view; a zoom survives every re-render until the axis
  // changes meaning: a y-range is dropped when the flux unit switches (fν μJy
  // vs fλ erg/s/cm²/Å differ by ~19 orders of magnitude) or Auto-y toggles,
  // and everything is dropped with the spectrum.
  const view = usePlotView({ '*': fitsPath, yaxis: `${fluxUnit}-${autoStretch ? 'auto' : 'full'}-${logY ? 'log' : 'lin'}` });

  // The one active tool (toolbar): zoom and pan act on the plot and the cube's
  // image; the cube's tools act on the image and leave the plot without a drag.
  const [tool, setTool] = useState<PlotTool>('zoom');
  const [cubeReady, setCubeReady] = useState(false);
  /** Home resets the cube image's view too */
  const [cubeHome, setCubeHome] = useState(0);
  const { setDragmode } = view;
  const chooseTool = useCallback((t: PlotTool) => {
    setTool(t);
    setDragmode(t === 'zoom' || t === 'pan' ? t : false);
  }, [setDragmode]);
  // Observed range in view (μm), for the rest-frame axis ticks; null = home.
  const xView = view.axes.xaxis;
  const obsRange = Array.isArray(xView) ? xView : null;

  // Update state when preferences change
  useEffect(() => {
    setFluxUnit(spectrumPreferences.fluxUnit);
    setColorscale(spectrumPreferences.colorscale2D);
    setColorMin(spectrumPreferences.snrMin);
    setColorMax(spectrumPreferences.snrMax);
  }, [spectrumPreferences]);

  // Update redshift when prop changes (inspection mode navigation)
  useEffect(() => {
    if (initialRedshift !== null && initialRedshift !== undefined) {
      setRedshift(initialRedshift);
    }
  }, [initialRedshift]);

  // Inspection-mode plot shortcuts (issue #245): 'f' toggles flux units
  // (fν ↔ fλ), 'y' toggles the 1D y-axis auto-stretch. Only wired in
  // inspection mode, where exactly one SpectrumPlot is mounted; the remaining
  // inspection shortcuts live in InspectionModeOverlay.
  useEffect(() => {
    if (!inspectionMode) return;
    const handler = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT') return;
      // Only plain F/Y are ours; let modifier combos (Ctrl/Cmd+F browser find,
      // Cmd+Y, etc.) through untouched.
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === 'f' || e.key === 'F') {
        e.preventDefault();
        setFluxUnit(prev => (prev === 'fnu' ? 'flambda' : 'fnu'));
      } else if (e.key === 'y' || e.key === 'Y') {
        e.preventDefault();
        setAutoStretch(prev => !prev);
      }
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [inspectionMode]);

  // Get current plot colors based on theme
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const plotColors = useMemo(() => getPlotColors(), [resolvedTheme]);

  // Memoize processed spectrum data - must be before early returns
  const processedData = useMemo(() => {
    if (!data) return null;

    // Each run of missing samples (a detector gap, masked pixels) becomes one
    // NaN, which Plotly draws as a break; dropping the run would draw a step
    // straight across it.
    const drawn = binSpectrum(data.wave, data.fnu, data.fnu_err, bin);
    const kept: number[] = [];
    drawn.fnu.forEach((v, i) => {
      if (v !== null || (kept.length > 0 && drawn.fnu[kept[kept.length - 1]] !== null)) kept.push(i);
    });
    while (kept.length > 0 && drawn.fnu[kept[kept.length - 1]] === null) kept.pop();

    const wave = kept.map(i => drawn.wave[i]);
    const fnuValues = kept.map(i => drawn.fnu[i] ?? NaN);
    const fnuErr = kept.map(i => (drawn.fnu[i] === null ? null : drawn.err[i]));

    // Calculate f_lambda values
    const flambda = fnuValues.map((f, i) => convertToFlambda(f, wave[i]));
    const flambdaErr = fnuErr.map((err, i) =>
      err !== null ? convertToFlambda(err, wave[i]) : null
    );

    // Process model data if available (inspection mode)
    let modelWave: (number | null)[] | null = null;
    let modelFnu: (number | null)[] | null = null;
    let modelFlambda: (number | null)[] | null = null;

    if (fitData) {
      modelWave = fitData.model_wave;
      modelFnu = fitData.model_fnu;
      // Null samples (non-finite in the FITS) must survive as nulls — Plotly
      // renders them as gaps, while arithmetic would coerce null to 0 and
      // plot a false zero-flux model point.
      modelFlambda = fitData.model_fnu.map((f, i) => {
        const w = fitData.model_wave[i];
        return f !== null && w !== null ? convertToFlambda(f, w) : null;
      });
    }

    // Line-fit model + continuum (fν in the sidecar, like the spectrum payload);
    // null samples outside the fitted windows stay null and render as gaps.
    let linesWave: (number | null)[] | null = null;
    let linesModelFnu: (number | null)[] | null = null;
    let linesModelFlambda: (number | null)[] | null = null;
    let linesContFnu: (number | null)[] | null = null;
    let linesContFlambda: (number | null)[] | null = null;
    if (lineFitData) {
      linesWave = lineFitData.wave;
      linesModelFnu = lineFitData.model_fnu;
      linesContFnu = lineFitData.cont_fnu;
      const toFlambda = (f: number | null, i: number) => {
        const w = lineFitData.wave[i];
        return f !== null && w !== null ? convertToFlambda(f, w) : null;
      };
      linesModelFlambda = lineFitData.model_fnu.map(toFlambda);
      linesContFlambda = lineFitData.cont_fnu.map(toFlambda);
    }

    return {
      wave, fnu: fnuValues, fnuErr, flambda, flambdaErr, modelWave, modelFnu, modelFlambda,
      linesWave, linesModelFnu, linesModelFlambda, linesContFnu, linesContFlambda,
    };
  }, [data, fitData, lineFitData, bin]);

  // fλ is drawn in units of a power of ten, named in the axis label, so its
  // ticks read 2, 4, 6 rather than 2e-19, 4e-19, 6e-19; fν (μJy) as is. From
  // the native samples: binning must not change the unit under a y-zoom.
  const fluxExponent = useMemo(
    () => (data ? flambdaExponent(data.fnu.map((f, i) => (f === null ? null : convertToFlambda(f, data.wave[i])))) : -20),
    [data],
  );
  const fluxScale = fluxUnit === 'flambda' ? 10 ** -fluxExponent : 1;
  const yFormat = fluxUnit === 'flambda' ? '.3f' : '.3e';

  // Memoize the redshift-INDEPENDENT figure — every trace but the emission
  // lines, and every axis but the rest-frame overlay. Dragging the redshift
  // slider must not rebuild the heatmap / spectrum / profile / model traces:
  // they keep their identity across frames so Plotly.react can skip them and
  // only the emission-line traces + xaxis3 change (#500).
  const basePlotData = useMemo(() => {
    if (!data || !processedData) return null;

    const {
      wave, fnu, fnuErr, flambda, flambdaErr, modelWave, modelFnu, modelFlambda,
      linesWave, linesModelFnu, linesModelFlambda, linesContFnu, linesContFlambda,
    } = processedData;

    // Select flux values based on current unit, in the axis's power of ten
    const scale = <T extends number | null>(a: T[]): T[] =>
      (fluxScale === 1 ? a : a.map((v) => (v === null ? v : v * fluxScale)) as T[]);
    const flux = scale(fluxUnit === 'fnu' ? fnu : flambda);
    const fluxErr = scale(fluxUnit === 'fnu' ? fnuErr : flambdaErr);
    const pick = (a: (number | null)[] | null, b: (number | null)[] | null) => {
      const v = fluxUnit === 'fnu' ? a : b;
      return v ? scale(v) : null;
    };
    const modelFlux = pick(modelFnu, modelFlambda);
    const linesModelFlux = pick(linesModelFnu, linesModelFlambda);
    const linesContFlux = pick(linesContFnu, linesContFlambda);
    const hoverLabel = getHoverLabel(fluxUnit);

    // Calculate upper and lower bounds for error band
    const upperBound = flux.map((f, i) => {
      const err = fluxErr[i];
      return err !== null ? f + err : f;
    });
    // A log axis drops values at or below zero, which would tear the band's outline.
    let peak = 0;
    for (const f of flux) if (Number.isFinite(f) && Math.abs(f) > peak) peak = Math.abs(f);
    const floor = logY ? peak * 1e-4 : -Infinity;
    const lowerBound = flux.map((f, i) => {
      const err = fluxErr[i];
      return Math.max(floor, err !== null ? f - err : f);
    });

    // Get wavelength range from non-NaN values
    let waveMin = Infinity;
    let waveMax = -Infinity;
    for (const w of wave) {
      if (!isFinite(w)) continue;
      if (w < waveMin) waveMin = w;
      if (w > waveMax) waveMax = w;
    }

    // Build step-function coordinates for cross-dispersion profile
    // Using 'vh' (vertical-horizontal) pattern to match matplotlib's where='post'
    const buildStepCoords = (xVals: number[], yVals: number[]) => {
      const stepX: number[] = [];
      const stepY: number[] = [];
      for (let i = 0; i < xVals.length; i++) {
        // Start of step (vertical line up)
        stepX.push(xVals[i]);
        stepY.push(i === 0 ? yVals[0] - 0.5 : yVals[i - 1] + 0.5);
        // End of step (at current y)
        stepX.push(xVals[i]);
        stepY.push(yVals[i] + 0.5);
      }
      return { stepX, stepY };
    };

    // The 2-D panel: the deployed 2-D spectrum, or a pseudo-slit drawn on the
    // cube (IFU), with its profile and extraction weights.
    const slit = cubeOverlay.slit;
    const twoD = slit
      ? { snr_2d: slit.snr_2d, profile: slit.profile, profile_fit: slit.profile_fit, profile_pix: slit.profile_pix }
      : heat ? { snr_2d: heat.snr_2d, profile: data.profile, profile_fit: data.profile_fit, profile_pix: data.profile_pix } : null;
    const spatialUnit = isIfu ? 'spaxel' : 'pix';
    // Check if profile data exists (for backwards compatibility)
    const hasProfile = slit !== null || Boolean(data.profile && data.profile_fit && data.profile_pix);

    // Combined traces for stacked subplots
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const traces: any[] = [
      // 2D S/N heatmap (top-left subplot, shares xaxis with 1D spectrum) —
      // only once the full payload is in; the panel stays empty until then.
      ...(twoD ? [{
        z: twoD.snr_2d,
        x: data.wave,
        y: hasProfile ? twoD.profile_pix : undefined,
        type: 'heatmap' as const,
        colorscale: COLORSCALE_STOPS[colorscale],
        zmin: colorMin,
        zmax: colorMax,
        showscale: false, // Remove colorbar - using profile panel instead
        hovertemplate: `λ: %{x:.3f} μm<br>y: %{y:.1f} ${spatialUnit}<br>S/N: %{z:.1f}<extra></extra>`,
        xaxis: 'x',
        yaxis: 'y2',
      }] : []),
      // Error band (bottom subplot)
      {
        ...bandOutline(wave, upperBound, lowerBound),
        fill: 'toself',
        fillcolor: accentColorHex + '26', // Add 15% opacity (hex 26 ≈ 15%)
        line: { color: 'transparent', shape: 'hvh' },
        name: '1σ error',
        uid: 'error',
        hoverinfo: 'skip' as const,
        showlegend: true,
        xaxis: 'x',
        yaxis: 'y',
      },
      // Main spectrum line (bottom subplot)
      {
        x: wave,
        y: flux,
        type: 'scatter' as const,
        mode: 'lines' as const,
        name: 'Flux', // not the bin size: a wider legend would shift the panels
        uid: 'flux',
        line: {
          color: accentColorHex,
          width: 1.5,
          shape: 'hvh',
        },
        hovertemplate: `λ: %{x:.3f} μm<br>${hoverLabel}: %{y:${yFormat}}<extra></extra>`,
        xaxis: 'x',
        yaxis: 'y',
      },
      // Invisible trace keeping the rest-frame overlay axis rendered
      buildRestFrameAxisActivationTrace(waveMin, 'x3', 'y4'),
    ];

    // Add cross-dispersion profile traces if data exists
    if (hasProfile && twoD && !isIfu) {
      const { stepX: profStepX, stepY: profStepY } = buildStepCoords(twoD.profile, twoD.profile_pix);
      const { stepX: fitStepX, stepY: fitStepY } = buildStepCoords(twoD.profile_fit, twoD.profile_pix);

      // Optimal extraction weight fill (red, behind the profile line)
      traces.push({
        x: [...fitStepX, 0, 0],
        y: [...fitStepY, fitStepY[fitStepY.length - 1], fitStepY[0]],
        fill: 'toself',
        fillcolor: 'rgba(239, 68, 68, 0.3)',
        line: { color: 'transparent' },
        name: 'Extraction weight',
        hoverinfo: 'skip' as const,
        showlegend: false,
        xaxis: 'x2',
        yaxis: 'y3',
      });

      // Cross-dispersion profile line (adapts to theme)
      traces.push({
        x: profStepX,
        y: profStepY,
        type: 'scatter' as const,
        mode: 'lines' as const,
        name: 'Spatial profile',
        line: {
          color: plotColors.text,
          width: 1.5,
        },
        hovertemplate: `Profile: %{x:.2f}<br>y: %{y:.1f} ${spatialUnit}<extra></extra>`,
        showlegend: false,
        xaxis: 'x2',
        yaxis: 'y3',
      });

      // Zero line for profile panel
      traces.push({
        x: [0, 0],
        y: [-10, 10],
        type: 'scatter' as const,
        mode: 'lines' as const,
        line: { color: plotColors.grid, width: 1 },
        hoverinfo: 'skip' as const,
        showlegend: false,
        xaxis: 'x2',
        yaxis: 'y3',
      });
    }

    // Add best-fit model trace if user toggled "Model" on and zfit is available.
    if (showModel && modelWave && modelFlux) {
      traces.push({
        x: modelWave,
        y: modelFlux,
        type: 'scatter' as const,
        mode: 'lines' as const,
        name: 'Model',
        uid: 'model',
        line: {
          color: '#f97316',
          width: 2,
        },
        hovertemplate: `λ: %{x:.3f} μm<br>${hoverLabel}: %{y:${yFormat}}<extra></extra>`,
        xaxis: 'x',
        yaxis: 'y',
      });
    }

    // Emission-line fit: continuum (dashed) under the model, both drawn only
    // while "Lines" is on and the sidecar has landed. The caption carries the
    // redshift the lines were fit at, which is the inspected one, not the
    // slider's.
    // A stale fit (the inspected redshift moved, or the spectrum was
    // re-reduced, since it was made) is still drawn — it is what the catalog
    // holds until the next `linefit` + `deploy lines` — but greyed, dashed and
    // labelled, never presented as the current model.
    if (showLines && linesWave && linesModelFlux && linesContFlux) {
      const zCaption = lineFitData?.z_used !== null && lineFitData?.z_used !== undefined
        ? `z = ${lineFitData.z_used.toFixed(4)}${lineFitData.z_source === 'auto' ? ', auto' : ''}`
        : '';
      const staleCaption = lineFitStale === 'redshift'
        ? 'STALE: redshift changed since the fit'
        : lineFitStale === 'spectrum'
          ? 'STALE: spectrum re-reduced since the fit'
          : '';
      const caption = [zCaption, staleCaption].filter(Boolean).join('; ');
      const color = lineFitStale ? '#9ca3af' : '#a855f7';
      traces.push({
        x: linesWave,
        y: linesContFlux,
        type: 'scatter' as const,
        mode: 'lines' as const,
        name: lineFitStale ? 'Continuum (stale)' : 'Continuum',
        uid: 'line-continuum',
        line: { color, width: 1, dash: 'dot' },
        hovertemplate: `λ: %{x:.3f} μm<br>continuum ${hoverLabel}: %{y:${yFormat}}<extra></extra>`,
        xaxis: 'x',
        yaxis: 'y',
      });
      traces.push({
        x: linesWave,
        y: linesModelFlux,
        type: 'scatter' as const,
        mode: 'lines' as const,
        name: `Line model${caption ? ` (${caption})` : ''}`,
        uid: 'line-model',
        line: { color, width: 2, dash: lineFitStale ? 'dash' : 'solid' },
        hovertemplate: `λ: %{x:.3f} μm<br>line model${lineFitStale ? ' (stale)' : ''} ${hoverLabel}: %{y:${yFormat}}<extra></extra>`,
        xaxis: 'x',
        yaxis: 'y',
      });
    }

    // Smart y-axis auto-scaling (works in both normal and inspection mode).
    // A model informs the range only while it is actually drawn — otherwise
    // Auto-y would scale to an invisible trace, and the same spectrum would
    // stretch differently depending on whether fit data happened to exist.
    // The zfit model spans the whole spectrum, so it wins when both are on;
    // the line model alone (null outside its windows) frames the fitted lines.
    const rangeModel = showModel && modelFlux
      ? { flux: modelFlux, wave: processedData.modelWave }
      : showLines && linesModelFlux
        ? { flux: linesModelFlux, wave: linesWave }
        : null;
    const yAxisRange = computeYRange(flux, fluxErr, {
      modelFlux: rangeModel?.flux ?? null,
      modelWave: rangeModel?.wave ?? null,
      dataWave: wave,
      edgeTrim: Math.ceil(EDGE_TRIM / bin),
    });

    // Layout configuration with profile panel (xaxis3, the rest-frame
    // overlay, is added by the redshift-dependent memo below)
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const layout: any = {
      // Home view only, and no axis uirevision: the user's zoom is overlaid
      // by ResizablePlot from `view`.
      font: { family: 'Inter, system-ui, sans-serif', color: plotColors.text },
      // X-axis: Shared wavelength axis for both 2D and 1D spectra (linked zoom/pan)
      xaxis: {
        title: { text: 'Observed wavelength (μm)' },
        gridcolor: plotColors.grid,
        zerolinecolor: plotColors.grid,
        ...axisTicks(plotColors),
        domain: MSA_LAYOUT.x,
        range: [waveMin, waveMax],
      },
      // X-axis for profile panel (top-right, narrow)
      xaxis2: {
        gridcolor: plotColors.grid,
        zerolinecolor: plotColors.grid,
        domain: MSA_LAYOUT.x2,
        anchor: 'y3' as const,
        showticklabels: false,
        range: [-0.3, 1.2],
        fixedrange: true,
      },
      // Y-axis for 1D spectrum (bottom)
      // Its title is drawn by FluxAxisMenu, a button over the plot.
      yaxis: {
        gridcolor: plotColors.grid,
        zerolinecolor: plotColors.grid,
        exponentformat: 'e' as const,
        ...axisTicks(plotColors),
        domain: MSA_LAYOUT.y,
        anchor: 'x' as const,
        // log ticks at 1, 2, 5 per decade, not a label on every digit
        ...(logY ? logAxis(plotColors) : { type: 'linear' as const }),
        ...(autoStretch && yAxisRange
          ? { range: logY ? logRange(yAxisRange, flux) : yAxisRange, autorange: false as const }
          : { autorange: true as const }),
      },
      // Y-axis for 2D heatmap (top-left)
      yaxis2: {
        title: { text: slit ? slit.label : isIfu ? 'y [spaxel]' : 'y [pix]' },
        gridcolor: plotColors.grid,
        ...axisTicks(plotColors),
        domain: MSA_LAYOUT.y2,
        anchor: 'x' as const,
        range: [-10, 10],
      },
      // Y-axis for profile panel (top-right, matches yaxis2)
      yaxis3: {
        gridcolor: plotColors.grid,
        domain: MSA_LAYOUT.y2,
        anchor: 'x2' as const,
        matches: 'y2' as const, // Link range to yaxis2
        showticklabels: false,
      },
      // Y-axis for emission lines — hidden overlay on yaxis, fixed [0,1] range
      // so emission line traces never affect auto-scaling or double-click reset
      yaxis4: buildEmissionLineOverlayAxis('y'),
      margin: MSA_LAYOUT.margin,
      paper_bgcolor: plotColors.paper,
      plot_bgcolor: plotColors.bg,
      hovermode: 'x unified' as const,
      showlegend: true,
      legend: {
        x: 0.96,
        xanchor: 'center' as const,
        y: MSA_LAYOUT.y[1],
        yanchor: 'top' as const,
        bgcolor: plotColors.paper,
        bordercolor: plotColors.grid,
        borderwidth: 1,
        font: { size: 10 },
        tracegroupgap: 2,
        uirevision: 'constant',
      },
    };

    return { traces, layout, waveMin, waveMax };
  }, [data, heat, processedData, fluxUnit, fluxScale, yFormat, logY, colorscale, colorMin, colorMax, accentColorHex, plotColors, showModel, showLines, lineFitData, lineFitStale, autoStretch, cubeOverlay.slit, isIfu, bin]);

  // Emission line markers (drawn on the hidden overlay yaxis4 so they never
  // affect autoscaling or double-click reset) — the only traces that move
  // with the redshift slider.
  const emissionTraces = useMemo(() => {
    if (!basePlotData || !showEmissionLines) return [];
    return buildEmissionLineTraces(redshift, basePlotData.waveMin, basePlotData.waveMax, {
      yaxis: 'y4',
      grating,
      showlegend: true,
    });
  }, [basePlotData, showEmissionLines, redshift, grating]);

  // X-axis: Rest-frame wavelength (Å), overlays primary axis (shared builder —
  // see buildRestFrameAxis for the uirevision contract). Tracks the redshift
  // and the current observed view (user zoom, else the full range).
  const restFrameAxis = useMemo(() => {
    if (!basePlotData) return null;
    return buildRestFrameAxis({
      redshift,
      obsMin: obsRange ? obsRange[0] : basePlotData.waveMin,
      obsMax: obsRange ? obsRange[1] : basePlotData.waveMax,
      colors: plotColors,
      domain: isIfu ? [0, 1] : MSA_LAYOUT.x,
      anchor: 'y',
    });
  }, [basePlotData, redshift, obsRange, plotColors, isIfu]);

  // The cube panel's spectra (spaxels, a drawn aperture) in the plot's flux
  // unit, and its channel / band as shapes on the 1-D and 2-D panels.
  const cubeTraces = useMemo(() => {
    const hover = getHoverLabel(fluxUnit);
    return cubeOverlay.spectra.map((s) => ({ ...s, ...binSpectrum(s.wave, s.fnu, null, bin) })).map((s) => ({
      x: s.wave,
      y: fluxUnit === 'fnu' ? s.fnu : s.fnu.map((f, i) => (f === null ? null : convertToFlambda(f, s.wave[i]!) * fluxScale)),
      type: 'scatter' as const,
      mode: 'lines' as const,
      name: s.name,
      uid: `cube-${s.id}`,
      line: { color: s.color, width: 1, shape: 'hvh' as const, dash: s.dash ?? 'solid' },
      hovertemplate: `λ: %{x:.4f} μm<br>${s.name} ${hover}: %{y:${yFormat}}<extra></extra>`,
      xaxis: 'x',
      yaxis: 'y',
    }));
  }, [cubeOverlay.spectra, fluxUnit, fluxScale, yFormat, bin]);
  const cubeShapes = useMemo(() => {
    const shapes: object[] = [];
    const panels = ['y domain', 'y2 domain'];
    const span = (x0: number, x1: number, color: string, opacity: number) => panels.map((yref) => ({
      type: 'rect', xref: 'x', yref, x0, x1, y0: 0, y1: 1, fillcolor: color, opacity, line: { width: 0 }, layer: 'below',
    }));
    for (const [a, b] of cubeOverlay.sides) shapes.push(...span(a, b, '#94a3b8', 0.18));
    if (cubeOverlay.band) shapes.push(...span(cubeOverlay.band[0], cubeOverlay.band[1], '#f59e0b', 0.22));
    const cursor = cubeOverlay.cursor;
    if (cursor !== null) {
      shapes.push(...panels.map((yref) => ({
        type: 'line', xref: 'x', yref, x0: cursor, x1: cursor, y0: 0, y1: 1,
        line: { color: '#f59e0b', width: 1.5 },
      })));
    }
    return shapes;
  }, [cubeOverlay.band, cubeOverlay.sides, cubeOverlay.cursor]);

  // The plot's measured size, for the controls laid over it (the flux axis's
  // label, the S/N scale bar, an IFU spectrum's cube viewer). An IFU plot
  // leaves its right margin to the cube (CUBE_LAYOUT): the 2-D panel is as
  // tall as the cube's image less the navigator, and the legend sits in the
  // margin under the image. In pixels, so neither the image nor a growing
  // legend moves the plot.
  const frameRef = React.useRef<HTMLDivElement>(null);
  const [frameSize, setFrameSize] = useState<{ width: number; height: number }>({ width: 1000, height: 700 });
  const hasData = data !== null;
  useEffect(() => {
    const el = frameRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setFrameSize((s) => (
      s.width === el.clientWidth && s.height === el.clientHeight ? s : { width: el.clientWidth, height: el.clientHeight })));
    ro.observe(el);
    return () => ro.disconnect();
  }, [hasData]);
  const ifuSize = frameSize;

  // The left margin fits the tick labels: the 1-D panel's, with the flux
  // axis's label button beside them, and the 2-D panel's, with its title.
  const tickWidth = useTickWidths(frameRef, hasData);
  const marginL = Math.max(48, tickWidth.y + TICK_GAP + AXIS_BUTTON + 4, tickWidth.y2 + TICK_GAP + 20);
  const axisButtonLeft = marginL - tickWidth.y - TICK_GAP - AXIS_BUTTON - 1;
  const ifuLayout = useMemo(() => {
    if (!isIfu) return null;
    const { margin, image, nav, navGap, restAxis, readout } = CUBE_LAYOUT;
    const ph = Math.max(1, ifuSize.height - margin.t - margin.b);
    const pw = Math.max(1, ifuSize.width - marginL - margin.r);
    const twoD = image - nav - navGap;
    return {
      margin: { ...margin, autoexpand: false },
      domains: { y2: [Math.max(0, 1 - twoD / ph), 1], y: [0, Math.max(0.1, 1 - (image + restAxis) / ph)] },
      legend: { x: 1 + (CUBE_LAYOUT.scaleBar + 6) / pw, xanchor: 'left' as const, y: 1 - (image + readout + 8) / ph, yanchor: 'top' as const },
    };
  }, [isIfu, ifuSize, marginL]);

  // Where the 1-D and 2-D panels are, px from the plot's top-left.
  const geometry = useMemo(() => {
    const margin = { ...(isIfu ? CUBE_LAYOUT.margin : MSA_LAYOUT.margin), l: marginL };
    const ph = Math.max(1, frameSize.height - margin.t - margin.b);
    const pw = Math.max(1, frameSize.width - margin.l - margin.r);
    const y = ifuLayout ? ifuLayout.domains.y : MSA_LAYOUT.y;
    const y2 = ifuLayout ? ifuLayout.domains.y2 : MSA_LAYOUT.y2;
    const px = ([d0, d1]: number[]) => ({ top: margin.t + ph * (1 - d1), height: ph * (d1 - d0) });
    // the scale bar: in the gap before the profile panel, or at the cube column's left edge
    const barLeft = isIfu
      ? margin.l + pw + 3
      : margin.l + pw * MSA_LAYOUT.x[1] + (pw * (MSA_LAYOUT.x2[0] - MSA_LAYOUT.x[1]) - 8) / 2;
    return { oneD: px(y), twoD: px(y2), barLeft };
  }, [isIfu, ifuLayout, frameSize, marginL]);

  const plotData = useMemo(() => {
    if (!basePlotData) return null;
    const extra = [...cubeTraces, ...emissionTraces];
    // an IFU plot has no profile panel (xaxis2, yaxis3)
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
    const { xaxis2, yaxis3, ...rest } = basePlotData.layout;
    const base = ifuLayout ? rest : basePlotData.layout;
    return {
      traces: extra.length > 0 ? [...basePlotData.traces, ...extra] : basePlotData.traces,
      layout: {
        ...base,
        xaxis3: restFrameAxis,
        shapes: [
          panelFrame('x', 'y', plotColors),
          panelFrame('x', 'y2', plotColors),
          ...(ifuLayout ? [] : [panelFrame('x2', 'y3', plotColors)]),
          ...cubeShapes,
        ],
        margin: { ...base.margin, l: marginL },
        ...(ifuLayout ? {
          margin: { ...ifuLayout.margin, l: marginL },
          xaxis: { ...base.xaxis, domain: [0, 1] },
          yaxis: { ...base.yaxis, domain: ifuLayout.domains.y },
          yaxis2: { ...base.yaxis2, domain: ifuLayout.domains.y2 },
          legend: { ...base.legend, ...ifuLayout.legend, bgcolor: 'rgba(0,0,0,0)', borderwidth: 0 },
        } : {}),
      },
    };
  }, [basePlotData, cubeTraces, emissionTraces, restFrameAxis, cubeShapes, ifuLayout, plotColors, marginL]);

  // χ²(z) panel data — only built when the user toggles the Model overlay on.
  const chi2PlotData = useMemo(() => {
    if (!showModel || !fitData) return null;
    // Null best-fit scalars mean the chi2 grid had no finite minimum
    // (degenerate fit) — there is nothing meaningful to plot.
    if (fitData.redshift === null || fitData.chi2_min === null) return null;
    let chi2Min = Infinity;
    let chi2Max = -Infinity;
    for (const v of fitData.chi2_grid) {
      if (v === null) continue;
      if (v < chi2Min) chi2Min = v;
      if (v > chi2Max) chi2Max = v;
    }

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const traces: any[] = [
      {
        x: fitData.z_grid,
        y: fitData.chi2_grid,
        type: 'scatter' as const,
        mode: 'lines' as const,
        name: 'χ²(z)',
        line: { color: '#3b82f6', width: 2 },
        hovertemplate: 'z: %{x:.4f}<br>χ²: %{y:.2f}<extra></extra>',
        showlegend: false,
      },
      {
        x: [fitData.redshift, fitData.redshift],
        y: [chi2Min * 0.5, chi2Max * 2],
        type: 'scatter' as const,
        mode: 'lines' as const,
        name: 'Best fit',
        line: { color: '#f97316', width: 2, dash: 'dash' },
        hovertemplate: `Best fit<br>z: ${fitData.redshift.toFixed(4)}<br>χ²_min: ${fitData.chi2_min.toFixed(2)}<extra></extra>`,
        showlegend: false,
      },
    ];

    return {
      traces,
      layout: {
        title: {
          text: `Redshift fit · z = ${fitData.redshift.toFixed(4)}, χ²_min = ${fitData.chi2_min.toFixed(2)}, conf = ${fitData.confidence !== null ? `${fitData.confidence.toFixed(1)}%` : '—'}`,
          font: { size: 12, color: plotColors.text },
        },
        font: { family: 'Inter, system-ui, sans-serif', color: plotColors.text },
        xaxis: {
          title: { text: 'Redshift', font: { color: plotColors.text } },
          tickfont: { color: plotColors.textSecondary },
          gridcolor: plotColors.grid,
          zerolinecolor: plotColors.grid,
          ...axisTicks(plotColors),
          showline: true, mirror: true, linecolor: plotColors.frame,
        },
        yaxis: {
          title: { text: 'χ²', font: { color: plotColors.text } },
          tickfont: { color: plotColors.textSecondary },
          type: 'log' as const,
          gridcolor: plotColors.grid,
          zerolinecolor: plotColors.grid,
          ...axisTicks(plotColors),
          showline: true, mirror: true, linecolor: plotColors.frame,
          // Explicit log range only when it's well-defined (χ² should always
          // be positive, but a degenerate grid must not produce -Infinity).
          ...(chi2Min > 0 && chi2Max > 0
            ? { range: [Math.log10(chi2Min * 0.9), Math.log10(chi2Max * 1.1)], autorange: false }
            : { autorange: true as const }),
        },
        margin: { l: 80, r: 20, t: 40, b: 40 },
        paper_bgcolor: plotColors.paper,
        plot_bgcolor: plotColors.bg,
        hovermode: 'closest' as const,
        showlegend: false,
      },
    };
  }, [showModel, fitData, plotColors]);

  if (loading) {
    return (
      <div className="flex items-center justify-center h-[700px] bg-card border border-border rounded-lg">
        <Loader2 className="w-6 h-6 animate-spin text-primary mr-3" />
        <span className="text-text-secondary">Loading spectrum...</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center h-[700px] bg-card border border-border rounded-lg">
        <AlertCircle className="w-8 h-8 text-red-500 mb-3" />
        <p className="text-text-secondary">{error}</p>
        <button
          onClick={() => window.location.reload()}
          className="mt-4 px-4 py-2 text-sm text-primary hover:underline"
        >
          Try again
        </button>
      </div>
    );
  }

  if (!data || !processedData || !plotData) {
    return null;
  }

  return (
    <FullscreenPlot label={`${grating} spectrum`} className={bare ? '' : 'ring-1 ring-border rounded-lg overflow-hidden'}>
      {(fullscreen, fullscreenButton) => <>
      {heatError && (
        <div
          role="alert"
          className="flex items-center gap-2 border-b border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
        >
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>2-D spectrum unavailable: {heatError}</span>
          <button
            type="button"
            onClick={() => { void fullQuery.refetch(); }}
            className="ml-auto font-medium underline underline-offset-2"
          >
            Retry
          </button>
        </div>
      )}
      {fitError && (
        <div
          role="alert"
          className="flex items-center gap-2 border-b border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200"
        >
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>Best-fit model unavailable: {fitError}</span>
          <button
            type="button"
            onClick={() => { void fitQuery.refetch(); }}
            className="ml-auto font-medium underline underline-offset-2"
          >
            Retry
          </button>
        </div>
      )}
      {/* Toolbar: overlays at left, the view at right. The flux axis's
          settings are on its label and the 2-D scale on its bar, over the plot. */}
      <div className="relative flex shrink-0 flex-wrap items-center gap-2 pl-4 pr-2 py-1.5 border-b border-border bg-surface-2">
        <ToggleChip label="Line markers" pressed={showEmissionLines} onChange={setShowEmissionLines} />
        <FitsMenu
          items={[
            {
              label: 'Redshift fit',
              on: showModel,
              onChange: setShowModel,
              unavailable: noFit ? 'No redshift fit for this spectrum' : undefined,
              note: fitError ? 'failed' : showModel && fitQuery.isPending ? 'loading' : undefined,
            },
            {
              label: 'Line fit',
              on: showLines,
              onChange: setShowLines,
              unavailable: noLineFit ? 'No emission-line fit for this spectrum' : undefined,
              note: showLines && lineFitQuery.isPending ? 'loading' : lineFitStale ? 'stale' : undefined,
            },
          ]}
        />
        <BinMenu value={bin} onChange={setBin} />
        {showEmissionLines && (
          <RedshiftSliderControl
            redshift={redshift}
            onChange={(z) => {
              setRedshift(z);
              onRedshiftChange?.(z);
            }}
          />
        )}
        <div className="ml-auto flex items-center gap-0.5">
          <ToolButton title="Zoom" active={tool === 'zoom'} onClick={() => chooseTool('zoom')}><ZoomIn size={15} /></ToolButton>
          <ToolButton title="Pan" active={tool === 'pan'} onClick={() => chooseTool('pan')}><Move size={15} /></ToolButton>
          {isIfu && (
            <>
              <ToolButton title="Spaxel: click to pin" active={tool === 'spaxel'} disabled={!cubeReady} onClick={() => chooseTool('spaxel')}><Square size={13} strokeWidth={2.2} /></ToolButton>
              <ToolButton title="Aperture: drag a circle" active={tool === 'aperture'} disabled={!cubeReady} onClick={() => chooseTool('aperture')}><CircleDashed size={15} /></ToolButton>
              <ToolButton title="Slit: drag along it" active={tool === 'slit'} disabled={!cubeReady} onClick={() => chooseTool('slit')}><SlitIcon /></ToolButton>
            </>
          )}
          <div className="mx-1 h-4 w-px bg-border-strong" />
          <ToolButton title="Reset axes" onClick={() => { view.reset(); setCubeHome((n) => n + 1); }}><Home size={15} /></ToolButton>
          {inToolbar(fullscreenButton)}
        </div>
      </div>

      {/* Plot, with its controls laid over it; an IFU spectrum's cube viewer in its right margin */}
      <div ref={frameRef} className={`relative ${fullscreen ? 'min-h-[300px] flex-1' : 'h-[700px]'}`}>
        <Plot
          data={plotData.traces}
          layout={plotData.layout}
          config={SPECTRUM_PLOT_CONFIG}
          className="h-full w-full"
          view={view}
          {...(isIfu ? { onClick: onSpectrumClick, onDoubleClick: cancelPick } : {})}
        />
        <FluxAxisMenu
          label={fluxAxisLabel(fluxUnit, fluxExponent)}
          left={axisButtonLeft}
          top={geometry.oneD.top}
          height={geometry.oneD.height}
          fluxUnit={fluxUnit}
          onFluxUnit={setFluxUnit}
          log={logY}
          onLog={setLogY}
          auto={autoStretch}
          onAuto={setAutoStretch}
        />
        {(heat || cubeOverlay.slit) && (
          <ScaleBar
            left={geometry.barLeft}
            top={geometry.twoD.top}
            height={geometry.twoD.height}
            min={colorMin}
            max={colorMax}
            colorscale={colorscale}
            onRange={(lo, hi) => { setColorMin(lo); setColorMax(hi); }}
            onColorscale={setColorscale}
            onReset={() => { setColorMin(spectrumPreferences.snrMin); setColorMax(spectrumPreferences.snrMax); }}
          />
        )}
        {isIfu && (
          <CubePanel
            fitsPath={fitsPath}
            payload={heat}
            wave={data.wave}
            accent={accentColorHex}
            snrRange={snrRange}
            colorscale={colorscale}
            frame={{ ...ifuSize, left: marginL, xRange: obsRange ?? [basePlotData!.waveMin, basePlotData!.waveMax] }}
            pickedWave={pickedWave}
            onOverlay={setCubeOverlay}
            tool={tool}
            onTool={chooseTool}
            onCubeReady={setCubeReady}
            home={cubeHome}
          />
        )}
      </div>

      {/* χ²(z) panel — appears below the spectrum when Model is on. */}
      {chi2PlotData && (
        <div className="shrink-0 border-t border-border">
          <Plot
            data={chi2PlotData.traces}
            layout={chi2PlotData.layout}
            config={CHI2_PLOT_CONFIG}
            className="h-[220px]"
          />
        </div>
      )}
      </>}
    </FullscreenPlot>
  );
};
