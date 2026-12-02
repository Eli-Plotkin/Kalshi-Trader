"""H1: passing tests never fall below the baseline. Tests may move; they may not vanish.

Reads the JUnit XML that `make test` writes. Protected file: agents cannot edit it.

Usage: python scripts/gates/check_test_floor.py path/to/junit.xml
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET

FLOOR = 1091         # passing tests on 2026-12-02: 996 app tests + 95 gate self-tests


def passed(junit_path: str) -> int:
    root = ET.parse(junit_path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    total = 0
    for s in suites:
        total += (int(s.get("tests", 0)) - int(s.get("failures", 0))
                  - int(s.get("errors", 0)) - int(s.get("skipped", 0)))
    return total


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    n = passed(argv[1])
    if n < FLOOR:
        print(f"H1: {n} tests passed, below the floor of {FLOOR}. Tests may move but not vanish.",
              file=sys.stderr)
        return 1
    print(f"test floor: ok ({n} passed, floor {FLOOR})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
