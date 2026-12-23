"""GDAL settings that hold only while this package works.

Importing the package changes nothing in the host program. Exceptions and options are switched on for
the calling thread, inside :func:`gdal_env`, and put back afterwards.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from osgeo import gdal, ogr, osr


@contextmanager
def gdal_env(**options: str) -> Iterator[None]:
    """Runs a block with GDAL errors raised as exceptions and with the given options, on this thread only."""
    with (
        gdal.ExceptionMgr(useExceptions=True),
        ogr.ExceptionMgr(useExceptions=True),
        osr.ExceptionMgr(useExceptions=True),
        gdal.config_options(options, thread_local=True),
    ):
        yield
