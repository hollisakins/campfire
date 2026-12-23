/** Sexagesimal display of map coordinates. */

/**
 * Format RA in sexagesimal (HH:MM:SS.ss).
 */
export function formatRA(raDeg: number): string {
  const ra = ((raDeg % 360) + 360) % 360;
  const hours = ra / 15;
  const h = Math.floor(hours);
  const m = Math.floor((hours - h) * 60);
  const s = ((hours - h) * 60 - m) * 60;
  return `${h.toString().padStart(2, '0')}:${m.toString().padStart(2, '0')}:${s.toFixed(2).padStart(5, '0')}`;
}

/**
 * Format Dec in sexagesimal (+DD:MM:SS.s).
 */
export function formatDec(decDeg: number): string {
  const sign = decDeg >= 0 ? '+' : '-';
  const dec = Math.abs(decDeg);
  const d = Math.floor(dec);
  const m = Math.floor((dec - d) * 60);
  const s = ((dec - d) * 60 - m) * 60;
  return `${sign}${d.toString().padStart(2, '0')}:${m.toString().padStart(2, '0')}:${s.toFixed(1).padStart(4, '0')}`;
}
