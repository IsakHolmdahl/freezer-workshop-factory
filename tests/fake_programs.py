"""Write fake executables that run in this test's Python, wherever it is installed."""
import sys

# A "#!<python>" line cannot hold a path with spaces, so start in sh and exec Python.
# Python reads the second and third lines as a string literal and ignores them.
PYTHON_SHEBANG = f"#!/bin/sh\n'''exec' \"{sys.executable}\" \"$0\" \"$@\"\n' '''\n"
