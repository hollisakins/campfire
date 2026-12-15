'use client';

import { useCallback, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Maximize2, Minimize2 } from 'lucide-react';
import type { PlotParams } from 'react-plotly.js';
import { LazyPlot } from './LazyPlot';
import { applyPlotView, type PlotView } from './usePlotView';

/** A non-modal inline dialog promoted to the browser's top layer on demand.
 * Keeping the same DOM tree preserves Plotly's zoom and the controls' state.
 * showModal supplies focus containment and makes the page behind it inert. */
export function FullscreenPlot({
  label,
  className = '',
  children,
}: {
  label: string;
  className?: string;
  children: (fullscreen: boolean, fullscreenButton: ReactNode) => ReactNode;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const [fullscreen, setFullscreen] = useState(false);

  useLayoutEffect(() => {
    const dialog = dialogRef.current!;
    if (!fullscreen) {
      if (!dialog.open) {
        dialog.show();
        toggleRef.current?.focus({ preventScroll: true });
      }
      return;
    }

    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialog.close();
    dialog.showModal();
    toggleRef.current?.focus({ preventScroll: true });
    return () => {
      dialog.close();
      document.body.style.overflow = overflow;
    };
  }, [fullscreen]);

  return (
    <dialog
      ref={dialogRef}
      open
      aria-label={label}
      aria-modal={fullscreen || undefined}
      role={fullscreen ? 'dialog' : 'region'}
      onCancel={(event) => {
        event.preventDefault();
        setFullscreen(false);
      }}
      onKeyDown={(event) => {
        // Don't let Escape also dismiss an enclosing inspection overlay.
        if (fullscreen && event.key === 'Escape') event.stopPropagation();
      }}
      className={`m-0 max-w-none max-h-none p-0 text-text-primary bg-card ${fullscreen
        ? 'fixed inset-0 flex h-[100dvh] w-screen flex-col overflow-auto border-0'
        : `static block w-full border-0 ${className}`}`}
    >
      {children(fullscreen,
        <button
          ref={toggleRef}
          type="button"
          onClick={() => setFullscreen(value => !value)}
          aria-expanded={fullscreen}
          aria-label={fullscreen ? 'Exit full screen' : 'Full screen'}
          title={fullscreen ? 'Exit full screen (Esc)' : 'View plot full screen'}
          className="absolute right-3 top-2 inline-flex items-center justify-center rounded p-1.5 text-text-secondary hover:bg-card-hover hover:text-text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
        >
          {fullscreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
        </button>
      )}
    </dialog>
  );
}

// Plotly's own "home" icon, for the reset button that replaces its built-in one.
const HOME_ICON = {
  width: 928.6,
  height: 1000,
  path: 'm786 296v-267q0-15-11-26t-25-10h-214v214h-143v-214h-214q-15 0-25 10t-11 26v267q0 1 0 2t0 2l321 264 321-264q1-1 1-4z m124 39l-34-41q-5-5-12-6h-2q-7 0-12 3l-386 322-386-322q-7-4-13-4-7 2-12 7l-35 41q-4 5-3 13t6 12l401 334q18 15 42 15t43-15l136-114v109q0 8 5 13t13 5h107q8 0 13-5t5-13v-227l122-102q5-5 6-12t-4-13z',
  transform: 'matrix(1 0 0 -1 0 850)',
};

// react-plotly.js swallows a failed Plotly.react unless given a handler; the
// plot is then left half-updated and dead to the mouse, with nothing logged.
const logPlotError = (error: unknown) => console.error('Plotly update failed', error);

/** Plotly's window resize handler doesn't notice an element changing size.
 * Observe the plot slot, including changes from wrapped controls/model panels.
 *
 * Plotly always gets fresh copies of the layout and traces: it writes user
 * edits into the objects it is handed, which must never be memoized ones. With a `view`
 * (usePlotView) the zoom is React-owned: the layout prop is the home view,
 * the user's ranges are overlaid on it, and double-click / "Reset axes"
 * return to it. Plotly's built-in reset and autoscale are replaced because
 * they target the ranges of the first draw. */
export function ResizablePlot({
  className, view, data, layout, config, onRelayout, onDoubleClick, ...props
}: PlotParams & { className?: string; view?: PlotView }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<{ width: number; height: number }>();
  const reset = view?.reset;
  const capture = view?.capture;

  // Shallow trace copies for the same reason as the layout: a legend click
  // writes `visible` into the trace object. A trace with a `uid` keeps that
  // choice (Plotly's uirevision, matched by uid) when the traces are rebuilt.
  const plotData = useMemo(
    () => data.map(trace => ('uid' in trace ? { uirevision: 'constant', ...trace } : { ...trace })),
    [data],
  );
  const plotLayout = useMemo(
    () => ({ ...applyPlotView(layout, view), ...size }),
    [layout, view, size],
  );
  const plotConfig = useMemo(() => (reset ? {
    ...config,
    doubleClick: false as const,
    modeBarButtonsToRemove: [...(config?.modeBarButtonsToRemove ?? []), 'resetScale2d' as const, 'autoScale2d' as const],
    modeBarButtonsToAdd: [
      ...(config?.modeBarButtonsToAdd ?? []),
      { name: 'resetView', title: 'Reset axes', icon: HOME_ICON, click: reset },
    ],
  } : config), [config, reset]);
  const handleRelayout = useCallback((event: Plotly.PlotRelayoutEvent) => {
    const gd = containerRef.current?.querySelector('.js-plotly-plot') as { layout?: Record<string, unknown> } | null;
    capture?.(event as Record<string, unknown>, gd?.layout);
    onRelayout?.(event);
  }, [capture, onRelayout]);
  const handleDoubleClick = useCallback(() => {
    reset?.();
    onDoubleClick?.();
  }, [reset, onDoubleClick]);

  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) {
        setSize(previous => previous?.width === width && previous.height === height
          ? previous : { width, height });
      }
    });
    observer.observe(containerRef.current!);
    return () => observer.disconnect();
  }, []);

  return (
    <div ref={containerRef} className={className}>
      <LazyPlot
        {...props}
        data={plotData}
        layout={plotLayout}
        config={plotConfig}
        onRelayout={handleRelayout}
        onDoubleClick={handleDoubleClick}
        onError={props.onError ?? logPlotError}
        style={{ width: '100%', height: '100%' }}
      />
    </div>
  );
}
