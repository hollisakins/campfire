// The parts of the docs about the live catalog. A block between
//
//   <!-- live -->
//   <!-- /live -->
//
// (each on its own line, blank lines around it), and a page whose menu entry
// has `live: true` (config.ts), are shown only to a reader who may read the
// live catalog; content.test.ts checks that the rest does not refer to them.
// A release's own copy of a page leaves them out (python/campfire/dr_draft.py).

export interface DocPart {
  text: string;
  live: boolean;
}

/** A page's Markdown, cut at its markers. */
export function docParts(markdown: string): DocPart[] {
  const parts: DocPart[] = [];
  let live = false;
  for (const piece of markdown.split(/^(<!-- \/?live -->)$/m)) {
    if (piece === '<!-- live -->' || piece === '<!-- /live -->') {
      if (live === (piece === '<!-- live -->')) throw new Error(`docs: ${piece} out of place`);
      live = !live;
    } else if (piece.trim()) {
      parts.push({ text: piece, live });
    }
  }
  if (live) throw new Error('docs: <!-- live --> is not closed');
  return parts;
}
