"""#8342: Review marks every bar where the tie page read ADDED a tie (review/<slug>.ties-added.json)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import review_layout as rl


def test_added_ties_become_suspects(tmp_path):
    score = tmp_path / "love-dance.musicxml"
    (tmp_path / "review").mkdir()
    assert rl.added_tie_flags(score) == []  # no sidecar: nothing to mark
    sidecar = {"added": [{"measure": 4, "number": "4", "staff": 1, "pitch": "G4"}] + [
        {"measure": m, "number": str(m), "staff": 2, "pitch": "C3"} for m in range(5, 13)], "flagged": True}
    (tmp_path / "review" / "love-dance.ties-added.json").write_text(json.dumps(sidecar), encoding="utf-8")
    flags = rl.added_tie_flags(score)
    assert [(f["measure"], f["staff"], f["check"]) for f in flags[:2]] == [(4, 1, "tie_added"), (5, 2, "tie_added")]
    assert len(flags) == 9 and all("worth a look" in f["detail"] for f in flags)
    assert "G4 is held, not struck again" in flags[0]["detail"]


def test_refused_ties_are_marked_too(tmp_path):
    score = tmp_path / "love-dance.musicxml"
    (tmp_path / "review").mkdir()
    sidecar = {"added": [], "unplaced": [{"measure": 1, "number": "1", "staff": 1, "pitch": "F#4", "reason": "not-adjacent"},
                                         {"measure": None, "number": "99", "staff": 1, "pitch": "C4"}]}
    (tmp_path / "review" / "love-dance.ties-added.json").write_text(json.dumps(sidecar), encoding="utf-8")
    assert [(f["measure"], f["check"]) for f in rl.added_tie_flags(score)] == [(1, "tie_unplaced")]
