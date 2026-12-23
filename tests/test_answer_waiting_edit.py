"""Two answers within a second each keep the log as it was before them (#8584)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import answer_waiting_edit  # noqa: E402


def test_each_answer_keeps_its_own_copy_of_the_log(tmp_path, monkeypatch):
    monkeypatch.setattr(answer_waiting_edit, "is_open", lambda: False)
    monkeypatch.setattr(answer_waiting_edit.time, "strftime", lambda _f: "20261223-123012")
    log = tmp_path / "review" / "tiny.events.jsonl"
    log.parent.mkdir()
    log.write_bytes(b'{"kind": "withdraw"}\n')
    states = []
    for midi in ("55", "58", "67"):
        states.append(log.read_bytes())
        assert answer_waiting_edit.main(["tiny", "38", "2", "1", midi, "1", "--why", "t", "--library", str(tmp_path), "--go"]) == 0
    copies = sorted(log.parent.glob("*.pre-answer-*"), key=lambda p: len(p.name))
    assert [p.read_bytes() for p in copies] == states
