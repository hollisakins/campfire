# campfire-layout

The directory and storage-key layout of [CAMPFIRE](https://campfire-jwst.org),
the archive of JWST imaging and spectroscopy reductions: where each product
lives under a local data directory (`$CAMPFIRE_ROOT`), the object-storage key
it is published at, and the mapping between the two.

It has no dependencies and is used by the `campfire` client
([`campfire-jwst`](https://pypi.org/project/campfire-jwst/)), which installs it
at its own version, and by the `cfpipe` reduction pipeline. You don't need to
install it yourself.

Source: [`layout/`](https://github.com/hollisakins/campfire/tree/main/layout) in
the CAMPFIRE repository.
