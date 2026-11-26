"""Parked tabs stay bounded: waiting applications keep their place in the queue, not a tab forever."""
import time

import pytest

from jobhelper import db
from jobhelper.apply import agent, engine


class Page:
    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True

    def is_closed(self):
        return self.closed


@pytest.fixture(autouse=True)
def clean_parked():
    yield
    agent.PARKED.clear()
    agent.PARKED_AT.clear()


def _app(status, n):
    with db.session() as s:
        j = db.Job(source="greenhouse", external_id=f"t{n}", url="u", title="Tech Lead", company=f"Co{n}", status=status)
        s.add(j)
        s.flush()
        a = db.Application(job_id=j.id, portal="greenhouse", mode="auto", status=status)
        s.add(a)
        s.flush()
        return a.id


def _park(app_id, hours_ago):
    agent.PARKED[app_id] = [Page()]
    agent.PARKED_AT[app_id] = time.time() - hours_ago * 3600
    return agent.PARKED[app_id][0]


async def test_tidy_closes_stale_unneeded_and_over_cap_tabs(monkeypatch):
    monkeypatch.setattr(engine, "_park_hours", lambda: 2)
    old_wait = _park(_app("needs_user", 1), 5)            # waited past park_tab_hours
    gone = _park(_app("apply_yourself", 2), 0.1)          # nobody needs this tab
    review = _park(_app("awaiting_review", 3), 6)         # the filled form waits for the review hold
    fresh = [_park(_app("needs_user", 10 + i), 0.1 * (i + 1)) for i in range(4)]   # 4 recent, cap is 3
    out = await engine.tidy_tabs()
    assert old_wait.closed and gone.closed and not review.closed
    assert [p.closed for p in fresh] == [False, False, False, True]            # oldest over the cap closes
    assert out == {"closed": 3, "parked": 4}
    with db.session() as s:                                                    # the queue itself is untouched
        assert s.query(db.Application).filter_by(status="needs_user").count() == 5


async def test_cancelled_run_closes_its_tabs_and_blocked_run_parks_them(tmp_path, monkeypatch):
    class Ctx:
        def __init__(self, i):
            self.application_id, self.blocker, self.result = i, {"kind": "question"}, None

    class BrowserCtx:
        def __init__(self, pages):
            self.pages = pages

    tab = Page()
    await agent._settle_tabs(Ctx(1), tmp_path, BrowserCtx([tab]), set(), result_pending=False)   # cancelled
    assert tab.closed and 1 not in agent.PARKED

    tab = Page()
    monkeypatch.setattr(agent, "_screenshot", _noop)
    await agent._settle_tabs(Ctx(2), tmp_path, BrowserCtx([tab]), set(), result_pending=True)    # blocked
    assert not tab.closed and agent.PARKED[2] == [tab] and 2 in agent.PARKED_AT


async def _noop(*_):
    return None

