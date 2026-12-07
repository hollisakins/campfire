<!--
This file stores the template description for the Zenodo record of a CAMPFIRE
imaging data release. This comment is not included.

Edit this file to change default release record produced by `campfire dr
deposit preview TAG`. The text is Markdown (headings, paragraphs, lists,
tables, links, **bold**, *italic*, `code`); Zenodo gets it as HTML.

Available placeholders, written {{name}}:

About the record:
  {{release_name}}      the release's name, e.g. "COSMOS imaging release v1.3"
  {{version}}           its version, e.g. "v1.3"
  {{tag}}               its tag, e.g. "cosmos-v1.3"
  {{citation}}          how to cite it: authors, date, title, DOI
  {{doi}}               the DOI of this record
  {{release_page_url}}  the release's page on the portal
  {{files_api_url}}     the API route that lists its files
  {{page}}              the release's whole written page (not used below)

About the data:
  {{field}}             the field, e.g. "COSMOS"
  {{instruments}}       its instruments, e.g. "NIRCam and MIRI"
  {{filters}}           its filters, e.g. "F200W, F277W and F770W"
  {{n_filters}}         how many filters

  For each instrument, {{nircam_...}} below; the same with miri_, acswfc_ and
  wfc3ir_. All are empty for an instrument the release does not hold, so a
  paragraph about it is left out.
  {{nircam_n_filters}}         how many filters
  {{nircam_filters}}           the filters, e.g. "F115W, F150W and F444W"
  {{nircam_n_tiles}}           how many tiles
  {{nircam_n_mosaics}}         how many mosaics
  {{nircam_area}}              area covered, in arcmin², e.g. "1,940"
  {{nircam_table}}             a table of the mosaics (filter, tile, pixel
                               scale, files)
  {{nircam_pipeline_version}}  campfire-pipeline version
  {{nircam_jwst_version}}      jwst version
  {{nircam_crds_context}}      CRDS context

  One block for every instrument at once (not used below):
  {{summary}}           what it holds per instrument, in a phrase, e.g.
                        "NIRCam mosaics in 8 filters on 20 tiles covering
                        1,940 arcmin² and MIRI mosaics in 2 filters on 4
                        tiles covering 210 arcmin²" (a phrase, because the
                        number of instruments varies)
  {{mosaic_tables}}     a table of the mosaics (filter, tile, pixel scale,
                        files), one per instrument
  {{program_ids}}       the program IDs of the exposures behind the mosaics,
                        e.g. "1837, 2561" (from the mosaic_inputs table; known
                        once the release's bundle is built)
  {{what_changed}}      the release's notes (empty when it has none)
  {{software}}          the software versions, a list item per instrument
  {{method_docs}}       links to the release's documentation pages

A paragraph, list, table or quote whose placeholder is empty is left out, and
so is a heading left with nothing under it. An unknown placeholder gives an
error.
-->
CAMPFIRE, the COSMOS Archive of MultiPle-Field Internal Reductions & Extractions, is a platform distributing reduced JWST imaging and spectroscopy in extragalactic deep fields. This record covers CAMPFIRE {{field}} imaging release {{version}}. 
<!-- add release date? or does zenodo already handle that? -->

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

Full reduction documentation is available here: {{method_docs}}.

## Getting the data

This record holds all metadata associated with the release (ECSV and FITS tables), the reduction documentation and frozen data model, and enumeration of all data with the checksum of each file (`tables/files.ecsv`). These tables are provided individually and as one archive, `campfire-{{tag}}.tar.gz` for convenience. The record provides a stable citation and DOI for the release. The data themselves are served by CAMPFIRE: `sh download.sh` in the unpacked archive fetches them and verifies each against its checksum. 
<!-- The large files of an old release may be retired; the tables and checksums in this record remain. HBA: removed, can edit zenodo description for retired releases-->

## Citing

Cite this release as:

> {{citation}}

To acknowledge the observations in this release, the program IDs are: {{program_ids}}.

## Links

- Release page: {{release_page_url}}
- File list for programs: {{files_api_url}}
