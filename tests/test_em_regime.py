"""Current EM $ picks the credit-table row and can widen on the next print."""

from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest

from iron_fly_strategy.book import FlyBook
from iron_fly_strategy.config_state import apply_config_state
from iron_fly_strategy.spec import parse_spec

_ET = ZoneInfo("America/New_York")
_WALL = time(10, 40)

SPEC = """\
regime: "±15/20"
em_regime: true
credit_regime: false
cookies_below_em_pct: 50
cookies_min_flies: 1
stop: 0
picks:
  - at_time: "15:00"
    stop: 1
"""


def _apply(
    spec_text: str,
    *,
    em_now: float | None,
    em_pct: float | None = 70,
    wall: time = _WALL,
    book: FlyBook | None = None,
    latch: str | None = None,
    em_low: float | None = None,
    pick_fired: frozenset[int] | None = None,
):
    spec = parse_spec(spec_text)
    return apply_config_state(
        spec,
        book or FlyBook(),
        spot=6000,
        em_pct=em_pct,
        wall=wall,
        wing_width=None,
        wings=spec.wings,
        em_now=em_now,
        regime_latch=latch,
        em_low=em_low,
        pick_fired=pick_fired,
    )


def test_sixty_wide_is_a_wing_choice_and_latches_credit():
    spec = parse_spec("wings: 60\nwing_steps: [60, 50, 40, 30, 20]\n")
    assert spec.wings == "60"
    assert spec.auto["wing_steps"] == [60, 50, 40, 30, 20]
    book = FlyBook()
    book.open_fly(6000, 30.0, 60, datetime(2026, 11, 20, 10, 30, tzinfo=_ET))
    assert book.regime_credit == 30.0
    book.open_fly(6010, 12.0, 40, datetime(2026, 11, 20, 11, 0, tzinfo=_ET))
    assert book.regime_credit == 30.0


def test_em_regime_flag_parses_and_defaults_off():
    assert parse_spec("em_regime: true\n").auto["em_regime"] is True
    assert parse_spec("em_regime: false\n").auto["em_regime"] is False
    assert "em_regime" not in parse_spec("wings: 50\n").auto
    with pytest.raises(ValueError, match="em_regime"):
        parse_spec("em_regime: maybe\n")


def test_em_dollars_use_the_credit_table_and_ignore_the_desk_cap():
    assert _apply(SPEC, em_now=14.99).regime == "s1"
    assert _apply(SPEC, em_now=15).regime == "s2"
    assert _apply(SPEC, em_now=19).regime == "s2"
    assert _apply(SPEC, em_now=19.01).regime == "s3"
    assert _apply(SPEC, em_now=24).regime == "s3"
    assert _apply(SPEC, em_now=24.89).regime == "s3"
    assert _apply(SPEC, em_now=24.90).regime == "s4"
    assert _apply(SPEC, em_now=29.99).regime == "s4"
    assert _apply(SPEC, em_now=30).regime == "s5"
    assert _apply(SPEC, em_now=34.99).regime == "s5"
    assert _apply(SPEC, em_now=35).regime == "s6"
    assert _apply(SPEC, em_now=30, latch="s1").regime == "s5"
    assert parse_spec('regime: "±25/30"\n').regime == "s5"
    assert parse_spec('regime: "±30/35"\n').regime == "s6"


def test_a_later_print_can_widen_when_em_rises():
    book = FlyBook()
    high = _apply(SPEC, em_now=25, book=book)
    assert high.regime == "s4"
    assert high.regime_latch == ""
    low = _apply(SPEC, em_now=24, book=book, latch=high.regime_latch or None)
    assert low.regime == "s3"
    back = _apply(SPEC, em_now=25, book=book, latch="s3")
    assert back.regime == "s4"
    assert back.regime_latch == ""


def test_missing_em_keeps_the_desk_regime_until_a_reading_arrives():
    book = FlyBook()
    missing = _apply(SPEC, em_now=None, book=book)
    assert missing.regime == "s3"
    wide = _apply(SPEC, em_now=30, book=book, latch=missing.regime_latch)
    assert wide.regime == "s5"


def test_em_is_ignored_before_the_open_print():
    assert _apply(SPEC, em_now=30, wall=time(9, 30)).regime == "s3"


def test_cookies_below_em_turns_on_while_em_pct_stays_high():
    text = SPEC.replace("cookies_below_em_pct: 50", "cookies_below_em: 26")
    book = FlyBook()
    book.open_fly(6000, 22.0, 50, datetime(2026, 10, 16, 10, 40, tzinfo=_ET))
    tight = _apply(text, em_now=25, em_pct=80, book=book)
    assert tight.regime == "cookies"
    quiet = _apply(text, em_now=26, em_pct=40, book=book)
    assert quiet.regime == "s4"


def test_both_cookies_cuts_must_be_under():
    text = SPEC.replace("cookies_below_em_pct: 50", "cookies_below_em: 20\ncookies_below_em_pct: 50")
    book = FlyBook()
    book.open_fly(6000, 22.0, 50, datetime(2026, 10, 16, 10, 40, tzinfo=_ET))
    assert _apply(text, em_now=30, em_pct=40, book=book).regime == "s5"
    assert _apply(text, em_now=19, em_pct=80, book=book).regime == "s2"
    assert _apply(text, em_now=20, em_pct=50, book=book).regime == "s3"
    assert _apply(text, em_now=19, em_pct=40, book=book).regime == "cookies"
    assert _apply(text, em_now=None, em_pct=40, book=book).regime == "s3"
    assert _apply(text, em_now=19, em_pct=None, book=book).regime == "s2"
    assert _apply(text, em_now=30, em_pct=80, book=book).regime == "s5"


def test_cookies_stays_off_without_a_cut():
    text = SPEC.replace("cookies_below_em_pct: 50\n", "")
    book = FlyBook()
    book.open_fly(6000, 22.0, 50, datetime(2026, 10, 16, 10, 40, tzinfo=_ET))
    assert _apply(text, em_now=10, em_pct=10, book=book).regime == "s1"
    with pytest.raises(ValueError, match="cookies_below"):
        parse_spec("cookies_below: 50\n")


def test_f1_below_em_pct_holds_until_the_reading_is_under():
    text = 'f1_at: "10:30"\nregime: "±30/35"\nf1_below_em_pct: 83\n'
    assert _apply(text, em_now=70, em_pct=83).f1_at is None
    assert _apply(text, em_now=70, em_pct=82.9).f1_at == time(10, 30)


def test_f1_below_em_opens_while_em_pct_stays_high():
    text = 'f1_at: "10:30"\nregime: "±30/35"\nf1_below_em: 25\n'
    assert _apply(text, em_now=25, em_pct=40).f1_at is None
    assert _apply(text, em_now=24.9, em_pct=90).f1_at == time(10, 30)


def test_both_f1_cuts_must_release_the_first_fly():
    text = 'f1_at: "10:30"\nregime: "±30/35"\nf1_below_em: 20\nf1_below_em_pct: 83\n'
    assert _apply(text, em_now=30, em_pct=80).f1_at is None
    assert _apply(text, em_now=19, em_pct=90).f1_at is None
    assert _apply(text, em_now=20, em_pct=83).f1_at is None
    assert _apply(text, em_now=19, em_pct=80).f1_at == time(10, 30)
    assert _apply(text, em_now=None, em_pct=80).f1_at is None
    assert _apply(text, em_now=19, em_pct=None).f1_at is None
    assert _apply(text, em_now=10, em_pct=10, wall=time(9, 30)).f1_at is None
    assert _apply(text, em_now=10, em_pct=10, wall=time(10, 0)).f1_at is None


def test_f1_opens_on_the_clock_without_a_cut():
    text = 'f1_at: "10:30"\nregime: "±30/35"\n'
    assert _apply(text, em_now=90, em_pct=99).f1_at == time(10, 30)
    book = FlyBook()
    book.open_fly(6000, 22.0, 50, datetime(2026, 10, 16, 10, 40, tzinfo=_ET))
    held = 'f1_at: "10:30"\nregime: "±30/35"\nf1_below_em_pct: 50\n'
    assert _apply(held, em_now=90, em_pct=90, book=book).f1_at == time(10, 30)
    with pytest.raises(ValueError, match="f1_below"):
        parse_spec("f1_below: 83\n")


def test_cookies_stays_on_after_em_pct_recovers():
    book = FlyBook()
    book.open_fly(6000, 22.0, 50, datetime(2026, 10, 16, 10, 40, tzinfo=_ET))
    tight = _apply(SPEC, em_now=25, em_pct=40, book=book)
    assert tight.regime == "cookies"
    assert tight.regime_latch == "cookies"
    back = _apply(SPEC, em_now=30, em_pct=60, book=book, latch=tight.regime_latch)
    assert back.regime == "cookies"
    assert back.regime_latch == "cookies"
    empty = FlyBook()
    stayed = _apply(SPEC, em_now=30, em_pct=80, book=empty, latch="cookies")
    assert stayed.regime == "cookies"
    waiting = _apply(SPEC, em_now=25, em_pct=40)
    assert waiting.regime == "s4"


def test_credit_still_fills_in_when_em_is_missing_and_can_lose_to_em():
    text = SPEC.replace("credit_regime: false", "credit_regime: true")
    book = FlyBook()
    book.open_fly(6000, 12.0, 50, datetime(2026, 10, 16, 10, 40, tzinfo=_ET))
    assert _apply(text, em_now=None, book=book).regime == "s1"
    assert _apply(text, em_now=30, book=book, latch="s1").regime == "s5"


def test_clock_stop_still_applies_and_a_regime_pick_only_tightens():
    stopped = _apply(SPEC, em_now=25, wall=time(15, 0))
    assert stopped.regime == "s4"
    assert stopped.stop == 1
    text = """\
regime: "±15/20"
em_regime: true
credit_regime: false
picks:
  - at_em_pct: 60
    regime: "±7.5/10"
"""
    pinned = _apply(text, em_now=25, em_pct=50)
    assert pinned.regime == "s1"
    assert pinned.regime_latch == ""
    assert _apply(text, em_now=25, em_pct=70, latch=pinned.regime_latch or None).regime == "s4"


def test_em_latch_keeps_a_tighter_regime_after_em_bounces():
    text = """\
regime: "±20/25"
em_regime: false
em_latch: true
picks:
  - at_em: 26.5
    regime: "±15/20"
"""
    book = FlyBook()
    low = _apply(text, em_now=26.3, book=book)
    assert low.regime == "s3"
    bounced = _apply(text, em_now=28, book=book, latch=low.regime_latch)
    assert bounced.regime == "s3"
    assert bounced.regime_latch == "s3"


def test_em_latch_keeps_a_stop_once_the_session_low_clears_it():
    text = """\
stop: 0
em_latch: true
picks:
  - at_em: 9.5
    stop: 1
"""
    assert _apply(text, em_now=9.4, em_low=9.4).stop == 1
    assert _apply(text, em_now=10.5, em_low=9.4).stop == 1
    plain = """\
stop: 0
picks:
  - at_em: 9.5
    stop: 1
"""
    assert _apply(plain, em_now=10.5, em_low=9.4).stop == 0


def test_em_regime_off_ignores_the_reading():
    text = SPEC.replace("em_regime: true", "em_regime: false")
    state = _apply(text, em_now=30)
    assert state.regime == "s3"
    assert state.regime_latch == "s3"


def test_regime_down_from_25_30_lands_on_20_25():
    text = """\
regime: "±25/30"
em_latch: true
picks:
  - at_em_pct: 70
    regime_down: 1
"""
    state = _apply(text, em_now=32, em_pct=65, latch="s5")
    assert state.regime == "s4"
    assert state.regime_latch == "s4"


def test_regime_down_steps_one_band_on_em_pct():
    text = """\
regime: "±20/25"
em_regime: false
em_latch: true
credit_regime: false
picks:
  - at_em_pct: 70
    regime_down: 1
"""
    low = _apply(text, em_now=30, em_pct=65, latch="s4")
    assert low.regime == "s3"
    assert low.regime_latch == "s3"


def test_regime_down_stays_on_s1():
    text = """\
regime: "±7.5/10"
em_latch: true
picks:
  - at_em_pct: 70
    regime_down: 1
"""
    state = _apply(text, em_now=14, em_pct=65, latch="s1")
    assert state.regime == "s1"
    assert state.regime_latch == "s1"


def test_regime_down_latches_after_em_pct_bounces():
    text = """\
regime: "±20/25"
em_latch: true
picks:
  - at_em_pct: 70
    regime_down: 1
"""
    book = FlyBook()
    low = _apply(text, em_now=30, em_pct=65, book=book, latch="s4")
    assert low.regime == "s3"
    bounced = _apply(text, em_now=30, em_pct=75, book=book, latch=low.regime_latch)
    assert bounced.regime == "s3"
    assert bounced.regime_latch == "s3"


def test_regime_down_does_not_ratchet_while_em_pct_stays_low():
    text = """\
regime: "±20/25"
em_regime: false
em_latch: true
credit_regime: true
picks:
  - at_em_pct: 70
    regime_down: 1
"""
    book = FlyBook()
    book.open_fly(6000, 25.6, 50, datetime(2026, 11, 3, 10, 57, 32, tzinfo=_ET))
    first = _apply(text, em_now=30, em_pct=65, book=book, latch="s4")
    assert first.regime == "s3"
    second = _apply(text, em_now=30, em_pct=64, book=book, latch=first.regime_latch, pick_fired=first.pick_fired)
    assert second.regime == "s3"
    assert second.regime_latch == "s3"
    assert 0 in second.pick_fired


def test_regime_down_does_not_refire_after_em_pct_recovers():
    text = """\
regime: "±20/25"
em_regime: false
em_latch: true
credit_regime: true
picks:
  - at_em_pct: 70
    regime_down: 1
"""
    book = FlyBook()
    book.open_fly(6000, 25.6, 50, datetime(2026, 11, 3, 10, 57, tzinfo=_ET))
    first = _apply(text, em_now=30, em_pct=65, book=book, latch="s4")
    assert first.regime == "s3"
    wide = _apply(
        text,
        em_now=30,
        em_pct=80,
        book=book,
        latch=first.regime_latch,
        pick_fired=first.pick_fired,
    )
    assert wide.regime == "s3"
    again = _apply(
        text,
        em_now=30,
        em_pct=65,
        book=book,
        latch=wide.regime_latch,
        pick_fired=wide.pick_fired,
    )
    assert again.regime == "s3"
    assert again.pick_fired == first.pick_fired
