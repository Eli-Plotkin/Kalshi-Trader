"""Make autoresearch/ and misprice_discovery/ importable as flat module roots."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for d in (os.path.join(HERE, os.pardir), os.path.join(HERE, os.pardir, os.pardir, "misprice_discovery")):
    d = os.path.abspath(d)
    if d not in sys.path:
        sys.path.insert(0, d)
