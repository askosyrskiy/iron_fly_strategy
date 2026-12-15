"""cookies_from holds Cookies off until a clock. release_buffer_* lets tight grids widen with a dead zone."""

from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest

from iron_fly_strategy.book import FlyBook
from iron_fly_strategy.config_state import apply_config_state, cookies_on, cookies_released
from iron_fly_strategy.spec import parse_spec

_ET = ZoneInfo("America/New_York")

BASE = """\
regime: "±30/35"
em_latch: true
cookies_below_em_pct: 50
cookies_below_em: 30
cookies_min_flies: 1
picks:
  - at_em: 35
    regime: "±15/20"
  - at_em: 25
    regime: "±7.5/10"
"""
BUFFERED = BASE + "release_buffer_em: 5\nrelease_buffer_em_pct: 10\n"


def _book() -> FlyBook:
    book = FlyBook()
    book.open_fly(6000, 22.0, 50, datetime(2026, 12, 14, 10, 30, tzinfo=_ET))
    return book


def _step(text, book, state, *, em, pct, wall=time(14, 0)):
    spec = parse_spec(text)
    return apply_config_state(
        spec,
        book,
        spot=6000,
        em_pct=pct,
        wall=wall,
        wing_width=None,
        wings=spec.wings,
        em_now=em,
        regime_latch=state.regime_latch or None if state else None,
        pick_fired=state.pick_fired if state else None,
    )


def test_new_fields_parse_and_validate():
    auto = parse_spec('cookies_from: "13:00"\nrelease_buffer_em: 5\nrelease_buffer_em_pct: 10\n').auto
    assert auto["cookies_from"] == "13:00"
    assert auto["release_buffer_em"] == 5.0
    assert auto["release_buffer_em_pct"] == 10.0
    with pytest.raises(ValueError, match="cookies_from"):
        parse_spec('cookies_from: "soon"\n')
    with pytest.raises(ValueError, match="release_buffer_em"):
        parse_spec("release_buffer_em: -1\n")


def test_cookies_from_holds_cookies_off_until_the_clock():
    auto = parse_spec(BASE + 'cookies_from: "13:00"\n').auto
    low = dict(em_pct=40, em_now=25, open_flies=1)
    assert cookies_on(auto, wall=time(12, 59, 59), **low) is False
    assert cookies_on(auto, wall=time(13, 0), **low) is True
    # No clock passed: the old behavior.
    assert cookies_on(auto, **low) is True


def test_cookies_from_keeps_the_pick_grid_before_the_clock():
    text = BASE + 'cookies_from: "13:00"\n'
    book = _book()
    early = _step(text, book, None, em=24, pct=40, wall=time(11, 30))
    assert early.regime == "s1"  # the EM 25 pick, not cookies
    late = _step(text, book, early, em=24, pct=40, wall=time(13, 0))
    assert late.regime == "cookies"


def test_without_a_buffer_cookies_never_releases():
    book = _book()
    state = _step(BASE, book, None, em=24, pct=40)
    assert state.regime == "cookies"
    state = _step(BASE, book, state, em=45, pct=90)
    assert state.regime == "cookies"
    assert cookies_released(parse_spec(BASE).auto, em_pct=90, em_now=45) is False


def test_cookies_releases_only_at_cut_plus_buffer_and_then_widens():
    book = _book()
    state = _step(BUFFERED, book, None, em=24, pct=40)
    assert state.regime == "cookies"
    # Dead zone: over the 30 cut, under 35 and 60%.
    state = _step(BUFFERED, book, state, em=33, pct=55)
    assert state.regime == "cookies"
    # EM reaches 35 (30 + 5): cookies lets go. The EM 25 pick (25 + 5 = 30) lets go too, but the
    # EM 35 pick fired at 24 and is held until 40, so the grid is the +-15/20 row, not full wide.
    state = _step(BUFFERED, book, state, em=35, pct=55)
    assert state.regime == "s3"
    state = _step(BUFFERED, book, state, em=40, pct=55)
    assert state.regime_latch != "cookies"


def test_pct_buffer_releases_cookies_on_its_own():
    book = _book()
    state = _step(BUFFERED, book, None, em=24, pct=40)
    state = _step(BUFFERED, book, state, em=26, pct=59.9)
    assert state.regime == "cookies"
    state = _step(BUFFERED, book, state, em=26, pct=60)
    assert state.regime != "cookies"


def test_no_flip_flop_on_the_edge():
    """A reading wobbling around the 30 cut stays in cookies, not on and off."""
    book = _book()
    state = _step(BUFFERED, book, None, em=29, pct=40)
    seen = []
    for em in (31, 29, 33, 29.9, 34.9, 30.5, 28):
        state = _step(BUFFERED, book, state, em=em, pct=45)
        seen.append(state.regime)
    assert set(seen) == {"cookies"}


def test_reentry_needs_strictly_under_the_cut():
    book = _book()
    state = _step(BUFFERED, book, None, em=24, pct=40)
    state = _step(BUFFERED, book, state, em=40, pct=70)
    assert state.regime != "cookies"
    state = _step(BUFFERED, book, state, em=31, pct=45)  # back in the dead zone, still out
    assert state.regime != "cookies"
    state = _step(BUFFERED, book, state, em=29.9, pct=45)
    assert state.regime == "cookies"


def test_fired_em_regime_pick_widens_after_its_buffer():
    text = BUFFERED.replace("cookies_below_em_pct: 50\ncookies_below_em: 30\ncookies_min_flies: 1\n", "")
    book = FlyBook()
    state = _step(text, book, None, em=24, pct=40)
    assert state.regime == "s1"  # EM 25 pick fired (and the 35 pick, tighter wins)
    state = _step(text, book, state, em=29, pct=40)  # over 25, under 30: held
    assert state.regime == "s1"
    state = _step(text, book, state, em=30, pct=40)  # 25 + 5: the 25 pick lets go, 35 pick still held
    assert state.regime == "s3"
    state = _step(text, book, state, em=39.9, pct=40)  # under 35 + 5: still held
    assert state.regime == "s3"
    state = _step(text, book, state, em=40, pct=40)  # both released: wide again
    assert state.regime == "s6"
    # Fires again when EM drops back under.
    state = _step(text, book, state, em=24, pct=40)
    assert state.regime == "s1"


def test_without_a_buffer_a_fired_pick_stays_tight():
    text = BASE.replace("cookies_below_em_pct: 50\ncookies_below_em: 30\ncookies_min_flies: 1\n", "")
    book = FlyBook()
    state = _step(text, book, None, em=24, pct=40)
    state = _step(text, book, state, em=60, pct=95)
    assert state.regime == "s1"


def test_clock_pick_still_holds_while_em_picks_release():
    text = (
        BUFFERED.replace("cookies_below_em_pct: 50\ncookies_below_em: 30\ncookies_min_flies: 1\n", "")
        + 'picks_extra: 1\n'
    )
    text = text.replace("picks_extra: 1\n", "")
    text = text.replace("picks:\n", 'picks:\n  - at_time: "13:00"\n    regime: "±20/25"\n', 1)
    book = FlyBook()
    state = _step(text, book, None, em=24, pct=40, wall=time(14, 0))
    state = _step(text, book, state, em=60, pct=95, wall=time(14, 1))
    assert state.regime == "s4"
