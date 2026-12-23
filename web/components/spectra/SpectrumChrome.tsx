'use client';

/**
 * The single-spectrum plot's controls that sit on the figure itself rather
 * than in its toolbar: the 1-D flux axis's label, which opens the axis's
 * settings (unit, linear/log, auto/full range), and the S/N scale bar at the
 * 2-D panel's edge, which sets the 2-D image's (and an IFU cube image's)
 * range and colormap. Plus the toolbar's pieces: icon buttons, the fits menu
 * and the binning. Positions come from SpectrumPlot, in pixels over the plot.
 */

import React, { useEffect, useRef, useState } from 'react';
import { ChevronDown } from 'lucide-react';
import type { Colorscale2D, FluxUnit } from '@/lib/types';
import { COLORSCALE_2D_OPTIONS } from '@/lib/types';
import { COLORSCALE_STOPS } from '@/lib/utils/colorscale2d';
import { BIN_SIZES, type BinSize } from './binning';

/** Tick marks plus their labels' pad, px (axisTicks in plotting-utils). */
export const TICK_GAP = 5 + 3;
/** The flux axis's label button, px wide. */
export const AXIS_BUTTON = 22;

/**
 * The widest tick label of the plot's y and y2 axes, px, measured after
 * every redraw (zoom and unit change the labels): what the plot's left
 * margin and the flux axis's label are placed by.
 */
export function useTickWidths(frameRef: React.RefObject<HTMLElement | null>, active: boolean) {
  const [widths, setWidths] = useState<{ y: number; y2: number }>({ y: 24, y2: 18 });
  useEffect(() => {
    const frame = frameRef.current;
    if (!frame || !active) return;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    let gd: any = null;
    let timer = 0;
    const widest = (sel: string) => {
      let w = 0;
      frame.querySelectorAll<SVGTextElement>(sel).forEach((t) => { w = Math.max(w, t.getBBox().width); });
      return Math.ceil(w);
    };
    const measure = () => {
      const y = widest('g.ytick text');
      const y2 = widest('g.y2tick text');
      if (y === 0 && y2 === 0) return;
      setWidths((o) => (Math.abs(o.y - y) > 1 || Math.abs(o.y2 - y2) > 1 ? { y, y2 } : o));
    };
    const attach = () => {
      gd = frame.querySelector('.js-plotly-plot');
      if (!gd?.on) { timer = window.setTimeout(attach, 200); return; }
      gd.on('plotly_afterplot', measure);
      measure();
    };
    attach();
    return () => { window.clearTimeout(timer); gd?.removeListener?.('plotly_afterplot', measure); };
  }, [frameRef, active]);
  return widths;
}

/** FullscreenPlot's toggle, restyled to sit in a toolbar's button group. */
export function inToolbar(button: React.ReactNode) {
  return React.isValidElement<{ className?: string }>(button)
    ? React.cloneElement(button, { className: 'inline-flex h-7 w-7 items-center justify-center rounded text-text-secondary transition-colors hover:bg-card-hover hover:text-text-primary' })
    : button;
}

export /** The slit tool's icon: a bar, as the slit is drawn on the image. */
const SlitIcon = () => (
  <svg width={14} height={14} viewBox="0 0 14 14" aria-hidden>
    <rect x={5.4} y={-0.5} width={3.2} height={15} rx={0.6} transform="rotate(40 7 7)" fill="none" stroke="currentColor" strokeWidth={1.4} />
  </svg>
);

/** Close a popover on a press outside `ref` or on Escape. */
function useDismiss(open: boolean, close: () => void, ref: React.RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { if (!ref.current?.contains(e.target as Node)) close(); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
    document.addEventListener('pointerdown', onDown, true);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('pointerdown', onDown, true);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open, close, ref]);
}

function Segmented<T extends string>({ value, options, onChange, label }: {
  value: T;
  options: Array<[T, string]>;
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="flex overflow-hidden rounded border border-border dark:border-border-strong">
      {options.map(([v, text]) => (
        <button
          key={v}
          type="button"
          role="radio"
          aria-checked={value === v}
          onClick={() => onChange(v)}
          className={`flex-1 px-2.5 py-0.5 text-xs transition-colors ${value === v
            ? 'bg-primary text-on-primary'
            : 'bg-card text-text-secondary hover:bg-card-hover'}`}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

/** The 1-D panel's y-axis title, drawn as a button that opens the axis's settings. */
export function FluxAxisMenu({ label, left, top, height, fluxUnit, onFluxUnit, log, onLog, auto, onAuto }: {
  label: string;
  /** px from the plot's left: just outside the tick labels */
  left: number;
  /** the 1-D panel's extent, px from the plot's top */
  top: number;
  height: number;
  fluxUnit: FluxUnit;
  onFluxUnit: (u: FluxUnit) => void;
  log: boolean;
  onLog: (log: boolean) => void;
  /** the Range row (Auto-y / full), when the plot has one */
  auto?: boolean;
  onAuto?: (auto: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useDismiss(open, () => setOpen(false), ref);
  return (
    <div ref={ref} className="absolute z-10" style={{ position: 'absolute', zIndex: 10, left, top, height, width: 22 }}>
      <button
        type="button"
        aria-label="Flux axis"
        aria-expanded={open}
        title="Flux axis"
        onClick={() => setOpen((o) => !o)}
        className={`flex h-full w-full items-center justify-center rounded text-[13px] text-text-primary hover:bg-card-hover ${open ? 'bg-card-hover' : ''}`}
      >
        <span className="inline-flex items-center gap-1 whitespace-nowrap" style={{ writingMode: 'vertical-rl', transform: 'rotate(180deg)' }}>
          {label}
          <ChevronDown size={12} className="rotate-90 text-text-secondary" />
        </span>
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Flux axis settings"
          style={{ position: 'absolute', zIndex: 20, left: '100%', top: '50%' }}
          className="absolute left-full top-1/2 z-20 ml-1 flex w-36 -translate-y-1/2 flex-col gap-1.5 rounded-md border border-border bg-card p-2 shadow-md"
        >
          <Segmented label="Unit" value={fluxUnit} onChange={onFluxUnit} options={[['fnu', 'fν'], ['flambda', 'fλ']]} />
          <Segmented label="Scale" value={log ? 'log' : 'linear'} onChange={(v) => onLog(v === 'log')} options={[['linear', 'Linear'], ['log', 'Log']]} />
          {onAuto && (
            <Segmented label="Range" value={auto ? 'auto' : 'full'} onChange={(v) => onAuto(v === 'auto')} options={[['auto', 'Auto'], ['full', 'Full']]} />
          )}
        </div>
      )}
    </div>
  );
}

const gradient = (name: Colorscale2D) =>
  `linear-gradient(to top, ${COLORSCALE_STOPS[name].map(([t, c]) => `${c} ${(t * 100).toFixed(1)}%`).join(', ')})`;

const roundHalf = (v: number) => Math.round(v * 2) / 2;

/**
 * The S/N scale of the 2-D image (and an IFU cube image), as a colorbar at
 * the 2-D panel's edge: drag its top or bottom end for the maximum or
 * minimum, its middle to shift both; double-click resets; a click opens the
 * colormap and exact values.
 */
export function ScaleBar({ left, top, height, min, max, colorscale, onRange, onColorscale, onReset, popoverSide = 'left' }: {
  left: number;
  top: number;
  height: number;
  min: number;
  max: number;
  colorscale: Colorscale2D;
  onRange: (min: number, max: number) => void;
  onColorscale: (c: Colorscale2D) => void;
  onReset: () => void;
  popoverSide?: 'left' | 'right';
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useDismiss(open, () => setOpen(false), ref);
  const drag = useRef<{ y: number; min: number; max: number; part: 'min' | 'max' | 'both'; moved: boolean } | null>(null);
  const END = Math.min(10, height / 4);

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    const r = e.currentTarget.getBoundingClientRect();
    const y = e.clientY - r.top;
    drag.current = { y: e.clientY, min, max, part: y < END ? 'max' : y > r.height - END ? 'min' : 'both', moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
    setActive(true);
  };
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    const dy = d.y - e.clientY;
    if (Math.abs(dy) > 2) d.moved = true;
    if (!d.moved) return;
    // dragging the bar's full height moves an end by its current span
    const dv = roundHalf((dy / height) * Math.max(1, d.max - d.min));
    if (d.part === 'max') onRange(d.min, Math.max(d.min + 0.5, d.max + dv));
    else if (d.part === 'min') onRange(Math.min(d.max - 0.5, d.min + dv), d.max);
    else onRange(d.min + dv, d.max + dv);
  };
  const onPointerUp = () => {
    const d = drag.current;
    drag.current = null;
    setActive(false);
    if (d && !d.moved) setOpen((o) => !o);
  };

  return (
    <div ref={ref} className="absolute z-10" style={{ position: 'absolute', zIndex: 10, left, top, height, width: 8 }}>
      <div
        role="slider"
        aria-label="2-D scale (S/N)"
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={max}
        aria-valuetext={`S/N ${min} to ${max}`}
        tabIndex={0}
        title="S/N scale"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onDoubleClick={() => { setOpen(false); onReset(); }}
        onMouseEnter={() => setActive(true)}
        onMouseLeave={() => { if (!drag.current) setActive(false); }}
        className="h-full w-full cursor-ns-resize rounded-sm ring-1 ring-border"
        style={{ background: gradient(colorscale), touchAction: 'none' }}
      />
      {active && !open && (
        <div
          className={`pointer-events-none absolute inset-y-0 flex flex-col justify-between font-mono text-[10px] leading-none text-text-secondary ${popoverSide === 'left' ? 'right-full mr-1 items-end' : 'left-full ml-1 items-start'}`}
        >
          <span className="rounded bg-card/90 px-0.5">{max}</span>
          <span className="rounded bg-card/90 px-0.5">S/N</span>
          <span className="rounded bg-card/90 px-0.5">{min}</span>
        </div>
      )}
      {open && (
        <div
          role="dialog"
          aria-label="2-D scale settings"
          style={{ position: 'absolute', zIndex: 20, top: 0, ...(popoverSide === 'left' ? { right: '100%' } : { left: '100%' }) }}
          className={`absolute top-0 z-20 flex w-44 flex-col gap-2 rounded-md border border-border bg-card p-2 text-xs shadow-md ${popoverSide === 'left' ? 'right-full mr-1.5' : 'left-full ml-1.5'}`}
        >
          <div className="flex items-center gap-1 text-text-secondary">
            <span>S/N</span>
            <input
              type="number" step={1} value={min} aria-label="S/N minimum"
              onChange={(e) => { const v = parseFloat(e.target.value); if (Number.isFinite(v)) onRange(v, max); }}
              className="w-12 rounded border border-border-strong bg-card px-1 py-0.5 text-text-primary"
            />
            <span>–</span>
            <input
              type="number" step={1} value={max} aria-label="S/N maximum"
              onChange={(e) => { const v = parseFloat(e.target.value); if (Number.isFinite(v)) onRange(min, v); }}
              className="w-12 rounded border border-border-strong bg-card px-1 py-0.5 text-text-primary"
            />
          </div>
          <div className="grid grid-cols-3 gap-1" role="radiogroup" aria-label="Colormap">
            {COLORSCALE_2D_OPTIONS.map((name) => (
              <button
                key={name}
                type="button"
                role="radio"
                aria-checked={colorscale === name}
                title={name}
                onClick={() => onColorscale(name)}
                className={`h-4 rounded-sm ${colorscale === name ? 'ring-2 ring-primary ring-offset-1 ring-offset-card' : 'ring-1 ring-border'}`}
                style={{ background: gradient(name).replace('to top', 'to right') }}
              />
            ))}
          </div>
          <button type="button" onClick={onReset} className="self-start text-text-secondary hover:text-text-primary hover:underline">
            Reset
          </button>
        </div>
      )}
    </div>
  );
}

/** A square icon button of the plot toolbar. */
export function ToolButton({ title, active, disabled, onClick, children }: {
  title: string;
  active?: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      title={title}
      aria-label={title}
      aria-pressed={active}
      disabled={disabled}
      onClick={onClick}
      className={`inline-flex h-7 w-7 items-center justify-center rounded transition-colors disabled:pointer-events-none disabled:opacity-40 ${active
        ? 'bg-primary/10 text-primary'
        : 'text-text-secondary hover:bg-card-hover hover:text-text-primary'}`}
    >
      {children}
    </button>
  );
}

/** A toggle with a text label, pressed when on. */
export function ToggleChip({ label, pressed, onChange, title }: {
  label: string;
  pressed: boolean;
  onChange: (on: boolean) => void;
  title?: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      title={title}
      onClick={() => onChange(!pressed)}
      className={`rounded-full border px-2.5 py-0.5 text-xs transition-colors ${pressed
        ? 'border-primary bg-primary/10 text-primary'
        : 'border-border text-text-secondary hover:bg-card-hover hover:text-text-primary dark:border-border-strong'}`}
    >
      {label}
    </button>
  );
}

/** The 1-D spectrum's binning: a chip that reads the bin size while one is on. */
export function BinMenu({ value, onChange }: { value: BinSize; onChange: (size: BinSize) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useDismiss(open, () => setOpen(false), ref);
  return (
    <div ref={ref} className="relative flex" style={{ position: 'relative' }}>
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen((o) => !o)}
        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs transition-colors ${value > 1
          ? 'border-primary bg-primary/10 text-primary'
          : 'border-border text-text-secondary hover:bg-card-hover hover:text-text-primary dark:border-border-strong'}`}
      >
        Bin{value > 1 ? ` · ${value} px` : ''}
        <ChevronDown size={12} />
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Binning"
          style={{ position: 'absolute', zIndex: 30, left: 0, top: '100%' }}
          className="absolute left-0 top-full z-30 mt-1 w-52 rounded-md border border-border bg-card p-2 shadow-md"
        >
          <Segmented
            label="Pixels per bin"
            value={String(value)}
            onChange={(v) => onChange(Number(v) as BinSize)}
            options={BIN_SIZES.map((n) => [String(n), n === 1 ? 'Off' : String(n)])}
          />
        </div>
      )}
    </div>
  );
}

export interface FitItem {
  label: string;
  on: boolean;
  onChange: (on: boolean) => void;
  /** why the fit can't be shown; the item is disabled */
  unavailable?: string;
  /** a note after the label (loading, stale) */
  note?: string;
}

/** The model overlays, one menu: each a checkable item, unavailable ones say why. */
export function FitsMenu({ items }: { items: FitItem[] }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useDismiss(open, () => setOpen(false), ref);
  const count = items.filter((i) => i.on && !i.unavailable).length;
  const stale = items.some((i) => i.on && i.note === 'stale');
  return (
    <div ref={ref} className="relative flex" style={{ position: 'relative' }}>
      <button
        type="button"
        aria-expanded={open}
        aria-haspopup="menu"
        onClick={() => setOpen((o) => !o)}
        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs transition-colors ${count > 0
          ? 'border-primary bg-primary/10 text-primary'
          : 'border-border text-text-secondary hover:bg-card-hover hover:text-text-primary dark:border-border-strong'}`}
      >
        Fits{count > 0 ? ` · ${count}` : ''}
        {stale && <span className="h-1.5 w-1.5 rounded-full bg-amber-500" title="A shown fit is stale" />}
        <ChevronDown size={12} />
      </button>
      {open && (
        <div role="menu" style={{ position: 'absolute', zIndex: 30, left: 0, top: '100%' }} className="absolute left-0 top-full z-30 mt-1 flex min-w-44 flex-col rounded-md border border-border bg-card py-1 text-xs shadow-md">
          {items.map((item) => (
            <button
              key={item.label}
              type="button"
              role="menuitemcheckbox"
              aria-checked={item.on && !item.unavailable}
              disabled={Boolean(item.unavailable)}
              title={item.unavailable}
              onClick={() => item.onChange(!item.on)}
              className="flex items-center gap-2 px-2.5 py-1 text-left hover:bg-card-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span className={`h-3 w-3 shrink-0 rounded-sm border ${item.on && !item.unavailable ? 'border-primary bg-primary' : 'border-border-strong'}`} />
              <span className="text-text-primary">{item.label}</span>
              {item.unavailable && <span className="ml-auto text-text-tertiary">none</span>}
              {!item.unavailable && item.note && (
                <span className={`ml-auto ${item.note === 'stale' ? 'text-amber-600 dark:text-amber-400' : 'text-text-tertiary'}`}>{item.note}</span>
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
