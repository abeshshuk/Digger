"""Digger's tests. Run from the Digger folder:  python3 -m unittest discover -s tests -t .
They never touch your real library: everything runs in a temporary folder."""
import os
import tempfile

os.environ["DIGGER_DATA"] = tempfile.mkdtemp(prefix="digger-test-")
