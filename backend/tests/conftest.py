from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

# Tests must never inherit billable cloud-provider routing from a developer's
# ignored .env file. Set these before test modules import and cache Settings.
for stage in (
    "EXTRACTION",
    "RESOLUTION",
    "SUMMARIZATION",
    "QUERY_PLANNING",
    "ANSWER",
    "CITATION_AUDIT",
    "RESEARCH_MEMORY",
):
    os.environ[f"IW_{stage}_PROVIDER"] = "mock"
    os.environ[f"IW_{stage}_MODEL"] = f"mock-{stage.casefold().replace('_', '-')}-test"
os.environ["IW_EMBEDDING_PROVIDER"] = "mock"
os.environ["IW_EMBEDDING_MODEL"] = "mock-embedding-test"
os.environ["IW_EMBEDDING_DIMENSION"] = "64"
