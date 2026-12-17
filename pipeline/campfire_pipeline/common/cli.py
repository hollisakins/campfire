"""Shared Click utilities for cfpipe CLIs."""

import click


def resolve_tiles(field, tiles, grid=None):
    """``--tiles`` as full tile names (``Field.resolve_tiles``), or the
    tiles of ``--grid`` (``Field.grid_tiles``), or ``None`` for neither; a
    name the field can't resolve is a usage error, as is a grid with no
    tiles to build."""
    try:
        if grid:
            if tiles:
                raise click.UsageError(
                    "--grid and --tiles both choose the tiles to build; "
                    "give one.")
            names = field.grid_tiles(grid)
            if not names:
                from campfire_pipeline.imaging import tilingrecord
                raise click.UsageError(
                    tilingrecord.no_tiles_message(field, grid))
            return names
        return field.resolve_tiles(list(tiles) if tiles else None)
    except ValueError as e:
        raise click.UsageError(str(e))


class VariadicOption(click.Option):
    """Click option that consumes multiple space-separated values after a single flag.

    Usage::

        @click.option('--filters', multiple=True, cls=VariadicOption, ...)

    Lets users write ``--filters f444w f200w f115w`` instead of repeating
    the flag (``--filters f444w --filters f200w --filters f115w``).
    """

    def add_to_parser(self, parser, ctx):
        super().add_to_parser(parser, ctx)
        name = self.opts[-1]
        opt = parser._long_opt.get(name)
        if opt is None:
            return
        original_process = opt.process

        def _eat_remaining(value, state):
            original_process(value, state)
            while state.rargs and not state.rargs[0].startswith('-'):
                original_process(state.rargs.pop(0), state)

        opt.process = _eat_remaining
