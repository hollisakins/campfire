<!--
The description of a CAMPFIRE data release's Zenodo record. This comment is
not part of it.

Edit this file to change what every release's record says;
`campfire dr deposit preview TAG` shows the result for one release. The text
is Markdown (headings, paragraphs, lists, tables, links, **bold**, *italic*,
`code`); Zenodo gets it as HTML.

Placeholders, written {{name}}:

  {{release_name}}      the release's name, e.g. "NIRSpec data release v1.0",
                        "COSMOS imaging v1.3"
  {{tag}}               its tag, e.g. "nirspec-v1.0"
  {{summary}}           its headline numbers, e.g. "1,234 spectra of 1,100
                        objects from 12 programs" (public data only; not used
                        below: the page opens with them)
  {{page}}              the release's written page, the text its release page
                        shows and its archive's README carries
  {{citation}}          how to cite it: authors, date, title, DOI
  {{program_ids}}       the JWST program IDs of its public spectra (empty for
                        an imaging release)
  {{doi}}               the DOI of this record
  {{release_page_url}}  the release's page on the portal
  {{files_api_url}}     the API route that lists its files

A paragraph, list, table or quote whose placeholder is empty is left out, and
so is a heading left with nothing under it. An unknown placeholder is an
error. The rehearsal notice of a sandbox record is added by CAMPFIRE, not by
this file.
-->
CAMPFIRE, the COSMOS Archive of MultiPle-Field Internal Reductions & Extractions, reduces and distributes JWST imaging and spectroscopy of extragalactic deep fields. This record is the data release {{release_name}}.

{{page}}

## Getting the data

This record holds the release's tables (ECSV and FITS), its documentation and data model, its citation and the list of its data files with the checksum of each (`tables/files.ecsv`): in one archive, `campfire-{{tag}}.tar.gz`, and for convenience beside it. The data files themselves are served by CAMPFIRE: `sh download.sh` in the unpacked archive fetches them and verifies each against its checksum. The large files of an old release may be retired; the tables and checksums in this record remain.

## Citing

Cite this release as:

> {{citation}}

To acknowledge the JWST observations in this release, the program IDs are: {{program_ids}}.

## Links

- Release page: {{release_page_url}}
- File list for programs: {{files_api_url}}
