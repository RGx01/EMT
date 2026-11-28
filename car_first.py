"""The EV Split switch's two values (28 Nov 2026, the user; the car's share stored design).

On an account with an EV charger, settle() stores each device's share of a half-hour twice: the
charger's view (the charger's reading first, the other devices from what is left) and, on a half-hour
Octopus has split, Octopus's view (Octopus's car, the other devices from what it leaves). The Charts
page's EV Split switch chooses which the day charts and Usage Stats read: on (`OCTOPUS`, the default)
Octopus's view where it is stored, else the charger's; off (`METER`) the charger's throughout. The
Overview and Insights have no switch and read it on; the bill card is always Octopus's split.
"""

OCTOPUS = "octopus"
METER = "meter"


def mode(value) -> str:
    """The choice from a request's `car`: `meter`, else Octopus's split."""
    return METER if str(value or "").strip().lower() == METER else OCTOPUS
