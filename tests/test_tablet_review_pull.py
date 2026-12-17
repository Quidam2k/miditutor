"""tablet_review_pull (#8260): carries the tablet's review outbox to Pinocchio once, never twice,
and marks lines sent on the tablet only after they are confirmed there."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import tablet_review_pull as pull  # noqa: E402

ID1 = "11111111-1111-4111-8111-111111111111"
ID2 = "22222222-2222-4222-8222-222222222222"


def ev(i, sent=False):
    e = {"slug": "tune", "id": i, "kind": "mark", "ts": 1, "system": 0, "measure": 2, "origin": "pinocchio"}
    if sent:
        e["sent"] = True
    return e


class FakePage:
    """The tablet tab: evaluate() reads or marks its localStorage outbox."""

    def __init__(self, lines):
        self.raw = json.dumps(lines)

    def evaluate(self, js, arg=None):
        if arg is None:
            return self.raw
        lines = json.loads(self.raw)
        n = 0
        for o in lines:
            if o["id"] in arg and not o.get("sent"):
                o["sent"] = True
                n += 1
        self.raw = json.dumps(lines)
        return n


class FakeMac:
    def __init__(self, fail_append=False, lose_append=False):
        self.lines, self.fail_append, self.lose_append = [], fail_append, lose_append

    def ids(self, host, slugs):
        return {json.loads(line)["id"] for line in self.lines}

    def append(self, host, lines):
        if self.fail_append:
            raise pull.Failure("ssh died")
        if not self.lose_append:  # lose = a prune on the Mac renamed the file under the append
            self.lines += [line.strip() for line in lines]


@pytest.fixture
def mac(monkeypatch, tmp_path):
    m = FakeMac()
    monkeypatch.setattr(pull, "read_home_ids", m.ids)
    monkeypatch.setattr(pull, "append_lines", m.append)
    monkeypatch.setattr(pull, "REPO_ROOT", tmp_path)
    return m


def test_select_fresh_skips_sent_home_bad_and_repeats():
    out = [ev(ID1), ev(ID2, sent=True), ev(ID1), {"slug": "Bad Slug", "id": "x", "kind": "mark", "ts": 1}, "junk"]
    fresh, already, bad = pull.select_fresh(out, set())
    assert [e["id"] for e in fresh] == [ID1] and already == 0 and bad == 2
    assert "sent" not in fresh[0]
    fresh, already, _ = pull.select_fresh(out, {ID1})
    assert fresh == [] and already == 2


def test_sends_once_marks_sent_and_rerun_adds_nothing(mac, tmp_path):
    page = FakePage([ev(ID1), ev(ID2)])
    assert pull.run_with_page(page, "mac", False) == 0
    assert sorted(json.loads(x)["id"] for x in mac.lines) == [ID1, ID2]
    assert all(o["sent"] for o in json.loads(page.raw))
    assert list((tmp_path / "data" / "tablet_review_backup").iterdir())
    assert pull.run_with_page(page, "mac", False) == 0
    assert len(mac.lines) == 2


def test_crash_after_append_before_marking_does_not_double(mac):
    page = FakePage([ev(ID1)])
    mac.lines.append(json.dumps(ev(ID1)))  # an earlier run appended, then died before marking
    assert pull.run_with_page(page, "mac", False) == 0
    assert len(mac.lines) == 1
    assert json.loads(page.raw)[0]["sent"] is True


@pytest.mark.parametrize("how", ["fail_append", "lose_append"])
def test_failed_or_lost_append_leaves_tablet_unmarked(mac, how):
    setattr(mac, how, True)
    page = FakePage([ev(ID1)])
    with pytest.raises(pull.Failure):
        pull.run_with_page(page, "mac", False)
    assert "sent" not in json.loads(page.raw)[0]
    setattr(mac, how, False)
    assert pull.run_with_page(page, "mac", False) == 0
    assert len(mac.lines) == 1


def test_dry_run_changes_nothing(mac):
    page = FakePage([ev(ID1)])
    assert pull.run_with_page(page, "mac", True) == 0
    assert mac.lines == [] and "sent" not in json.loads(page.raw)[0]
