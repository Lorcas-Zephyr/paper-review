"""Import paths for the reflection service's legacy and current test suites."""

from __future__ import annotations

import sys
from pathlib import Path


REFLECTION_ROOT = Path(__file__).resolve().parents[1]
LEGACY_REVIEW_ROOT = REFLECTION_ROOT / "member_d" / "review_decision"

for path in (REFLECTION_ROOT, LEGACY_REVIEW_ROOT):
    value = str(path)
    if value not in sys.path:
        sys.path.insert(0, value)
