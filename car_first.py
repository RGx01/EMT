"""The car's share of a half-hour on the charts, Octopus's or the charger's (28 Nov 2026, the user).

On Intelligent Octopus Go, EMT stores each device's share of the grid as the meters measured it:
the car first by the charger's own reading, then the other devices (a battery) from what is left,
and Direct import the rest. Octopus later splits the half-hour's grid import between the car and the
house, and the bill card shows that split. The charts can show either, chosen on the page:

- **Octopus's split** (the default): the car is Octopus's kWh and £. Where that and the other
  devices' stored grid shares do not fit in the half-hour's import (a battery charging beside the
  car: two meters' figures overlapping by a few hundredths of a kWh), the other devices are clipped,
  in proportion, to what is left. The car was cut to fit instead until now, which left it neither
  Octopus's figure nor the charger's.
- **The charger's meter**: the stored shares as they are; the car is the charger's reading.

`fold` is the rule for one half-hour. The half-hour's import and £ never move: whatever the car
gains, Direct import gives up first, then the other devices; Direct's £ is what is left of the
half-hour's. Display only — nothing stored changes.
"""

OCTOPUS = "octopus"
METER = "meter"


def mode(value) -> str:
    """The choice from a request's `car`: `meter`, else Octopus's split."""
    return METER if str(value or "").strip().lower() == METER else OCTOPUS


def fold(direct, car, others, target):
    """One half-hour with the car at `target`.

    `direct`, `car`, `target` are (kWh, £); `others` is {meter: (kWh, £)} — the other devices'
    stored grid shares. Returns (direct, car, others) in the same shapes. The totals of kWh and £
    across the three are unchanged. A device is clipped in proportion to its kWh, its £ with it
    (at its own price). Where even the devices' whole shares cannot make room, the car takes all the
    half-hour has, at its own price."""
    dk_, dc_ = float(direct[0]), float(direct[1])
    ck, cc = float(car[0]), float(car[1])
    tk, tc = float(target[0]), float(target[1])
    others = {m: (float(k), float(c)) for m, (k, c) in (others or {}).items()}
    total_k = dk_ + ck + sum(k for k, _c in others.values())
    total_c = dc_ + cc + sum(c for _k, c in others.values())
    gain = tk - ck
    room = max(dk_, 0.0)
    if gain <= room + 1e-9:
        # Direct holds it: the car's change comes from (or goes to) Direct, as before.
        return (dk_ - gain, dc_ - (tc - cc)), (tk, tc), dict(others)
    need = gain - room
    pool = sum(k for k, _c in others.values() if k > 0)
    take = min(need, pool)
    new_others = {}
    for m, (k, c) in others.items():
        if k > 0 and pool > 0:
            f = 1.0 - take / pool
            new_others[m] = (k * f, c * f)
        else:
            new_others[m] = (k, c)
    if need - take > 1e-9:
        # The devices' whole shares were not room enough: the car has what is left, at its own price.
        nk = tk - (need - take)
        new_car = (nk, tc * nk / tk if tk > 1e-12 else 0.0)
    else:
        new_car = (tk, tc)
    ok = sum(k for k, _c in new_others.values())
    oc = sum(c for _k, c in new_others.values())
    new_direct = (max(0.0, total_k - new_car[0] - ok), total_c - new_car[1] - oc)
    return new_direct, new_car, new_others
