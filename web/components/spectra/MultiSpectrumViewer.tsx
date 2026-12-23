'use client';

import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { useQueries, type UseQueryResult, useQueryClient } from '@tanstack/react-query';
import { Home, Loader2, Move, ZoomIn } from 'lucide-react';
import type { SpectrumData1D } from '@/app/api/spectrum/route';
import { spectrum1dQueryOptions, useSidecarAddress, useSpectrumCacheTrim } from '@/lib/hooks/useSpectrumJson';
import { usePreferences } from '@/lib/contexts/PreferencesContext';
import { useTheme } from '@/lib/contexts/ThemeContext';
import {
  getPlotColors,
  convertToFlambda,
  computeYRange,
  EDGE_TRIM,
  flambdaExponent,
  fluxAxisLabel,
  axisTicks,
  panelFrame,
  logAxis,
  logRange,
  buildRestFrameAxis,
  buildRestFrameAxisActivationTrace,
  buildEmissionLineTraces,
  buildEmissionLineOverlayAxis,
} from './plotting-utils';
import type { FluxUnit } from './plotting-utils';
import { RedshiftSliderControl } from './PlottingControls';
import { AXIS_BUTTON, BinMenu, FluxAxisMenu, inToolbar, TICK_GAP, ToggleChip, ToolButton, useTickWidths } from './SpectrumChrome';
import { binSpectrum, type BinSize, type Samples } from './binning';
import { FullscreenPlot, ResizablePlot as Plot } from '@/components/plot/FullscreenPlot';
import { usePlotView } from '@/components/plot/usePlotView';

// No modebar: zoom, pan and home are in the plot's toolbar.
const PLOT_CONFIG = { responsive: true, displayModeBar: false, displaylogo: false };
const MARGIN = { r: 20, t: 40, b: 62 };

export interface SpectrumSource {
  fitsPath: string;
  label: string;
  color: string;
  /** Hidden sources stay loaded and keep contributing to the y-range, so
   *  toggling visibility doesn't rescale the plot. */
  visible: boolean;
}

interface MultiSpectrumViewerProps {
  sources: SpectrumSource[];
  grating: string | null;
  redshift: number | null;
}

export const MultiSpectrumViewer: React.FC<MultiSpectrumViewerProps> = ({
  sources,
  grating,
  redshift: initialRedshift,
}) => {
  const { spectrumPreferences } = usePreferences();
  const { resolvedTheme } = useTheme();

  // Spectrum JSON via the shared TanStack cache (lib/hooks/useSpectrumJson,
  // #500): one query per source, enabled while the source is visible. Data
  // for a hidden source stays in the cache and keeps contributing to the
  // y-range, so toggling visibility never rescales the plot. Traces appear
  // progressively as each query resolves.
  const combineSpectrumQueries = useCallback(
    (results: UseQueryResult<SpectrumData1D>[]) => {
      const map = new Map<string, SpectrumData1D>();
      let total = 0;
      let pending = 0;
      sources.forEach((s, i) => {
        const r = results[i];
        if (r?.data) map.set(s.fitsPath, r.data);
        if (s.visible) {
          total++;
          // A failed fetch is dropped from the plot, not waited on (it used
          // to be skipped silently; TanStack retries once first).
          if (!r?.data && r?.status === 'pending') pending++;
        }
      });
      return {
        loadedData: map,
        loading: pending > 0,
        loadingProgress: pending > 0 ? { loaded: total - pending, total } : null,
      };
    },
    [sources],
  );
  // The 1-D sidecar only (perf T2-D2, #508): this viewer never draws the 2-D
  // S/N array, so it does not wait for it.
  const queryClient = useQueryClient();
  const dr = useSidecarAddress();
  const { loadedData, loading, loadingProgress } = useQueries({
    queries: sources.map(s => ({ ...spectrum1dQueryOptions(queryClient, s.fitsPath, dr), enabled: s.visible })),
    combine: combineSpectrumQueries,
  });
  // Bound the shared cache as spectra land (idle entries beyond the cap go).
  useSpectrumCacheTrim(loadedData);

  const [fluxUnit, setFluxUnit] = useState<FluxUnit>(spectrumPreferences.fluxUnit);
  const [showEmissionLines, setShowEmissionLines] = useState(true);
  const [redshift, setRedshift] = useState(initialRedshift ?? 0);
  // The user's zoom (components/plot/usePlotView); the layout below is the
  // home view. A y-zoom set in fν must not survive a switch to fλ (the units
  // differ by ~19 orders of magnitude).
  const [logY, setLogY] = useState(false);
  const view = usePlotView({ yaxis: `${fluxUnit}-${logY ? 'log' : 'lin'}` });
  const xView = view.axes.xaxis;
  const observedRange = Array.isArray(xView) ? xView : null;

  // Sync redshift when initialRedshift changes
  useEffect(() => {
    if (initialRedshift != null) setRedshift(initialRedshift);
  }, [initialRedshift]);


  // fλ is shown in units of 10ⁿ, n from every loaded spectrum (hidden ones
  // too, so toggling one never rescales the axis)
  const fluxExponent = useMemo(() => {
    const values: number[] = [];
    for (const d of loadedData.values()) {
      for (let i = 0; i < d.wave.length; i++) {
        const v = d.fnu[i];
        if (v != null && isFinite(v)) values.push(convertToFlambda(v, d.wave[i]!));
      }
    }
    return flambdaExponent(values);
  }, [loadedData]);
  const fluxScale = fluxUnit === 'flambda' ? 10 ** -fluxExponent : 1;

  // What is drawn: every loaded spectrum at the chosen binning.
  const [bin, setBin] = useState<BinSize>(1);
  const drawn = useMemo(() => {
    const map = new Map<string, Samples>();
    for (const [path, d] of loadedData) map.set(path, binSpectrum(d.wave, d.fnu, d.fnu_err, bin));
    return map;
  }, [loadedData, bin]);

  // Redshift-INDEPENDENT traces — the error bands and flux lines of every
  // visible source, plus the merged x/y ranges. Dragging the redshift slider
  // (or zooming, or switching theme) must not rebuild these: they keep their
  // identity so Plotly.react can skip them and only the emission-line traces
  // and the rest-frame axis change (#500).
  const base = useMemo(() => {
    const visibleSources = sources.filter(s => s.visible && loadedData.has(s.fitsPath));

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const allTraces: any[] = [];

    // Y-range: per-source smart ranges, merged. Computed over ALL loaded
    // sources (hidden included) so toggling a spectrum doesn't rescale the
    // plot. Per-source rather than on the concatenation: edge-trimming and
    // the MAD statistics inside computeYRange are only meaningful within a
    // single spectrum.
    let yRange: [number, number] | undefined;
    let yLogRange: [number, number] | undefined;
    for (const source of sources) {
      const data = drawn.get(source.fitsPath);
      if (!data) continue;
      const srcFlux: number[] = [];
      const srcFluxErr: (number | null)[] = [];
      for (let i = 0; i < data.wave.length; i++) {
        const v = data.fnu[i];
        if (v == null || !isFinite(v)) continue;
        srcFlux.push(fluxUnit === 'flambda' ? convertToFlambda(v, data.wave[i]) * fluxScale : v);
        const e = data.err[i];
        srcFluxErr.push(e == null ? null : (fluxUnit === 'flambda' ? convertToFlambda(e, data.wave[i]) * fluxScale : e));
      }
      const r = computeYRange(srcFlux, srcFluxErr, { edgeTrim: Math.ceil(EDGE_TRIM / bin) });
      if (!r) continue;
      yRange = yRange ? [Math.min(yRange[0], r[0]), Math.max(yRange[1], r[1])] : r;
      const lr = logRange(r, srcFlux);
      yLogRange = yLogRange ? [Math.min(yLogRange[0], lr[0]), Math.max(yLogRange[1], lr[1])] : lr;
    }

    for (const source of visibleSources) {
      const data = drawn.get(source.fitsPath);
      if (!data) continue;

      const wave = data.wave;
      const flux = wave.map((w, i) => {
        const v = data.fnu[i];
        if (v == null) return null;
        return fluxUnit === 'flambda' ? convertToFlambda(v, w) * fluxScale : v;
      });
      const fluxErr = wave.map((w, i) => {
        const e = data.err[i];
        if (e == null) return null;
        return fluxUnit === 'flambda' ? convertToFlambda(e, w) * fluxScale : e;
      });

      // Error band: split into contiguous non-null segments, each a toself polygon.
      // This avoids cross-grating fill (tonexty) and null-gap artifacts (toself with nulls).
      type Segment = { wave: number[]; upper: number[]; lower: number[] };
      const segments: Segment[] = [];
      let seg: Segment | null = null;
      for (let i = 0; i < wave.length; i++) {
        if (flux[i] != null && fluxErr[i] != null) {
          if (!seg) seg = { wave: [], upper: [], lower: [] };
          seg.wave.push(wave[i]);
          seg.upper.push(flux[i]! + fluxErr[i]!);
          seg.lower.push(flux[i]! - fluxErr[i]!);
        } else if (seg) {
          segments.push(seg);
          seg = null;
        }
      }
      if (seg) segments.push(seg);

      for (const s of segments) {
        allTraces.push({
          x: [...s.wave, ...s.wave.slice().reverse()],
          // a log axis can't draw a band below zero: floor it far under the flux
          y: logY
            ? [...s.upper, ...s.lower.slice().reverse()].map((v) => Math.max(v, 1e-4 * Math.max(...s.upper)))
            : [...s.upper, ...s.lower.slice().reverse()],
          type: 'scatter',
          mode: 'lines',
          line: { color: 'transparent', width: 0, shape: 'hvh' },
          fill: 'toself',
          fillcolor: source.color + '26', // 15% opacity
          showlegend: false,
          hoverinfo: 'skip',
        });
      }

      // Main flux trace
      allTraces.push({
        x: wave,
        y: flux,
        type: 'scatter',
        mode: 'lines',
        line: { color: source.color, width: 1.5, shape: 'hvh' },
        name: source.label,
        showlegend: false,
        hovertemplate: `${source.label}<br>λ: %{x:.4f} μm<br>${fluxUnit === 'fnu' ? 'fν' : 'fλ'}: %{y:${fluxUnit === 'fnu' ? '.4g' : '.3f'}}<extra></extra>`,
      });
    }

    // Compute x-axis range from all loaded sources (non-NaN wave values).
    // Loop, not Math.min(...spread): the concatenation of every spectrum can
    // reach argument-count limits and throw.
    let xWaveMin = Infinity;
    let xWaveMax = -Infinity;
    for (const s of sources) {
      const d = loadedData.get(s.fitsPath);
      if (!d) continue;
      for (const w of d.wave) {
        if (!isFinite(w)) continue;
        if (w < xWaveMin) xWaveMin = w;
        if (w > xWaveMax) xWaveMax = w;
      }
    }
    const xRange: [number, number] | undefined =
      xWaveMin < xWaveMax ? [xWaveMin, xWaveMax] : undefined;

    return { traces: allTraces, xRange, yRange, yLogRange };
  }, [sources, loadedData, drawn, bin, fluxUnit, fluxScale, logY]);

  const visibleCount = sources.filter(s => s.visible).length;
  const hasPlot = visibleCount > 0;

  // The plot's height (for the flux axis's label) and its tick labels' width
  // (for the left margin), measured.
  const frameRef = React.useRef<HTMLDivElement>(null);
  const [frameHeight, setFrameHeight] = useState(500);
  useEffect(() => {
    const el = frameRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setFrameHeight(el.clientHeight));
    ro.observe(el);
    return () => ro.disconnect();
  }, [hasPlot]);
  const tickWidth = useTickWidths(frameRef, loadedData.size > 0);
  const marginL = Math.max(48, tickWidth.y + TICK_GAP + AXIS_BUTTON + 4);

  // Everything that moves with the slider, the zoom or the theme: emission
  // lines, the rest-frame overlay axis, and the layout.
  const { traces, layout } = useMemo(() => {
    const plotColors = getPlotColors();
    const { xRange, yRange, yLogRange } = base;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const overlayTraces: any[] = [];

    // Emission lines — z = 0 is a valid rest frame; no redshift gate, or the
    // toggle silently does nothing for objects without a catalog redshift.
    // Drawn on the hidden overlay yaxis2 so they never affect autoscaling.
    if (showEmissionLines && xRange) {
      overlayTraces.push(...buildEmissionLineTraces(redshift, xRange[0], xRange[1], {
        yaxis: 'y2',
        grating: grating ?? undefined,
      }));
    }

    // Current observed view for rest-frame axis ticks: user zoom if set,
    // otherwise the full data range (null = full-range convention).
    const effRange = observedRange ?? xRange;

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const plotLayout: any = {
      autosize: true,
      margin: { ...MARGIN, l: marginL },
      shapes: [panelFrame('x', 'y', plotColors)],
      paper_bgcolor: plotColors.paper,
      plot_bgcolor: plotColors.bg,
      font: { color: plotColors.text, size: 12 },
      hovermode: 'x unified',
      legend: { uirevision: 'constant' },
      xaxis: {
        title: { text: 'Observed wavelength (μm)', standoff: 10 },
        gridcolor: plotColors.grid,
        zerolinecolor: plotColors.grid,
        ...axisTicks(plotColors),
        tickfont: { color: plotColors.text },
        ...(xRange && { range: xRange }),
      },
      yaxis: {
        // its title is drawn by FluxAxisMenu, a button over the plot
        gridcolor: plotColors.grid,
        zerolinecolor: plotColors.grid,
        ...axisTicks(plotColors),
        tickfont: { color: plotColors.text },
        ...(logY
          ? { ...logAxis(plotColors), ...(yLogRange && { range: yLogRange }) }
          : { type: 'linear', range: yRange }),
      },
      // Emission line overlay axis (hidden, fixed 0-1)
      yaxis2: buildEmissionLineOverlayAxis('y'),
    };

    // Rest-frame axis overlay — always present once data is loaded (labels
    // observed-frame Å at z = 0). Shared builder, see buildRestFrameAxis.
    if (effRange) {
      plotLayout.xaxis2 = buildRestFrameAxis({
        redshift,
        obsMin: effRange[0],
        obsMax: effRange[1],
        colors: plotColors,
      });
      overlayTraces.push(buildRestFrameAxisActivationTrace(effRange[0], 'x2', 'y2'));
    }

    return {
      traces: overlayTraces.length > 0 ? [...base.traces, ...overlayTraces] : base.traces,
      layout: plotLayout,
    };
    // resolvedTheme is a real dependency: getPlotColors() reads CSS variables
    // that change with the theme class on <html>.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [base, fluxUnit, logY, marginL, showEmissionLines, redshift, grating, observedRange, resolvedTheme]);


  if (visibleCount === 0) {
    return (
      <div className="flex items-center justify-center h-[200px] bg-card border border-border rounded-lg text-text-secondary">
        No spectra selected. Check targets in the table above to compare.
      </div>
    );
  }

  return (
    <FullscreenPlot label="Spectrum comparison">
      {(fullscreen, fullscreenButton) => <>
      {/* Controls bar */}
      <div className="relative flex shrink-0 flex-wrap items-center gap-2 pl-4 pr-2 py-1.5 border-b border-border bg-surface-2">
        <ToggleChip label="Line markers" pressed={showEmissionLines} onChange={setShowEmissionLines} />
        <BinMenu value={bin} onChange={setBin} />
        {showEmissionLines && <RedshiftSliderControl redshift={redshift} onChange={setRedshift} />}
        <div className="ml-auto flex items-center gap-0.5">
          <ToolButton title="Zoom" active={view.dragmode !== 'pan'} onClick={() => view.setDragmode('zoom')}><ZoomIn size={15} /></ToolButton>
          <ToolButton title="Pan" active={view.dragmode === 'pan'} onClick={() => view.setDragmode('pan')}><Move size={15} /></ToolButton>
          <ToolButton title="Reset axes" onClick={view.reset}><Home size={15} /></ToolButton>
          {inToolbar(fullscreenButton)}
        </div>
      </div>

      {/* Plot */}
      <div ref={frameRef} className={fullscreen ? 'relative min-h-[300px] flex-1' : 'relative h-[500px]'}>
        {loading && (
          <div className="absolute inset-0 flex items-center justify-center bg-card/80 z-10 rounded-lg">
            <div className="flex items-center gap-2">
              <Loader2 className="w-5 h-5 animate-spin text-primary" />
              {loadingProgress && loadingProgress.total > 1 && (
                <span className="text-sm text-text-secondary">
                  Loading spectra ({loadingProgress.loaded}/{loadingProgress.total})
                </span>
              )}
            </div>
          </div>
        )}
        <Plot
          data={traces}
          layout={layout}
          config={PLOT_CONFIG}
          view={view}
          className="absolute inset-0"
        />
        <FluxAxisMenu
          label={fluxAxisLabel(fluxUnit, fluxExponent)}
          left={marginL - tickWidth.y - TICK_GAP - AXIS_BUTTON - 1}
          top={MARGIN.t}
          height={Math.max(0, frameHeight - MARGIN.t - MARGIN.b)}
          fluxUnit={fluxUnit}
          onFluxUnit={setFluxUnit}
          log={logY}
          onLog={setLogY}
        />
      </div>
      </>}
    </FullscreenPlot>
  );
};
