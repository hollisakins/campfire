'use client';

/**
 * FitsGL map surface (epic #337, Phase 4.5). Renders a deployed FitsGL tile-pyramid
 * dataset in `<FitsViewer>` as the map for a field that has one, replacing the
 * Leaflet + PNG-tile path (`MapViewer` dispatches to it per field). The full CAMPFIRE
 * "cloud DS9" control surface: the map is the hero,
 * full-bleed, with glass/blur chrome floating over it — a top-center band rail
 * (field + band/RGB) and a collapsible right dock (Display panel). Object markers go
 * through the viewer's ref handle (FitsGL owns culling/hit-test), and the shared
 * `CoordinateOverlay` / `MapContextMenu` are fed via callbacks. Shutters + the Layers
 * panel + tool rail + status pill land in later chunks; the NIRSpec Filters slide-over
 * reuses the existing `FiltersModal`.
 *
 * `onCursor`/`onFrame` are fixed at viewer construction, so everything they touch is
 * read through refs (never stale closures).
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import {
  FitsViewer,
  TileLoadingBar,
  deriveViewerConfig,
  explorerBandsFromConfig,
  defaultViewFromConfig,
  defaultExplorerState,
  loadFitsglConfig,
  rainbowAction,
  rgbActiveGroup,
  type FitsViewerHandle,
  type ExplorerBand,
  type ExplorerState,
  type FitsglConfig,
} from '@fitsgl/core/react';
import {
  parseSkyCoord,
  pixToSky,
  skyToPix,
  type BandWeight,
  type ColormapName,
  type StretchMode,
  type CursorInfo,
  type MarkerEvent,
  type MarkerInput,
  type RegionInput,
  type ResolvedRegion,
  type TrilogyParams,
  type ViewerConfig,
  type ViewerFrameInfo,
} from '@fitsgl/core';
import type { FitsglDataset, MapObjectMarker, Shutter, SkyBbox } from '@/lib/actions/map';
import { WHOLE_FIELD_BBOX } from '@/lib/hooks/useFieldSlits';
import { MARKER_QUALITY_COLORS, QUALITY_LABELS } from '@/lib/types';
import { makeFitsglWorker } from '@/lib/fits/fitsglWorker';
import { getObservationColor } from './observation-colors';
import { SHUTTER_HEIGHT_ARCSEC, SHUTTER_WIDTH_ARCSEC, shutterOutline } from '@/lib/utils/shutter-overlay';
import { BandRail, RGB_OPTION } from './fitsgl/BandRail';
import { DisplayPanel } from './fitsgl/DisplayPanel';
import { LayersPanel } from './fitsgl/LayersPanel';
import { ToolRail } from './fitsgl/ToolRail';
import { GoToBox, type GoToStatus } from './fitsgl/GoToBox';
import { StatusPill } from './fitsgl/StatusPill';
import { FitsglOverlays, type FitsglOverlaysHandle } from './fitsgl/FitsglOverlays';
import { useDisplayStretch, type ChannelKey, type LimitPreset } from './fitsgl/useDisplayStretch';
import { useColormap } from './fitsgl/useColormap';
import type { RulerMeasurement } from './fitsgl/ruler';
import { GLASS } from './fitsgl/glass';
import { formatTargetParam, parseTargetParam, type MapTarget } from '@/lib/utils/map-target';
import { formatRA, formatDec } from '@/lib/utils/wcs';
import { browserUrl } from '@/lib/host-aliases';

/** Ruler/graticule colours drawn over the always-dark map well (theme-independent). */
const RULER_ACCENT = '#fb923c';
const GRID_LINE = 'rgba(148,163,184,0.35)';
const GRID_LABEL = 'rgba(203,213,225,0.8)';

/** Stuck-closed shutters read red-dashed on both surfaces. */
const SHUTTER_STUCK_COLOR = '#ef4444';

interface FitsGLMapSurfaceProps {
  dataset: FitsglDataset;
  markers: MapObjectMarker[];
  showMarkers: boolean;
  highlightObjectId?: string;
  markerFilter?: (marker: MapObjectMarker) => boolean;
  initialCenter?: { ra: number; dec: number };
  initialZoom?: number;
  /** Band to open on (e.g. from /map?filter=...); falls back to the dataset
   *  default view when absent or not in the band inventory. */
  initialBand?: string;
  /** Pinned go-to crosshair from `/map?target=<ra>,<dec>` — independent of
   *  `initialCenter`, so a shared link can centre and pin separately. */
  initialTarget?: MapTarget | null;
  /** Field switcher (shared across the Leaflet + FitsGL surfaces). */
  fields: string[];
  selectedField: string;
  onFieldChange: (field: string) => void;
  onToggleMarkers: (visible: boolean) => void;
  markerCount: number;
  /** NIRSpec MSA shutters for the field (rendered as FitsGL sky-polygon regions). */
  shutters: Shutter[];
  showShutters: boolean;
  onToggleShutters: (visible: boolean) => void;
  /** Restricts the drawn shutters to those whose target belongs to a filtered object. */
  shutterFilter?: (shutter: Shutter) => boolean;
  /** Sky box of the current view after each (debounced) pan/zoom — scopes
   *  the shutter query to what is on screen (perf T1-6 / #502). */
  onViewBounds?: (bbox: SkyBbox | null) => void;
  /** Live RA/Dec under the cursor → shared CoordinateOverlay (null on leave). */
  onCursorCoords: (coords: { ra: number; dec: number } | null) => void;
  /** Right-click at a sky position → shared MapContextMenu. */
  onContextMenu: (data: { coords: { ra: number; dec: number }; position: { x: number; y: number } }) => void;
  /** Opens the shared NIRSpec filters modal (page-level FiltersModal). */
  onOpenFilters?: () => void;
  hasActiveFilters?: boolean;
}

function hexToRgba(hex: string, a: number): [number, number, number, number] {
  const h = hex.replace('#', '');
  return [
    parseInt(h.slice(0, 2), 16) / 255,
    parseInt(h.slice(2, 4), 16) / 255,
    parseInt(h.slice(4, 6), 16) / 255,
    a,
  ];
}

function updateMapUrl(params: Record<string, string | undefined>) {
  const url = new URL(window.location.href);
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined) url.searchParams.set(key, value);
    else url.searchParams.delete(key);
  }
  window.history.replaceState(null, '', url.toString());
}


/**
 * Map NIRSpec shutters to FitsGL sky-polygon regions (epic #337, Phase 4b). Each
 * shutter is a `ra`/`dec` + `position_angle` (deg East of North) +
 * angular extents; we project its outline (four corners, or a polygon on an IFU
 * aperture's ellipse) to ICRS `vertices` and let FitsGL
 * place them through the mosaic WCS (a footprint that scales with zoom / rotates with
 * the display). Colour matches the Leaflet `CanvasSlitLayer`: per-observation stroke
 * with a faint fill, stuck-closed = red dashed. Non-matching shutters are dropped.
 *
 * Polygons (not the instanced sky-*rect* path) because `@fitsgl/core` 0.2.0's sky-rect
 * `skyBasis` guard mis-measures the East pixel scale by a factor of cos(dec) and drops
 * every rect on a field more than a few degrees off the equator (bug reported upstream;
 * a sky polygon projects each vertex independently and is unaffected).
 */
function shuttersToRegions(
  shutters: readonly Shutter[],
  filter?: (s: Shutter) => boolean,
): RegionInput[] {
  const visible = filter ? shutters.filter(filter) : shutters;
  // Stable per-observation colours from the FULL set (so a filter never reshuffles them).
  const observations = [...new Set(shutters.map((s) => s.observation))].sort();
  return visible.map((s, i): RegionInput => {
    const stuck = s.shutter_state === 'stuck_closed';
    const color = stuck ? SHUTTER_STUCK_COLOR : getObservationColor(s.observation, observations);
    return {
      id: `shutter-${i}`,
      shape: 'polygon',
      vertices: shutterOutline(
        s.ra,
        s.dec,
        s.position_angle,
        s.aperture_width_arcsec ?? SHUTTER_WIDTH_ARCSEC,
        s.aperture_height_arcsec ?? SHUTTER_HEIGHT_ARCSEC,
        s.shape,
      ),
      stroke: color,
      // ~13%, the faint footprint tint (CanvasSlitLayer uses 0.08 alpha); an IFU field is an outline
      fill: s.shutter_state === 'field' ? undefined : `${color}22`,
      strokeWidth: stuck ? 1.5 : 1,
      dash: stuck ? ([3, 2] as const) : undefined,
      data: {
        targetId: s.target_name,
        observation: s.observation,
        state: s.shutter_state,
      },
    };
  });
}

export function FitsGLMapSurface({
  dataset,
  markers,
  showMarkers,
  highlightObjectId,
  markerFilter,
  initialCenter,
  initialZoom,
  initialBand,
  initialTarget = null,
  fields,
  selectedField,
  onFieldChange,
  onToggleMarkers,
  markerCount,
  shutters,
  showShutters,
  onToggleShutters,
  shutterFilter,
  onViewBounds,
  onCursorCoords,
  onContextMenu,
  onOpenFilters,
  hasActiveFilters,
}: FitsGLMapSurfaceProps) {
  const [config, setConfig] = useState<FitsglConfig | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [bands, setBands] = useState<ExplorerBand[]>([]);
  const [viewState, setViewState] = useState<ExplorerState | null>(null);
  const [dockOpen, setDockOpen] = useState(true);
  const [readyTick, setReadyTick] = useState(0);
  // Colormap is driven imperatively (reverse needs a LUT, which the controlled
  // config can't carry), so it lives outside `viewState` (whose `colormap` stays
  // pinned to 'gray' to keep deriveViewerConfig off the colormap path).
  const [colormapName, setColormapName] = useState<ColormapName>('gray');
  const [colormapReversed, setColormapReversed] = useState(false);
  // RGB color tuning, driven imperatively like the colormap: contrast
  // narrows/widens the simple-RGB shared limits about their midpoint; saturation
  // and temperature are the viewer's post-stretch composite uniforms. All reset
  // on a dataset change.
  const [contrast, setContrast] = useState(1);
  const [saturation, setSaturation] = useState(1);
  const [temperature, setTemperature] = useState(0);
  // The contrast=1 baseline the slider scales from (null ⇒ the hook's current
  // shared range, i.e. whatever the last preset/auto-stretch produced).
  const rgbBaseRef = useRef<{ min: number; max: number } | null>(null);
  // Layers + cursor tools + live readouts (status pill).
  const [graticule, setGraticule] = useState(false);
  const [tool, setTool] = useState<'pan' | 'ruler'>('pan');
  const [cursor, setCursor] = useState<{ ra: number | null; dec: number | null; values: ReadonlyArray<number | null> | null; native: boolean } | null>(null);
  const [zoom, setZoom] = useState<number | null>(null);
  const [rulerMeasure, setRulerMeasure] = useState<RulerMeasurement | null>(null);
  // Go-to: the pinned crosshair (sky), whether it landed on the mosaic (read back
  // from the engine, which owns the native bounds), and the box's open state.
  //
  // Seeded from the LIVE url, not from `initialTarget` alone. The engine dispatch in
  // `MapViewer` unmounts this surface when the user switches to a Leaflet-only field,
  // and `initialTarget` is server-derived at page load — the map syncs its url with
  // `history.replaceState`, which never re-runs the server component — so on the way
  // back that prop is stale and would revert (or, once the effect below fires, erase)
  // a pin made in between. The url is authoritative instead: this surface writes it on
  // every change, and both engines' url sync only sets/deletes its own keys, so
  // `target` survives the round trip. On first load the param is exactly what the
  // server parsed, so hydration matches; a cleared pin reads back as no pin.
  const [target, setTarget] = useState<MapTarget | null>(() =>
    typeof window === 'undefined'
      ? initialTarget
      : parseTargetParam(new URLSearchParams(window.location.search).get('target') ?? undefined),
  );
  const [targetInside, setTargetInside] = useState<boolean | null>(null);
  const [gotoOpen, setGotoOpen] = useState(false);

  const handleRef = useRef<FitsViewerHandle | null>(null);
  const overlaysRef = useRef<FitsglOverlaysHandle | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const lastZoom = useRef(0);
  // Initial view read through refs: onReady is fixed at construction but re-fires
  // on a dataset reload (field switch), so it must see the CURRENT initial props.
  const initialCenterRef = useRef(initialCenter);
  const initialZoomRef = useRef(initialZoom);
  const initialBandRef = useRef(initialBand);
  const targetRef = useRef(target);
  useEffect(() => { initialCenterRef.current = initialCenter; }, [initialCenter]);
  useEffect(() => { initialZoomRef.current = initialZoom; }, [initialZoom]);
  useEffect(() => { initialBandRef.current = initialBand; }, [initialBand]);
  useEffect(() => { targetRef.current = target; }, [target]);
  const lastCursorSky = useRef<{ ra: number; dec: number } | null>(null);
  const initialApplied = useRef(false);
  // Popup: the clicked marker + its world position (repositioned every frame).
  const popupWorld = useRef<{ worldX: number; worldY: number } | null>(null);
  const [popup, setPopup] = useState<{ marker: MapObjectMarker; x: number; y: number } | null>(null);
  const urlDebounce = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  // Display (stretch / limits / trilogy) imperative bridge.
  const display = useDisplayStretch({ handleRef, bands, state: viewState, readyTick });

  // Colormap is applied imperatively (single-band only; reverse → reversed LUT).
  const sourceKey = viewState
    ? viewState.mode === 'rgb'
      ? `rgb:${viewState.rgb.r}|${viewState.rgb.g}|${viewState.rgb.b}`
      : `single:${viewState.band}`
    : 'none';
  useColormap({
    handleRef,
    name: colormapName,
    reversed: colormapReversed,
    single: viewState?.mode !== 'rgb',
    sourceKey,
    readyTick,
  });

  // Latest prop/hook callbacks read through refs (onCursor/onFrame are fixed at
  // construction, so their closures must never capture stale props).
  const onCursorCoordsRef = useRef(onCursorCoords);
  const onContextMenuRef = useRef(onContextMenu);
  const onViewBoundsRef = useRef(onViewBounds);
  const seedFromFrameRef = useRef(display.seedFromFrame);
  useEffect(() => { onCursorCoordsRef.current = onCursorCoords; }, [onCursorCoords]);
  useEffect(() => { onViewBoundsRef.current = onViewBounds; }, [onViewBounds]);
  useEffect(() => { onContextMenuRef.current = onContextMenu; }, [onContextMenu]);
  useEffect(() => { seedFromFrameRef.current = display.seedFromFrame; }, [display.seedFromFrame]);

  // Load fitsgl.json → inventory + default view → initial explorer state.
  // North-up is forced on and not exposed (locked decision 4).
  useEffect(() => {
    let cancelled = false;
    setConfig(null);
    setLoadError(null);
    initialApplied.current = false;
    // Stored on the primary tiles host; band urls resolve against this one.
    loadFitsglConfig(browserUrl(dataset.fitsgl_json_url))
      .then((cfg) => {
        if (cancelled) return;
        const b = explorerBandsFromConfig(cfg);
        const dv = defaultViewFromConfig(cfg);
        setConfig(cfg);
        setBands(b);
        // north-up forced on (decision 4); colormap pinned to 'gray' so it is driven
        // imperatively (useColormap) rather than through the config.
        let state: ExplorerState = { ...defaultExplorerState(b, dv), northUp: true, colormap: 'gray' };
        // Deep link: /map?filter=<band> opens single-band on that band instead
        // of the dataset default (which may be RGB or a different band).
        const wanted = initialBandRef.current?.toLowerCase();
        const match = wanted ? b.find((bb) => bb.name.toLowerCase() === wanted) : undefined;
        if (match) {
          state = { ...state, mode: 'single', band: match.name,
                    stretch: state.stretch === 'trilogy' ? 'asinh' : state.stretch };
        }
        setViewState(state);
        setColormapName(dv.colormap ?? 'gray');
        setColormapReversed(false);
        setContrast(1);
        setSaturation(1);
        setTemperature(0);
        rgbBaseRef.current = null;
      })
      .catch((e) => { if (!cancelled) setLoadError(String(e?.message ?? e)); });
    return () => { cancelled = true; };
  }, [dataset.fitsgl_json_url]);

  const viewerConfig: ViewerConfig | null = useMemo(
    () => (bands.length && viewState ? deriveViewerConfig(bands, viewState) : null),
    [bands, viewState],
  );

  // Marker inputs (sky-positioned; FitsGL projects via the manifest WCS). Hollow
  // circles — an unfilled ring keeps the object itself visible — with the border
  // colored by redshift quality. A filter dims non-matching objects rather than
  // hiding them; the highlighted object gets a larger white ring, matching the
  // Leaflet layer's emphasis. FitsGL draws (and hit-tests topmost) in input order,
  // so sort dimmed non-matches to the bottom, then ascending quality (secure on
  // top), with the highlighted object above everything.
  const markerInputs = useMemo<MarkerInput[]>(() => {
    const entries = markers.map((m) => {
      const matches = !markerFilter || markerFilter(m);
      const highlighted = m.object_name === highlightObjectId;
      const base = MARKER_QUALITY_COLORS[m.redshift_quality] ?? MARKER_QUALITY_COLORS[0];
      const input: MarkerInput = {
        id: m.object_name,
        ra: m.ra,
        dec: m.dec,
        shape: 'circle',
        size: highlighted ? 16 : matches ? 10 : 6,
        edgeWidth: highlighted ? 2.5 : 1.5,
        color: highlighted ? '#ffffff' : matches ? base : hexToRgba(base, 0.25),
        data: { objectId: m.object_name },
      };
      const zOrder = highlighted ? 100 : (matches ? 10 : 0) + m.redshift_quality;
      return { input, zOrder };
    });
    entries.sort((a, b) => a.zOrder - b.zOrder);
    return entries.map((e) => e.input);
  }, [markers, markerFilter, highlightObjectId]);

  // Push markers whenever they (or the toggle) change and the viewer is ready.
  useEffect(() => {
    const h = handleRef.current;
    if (!h) return;
    h.setMarkers(showMarkers ? markerInputs : []);
  }, [markerInputs, showMarkers]);

  // Shutter region inputs (sky-polygon footprints; FitsGL projects via the manifest WCS).
  const shutterRegions = useMemo<RegionInput[]>(
    () => shuttersToRegions(shutters, shutterFilter),
    [shutters, shutterFilter],
  );

  // Push shutter regions on change, mirroring the marker path.
  useEffect(() => {
    const h = handleRef.current;
    if (!h) return;
    h.setRegions(showShutters ? shutterRegions : []);
  }, [shutterRegions, showShutters]);

  // Re-apply both overlays after a (re)ready. onReady is fixed at construction and
  // re-fires on every band reload; reading the latest marker/shutter state through a
  // ref keeps a reload (e.g. an RGB toggle) from restoring stale overlay visibility.
  const applyOverlaysRef = useRef<(h: FitsViewerHandle) => void>(() => {});
  useEffect(() => {
    applyOverlaysRef.current = (h) => {
      h.setMarkers(showMarkers ? markerInputs : []);
      h.setRegions(showShutters ? shutterRegions : []);
      // The go-to crosshair is not reapplied by the engine across a viewer
      // rebuild (same as markers), so it re-pushes here too.
      h.setTarget(targetRef.current);
      setTargetInside(targetRef.current ? h.getTarget()?.insideImage ?? null : null);
    };
  }, [showMarkers, markerInputs, showShutters, shutterRegions]);

  // Push the pinned target when it changes (a jump, a clear, or the initial
  // `?target=`). Gated on a ready viewer like the other overlay pushes.
  useEffect(() => {
    const h = handleRef.current;
    if (!h || readyTick === 0) return;
    h.setTarget(target);
    setTargetInside(target ? h.getTarget()?.insideImage ?? null : null);
    updateMapUrl({ target: target ? formatTargetParam(target) : undefined });
  }, [target, readyTick]);

  const markerById = useMemo(() => {
    const map = new Map<string, MapObjectMarker>();
    for (const m of markers) map.set(m.object_name, m);
    return map;
  }, [markers]);

  const onReady = useCallback((handle: FitsViewerHandle) => {
    handleRef.current = handle;
    applyOverlaysRef.current(handle);
    setReadyTick((t) => t + 1);
    if (!initialApplied.current) {
      initialApplied.current = true;
      handle.fitToImage();
      const center = initialCenterRef.current;
      const zoom = initialZoomRef.current;
      const wcs = handle.getViewer()?.getWcs() ?? null;
      if (center && wcs) {
        const p = skyToPix(wcs, center.ra, center.dec);
        handle.setCenter(p.x, p.y);
      }
      if (zoom !== undefined) handle.setZoom(zoom);
    }
  }, []);

  const onCursor = useCallback((info: CursorInfo | null) => {
    const sky = info && info.ra !== null && info.dec !== null ? { ra: info.ra, dec: info.dec } : null;
    lastCursorSky.current = sky;
    onCursorCoordsRef.current(sky);
    setCursor(info ? { ra: info.ra, dec: info.dec, values: info.values, native: info.native } : null);
  }, []);

  const onFrame = useCallback((info: ViewerFrameInfo) => {
    const h = handleRef.current;
    // Seed the Display histogram handles from the viewer's auto-stretch once a
    // freshly-switched source has drawn (no-op until a seed is pending).
    seedFromFrameRef.current();
    // Reproject the Canvas2D overlays (graticule / ruler) for the new view.
    overlaysRef.current?.redraw();
    // Track zoom for the status pill (only on meaningful change → fewer renders).
    if (!lastZoom.current || Math.abs(info.zoom - lastZoom.current) / info.zoom > 0.01) {
      lastZoom.current = info.zoom;
      setZoom(info.zoom);
    }
    // Reposition the open popup to track its marker across pan/zoom. imageToScreen
    // returns viewport-client coords; the popup is absolute inside the map root, so
    // localise to the root (matching the canvas-relative click position).
    if (popupWorld.current && h) {
      const s = h.imageToScreen(popupWorld.current.worldX, popupWorld.current.worldY);
      const rect = rootRef.current?.getBoundingClientRect();
      setPopup((prev) => (prev && s && rect ? { ...prev, x: s.x - rect.left, y: s.y - rect.top } : prev));
    }
    // Debounced URL sync (centre → sky via the manifest WCS + FitsGL zoom).
    const wcs = h?.getViewer()?.getWcs() ?? null;
    if (urlDebounce.current) clearTimeout(urlDebounce.current);
    urlDebounce.current = setTimeout(() => {
      const params: Record<string, string> = { z: info.zoom.toFixed(3) };
      if (wcs) {
        const sky = pixToSky(wcs, info.centerX, info.centerY);
        params.ra = sky.ra.toFixed(4);
        params.dec = sky.dec.toFixed(4);
      }
      updateMapUrl(params);
      // View box for the shutter query: the root's four corners → world px →
      // sky. Null (whole field) if the viewer can't map a corner yet.
      const report = onViewBoundsRef.current;
      if (report && h && wcs) {
        const rect = rootRef.current?.getBoundingClientRect();
        const corners = rect
          ? [[rect.left, rect.top], [rect.right, rect.top], [rect.left, rect.bottom], [rect.right, rect.bottom]]
              .map(([cx, cy]) => h.screenToImage(cx, cy))
          : [];
        if (corners.length === 4 && corners.every((c) => c !== null)) {
          const skies = corners.map((c) => pixToSky(wcs, c!.x, c!.y));
          const ras = skies.map((s) => s.ra);
          const decs = skies.map((s) => s.dec);
          const bbox: SkyBbox = {
            raMin: Math.min(...ras), raMax: Math.max(...ras),
            decMin: Math.min(...decs), decMax: Math.max(...decs),
          };
          const finite = [bbox.raMin, bbox.raMax, bbox.decMin, bbox.decMax].every(Number.isFinite);
          report(finite && bbox.raMax - bbox.raMin <= 180 ? bbox : WHOLE_FIELD_BBOX);
        } else {
          // Viewer can't map the corners yet: leave the previous box alone
          // (null would keep the shutter query disabled).
        }
      }
    }, 300);
  }, []);

  // FitsGL fires onMarkerClick on mouseup; the browser then delivers the DOM
  // `click` for the same gesture to the root handler, which must not close the
  // popup it just opened. Consumed (or overwritten) by the very next click.
  const suppressNextRootClick = useRef(false);

  const onMarkerClick = useCallback((e: MarkerEvent) => {
    const objectId = e.marker.data?.objectId as string | undefined;
    const marker = objectId ? markerById.get(objectId) : undefined;
    if (!marker) return;
    suppressNextRootClick.current = true;
    popupWorld.current = { worldX: e.worldX, worldY: e.worldY };
    setPopup({ marker, x: e.screenX, y: e.screenY });
  }, [markerById]);

  const closePopup = useCallback(() => {
    popupWorld.current = null;
    setPopup(null);
  }, []);

  // Pointer cursor over a clickable marker (the canvas only sets its own cursor
  // for modal tools, so the root style shows through in pan mode).
  const onMarkerHover = useCallback((e: MarkerEvent | null) => {
    const root = rootRef.current;
    if (root) root.style.cursor = e ? 'pointer' : '';
  }, []);

  // Click anywhere (that isn't the marker click that opened it, and isn't the
  // tail end of a pan drag) dismisses the popup.
  const pointerDownPos = useRef<{ x: number; y: number } | null>(null);
  const handleRootPointerDown = useCallback((ev: React.PointerEvent<HTMLDivElement>) => {
    pointerDownPos.current = { x: ev.clientX, y: ev.clientY };
  }, []);
  const handleRootClick = useCallback((ev: React.MouseEvent<HTMLDivElement>) => {
    if (suppressNextRootClick.current) {
      suppressNextRootClick.current = false;
      return;
    }
    const down = pointerDownPos.current;
    if (down && Math.hypot(ev.clientX - down.x, ev.clientY - down.y) > 5) return;
    closePopup();
  }, [closePopup]);

  // Right-click → context menu at the cursor's sky position. Passes ABSOLUTE
  // client coords; the parent (MapViewer.handleContextMenu) subtracts the map
  // wrapper rect itself, exactly as the Leaflet MapEvents path does.
  const handleContextMenu = useCallback((ev: React.MouseEvent<HTMLDivElement>) => {
    const coords = lastCursorSky.current;
    if (!coords) return;
    ev.preventDefault();
    onContextMenuRef.current({
      coords,
      position: { x: ev.clientX, y: ev.clientY },
    });
  }, []);

  // Band-rail intent handler (a pure state update → deriveViewerConfig): the
  // band dropdown's RGB_OPTION enters composite mode, a band name drops to
  // single mode on it. trilogy is RGB-only, so leaving RGB coerces the curve.
  const canComposite = bands.length >= 2;
  const leaveTrilogy = (stretch: StretchMode): StretchMode => (stretch === 'trilogy' ? 'asinh' : stretch);
  const onSelectDisplay = useCallback((value: string) =>
    setViewState((s) => {
      if (!s) return s;
      if (value === RGB_OPTION) return s.mode === 'rgb' ? s : { ...s, mode: 'rgb' };
      return { ...s, mode: 'single', band: value, stretch: leaveTrilogy(s.stretch) };
    }), []);
  // Display-panel intent handlers. RGB construction lives entirely in the panel
  // (revised decision 1): channel assignment, simple|trilogy sub-mode, weights,
  // trilogy knobs, and the simple-mode shared range / contrast / saturation.
  const onSetRgbRole = useCallback((role: 'r' | 'g' | 'b', band: string) =>
    setViewState((s) => (s ? { ...s, rgb: { ...s.rgb, [role]: band } } : s)), []);
  const onSetStretch = useCallback((mode: StretchMode) =>
    setViewState((s) => (s ? { ...s, stretch: mode } : s)), []);
  const onSetRgbSubMode = useCallback((m: 'simple' | 'trilogy') =>
    setViewState((s) => {
      if (!s) return s;
      const stretch = m === 'trilogy' ? 'trilogy' : leaveTrilogy(s.stretch);
      return stretch === s.stretch ? s : { ...s, stretch };
    }), []);
  const onApplyWeights = useCallback((entries: Array<{ band: string; weight: BandWeight }>) =>
    setViewState((s) => {
      if (!s) return s;
      const weights: Record<string, BandWeight> = {};
      for (const e of entries) weights[e.band] = e.weight;
      return { ...s, weights, weightBands: entries.map((e) => e.band) };
    }), []);
  const onRainbowWeights = useCallback(() =>
    setViewState((s) => (s ? { ...s, ...rainbowAction(bands, rgbActiveGroup(bands, s.rgb)) } : s)), [bands]);
  const onSetTrilogyParams = useCallback((patch: Partial<TrilogyParams>) =>
    setViewState((s) => (s ? { ...s, trilogyParams: { ...s.trilogyParams, ...patch } } : s)), []);
  const onSetHandle = useCallback((key: ChannelKey, min: number, max: number) =>
    display.setHandle(key, min, max), [display]);

  // Simple-RGB shared range + contrast + saturation. Dragging the shared handles
  // establishes a new contrast=1 baseline; the contrast slider then scales the
  // limits about their midpoint; presets reset both to the fresh envelope.
  const onSetSharedRange = useCallback((min: number, max: number) => {
    rgbBaseRef.current = { min, max };
    setContrast(1);
    display.setSharedHandle(min, max);
  }, [display]);
  const onSetContrast = useCallback((c: number) => {
    setContrast(c);
    const base = rgbBaseRef.current ?? display.sharedRange;
    if (!base) return;
    const mid = (base.min + base.max) / 2;
    const half = (base.max - base.min) / 2 / Math.max(c, 1e-6);
    display.setSharedHandle(mid - half, mid + half);
  }, [display]);
  const onApplyPreset = useCallback(async (preset: LimitPreset) => {
    await display.applyPreset(preset);
    rgbBaseRef.current = null; // next contrast change scales the fresh envelope
    setContrast(1);
  }, [display]);
  // Saturation and temperature are live viewer uniforms (identity for
  // single-band); re-pushed after every viewer (re)ready since a rebuilt viewer
  // starts neutral.
  useEffect(() => {
    handleRef.current?.getViewer()?.setSaturation(saturation);
  }, [saturation, readyTick]);
  useEffect(() => {
    handleRef.current?.getViewer()?.setTemperature(temperature);
  }, [temperature, readyTick]);
  // A source-identity change invalidates the simple-RGB tuning baseline.
  useEffect(() => {
    rgbBaseRef.current = null;
    setContrast(1);
  }, [sourceKey]);

  // Go to a sky position: recentre, zoom in to native if currently zoomed out, and
  // pin the crosshair so the place stays marked while panning around it. Parsing is
  // FitsGL's `parseSkyCoord` (decimal, colon/space sexagesimal, h-m-s), the same
  // parser its own viewer uses. An off-image coordinate is still pinned — it is a
  // valid sky position, and the box says "outside image".
  const onGoTo = useCallback((text: string): GoToStatus => {
    const h = handleRef.current;
    const wcs = h?.getViewer()?.getWcs() ?? null;
    if (!h || !wcs) return 'no-wcs';
    const sky = parseSkyCoord(text);
    if (!sky) return 'bad-input';
    const p = skyToPix(wcs, sky.ra, sky.dec);
    if (!Number.isFinite(p.x) || !Number.isFinite(p.y)) return 'bad-input';
    h.setCenter(p.x, p.y);
    if ((h.getCameraState()?.zoom ?? 1) < 1) h.setZoom(1);
    setTarget({ ra: sky.ra, dec: sky.dec });
    return 'ok';
  }, []);
  const onClearTarget = useCallback(() => setTarget(null), []);

  // `G` opens the go-to box; Escape closes it and clears the pin — but ONLY while
  // the box is open, since Escape also dismisses the context menu and the dock
  // popovers, and losing a pinned crosshair to one of those would be a surprise.
  // Suppressed while typing in a field or when a modifier is held (the house guard
  // — see `FloatingInspectionPanel`); a key typed into the box's input never
  // reaches this listener, so the box handles that Escape itself.
  const gotoOpenRef = useRef(gotoOpen);
  useEffect(() => { gotoOpenRef.current = gotoOpen; }, [gotoOpen]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const el = e.target as HTMLElement | null;
      const tag = el?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el?.isContentEditable) return;
      if (e.key === 'g' || e.key === 'G') {
        e.preventDefault();
        setGotoOpen(true);
      } else if (e.key === 'Escape' && gotoOpenRef.current) {
        setGotoOpen(false);
        setTarget(null);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Sexagesimal rendering for the box's resolved-coordinate hint (CAMPFIRE's
  // formatters, matching the status pill — decision 8).
  const formatTarget = useCallback(
    (t: MapTarget) => `${formatRA(t.ra)} ${formatDec(t.dec)}`,
    [],
  );

  // Tool-rail actions.
  const onFit = useCallback(() => handleRef.current?.fitToImage(), []);
  const onExport = useCallback(() => {
    const url = handleRef.current?.exportPNG();
    if (!url) return;
    const a = document.createElement('a');
    a.href = url;
    a.download = `${selectedField}-fitsgl.png`;
    a.click();
  }, [selectedField]);

  // Hover tooltip for a shutter region (FitsGL's built-in popup).
  const regionTooltip = useCallback((r: ResolvedRegion) => {
    const d = r.data as { targetId?: string; observation?: string; state?: string };
    if (!d?.targetId) return null;
    const stuck = d.state === 'stuck_closed';
    return `${d.targetId} · ${d.observation ?? ''}${stuck ? ' · stuck' : ''}`;
  }, []);

  if (loadError) {
    return (
      <div className="flex items-center justify-center h-full bg-surface-2">
        <div className="text-center text-text-secondary">
          <p className="text-lg font-medium mb-2">Could not load the FitsGL map</p>
          <p className="text-sm font-mono">{loadError}</p>
        </div>
      </div>
    );
  }

  return (
    <div
      ref={rootRef}
      className="fitsgl-chrome relative h-full w-full overflow-hidden"
      onContextMenu={handleContextMenu}
      onPointerDown={handleRootPointerDown}
      onClick={handleRootClick}
    >
      {viewerConfig && (
        <FitsViewer
          config={viewerConfig}
          tileOptions={{ workerFactory: makeFitsglWorker }}
          onReady={onReady}
          onCursor={onCursor}
          onFrame={onFrame}
          onMarkerClick={onMarkerClick}
          onMarkerHover={onMarkerHover}
          regionTooltip={regionTooltip}
          onError={(err) => setLoadError(String((err as Error)?.message ?? err))}
          className="h-full w-full"
          style={{ background: 'var(--header)' }}
        />
      )}
      {/* Tile-load progress along the top edge; hidden once the view is loaded. */}
      {viewerConfig && <TileLoadingBar color="var(--primary)" style={{ zIndex: 500 }} />}
      {viewerConfig && (
        <FitsglOverlays
          ref={overlaysRef}
          handleRef={handleRef}
          graticule={graticule}
          tool={tool}
          readyTick={readyTick}
          accent={RULER_ACCENT}
          gridLine={GRID_LINE}
          gridLabel={GRID_LABEL}
          onMeasure={setRulerMeasure}
        />
      )}
      {!config && !loadError && (
        <div className="absolute inset-0 flex items-center justify-center bg-surface-2 text-text-secondary">
          Loading FitsGL map…
        </div>
      )}

      {/* Left tool rail — modal tools + actions + filters launcher. */}
      {viewState && (
        <ToolRail
          tool={tool}
          onSetTool={setTool}
          gotoOpen={gotoOpen}
          onToggleGoto={() => setGotoOpen((o) => !o)}
          onFit={onFit}
          onExport={onExport}
          onOpenFilters={onOpenFilters}
          hasActiveFilters={hasActiveFilters}
        />
      )}

      {/* Go-to-coordinate box (the rail's ⌖ launcher, or the G key). */}
      {viewState && gotoOpen && (
        <GoToBox
          target={target}
          targetInside={targetInside}
          formatTarget={formatTarget}
          onGo={onGoTo}
          onClear={onClearTarget}
          onClose={() => setGotoOpen(false)}
        />
      )}

      {/* Band rail — merged field select + band/RGB (top-center). */}
      {viewState && (fields.length > 1 || bands.length > 1) && (
        <BandRail
          fields={fields}
          selectedField={selectedField}
          onFieldChange={onFieldChange}
          bands={bands}
          state={viewState}
          canComposite={canComposite}
          onSelectDisplay={onSelectDisplay}
        />
      )}

      {/* Right control dock — Display + Layers panels. Height hugs the content
          (up to the old fixed extent, then scrolls); collapse slides it off the
          right edge (kept mounted so the panel state survives + animates). */}
      {viewState && (
        <div
          className={`absolute right-0 top-16 z-[500] max-h-[calc(100%-8rem)] w-[13.5rem] overflow-y-auto rounded-l-xl ${GLASS} p-3 transition-transform duration-200 ease-out ${
            dockOpen ? 'translate-x-0' : 'pointer-events-none translate-x-full'
          }`}
          aria-hidden={!dockOpen}
        >
          <DisplayPanel
            state={viewState}
            bands={bands}
            channels={display.channels}
            hasZscale={display.hasZscale}
            hasTrilogy={display.hasTrilogy}
            colormap={colormapName}
            colormapReversed={colormapReversed}
            sharedRange={display.sharedRange}
            contrast={contrast}
            saturation={saturation}
            temperature={temperature}
            onSetStretch={onSetStretch}
            onSetRgbSubMode={onSetRgbSubMode}
            onSetRgbRole={onSetRgbRole}
            onApplyWeights={onApplyWeights}
            onRainbowWeights={onRainbowWeights}
            onSetTrilogyParams={onSetTrilogyParams}
            onSetColormap={setColormapName}
            onToggleReverseColormap={setColormapReversed}
            onSetHandle={onSetHandle}
            onSetSharedRange={onSetSharedRange}
            onSetContrast={onSetContrast}
            onSetSaturation={setSaturation}
            onSetTemperature={setTemperature}
            onApplyPreset={onApplyPreset}
          />
          <div className="mt-3 border-t border-border pt-3">
            <LayersPanel
              showMarkers={showMarkers}
              onToggleMarkers={onToggleMarkers}
              markerCount={markerCount}
              graticule={graticule}
              onToggleGraticule={setGraticule}
              // Field has NIRSpec objects ⇒ it has shutters; the shutter query
              // itself only runs while the overlay is on (#502).
              shuttersAvailable={markers.length > 0}
              showShutters={showShutters}
              onToggleShutters={onToggleShutters}
              shutterCount={shutters.length}
            />
          </div>
        </div>
      )}
      {viewState && (
        <button
          type="button"
          onClick={() => setDockOpen((o) => !o)}
          className={`absolute top-20 z-[501] flex h-11 w-4 items-center justify-center rounded-l-lg ${GLASS} text-text-tertiary transition-[right] duration-200 ease-out hover:text-text-primary`}
          style={{ right: dockOpen ? '13.5rem' : 0 }}
          aria-label={dockOpen ? 'Collapse controls' : 'Expand controls'}
          title={dockOpen ? 'Collapse controls' : 'Expand controls'}
        >
          {dockOpen ? '›' : '‹'}
        </button>
      )}

      {/* Status pill — dual RA/Dec + value + zoom + band·stretch (+ ruler). */}
      {viewState && (
        <StatusPill
          ra={cursor?.ra ?? null}
          dec={cursor?.dec ?? null}
          values={cursor?.values ?? null}
          native={cursor?.native ?? false}
          zoom={zoom}
          bandLabel={viewState.mode === 'rgb' ? 'RGB' : viewState.band}
          stretch={viewState.stretch}
          ruler={tool === 'ruler' ? rulerMeasure : null}
          target={target}
          targetInside={targetInside}
          showValue={!(viewState.mode === 'rgb' && viewState.stretch === 'trilogy')}
        />
      )}

      {/* Clicked-marker popup (custom; FitsGL has no Leaflet Popup). */}
      {popup && (() => {
        const q = QUALITY_LABELS.find((l) => l.value === popup.marker.redshift_quality);
        return (
          <div
            // text-text-primary is explicit (not inherited): the chrome's card is
            // pinned dark in both themes, but the inherited body color is not.
            className="absolute z-[600] min-w-[200px] -translate-x-1/2 -translate-y-full rounded-lg border border-border bg-card p-3 text-sm text-text-primary shadow-lg"
            style={{ left: popup.x, top: popup.y - 12 }}
            onClick={(ev) => ev.stopPropagation()}
          >
            <button
              onClick={closePopup}
              className="absolute right-2 top-1 text-text-tertiary hover:text-text-primary"
              aria-label="Close"
            >
              ×
            </button>
            <div className="mb-1 font-mono font-bold">
              <Link
                href={`/nirspec/objects/${encodeURIComponent(popup.marker.object_name)}`}
                className="text-primary-text underline hover:text-primary"
                onClick={() => sessionStorage.setItem('campfire-map-return-url', window.location.href)}
              >
                {popup.marker.object_name}
              </Link>
            </div>
            <div className="space-y-0.5 text-xs">
              {popup.marker.redshift !== null && <div>z = {popup.marker.redshift.toFixed(4)}</div>}
              <div>Quality: {q?.icon} {q?.label ?? 'Unknown'}</div>
              <div className="text-text-tertiary">
                {popup.marker.n_targets} target{popup.marker.n_targets !== 1 ? 's' : ''}, {popup.marker.n_spectra} spectr{popup.marker.n_spectra !== 1 ? 'a' : 'um'}
              </div>
              <div className="text-text-tertiary">
                RA: {popup.marker.ra.toFixed(5)}, Dec: {popup.marker.dec.toFixed(5)}
              </div>
            </div>
          </div>
        );
      })()}
    </div>
  );
}
