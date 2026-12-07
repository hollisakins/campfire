<!--
The default page of an imaging data release (one field, every instrument).
This comment is not part of it.

`campfire dr release` fills this in once, when a release is frozen, and writes
the result as the release's draft page (README.md) for you to edit and push.
Edit this file to change the default of every future release; a release's own
page is edited in its draft and with `campfire dr page push`. The text is
Markdown.

Placeholders, written {{name}}:

  {{release_name}}   the release's name, e.g. "COSMOS imaging v1.3"
  {{tag}}            its tag, e.g. "cosmos-v1.3"
  {{field}}          the field, e.g. "COSMOS"
  {{instruments}}    its instruments, e.g. "NIRCam and MIRI"
  {{filters}}        its filters, e.g. "F200W, F277W and F770W"
  {{n_filters}}      how many filters
  {{program_ids}}    the program IDs of the exposures behind the mosaics
                     (empty in a draft: known once the bundle is built)
  {{summary}}        what it holds, in a phrase, e.g. "NIRCam mosaics in 8
                     filters on 20 tiles covering 1,940 arcmin² and MIRI
                     mosaics in 2 filters on 4 tiles covering 210 arcmin²"
  {{mosaic_tables}}  a table of the mosaics (filter, tile, pixel scale,
                     files), one per instrument under its own heading when
                     there are several
  {{what_changed}}   the release's notes; a TODO line when there are none
  {{software}}       the software versions, a list item per instrument
  {{method_docs}}    links to the documentation pages copied with the release

A paragraph, list, table or quote whose placeholder is empty is left out, and
so is a heading left with nothing under it. An unknown placeholder is an error.
-->
## What is in this release

{{release_name}} holds {{summary}}.

{{mosaic_tables}}

### What changed

{{what_changed}}

## Reduction

{{software}}

TODO: one or two sentences on what is specific to this reduction.

The method as of this release: {{method_docs}}.

### Known limitations

- TODO, or delete this section.
