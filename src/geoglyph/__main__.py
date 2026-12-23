"""Lets `python -m geoglyph` stand in for the `geoglyph` command."""

import sys

from .cli import main

sys.exit(main())
