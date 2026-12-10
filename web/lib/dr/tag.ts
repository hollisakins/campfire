/**
 * A data release's tag. A release is browsed at its own address
 * (`/releases/<tag>/browse`, lib/sources); routes that take a tag as a
 * parameter check its shape here. Tags travel verbatim (case-sensitive).
 * No directive: both sides import this.
 */

/** Same shape the database accepts. */
export const DR_TAG_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$/;

/** A well-formed tag, or null for anything else (never lowercased). */
export function parseDrTag(value: string | null | undefined): string | null {
  if (typeof value !== 'string') return null;
  return DR_TAG_RE.test(value) ? value : null;
}
