"""``python -m commerce`` — the module-launch form of the commerce shell path.

Imports the console script's main so this root carries the same surface; the
maistro_ext_harness.__main__ precedent for a package's own CLI launched by
module.
"""

from __future__ import annotations

import sys

from commerce.cli import main

if __name__ == "__main__":
    sys.exit(main())
