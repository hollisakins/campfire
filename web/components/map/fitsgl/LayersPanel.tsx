'use client';

/**
 * Layers panel (epic #337, Phase 4.5) — docked-right toggles for what's drawn OVER
 * the imagery: NIRSpec objects, MSA shutters
 * (Phase 4b, rendered as FitsGL regions), and the RA/Dec graticule. No quality
 * legend (locked decision 5).
 */

import { PANEL_CAP } from './glass';
import { SwitchVisual } from './Switch';

interface ToggleRowProps {
  label: string;
  on: boolean;
  onToggle: (on: boolean) => void;
  disabled?: boolean;
  hint?: string;
}

function ToggleRow({ label, on, onToggle, disabled, hint }: ToggleRowProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={disabled}
      onClick={() => onToggle(!on)}
      className={`flex w-full items-center justify-between py-1 text-xs ${disabled ? 'cursor-default text-text-tertiary' : 'text-text-secondary hover:text-text-primary'}`}
    >
      <span>{label}{hint && <span className="ml-1.5 text-[10px] text-text-tertiary">{hint}</span>}</span>
      <SwitchVisual on={on} />
    </button>
  );
}

interface LayersPanelProps {
  /** False: no object or shutter rows. */
  overlays?: boolean;
  showMarkers: boolean;
  onToggleMarkers: (on: boolean) => void;
  markerCount: number;
  graticule: boolean;
  onToggleGraticule: (on: boolean) => void;
  /** MSA shutters (Phase 4b) — disabled when the field carries none. */
  shuttersAvailable?: boolean;
  showShutters?: boolean;
  onToggleShutters?: (on: boolean) => void;
  shutterCount?: number;
}

export function LayersPanel({
  overlays = true,
  showMarkers,
  onToggleMarkers,
  markerCount,
  graticule,
  onToggleGraticule,
  shuttersAvailable = false,
  showShutters = false,
  onToggleShutters,
  shutterCount = 0,
}: LayersPanelProps) {
  return (
    <div className="space-y-1">
      <h4 className={PANEL_CAP}>Layers</h4>
      {overlays && <ToggleRow label={`NIRSpec objects (${markerCount})`} on={showMarkers} onToggle={onToggleMarkers} />}
      {overlays && <ToggleRow
        label={showShutters ? `MSA shutters (${shutterCount})` : 'MSA shutters'}
        on={shuttersAvailable ? showShutters : false}
        onToggle={onToggleShutters ?? (() => {})}
        disabled={!shuttersAvailable}
      />}
      <ToggleRow label="Graticule" on={graticule} onToggle={onToggleGraticule} />
    </div>
  );
}
