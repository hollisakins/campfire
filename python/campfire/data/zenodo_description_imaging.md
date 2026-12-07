<!--
This file stores the template description for the Zenodo record of a CAMPFIRE
imaging data release. This comment is not included.

Edit this file to change default release record produced by `campfire dr
deposit preview TAG`. The text is Markdown (headings, paragraphs, lists,
tables, links, **bold**, *italic*, `code`); Zenodo gets it as HTML.

Available placeholders, written {{name}}:

About the record:
  {{release_name}}      the release's name, e.g. "COSMOS imaging v1.3"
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
so is a heading left with nothing under it. An unknown placeholder is an
error. The rehearsal notice of a sandbox record is added by CAMPFIRE, not by
this file.
-->
CAMPFIRE, the COSMOS Archive of MultiPle-Field Internal Reductions & Extractions, reduces and distributes JWST imaging and spectroscopy of extragalactic deep fields. This record is the data release {{release_name}}.

## What is in this release

{{release_name}} holds {{summary}}.

{{mosaic_tables}}

### What changed

{{what_changed}}

## Reduction

{{software}}

The method as of this release: {{method_docs}}.

## Getting the data

This record holds the release's tables (ECSV and FITS), its documentation and data model, its citation and the list of its data files with the checksum of each (`tables/files.ecsv`): in one archive, `campfire-{{tag}}.tar.gz`, and for convenience beside it. The data files themselves are served by CAMPFIRE: `sh download.sh` in the unpacked archive fetches them and verifies each against its checksum. The large files of an old release may be retired; the tables and checksums in this record remain.

## Citing

Cite this release as:

> {{citation}}

To acknowledge the observations in this release, the program IDs are: {{program_ids}}.

## Links

- Release page: {{release_page_url}}
- File list for programs: {{files_api_url}}
