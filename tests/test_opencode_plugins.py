"""Runs the Node tests for the ASF OpenCode plugins (skipped when node is missing)."""
import shutil
import subprocess
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parent.parent / "harness-configs" / "asf-opencode"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_asf_compactions_plugin():
    result = subprocess.run(["node", "--test", "asf_compactions_test.mjs"], cwd=HARNESS,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
