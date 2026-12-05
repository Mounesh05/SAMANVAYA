"""Every GET route, called by every role of another organisation with organisation A's ids, returns none
of A's data. Runs the sweep script in its own process (it must set DB_NAME before the app is imported).
Needs a local MongoDB; skipped without one."""
import os
import subprocess
import sys

import pytest
from pymongo import MongoClient
from pymongo.errors import PyMongoError

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _mongo_available():
    try:
        MongoClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=1000).admin.command("ping")
        return True
    except PyMongoError:
        return False


@pytest.mark.skipif(not _mongo_available(), reason="needs a local MongoDB")
def test_no_route_returns_another_organisations_data():
    result = subprocess.run([sys.executable, "scripts/cross_org_leak_sweep.py"], cwd=BACKEND, capture_output=True,
                            text=True, timeout=1500)
    report = "\n".join(line for line in result.stdout.splitlines() if line.startswith(("checked", "control", "LEAK", "SWEEP")))
    assert result.returncode == 0, report
