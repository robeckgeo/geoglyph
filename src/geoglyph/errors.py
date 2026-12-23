"""The one exception this package raises for problems a caller can fix."""


class GeoglyphError(Exception):
    """A raster, style or option that cannot be used, with a message that says what to change."""
