"""Run the shell characterization of the outbound chat delivery seam."""
from pathlib import Path
import subprocess

SCRIPT = Path(__file__).resolve().parent / "outbound_delivery_characterization.sh"


def test_outbound_delivery_characterization():
    result = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
