<!--
The default page of an imaging data release (one field, every instrument).
This comment is not part of it.

`campfire dr release` fills this in once, when a release is frozen, and writes
the result as the release's draft page (README.md) for you to edit and push.
Edit this file to change the default of every future release; a release's own
page is edited in its draft and with `campfire dr page push`. The text is
Markdown.

Placeholders, written {{name}}:

  {{release_name}}   the release's name, e.g. "COSMOS imaging release v1.3"
  {{version}}        its version, e.g. "v1.3"
  {{tag}}            its tag, e.g. "cosmos-v1.3"
  {{field}}          the field, e.g. "COSMOS"
  {{instruments}}    its instruments, e.g. "NIRCam and MIRI"
  {{filters}}        its filters, e.g. "F200W, F277W and F770W"
  {{n_filters}}      how many filters
  {{program_ids}}    the program IDs of the exposures behind the mosaics
                     (empty in a draft: known once the bundle is built)

  For each instrument, {{nircam_...}} below; the same with miri_, acswfc_ and
  wfc3ir_. All are empty for an instrument the release does not hold, so a
  paragraph about it is left out.
  {{nircam_n_filters}}how many filters
  {{nircam_filters}}  the filters, e.g. "F115W, F150W and F444W"
  {{nircam_n_tiles}}  how many tiles
  {{nircam_n_mosaics}}how many mosaics
  {{nircam_area}}     area covered, in arcmin², e.g. "1,940"
  {{nircam_table}}    a table of the mosaics (filter, tile, pixel
                               scale, files)
  {{nircam_pipeline_version}}  campfire-pipeline version
  {{nircam_jwst_version}}      jwst version
  {{nircam_crds_context}}      CRDS context

  One block for every instrument at once (not used below):
  {{summary}}        what it holds, in a phrase, e.g. "NIRCam mosaics in 8
                     filters on 20 tiles covering 1,940 arcmin² and MIRI
                     mosaics in 2 filters on 4 tiles covering 210 arcmin²"
  {{mosaic_tables}}  a table of the mosaics (filter, tile, pixel scale,
                     files), one per instrument under its own heading when
                     there are several
  {{what_changed}}   the release's notes; a TODO line when there are none
  {{software}}       the software versions, a list item per instrument
  {{method_docs}}    links to the documentation pages copied with the release
                     (not used below: the release page lists them)

A paragraph, list, table or quote whose placeholder is empty is left out, and
so is a heading left with nothing under it. An unknown placeholder is an error.
-->
## What is in this release

This release holds {{instruments}} imaging of the {{field}} field.

### NIRCam

NIRCam mosaics in {{nircam_n_filters}} filters ({{nircam_filters}}) on {{nircam_n_tiles}} tiles, covering {{nircam_area}} arcmin².

{{nircam_table}}

### MIRI

MIRI mosaics in {{miri_n_filters}} filters ({{miri_filters}}) on {{miri_n_tiles}} tiles, covering {{miri_area}} arcmin².

{{miri_table}}

### What changed

{{what_changed}}

## Reduction

NIRCam was reduced with campfire-pipeline {{nircam_pipeline_version}}, jwst {{nircam_jwst_version}} and CRDS context {{nircam_crds_context}}.

MIRI was reduced with campfire-pipeline {{miri_pipeline_version}}, jwst {{miri_jwst_version}} and CRDS context {{miri_crds_context}}.

TODO: one or two sentences on what is specific to this reduction.

### Known limitations

- TODO, or delete this section.
