"""Tests of mcp-mailcow (data/Dockerfiles/mcp). Dev only: pip install -r requirements-dev.txt, then pytest tests/mcp."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "data" / "Dockerfiles" / "mcp"))
