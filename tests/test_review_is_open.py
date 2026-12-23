"""install_review_desk.is_open: a script that edits Review's files must not run while Review does (#8535)."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from install_review_desk import is_open  # noqa: E402


@pytest.mark.skipif(sys.platform != "win32", reason="Review runs on Windows")
def test_open_only_while_that_very_exe_runs(tmp_path):
    exe = tmp_path / "MidiTutor.exe"
    assert not is_open(exe)
    shutil.copy2(Path(os.environ["SystemRoot"]) / "System32" / "PING.EXE", exe)
    running = subprocess.Popen([str(exe), "-n", "30", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        assert is_open(exe)
    finally:
        running.kill()
        running.wait()
    assert not is_open(exe)
    assert exe.is_file()
