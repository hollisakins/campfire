<!--
This file stores the template description for the Zenodo record of a CAMPFIRE
spectroscopy (NIRSpec) data release. This comment is not included.

Edit this file to change default release record produced by `campfire dr
deposit preview TAG`. The text is Markdown (headings, paragraphs, lists,
tables, links, **bold**, *italic*, `code`); Zenodo gets it as HTML.

Available placeholders, written {{name}}:

About the record:
  {{release_name}}      the release's name, e.g. "NIRSpec release v1.0"
  {{version}}           its version, e.g. "v1.0"
  {{tag}}               its tag, e.g. "nirspec-v1.0"
  {{citation}}          how to cite it: authors, date, title, DOI
  {{doi}}               the DOI of this record
  {{release_page_url}}  the release's page on the portal
  {{files_api_url}}     the API route that lists its files
  {{page}}              the release's whole written page (not used below)

About the data (public programs only):
  {{n_spectra}}         spectra in the release
  {{n_objects}}         objects they belong to
  {{n_programs}}        programs they come from
  {{n_observations}}    observations they come from
  {{gratings}}          spectra per grating, most first, e.g. "1,023 PRISM,
                        210 G395M and 12 G235M"
  {{n_inspected}}       objects with a visually inspected redshift (any grade)
  {{n_secure}}          ... graded secure
  {{n_probable}}        ... graded probable
  {{n_tentative}}       ... graded tentative
  {{n_impossible}}      ... graded impossible to determine
  {{program_ids}}       the JWST program IDs, e.g. "1345, 2565"
  {{photometry}}        the photometric catalogs objects are matched to, e.g.
                        "COSMOS v1.2 (cosmos)" (not used below)
  {{summary}}           the headline numbers as one phrase (not used below)
  {{what_changed}}      the release's notes (empty when it has none)
  {{pipeline_versions}}  campfire-pipeline version(s) of the spectra; a
                        count when there are more than three
  {{jwst_versions}}     jwst version(s)
  {{crds_contexts}}     CRDS context(s)
  {{software}}          the three above as one list item (not used below)
  {{method_docs}}       links to the release's documentation pages
  {{metadata_url}}      the release's programs and observations pages

A paragraph, list, table or quote whose placeholder is empty is left out, and
so is a heading left with nothing under it. An unknown placeholder is an
error. The rehearsal notice of a sandbox record is added by CAMPFIRE, not by
this file.
-->
CAMPFIRE, the COSMOS Archive of MultiPle-Field Internal Reductions & Extractions, reduces and distributes JWST imaging and spectroscopy of extragalactic deep fields. This record is CAMPFIRE NIRSpec release {{version}}.

## What is in this release

This release holds {{n_spectra}} spectra of {{n_objects}} objects, from {{n_programs}} programs and {{n_observations}} observations. By grating: {{gratings}}.

{{n_inspected}} of the objects have a visually inspected redshift: {{n_secure}} secure, {{n_probable}} probable, {{n_tentative}} tentative and {{n_impossible}} impossible to determine.

### What changed

{{what_changed}}

## Reduction

The spectra were reduced with campfire-pipeline {{pipeline_versions}}, jwst {{jwst_versions}} and CRDS context {{crds_contexts}}.

The method as of this release: {{method_docs}}.

## Getting the data

This record holds the release's tables (ECSV and FITS), its documentation and data model, its citation and the list of its data files with the checksum of each (`tables/files.ecsv`): in one archive, `campfire-{{tag}}.tar.gz`, and for convenience beside it. The data files themselves are served by CAMPFIRE: `sh download.sh` in the unpacked archive fetches them and verifies each against its checksum. The large files of an old release may be retired; the tables and checksums in this record remain.

## Citing

Cite this release as:

> {{citation}}

To acknowledge the JWST observations in this release, the program IDs are: {{program_ids}}.

## Links

- Release page: {{release_page_url}}
- File list for programs: {{files_api_url}}
