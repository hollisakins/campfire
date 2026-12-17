'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronRight, ImageIcon, Loader2 } from 'lucide-react';
import { ResizablePlot } from '@/components/plot/FullscreenPlot';
import { usePlotView } from '@/components/plot/usePlotView';
import { fetchJson } from '@/lib/fetch-json';
import { imagingInstrumentColor } from '@/lib/imaging-instruments';
import {
  axisTicks, depthExtent, depthHeatmap, exposureTicks, formatExposure, offsetToSky, readDepthMeta,
  regionRing, secondsAt, sexagesimal, skyToOffset, unpackSeconds,
  type DepthImage, type FieldRegion, type InstrumentFootprint,
} from '@/lib/expmap-depth';

export interface CoverageInstrument {
  /** The instrument token (`nircam`, `acswfc`, ...). */
  id: string;
  label: string;
  /** Its filters, in display order. */
  filters: string[];
}

interface CoveragePanelProps {
  field: string;
  /** The release being browsed, or null on the live field. */
  tag: string | null;
  instruments: CoverageInstrument[];
  /** Each instrument's coverage outline, by token (may lack some). */
  footprints: Record<string, InstrumentFootprint>;
  regions: FieldRegion[];
  /** The field's center [ra, dec], the frame until an exposure map loads. */
  center: [number, number] | null;
}

// The well stays dark in both app themes, like the map surface; the rail sits
// on a slightly lighter dark so the selected filter reads as joined to it.
const WELL = '#0d0b12';
const REGION_COLOR = '#e6e1f0';
const MONO = 'JetBrains Mono, ui-monospace, monospace';
const SANS = 'Inter, system-ui, sans-serif';
// magma from its first clearly visible step, so the shallowest exposure still
// stands off the well
const SCALE: [number, string][] = [[0, '#3b0f70'], [0.125, '#641a80'], [0.25, '#8c2981'], [0.375, '#b73779'], [0.5, '#de4968'], [0.625, '#f7705c'], [0.75, '#fe9f6d'], [0.875, '#fecf92'], [1, '#fcfdbf']];

type Layer =
  | { kind: 'depth'; image: DepthImage; range: [number, number] }
  | { kind: 'figure'; url: string }
  | { kind: 'missing' };

async function loadLayer(field: string, tag: string | null, instrument: string, filter: string): Promise<Layer> {
  const q = new URLSearchParams({ field, instrument, filter });
  if (tag) q.set('tag', tag);
  // the delivery front's copy when there is one, else the bytes from the route
  let url: string | null = null;
  try {
    url = (await fetchJson<{ url: string | null }>(`/api/imaging/expmap?${q.toString()}&resolve=1`)).url;
  } catch { /* a missing map answers below */ }
  let res = url ? await fetch(url).catch(() => null) : null;
  if (!res || !res.ok) res = await fetch(`/api/imaging/expmap?${q.toString()}`);
  if (res.status === 404) return { kind: 'missing' };
  if (!res.ok) throw new Error(`exposure map: ${res.status}`);
  const bytes = new Uint8Array(await res.arrayBuffer());
  const blob = new Blob([bytes], { type: 'image/png' });
  const meta = readDepthMeta(bytes);
  // a figure from before the pipeline wrote the map itself: shown as it is
  if (!meta) return { kind: 'figure', url: URL.createObjectURL(blob) };
  const bitmap = await createImageBitmap(blob, { colorSpaceConversion: 'none', premultiplyAlpha: 'none' });
  const canvas = document.createElement('canvas');
  canvas.width = bitmap.width; canvas.height = bitmap.height;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('exposure map: no canvas');
  ctx.drawImage(bitmap, 0, 0);
  const seconds = unpackSeconds(ctx.getImageData(0, 0, bitmap.width, bitmap.height).data, bitmap.width, bitmap.height);
  let lo = Infinity, hi = 0;
  for (let i = 0; i < seconds.length; i++) { const v = seconds[i]; if (v > 0) { if (v < lo) lo = v; if (v > hi) hi = v; } }
  if (hi === 0) return { kind: 'missing' };
  return { kind: 'depth', image: { meta, width: bitmap.width, height: bitmap.height, seconds }, range: [lo, Math.max(hi, lo * 1.5)] };
}

function ringTraces(rings: [number, number][][], color: string, width: number, dash?: string) {
  const x: (number | null)[] = [], y: (number | null)[] = [];
  for (const ring of rings) {
    for (const [px, py] of ring) { x.push(px); y.push(py); }
    if (ring.length > 0) { x.push(ring[0][0]); y.push(ring[0][1]); }   // closed, whether or not it was stored so
    x.push(null); y.push(null);
  }
  const base = { type: 'scatter' as const, mode: 'lines' as const, x, y, hoverinfo: 'skip' as const, showlegend: false };
  // a dark line under the coloured one keeps it readable over a bright map
  return [{ ...base, line: { color: WELL, width: width + 2.5 }, opacity: 0.8 }, { ...base, line: { color, width, dash: dash ?? 'solid' } }];
}

const PLOT_CONFIG = { displayModeBar: false, scrollZoom: true };

type Box = [number, number, number, number];   // xmin, xmax, ymin, ymax (arcsec)

function squareView(box: Box): { x: [number, number]; y: [number, number] } {
  const cx = (box[0] + box[1]) / 2, cy = (box[2] + box[3]) / 2;
  const half = Math.max(box[1] - box[0], box[3] - box[2], 10) / 2 * 1.06;
  return { x: [cx + half, cx - half], y: [cy - half, cy + half] };   // east to the left
}

/**
 * The field-overview coverage panel: an accordion of the field's instruments
 * beside a dark plot well. Opening an instrument lists its filters; the
 * selected filter's exposure map is drawn as depth. The square in an
 * instrument's header shows or hides that instrument's footprint over
 * whatever is drawn, and the field's named regions are a section of their own.
 */
export const CoveragePanel: React.FC<CoveragePanelProps> = ({ field, tag, instruments, footprints, regions, center }) => {
  const first = instruments.find((i) => i.filters.length > 0) ?? null;
  const [open, setOpen] = useState<string | null>(first?.id ?? null);
  const [selected, setSelected] = useState<{ instrument: string; filter: string } | null>(
    first ? { instrument: first.id, filter: first.filters[0] } : null);
  const [hidden, setHidden] = useState<Set<string>>(new Set());          // instruments whose footprint is off
  const [shownRegions, setShownRegions] = useState<Set<string>>(new Set());
  const [highlight, setHighlight] = useState<string | null>(null);
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const railRef = useRef<HTMLDivElement>(null);
  const wellRef = useRef<HTMLDivElement>(null);

  // Keep the selection valid when the field or its instruments change.
  const signature = instruments.map((i) => `${i.id}:${i.filters.join(',')}`).join('|');
  useEffect(() => {
    setSelected((s) => {
      if (s && instruments.some((i) => i.id === s.instrument && i.filters.includes(s.filter))) return s;
      return first ? { instrument: first.id, filter: first.filters[0] } : null;
    });
    setOpen((o) => (o === 'regions' || instruments.some((i) => i.id === o) ? o : first?.id ?? null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);

  const layerQuery = useQuery({
    queryKey: ['expmap-layer', field, tag, selected?.instrument, selected?.filter],
    queryFn: () => loadLayer(field, tag, selected!.instrument, selected!.filter),
    enabled: !!selected,
    staleTime: Infinity,
    retry: 1,
  });
  const layer = layerQuery.data ?? null;
  const depth = layer?.kind === 'depth' ? layer : null;

  // The tangent point everything is drawn about: the exposure maps' own (one
  // per field, kept while another filter loads), else the field's center,
  // else a footprint's first corner.
  const [tangent, setTangent] = useState<{ field: string; crval: [number, number] } | null>(null);
  const crval = depth?.image.meta.crval;
  if (crval && (tangent?.field !== field || tangent.crval[0] !== crval[0] || tangent.crval[1] !== crval[1])) {
    setTangent({ field, crval });
  }
  const anyRing = Object.values(footprints)[0]?.rings[0]?.[0];
  const frame: [number, number] | null = crval ?? (tangent?.field === field ? tangent.crval : null) ?? center ?? anyRing ?? null;
  const frameKey = frame ? `${frame[0]},${frame[1]}` : '';

  const outlines = useMemo(() => {
    if (!frame) return {} as Record<string, [number, number][][]>;
    const out: Record<string, [number, number][][]> = {};
    for (const [inst, fp] of Object.entries(footprints)) out[inst] = fp.rings.map((ring) => ring.map(([ra, dec]) => skyToOffset(ra, dec, frame)));
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [footprints, frameKey]);
  const regionRings = useMemo(
    () => (frame ? regions.map((r) => regionRing(r, frame)) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [regions, frameKey]);

  // The whole field: every footprint and the map drawn. Fixed per frame, so
  // picking another filter of the field does not move the view.
  const home = useMemo(() => {
    const box: Box = [Infinity, -Infinity, Infinity, -Infinity];
    const grow = (x: number, y: number) => { box[0] = Math.min(box[0], x); box[1] = Math.max(box[1], x); box[2] = Math.min(box[2], y); box[3] = Math.max(box[3], y); };
    for (const rings of Object.values(outlines)) for (const ring of rings) for (const [x, y] of ring) grow(x, y);
    if (depth && !Number.isFinite(box[0])) { const e = depthExtent(depth.image); grow(e[0], e[2]); grow(e[1], e[3]); }
    return Number.isFinite(box[0]) ? squareView(box) : null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [outlines, depth ? frameKey : '']);
  // The zoom is React's (usePlotView): the layout below is the home view,
  // and another tangent point starts from it again.
  const view = usePlotView({ '*': frameKey });
  const zx = view.axes.xaxis, zy = view.axes.yaxis;
  const shown = useMemo(() => (home ? {
    x: Array.isArray(zx) ? zx : home.x, y: Array.isArray(zy) ? zy : home.y,
  } : null), [home, zx, zy]);

  const heat = useMemo(() => (depth ? depthHeatmap(depth.image) : null), [depth]);
  const range = useMemo((): [number, number] | null => {
    if (!depth || !selected) return null;
    const shared = footprints[selected.instrument]?.texpRange;
    const [lo, hi] = shared ?? depth.range;
    return [Math.log10(Math.max(lo, 1)), Math.log10(Math.max(hi, lo * 1.5))];
  }, [depth, selected, footprints]);

  const figure = useMemo(() => {
    if (!shown || !frame) return null;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const data: any[] = [];
    if (heat && range) {
      const ticks = exposureTicks(range[0], range[1]);
      data.push({
        type: 'heatmap', z: heat.z, x0: heat.x0, dx: heat.dx, y0: heat.y0, dy: heat.dy,
        zmin: range[0], zmax: range[1], colorscale: SCALE, hoverinfo: 'skip', zsmooth: false,
        colorbar: {
          thickness: 9, len: 0.86, outlinewidth: 0, xpad: 6, ...ticks, ticks: 'outside', ticklen: 3, tickcolor: '#4a4a5a',
          tickfont: { family: MONO, size: 10, color: '#b8aec6' },
          title: { text: 'exposure time', side: 'right', font: { family: SANS, size: 11, color: '#8b8398' } },
        },
      });
    }
    for (const inst of instruments) {
      const rings = outlines[inst.id];
      if (!rings || hidden.has(inst.id)) continue;
      data.push(...ringTraces(rings, imagingInstrumentColor(inst.id), highlight === inst.id ? 3.4 : 2));
    }
    regions.forEach((r, i) => {
      if (!shownRegions.has(r.name)) return;
      data.push(...ringTraces([regionRings[i]], REGION_COLOR, highlight === `region:${r.name}` ? 2.8 : 1.4, 'dash'));
    });

    // Plotly widens one axis to keep the sky's scale equal on both, so the
    // ticks run on past the view asked for.
    const xs = axisTicks(shown.x[0], shown.x[1], frame, 'ra', 1);
    const ys = axisTicks(shown.y[0], shown.y[1], frame, 'dec', 1);
    const width = Math.abs(shown.x[0] - shown.x[1]);
    const bar = [...[1, 2, 5, 10, 30, 60, 120, 300, 600, 1200, 3600]].reverse().find((b) => b <= width * 0.22) ?? 1;
    const bx = Math.max(...shown.x) - width * 0.04, by = Math.min(...shown.y) + (Math.abs(shown.y[1] - shown.y[0])) * 0.045;
    const axis = {
      showgrid: true, gridcolor: 'rgba(74,74,90,.45)', gridwidth: 0.5, zeroline: false, ticks: 'inside' as const, ticklen: 4,
      tickcolor: '#c9c4d6', linecolor: '#5a5070', showline: true, mirror: true, tickmode: 'array' as const,
      tickfont: { family: MONO, size: 10, color: '#b8aec6' },
    };
    const home0 = home ?? shown;
    const layout = {
      paper_bgcolor: WELL, plot_bgcolor: WELL, margin: { l: 78, r: heat ? 8 : 16, t: 10, b: 40 }, dragmode: 'pan' as const, showlegend: false,
      xaxis: { ...axis, ...xs, range: home0.x, title: { text: 'RA', standoff: 6, font: { family: SANS, size: 11, color: '#8b8398' } } },
      yaxis: { ...axis, ...ys, range: home0.y, scaleanchor: 'x' as const, scaleratio: 1, title: { text: 'Dec', standoff: 4, font: { family: SANS, size: 11, color: '#8b8398' } } },
      shapes: [{ type: 'line' as const, x0: bx, x1: bx - bar, y0: by, y1: by, line: { color: REGION_COLOR, width: 2 } }],
      annotations: [{ x: bx - bar / 2, y: by, yshift: 9, text: bar >= 60 ? `${bar / 60}′` : `${bar}″`, showarrow: false, font: { family: MONO, size: 10.5, color: REGION_COLOR } }],
    };
    return { data, layout };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, home, frameKey, heat, range, outlines, regionRings, hidden, shownRegions, highlight, instruments, regions]);

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const gd = wellRef.current?.querySelector('.js-plotly-plot') as any, full = gd?._fullLayout;
    if (!full?.xaxis || !full?.yaxis) return;
    const rect = (gd as HTMLElement).getBoundingClientRect();
    const px = e.clientX - rect.left - full.xaxis._offset, py = e.clientY - rect.top - full.yaxis._offset;
    if (px < 0 || py < 0 || px > full.xaxis._length || py > full.yaxis._length) { setCursor(null); return; }
    setCursor({ x: full.xaxis.p2d(px), y: full.yaxis.p2d(py) });
  };

  const rows = open && open !== 'regions' ? instruments.find((i) => i.id === open)?.filters ?? [] : [];
  const onKeyDown = (e: React.KeyboardEvent) => {
    if ((e.key !== 'ArrowDown' && e.key !== 'ArrowUp') || rows.length === 0 || !open) return;
    e.preventDefault();
    const at = selected?.instrument === open ? rows.indexOf(selected.filter) : -1;
    const next = (Math.max(at, 0) + (at < 0 ? 0 : e.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length;
    setSelected({ instrument: open, filter: rows[next] });
  };
  useEffect(() => {
    railRef.current?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [selected]);

  if (instruments.every((i) => i.filters.length === 0)) {
    return (
      <div className="flex w-full aspect-square items-center justify-center rounded-lg border border-border text-text-tertiary" style={{ background: WELL }}>
        <span className="text-xs">No exposure maps available</span>
      </div>
    );
  }

  const selectedLabel = selected
    ? `${instruments.find((i) => i.id === selected.instrument)?.label ?? selected.instrument} ${selected.filter.toUpperCase()}`
    : '';
  const sky = cursor && frame ? offsetToSky(cursor.x, cursor.y, frame) : null;
  const toggle = (set: Set<string>, key: string) => { const next = new Set(set); if (next.has(key)) next.delete(key); else next.add(key); return next; };

  return (
    <div className="flex w-full rounded-lg overflow-hidden border border-border bg-[#161320]">
      {/* Instruments, each a section; the open one lists its filters */}
      <div
        ref={railRef}
        tabIndex={0}
        onKeyDown={onKeyDown}
        onMouseLeave={() => setHighlight(null)}
        className="w-[128px] flex-none overflow-y-auto outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-primary/40"
      >
        {instruments.map((inst, n) => {
          const isOpen = open === inst.id;
          const hasFootprint = !!outlines[inst.id];
          const on = hasFootprint && !hidden.has(inst.id);
          const color = imagingInstrumentColor(inst.id);
          return (
            <div key={inst.id} className={n > 0 ? 'border-t border-[#332c40]' : ''}>
              <div className="flex items-stretch group" onMouseEnter={() => setHighlight(on ? inst.id : null)}>
                <button
                  type="button"
                  aria-expanded={isOpen}
                  onClick={() => setOpen(isOpen ? null : inst.id)}
                  className={`flex-1 min-w-0 flex items-center gap-1.5 pl-2 pr-1 py-2 text-left text-[12px] font-semibold transition-colors group-hover:bg-[#1d1927] ${isOpen ? 'text-[#f1ecf6]' : 'text-[#b8aec6]'}`}
                >
                  <ChevronRight className={`w-3 h-3 flex-none text-[#6f6880] transition-transform ${isOpen ? 'rotate-90' : ''}`} />
                  <span className="truncate">{inst.label}</span>
                </button>
                {hasFootprint && (
                  <button
                    type="button"
                    aria-pressed={on}
                    aria-label={`${inst.label} footprint`}
                    title="Footprint"
                    onClick={() => setHidden((h) => toggle(h, inst.id))}
                    className="w-7 flex-none grid place-items-center group-hover:bg-[#1d1927]"
                  >
                    <span
                      className="block w-3 h-3 rounded-[3px] border-[1.5px]"
                      style={on ? { borderColor: color, background: color, boxShadow: 'inset 0 0 0 2px #161320' } : { borderColor: '#4b4459' }}
                    />
                  </button>
                )}
              </div>
              {isOpen && (
                <div className="pb-1.5">
                  {inst.filters.map((f) => {
                    const active = selected?.instrument === inst.id && selected.filter === f;
                    return (
                      <button
                        key={f}
                        type="button"
                        aria-pressed={active}
                        data-active={active}
                        onClick={() => setSelected({ instrument: inst.id, filter: f })}
                        className={`w-full text-left font-mono text-[11px] pl-[26px] pr-2 py-1.5 transition-colors ${
                          active ? 'bg-[#0d0b12] text-[#f1ecf6] font-semibold' : 'text-[#8b8398] hover:text-[#b8aec6] hover:bg-[#1d1927]'
                        }`}
                      >
                        {f.toUpperCase()}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
        {regions.length > 0 && (
          <div className="border-t border-[#332c40]">
            <button
              type="button"
              aria-expanded={open === 'regions'}
              onClick={() => setOpen(open === 'regions' ? null : 'regions')}
              className={`w-full flex items-center gap-1.5 pl-2 pr-1 py-2 text-left text-[12px] font-semibold transition-colors hover:bg-[#1d1927] ${open === 'regions' ? 'text-[#f1ecf6]' : 'text-[#b8aec6]'}`}
            >
              <ChevronRight className={`w-3 h-3 flex-none text-[#6f6880] transition-transform ${open === 'regions' ? 'rotate-90' : ''}`} />
              Regions
            </button>
            {open === 'regions' && (
              <div className="pb-1.5">
                {regions.map((r) => {
                  const on = shownRegions.has(r.name);
                  return (
                    <button
                      key={r.name}
                      type="button"
                      aria-pressed={on}
                      onMouseEnter={() => setHighlight(on ? `region:${r.name}` : null)}
                      onClick={() => setShownRegions((s) => toggle(s, r.name))}
                      className={`w-full flex items-center justify-between gap-2 text-left text-[11.5px] pl-[26px] pr-2 py-1.5 transition-colors hover:bg-[#1d1927] ${on ? 'text-[#f1ecf6]' : 'text-[#8b8398] hover:text-[#b8aec6]'}`}
                    >
                      <span className="truncate">{r.name}</span>
                      <span className="w-3 flex-none border-t-[1.5px] border-dashed" style={{ borderColor: on ? REGION_COLOR : '#4b4459' }} />
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Plot well */}
      <div className="flex-1 min-w-0 flex flex-col" style={{ background: WELL }}>
        <div ref={wellRef} className="relative w-full aspect-square" onPointerMove={onPointerMove} onPointerLeave={() => setCursor(null)}>
          {layer?.kind === 'figure' ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={layer.url} alt={`${selectedLabel} exposure map`} className="block w-full h-full object-contain" />
          ) : figure ? (
            <ResizablePlot
              className="absolute inset-0"
              view={view}
              data={figure.data}
              layout={figure.layout}
              config={PLOT_CONFIG}
            />
          ) : null}
          {(layerQuery.isLoading || layer?.kind === 'missing' || layerQuery.isError) && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 text-text-tertiary pointer-events-none">
              {layerQuery.isLoading ? <Loader2 className="w-5 h-5 animate-spin opacity-60" /> : (
                <>
                  <ImageIcon className="w-7 h-7 opacity-40" />
                  <span className="text-xs">{layerQuery.isError ? 'Exposure map could not be loaded' : 'Exposure map not yet deployed for this filter'}</span>
                </>
              )}
            </div>
          )}
        </div>
        {layer?.kind !== 'figure' && (
          <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-3 pb-2.5 pt-1 min-h-[30px] font-mono text-[11px] text-[#8b8398] tabular-nums">
            <span>
              {sky ? (
                <>
                  RA <b className="font-medium text-[#f1ecf6]">{sexagesimal(sky[0], true, 2)}</b>{' '}
                  Dec <b className="font-medium text-[#f1ecf6]">{sexagesimal(sky[1], false, 1)}</b>
                  {depth && cursor && (
                    <>{'  '}{selectedLabel} <b className="font-medium text-[#f1ecf6]">{formatExposure(secondsAt(depth.image, cursor.x, cursor.y))}</b></>
                  )}
                </>
              ) : selectedLabel}
            </span>
            <button
              type="button"
              onClick={view.reset}
              className="font-sans text-[11px] font-medium rounded-md border border-[#332c40] px-2 py-0.5 hover:text-[#f1ecf6] hover:border-[#5a5070] transition-colors"
            >
              Reset view
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
