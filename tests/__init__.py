"""Test package bootstrap.

Must run before any `crosswatch` import so the app's data dir (config, log
file) points at a scratch location instead of the real user data dir.
"""

import os
import tempfile

os.environ.setdefault(
    "CROSSWATCH_HOME",
    os.path.join(tempfile.gettempdir(), "crosswatch-test-data"),
)
