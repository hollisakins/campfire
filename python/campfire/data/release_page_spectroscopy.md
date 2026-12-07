<!--
The default page of a spectroscopy (NIRSpec) data release. This comment is not
part of it.

`campfire dr release` fills this in once, when a release is frozen, and writes
the result as the release's draft page (README.md) for you to edit and push.
Edit this file to change the default of every future release; a release's own
page is edited in its draft and with `campfire dr page push`. The text is
Markdown.

Placeholders, written {{name}}. Every number counts the public programs only.

  {{release_name}}    the release's name, e.g. "NIRSpec release v1.0"
  {{version}}         its version, e.g. "v1.0"
  {{tag}}             its tag, e.g. "nirspec-v1.0"
  {{n_spectra}}       spectra in the release
  {{n_objects}}       objects they belong to
  {{n_programs}}      programs they come from
  {{n_observations}}  observations they come from
  {{gratings}}        spectra per grating, most first, e.g. "1,023 PRISM,
                      210 G395M and 12 G235M"
  {{n_inspected}}     objects with a visually inspected redshift (any grade)
  {{n_secure}}        ... graded secure
  {{n_probable}}      ... graded probable
  {{n_tentative}}     ... graded tentative
  {{n_impossible}}    ... graded impossible to determine
  {{program_ids}}     the JWST program IDs, e.g. "1345, 2565" (not used
                      below: the release's citation text lists them)
  {{photometry}}      the photometric catalogs objects are matched to, e.g.
                      "COSMOS v1.2 (cosmos)" (not used below)
  {{what_changed}}    the release's notes; a TODO line when there are none
  {{pipeline_versions}}  campfire-pipeline version(s) of the spectra; a
                      count when there are more than three
  {{jwst_versions}}   jwst version(s)
  {{crds_contexts}}   CRDS context(s)
  {{software}}        the three above as one list item (not used below)
  {{method_docs}}     links to the documentation pages copied with the release
                      (not used below: the release page lists them)
  {{metadata_url}}    the release's own programs and observations pages

A paragraph, list, table or quote whose placeholder is empty is left out, and
so is a heading left with nothing under it. An unknown placeholder is an error.
-->
## What is in this release

This release holds {{n_spectra}} spectra of {{n_objects}} objects, from {{n_programs}} programs and {{n_observations}} observations. By grating: {{gratings}}.

{{n_inspected}} of the objects have been visually inspected, with redshift quality assigned: {{n_secure}} secure, {{n_probable}} probable, {{n_tentative}} tentative and {{n_impossible}} impossible to determine.

The programs and observations of the release are listed under [metadata]({{metadata_url}}).

### What changed

{{what_changed}}

## Reduction

The spectra were reduced with campfire-pipeline {{pipeline_versions}}, jwst {{jwst_versions}} and CRDS context {{crds_contexts}}.

TODO: one or two sentences on what is specific to this reduction.

### Known limitations

- TODO, or delete this section.
