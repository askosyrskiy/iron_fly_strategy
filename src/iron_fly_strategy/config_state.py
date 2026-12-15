"""One pass over the desk YAML for a single print.

The auto overlay runs first. With em_regime on, the current EM $ picks the
same row as the first-fly credit table, and a later reading can widen it
again, until cookies. Cookies turns on when every set EM cut is under
once enough flies are open, and then stays for the session. Otherwise the first-fly credit
band cannot widen. Picks that have turned on can tighten the regime. They
cannot widen it. A clock pick stays on the tightest grid reached, from
±30/35 through ±25/30, ±20/25, ±15/20, ±10/15, ±7.5/10, to ±2.5/5. An EM or EM% pick follows
the current reading and turns off when the reading is back above its level.
With em_latch, a regime step that has fired stays tight after a bounce, and
a stop or wing step stays on once the session low has cleared its level.
cookies_from holds Cookies off until that clock. release_buffer_em and
release_buffer_em_pct let a tight grid widen again: Cookies and each fired EM
regime step turn off only once the reading is at or over its level plus the
buffer, and turn on again only when strictly under the level. A reading in
between keeps whatever grid it has, so an edge reading cannot flip it.
Then the 0.40-put wing width. The book regime and stop are updated in place.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time

from iron_fly_strategy.book import FlyBook
from iron_fly_strategy.rules import scale_mode, wings_for_clock
from iron_fly_strategy.spec import DeskSpec

# Lower is tighter on the s1–s6 credit ladder.
_REGIME_LADDER = ("s1", "s2", "s3", "s4", "s5", "s6")
_WIDTH = {"s1": 1, "s2": 2, "s3": 3, "s4": 4, "s5": 5, "s6": 6}
# Lower is tighter. Cookies and the ladder are both the ±2.5/5 grid.
_TIGHT = {"cookies": 0, "ladder": 0, "s1": 1, "s2": 2, "s3": 3, "s4": 4, "s5": 5, "s6": 6}
_WINGS_FROM = time(9, 35)
_PUT_TARGET = 0.40
# Open EM is the 9:30:00–9:30:30 average and is published on the next print.
_EM_FROM = time(9, 30, 30)


@dataclass(frozen=True)
class ConfigState:
    regime: str
    wings: str
    stop: int
    f1_at: time | None
    latest_wings: str = ""
    regime_latch: str = ""
    pick_fired: frozenset[int] = frozenset()


def apply_config_state(
    spec: DeskSpec,
    book: FlyBook,
    *,
    spot: float,
    em_pct: float | None,
    wall: time,
    wing_width: float | None,
    wings: str,
    em_now: float | None = None,
    wing_mid: float | None = None,
    latest_wings: str | None = None,
    em_pct_low: float | None = None,
    em_low: float | None = None,
    regime_latch: str | None = None,
    pick_fired: frozenset[int] | None = None,
) -> ConfigState:
    """Regime, wings, stop, and F1 for this SPX print. `spot` is that print.

    `latest_wings` is the narrowest width already chosen. This pass can narrow
    it. It cannot go wider, so a 20-wide latch stays 20 when the 0.40 put
    reads wide again.

    An EM% pick is on only while the current EM% is below its level. An EM
    pick is on only while the current EM is below its level. A dip that has
    already recovered does not keep the pick on.

    `regime_latch` is the tightest regime from the credit overlay or a clock
    pick, and cookies once that grid has turned on. An EM pick can tighten
    this print. It does not stick after the reading recovers, unless em_latch
    is on. A wider pick cannot leave cookies or a clock pick's grid.
    em_regime does not use that latch for the credit-table rows: the current
    EM $ sets the row, and the next print may widen it, until cookies has latched.
    """
    del spot
    book.regime = spec.regime
    book.stop_pad = spec.stop
    width = wings
    release = _release_on(spec) and _em_ready(wall)
    if release:
        # Buffered release rebuilds the latch each print: clock picks and the
        # fired EM picks that are still held, plus cookies until it releases.
        if regime_latch == "cookies" and cookies_released(spec.auto, em_pct=em_pct, em_now=em_now):
            regime_latch = None
        elif regime_latch != "cookies":
            regime_latch = None
        pick_fired = frozenset(
            index
            for index in (pick_fired or ())
            if not (
                index < len(spec.picks)
                and _em_regime_pick(spec.picks[index])
                and pick_released(spec.picks[index], spec.auto, em_pct=em_pct, em_now=em_now)
            )
        )
    # Use Config / desk:auto run the overlay; flat YAML has no desk: and defaults auto.
    em_follow = _trading_auto(spec) and _overlay(spec, book, em_pct=em_pct, wall=wall, em_now=em_now)
    if book.regime == "cookies" or regime_latch == "cookies":
        book.regime = "cookies"
        held = "cookies"
        em_follow = False
    elif em_follow:
        held = ""
    else:
        held = _tighter(book.regime, regime_latch)
        book.regime = held
    latch = bool(spec.auto.get("em_latch"))
    down_floor = _regime_down_floor(spec, book, wall=wall, em_pct=em_pct, em_now=em_now)
    fired: set[int] = set(pick_fired or ())
    for index, pick in enumerate(spec.picks):
        if release and index in fired and _em_regime_pick(pick):
            # Held between its level and level + buffer, so the grid stays tight.
            book.regime = _tighter(book.regime, _pick_regime(pick, down_floor))
            held = _tighter(held, book.regime)
        if not pick_is_on(
            pick,
            wall=wall,
            em_pct=em_pct,
            em_now=em_now,
            em_pct_low=em_pct_low,
            em_low=em_low,
            latch=latch,
        ):
            continue
        if _em_regime_pick(pick) and index in fired:
            pass
        elif "regime" in pick:
            book.regime = _tighter(book.regime, str(pick["regime"]))
            if "at" in pick or latch:
                held = _tighter(held, book.regime)
            if _em_regime_pick(pick):
                fired.add(index)
        elif "regime_down" in pick:
            steps = int(pick["regime_down"])
            tightened = down_floor
            for _ in range(steps):
                tightened = _regime_one_step_tighter(tightened)
            book.regime = _tighter(book.regime, tightened)
            if "at" in pick or latch:
                held = _tighter(held, book.regime)
            fired.add(index)
        if "stop" in pick:
            book.stop_pad = int(pick["stop"])
        if "wings" in pick:
            width = str(pick["wings"])
    width = _not_wider(latest_wings, width)
    if _trading_auto(spec) and spec.auto.get("follow_wings") and wall >= _WINGS_FROM:
        width = _follow_width(
            wings=width,
            wing_width=wing_width,
            wing_mid=wing_mid,
            wall=wall,
            steps=_steps(spec),
        )
        width = _not_wider(latest_wings, width)
    return ConfigState(
        regime=book.regime,
        wings=width,
        stop=int(book.stop_pad),
        f1_at=_f1_at(spec, book, em_pct, wall, em_now),
        latest_wings=width,
        regime_latch=held if em_follow else (held or book.regime),
        pick_fired=frozenset(fired),
    )


def slippage_now(
    spec: DeskSpec,
    *,
    wall: time,
    em_pct: float | None = None,
    em_now: float | None = None,
) -> float:
    """Desk slippage, replaced by each pick that is on and sets its own."""
    value = float(spec.slippage)
    for pick in spec.picks:
        if "slippage" not in pick:
            continue
        if not pick_is_on(pick, wall=wall, em_pct=em_pct, em_now=em_now):
            continue
        value = float(pick["slippage"])
    return value


def pick_is_on(
    pick: dict[str, object],
    *,
    wall: time,
    em_pct: float | None = None,
    em_now: float | None = None,
    em_pct_low: float | None = None,
    em_low: float | None = None,
    latch: bool = False,
) -> bool:
    """True while a pick applies. A clock pick stays on after its time.

    An EM% pick applies only while EM% is below its level. An EM pick applies
    only while EM is below its level. Both wait until the open EM has latched.
    With latch, a stop or wing step stays on once the session low has cleared
    its level. A regime step latches in the caller instead, so the open print
    cannot pin a wide band.
    """
    if "at" in pick:
        return wall >= time.fromisoformat(str(pick["at"]))
    if not _em_ready(wall):
        return False
    if "at_em_pct" in pick:
        level = float(pick["at_em_pct"])
        if latch and "regime" not in pick and "regime_down" not in pick and em_pct_low is not None and float(em_pct_low) < level:
            return True
        return em_pct is not None and float(em_pct) < level
    if "at_em" in pick:
        level = float(pick["at_em"])
        if latch and "regime" not in pick and "regime_down" not in pick and em_low is not None and float(em_low) < level:
            return True
        return em_now is not None and float(em_now) < level
    return False


def _em_regime_pick(pick: dict[str, object]) -> bool:
    """EM or EM% pick that sets regime or regime_down — fires at most once per session."""
    if "regime" not in pick and "regime_down" not in pick:
        return False
    return "at_em_pct" in pick or "at_em" in pick


def _em_ready(wall: time) -> bool:
    """True once the open EM is published, on the first print after 9:30:30."""
    return wall > _EM_FROM


def _tighter(held: str | None, proposed: str | None) -> str:
    """Keep the tighter grid. An equal grid stays. An empty side leaves the other."""
    if not proposed:
        return held or ""
    if not held or held not in _TIGHT:
        return proposed if proposed in _TIGHT else (held or proposed)
    if proposed not in _TIGHT:
        return held
    if _TIGHT[proposed] < _TIGHT[held]:
        return proposed
    return held


def _regime_one_step_tighter(name: str) -> str:
    """One band tighter on s1–s6; cookies, ladder, and s1 stay put."""
    if name not in _REGIME_LADDER:
        return name
    index = _REGIME_LADDER.index(name)
    return _REGIME_LADDER[max(index - 1, 0)]


def _credit_regime_floor(
    spec: DeskSpec,
    book: FlyBook,
    *,
    wall: time,
    em_pct: float | None,
    em_now: float | None,
) -> str | None:
    """Credit-table band for this print, ignoring pick latch."""
    auto = spec.auto
    if not auto.get("credit_regime"):
        return None
    if not _em_ready(wall):
        return None
    credit = book.regime_credit
    if credit is None:
        return None
    return _clamp(scale_mode(float(credit)).name, _regime_cap(spec))


def _regime_down_floor(
    spec: DeskSpec,
    book: FlyBook,
    *,
    wall: time,
    em_pct: float | None,
    em_now: float | None,
) -> str:
    """Wide band regime_down steps from: fill credit row, else desk cap."""
    credit = _credit_regime_floor(spec, book, wall=wall, em_pct=em_pct, em_now=em_now)
    if credit is not None:
        return credit
    cap = _regime_cap(spec)
    if cap is not None:
        return cap
    return book.regime


def _overlay(
    spec: DeskSpec,
    book: FlyBook,
    *,
    em_pct: float | None,
    wall: time,
    em_now: float | None,
) -> bool:
    """Set the overlay regime. True when current EM $ owns this print.

    An owned print keeps the EM row only for this reading. The caller does
    not fold it into the tighten latch, so the next print can widen. Cookies
    is not owned: the caller keeps it after the reading recovers. Credit stays
    capped by the desk regime.
    """
    auto = spec.auto
    if not _em_ready(wall):
        em_pct = None
        em_now = None
    if cookies_on(auto, em_pct=em_pct, em_now=em_now, open_flies=len(book.active()), wall=wall):
        book.regime = "cookies"
        return False
    if auto.get("em_regime") and em_now is not None:
        book.regime = scale_mode(float(em_now)).name
        return True
    if not auto.get("credit_regime"):
        return False
    credit = book.regime_credit
    if credit is None:
        return False
    book.regime = _clamp(scale_mode(float(credit)).name, _regime_cap(spec))
    return False


def cookies_on(
    auto: dict[str, object],
    *,
    em_pct: float | None,
    em_now: float | None,
    open_flies: int,
    wall: time | None = None,
) -> bool:
    """True when enough flies are open and every set EM cut is strictly under.

    Each cut is optional. A set cut applies only while that reading is present
    and strictly under the level. No cut leaves cookies off. With cookies_from,
    cookies stays off until that clock (US/Eastern) whatever the reading.
    """
    start = auto.get("cookies_from")
    if start and wall is not None and wall < time.fromisoformat(str(start)):
        return False
    need = int(auto.get("cookies_min_flies") or 0)
    if open_flies < need:
        return False
    dollar = auto.get("cookies_below_em")
    percent = auto.get("cookies_below_em_pct")
    if dollar is None and percent is None:
        return False
    if dollar is not None and not (em_now is not None and float(em_now) < float(dollar)):
        return False
    if percent is not None and not (em_pct is not None and float(em_pct) < float(percent)):
        return False
    return True


def _release_on(spec: DeskSpec) -> bool:
    """True when a release buffer is set, so tight grids can widen again."""
    auto = spec.auto
    return auto.get("release_buffer_em") is not None or auto.get("release_buffer_em_pct") is not None


def cookies_released(
    auto: dict[str, object],
    *,
    em_pct: float | None,
    em_now: float | None,
) -> bool:
    """True once any cookies cut with a buffer is at or over its level + buffer.

    Cookies turns on strictly under every cut. It turns off only here, so a
    reading between the cut and cut + buffer keeps the grid it already has.
    No buffer set means it never releases.
    """
    return _over_release(
        auto,
        em_now=em_now,
        em_pct=em_pct,
        level_em=auto.get("cookies_below_em"),
        level_pct=auto.get("cookies_below_em_pct"),
    )


def pick_released(
    pick: dict[str, object],
    auto: dict[str, object],
    *,
    em_pct: float | None,
    em_now: float | None,
) -> bool:
    """True once a fired EM or EM% regime pick reads at or over level + buffer."""
    return _over_release(
        auto,
        em_now=em_now,
        em_pct=em_pct,
        level_em=pick.get("at_em"),
        level_pct=pick.get("at_em_pct"),
    )


def _over_release(
    auto: dict[str, object],
    *,
    em_now: float | None,
    em_pct: float | None,
    level_em: object,
    level_pct: object,
) -> bool:
    buffer_em = auto.get("release_buffer_em")
    buffer_pct = auto.get("release_buffer_em_pct")
    if level_em is not None and buffer_em is not None and em_now is not None:
        if float(em_now) >= float(level_em) + float(buffer_em):
            return True
    if level_pct is not None and buffer_pct is not None and em_pct is not None:
        if float(em_pct) >= float(level_pct) + float(buffer_pct):
            return True
    return False


def _pick_regime(pick: dict[str, object], down_floor: str) -> str | None:
    """The grid a regime or regime_down pick sets, or None."""
    if "regime" in pick:
        return str(pick["regime"])
    if "regime_down" in pick:
        tightened = down_floor
        for _ in range(int(pick["regime_down"])):
            tightened = _regime_one_step_tighter(tightened)
        return tightened
    return None


def _regime_cap(spec: DeskSpec) -> str | None:
    named = spec.auto.get("regime_max")
    if isinstance(named, str) and named in _WIDTH:
        return named
    if spec.regime in _WIDTH:
        return spec.regime
    return None


def _clamp(wanted: str, cap: str | None) -> str:
    if cap is None or wanted not in _WIDTH or cap not in _WIDTH:
        return wanted
    if _WIDTH[wanted] > _WIDTH[cap]:
        return cap
    return wanted


def _steps(spec: DeskSpec) -> tuple[int, ...]:
    raw = spec.auto.get("wing_steps")
    if isinstance(raw, list) and raw:
        return tuple(int(step) for step in raw)
    return (50, 40, 30, 25, 20)


def _not_wider(held: str | None, chosen: str) -> str:
    """Keep the narrower width. An empty latch leaves the choice alone."""
    if not held:
        return chosen
    try:
        old = int(held)
        new = int(chosen)
    except (TypeError, ValueError):
        return chosen
    if old > 0 and new > 0 and old < new:
        return str(old)
    return chosen


def _follow_width(
    *,
    wings: str,
    wing_width: float | None,
    wing_mid: float | None,
    wall: time,
    steps: tuple[int, ...],
) -> str:
    """Snap the 0.40 put width. Never widen past the width already latched."""
    if wing_width is None or not steps:
        return wings
    if wing_mid is not None and wing_mid < _PUT_TARGET:
        return wings
    snapped = _snap(float(wing_width), steps)
    return str(min(snapped, _latched(wings, wall, steps)))


def _snap(width: float, steps: tuple[int, ...]) -> int:
    lo, hi = min(steps), max(steps)
    clamped = min(float(hi), max(float(lo), width))
    return min(steps, key=lambda step: (abs(step - clamped), -step))


def _latched(wings: str, wall: time, steps: tuple[int, ...]) -> int:
    try:
        value = int(wings)
    except (TypeError, ValueError):
        value = 0
    if value > 0:
        return value
    return wings_for_clock(wall) if wall is not None else max(steps)


def _trading_auto(spec: DeskSpec) -> bool:
    """True for desk:auto (flat YAML defaults to auto). desk:manual skips overlays."""
    return spec.desk == "auto"


def _f1_at(
    spec: DeskSpec,
    book: FlyBook,
    em_pct: float | None,
    wall: time,
    em_now: float | None = None,
) -> time | None:
    """Clock for the first fly, or None while an EM cut still holds it.

    No cut leaves the clock alone. Every set cut must be present and strictly
    under its level before the fly opens. An open fly skips the hold. Readings
    wait until the open EM is out.
    """
    dollar = spec.auto.get("f1_below_em")
    percent = spec.auto.get("f1_below_em_pct")
    # Closed blotter rows do not count — only an active fly skips the EM hold.
    if not _trading_auto(spec) or (dollar is None and percent is None) or book.active():
        return spec.f1_at
    if not _em_ready(wall):
        em_pct = None
        em_now = None
    if dollar is not None and not (em_now is not None and float(em_now) < float(dollar)):
        return None
    if percent is not None and not (em_pct is not None and float(em_pct) < float(percent)):
        return None
    if spec.f1_at is not None and wall < spec.f1_at:
        return None
    return spec.f1_at or wall
