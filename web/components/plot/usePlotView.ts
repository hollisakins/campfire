'use client';

import { useCallback, useMemo, useState } from 'react';

/**
 * React-owned zoom state for a Plotly figure.
 *
 * Plotly's own bookkeeping can't be trusted across re-renders of a figure
 * whose layout changes:
 * - it mutates the layout object it is handed (a user zoom is written into
 *   `layout.xaxis.range`), which defeats `uirevision` when that object is a
 *   memoized one: the zoom then survives or resets depending on which memo
 *   happened to rebuild;
 * - double-click and "Reset axes" return to the ranges of the *first* draw
 *   (`_rangeInitial`), never updated by `Plotly.react`, so after a flux-unit
 *   switch or a model toggle they reset to a range that no longer applies.
 *
 * So the view lives here instead. The layout a component builds always
 * describes the *home* view; ranges the user sets are captured from relayout
 * events and overlaid on a fresh copy of that layout (`applyPlotView`), and a
 * reset just forgets them. Axes carry no `uirevision`: what is passed is what
 * is drawn. `ResizablePlot` does the wiring when given a `view`.
 */

/** A user-set range, or 'auto' for a user-requested autorange. */
export type AxisView = [number, number] | 'auto';

export interface PlotViewState {
  /** By layout axis name ('xaxis', 'yaxis2', …). Absent = home. */
  axes: Record<string, AxisView>;
  /** Modebar choices, which a re-render would otherwise revert. */
  dragmode?: string | false;
  hovermode?: string | false;
}

export interface PlotView extends PlotViewState {
  /** Record what a relayout event changed, read from Plotly's live layout. */
  capture: (event: Record<string, unknown>, liveLayout: Record<string, unknown> | undefined) => void;
  /** Back to the home view on every axis. */
  reset: () => void;
  /** Box zoom, pan or no drag, from the app's own toolbar (the modebar's buttons arrive through `capture`). */
  setDragmode: (mode: 'zoom' | 'pan' | false) => void;
}

const AXIS_RANGE_KEY = /^([xy]axis\d*)\.(?:range(?:\[[01]\])?|autorange)$/;

const EMPTY: PlotViewState = { axes: {} };

/**
 * The view after a relayout event. The event names the axes that changed (in
 * several shapes: `xaxis.range[0]`, `xaxis.range`, `xaxis.autorange`, one end
 * only when an axis end is dragged); their new ranges are read from the
 * layout Plotly has just written them into, so every shape is handled alike.
 */
export function captureRelayout(
  view: PlotViewState,
  event: Record<string, unknown>,
  liveLayout: Record<string, unknown> | undefined,
): PlotViewState {
  let next = view;
  const edit = () => (next === view ? (next = { ...view, axes: { ...view.axes } }) : next);
  const seen = new Set<string>();
  for (const key of Object.keys(event)) {
    const axis = AXIS_RANGE_KEY.exec(key)?.[1];
    if (!axis || seen.has(axis)) continue;
    seen.add(axis);
    const live = liveLayout?.[axis] as { range?: unknown; autorange?: unknown } | undefined;
    const range = live?.range;
    if (live?.autorange === true) {
      edit().axes[axis] = 'auto';
    } else if (Array.isArray(range) && typeof range[0] === 'number' && typeof range[1] === 'number') {
      edit().axes[axis] = [range[0], range[1]];
    }
  }
  if (typeof event.dragmode === 'string') edit().dragmode = event.dragmode;
  if (typeof event.hovermode === 'string' || event.hovermode === false) edit().hovermode = event.hovermode;
  return next;
}

/** A fresh deep copy of `layout` with the user's view overlaid. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function applyPlotView<L extends Record<string, any>>(layout: L, view?: PlotViewState): L {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const out: Record<string, any> = structuredClone(layout);
  if (!view) return out as L;
  for (const [axis, range] of Object.entries(view.axes)) {
    if (!out[axis]) continue;
    if (range === 'auto') {
      delete out[axis].range;
      out[axis].autorange = true;
    } else {
      out[axis].range = [...range];
      out[axis].autorange = false;
    }
  }
  if (view.dragmode !== undefined) out.dragmode = view.dragmode;
  if (view.hovermode !== undefined) out.hovermode = view.hovermode;
  return out as L;
}

/**
 * @param resetKeys Per-axis keys ('yaxis': `${fluxUnit}`); when one changes,
 *   the user's range on that axis is dropped (its coordinate changed meaning).
 *   The key '*' drops every axis.
 */
export function usePlotView(resetKeys: Record<string, string> = {}): PlotView {
  const [state, setState] = useState<{ view: PlotViewState; keys: Record<string, string> }>(
    { view: EMPTY, keys: resetKeys },
  );

  // Derive-and-store during render, so a stale range is never drawn even once.
  let view = state.view;
  const changed = Object.keys({ ...state.keys, ...resetKeys }).filter(k => state.keys[k] !== resetKeys[k]);
  if (changed.length > 0) {
    const axes = changed.includes('*')
      ? {}
      : Object.fromEntries(Object.entries(view.axes).filter(([axis]) => !changed.includes(axis)));
    view = { ...view, axes };
    setState({ view, keys: resetKeys });
  }

  const capture = useCallback<PlotView['capture']>((event, liveLayout) => {
    setState(s => {
      const next = captureRelayout(s.view, event, liveLayout);
      return next === s.view ? s : { ...s, view: next };
    });
  }, []);
  const reset = useCallback(() => {
    setState(s => (Object.keys(s.view.axes).length === 0 ? s : { ...s, view: { ...s.view, axes: {} } }));
  }, []);

  const setDragmode = useCallback((dragmode: 'zoom' | 'pan' | false) => {
    setState(s => (s.view.dragmode === dragmode ? s : { ...s, view: { ...s.view, dragmode } }));
  }, []);

  return useMemo(() => ({ ...view, capture, reset, setDragmode }), [view, capture, reset, setDragmode]);
}
