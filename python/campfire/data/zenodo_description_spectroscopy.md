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
error. 
-->
CAMPFIRE, the COSMOS Archive of Multi-Program, multi-Field, multi-Instrument Reductions & Extractions, is a platform distributing reduced JWST imaging and spectroscopy in extragalactic deep fields. This record covers CAMPFIRE NIRSpec release {{version}}.

## What is in this release

This release holds {{n_spectra}} spectra of {{n_objects}} objects, from {{n_programs}} programs and {{n_observations}} observations. By grating: {{gratings}}.

{{n_inspected}} of the objects have been visually inspected, with redshift quality assigned: {{n_secure}} secure, {{n_probable}} probable, {{n_tentative}} tentative and {{n_impossible}} impossible to determine.

### What changed

{{what_changed}}

## Reduction

The spectra were reduced with campfire-pipeline {{pipeline_versions}}, jwst {{jwst_versions}} and CRDS context {{crds_contexts}}.

Full reduction documentation is available here: {{method_docs}}.

## Getting the data

This record holds all metadata associated with the release (ECSV and FITS tables), the reduction documentation and frozen data model, and enumeration of all data with the checksum of each file (`tables/files.ecsv`). Everything is provided as one archive, `campfire-{{tag}}.tar.gz`. The record provides a stable citation and DOI for the release. The data products themselves are served by CAMPFIRE; access requires a CAMPFIRE account, which can be created [here](/signup). With an account, the NIRSpec spectra can be explored via the interactive browser through the [release page]({{release_page_url}}), or downloaded in bulk with the CAMPFIRE Python client:
```
pip install campfire-jwst
campfire login
campfire pull spec --dr {{tag}} --all
```

## Citing

Cite this release as:

> {{citation}}

To acknowledge the JWST observations in this release, the program IDs are: {{program_ids}}.

## Links

- Release page: {{release_page_url}}
- File list for programs: {{files_api_url}}
