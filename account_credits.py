"""
account_credits.py — the account's credits and Octoplus events on the bill
(docs/design/EMT-v5_account_credits_design.md, 10 Dec 2026). Pure: no store, no clock.

  * shown(credit)           — a credit the Bill Summary lists: a positive gross, not reversed, not a re-bill
                              entry (REVERSED_ACCOUNT_CHARGE corrects the bill, it gives nothing back);
  * match_happy_hours(...)  — each Weekend Happy Hour credit, oldest first, to the oldest joined
                              WEEKEND_HAPPY_HOUR event not yet paid with the same reward that ended before
                              the credit was made — Octopus pays them in order (design §5). No match, no hour:
                              never guessed;
  * card_rows(...)          — the rows bill_card's card gains for a bill period: the credits paid in it (by
                              `posted_date`, local), their total and the bill after them; the events taken
                              part in during it, with their Octopoints; the points held now. Rows of the
                              card's own kinds, every figure formatted, so the page, the PDF and the copy
                              print them as they print the rest.
"""
from datetime import datetime, timezone

WEEKEND_HAPPY_HOUR = "WEEKEND_HAPPY_HOUR"
REBILL_REASONS = frozenset({"REVERSED_ACCOUNT_CHARGE"})
# the events shown with their points, by type; a Weekend Happy Hour is shown by its credit
EVENT_LABELS = {"TURN_DOWN": "Saving Sessions", "TURN_UP": "Power Ups"}
_NOTE_MAX = 60


def shown(c: dict) -> bool:
    return ((c.get("gross_p") or 0) > 0 and not c.get("is_reversed")
            and (c.get("reason_code") or "") not in REBILL_REASONS)


def _naive_utc(s):
    """An ISO time (with or without an offset) as naive-UTC ISO; None where it cannot be read."""
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is not None:
        t = t.astimezone(timezone.utc).replace(tzinfo=None)
    return t.isoformat()


def _made(c: dict) -> str:
    """When a credit was made, naive UTC: its creation, else the end of the day it was posted."""
    return _naive_utc(c.get("created_at")) or (c["posted_date"] + "T23:59:59")


def match_happy_hours(credits: list, events: list) -> dict:
    """{credit id: event} for the Weekend Happy Hour credits that pay a joined event."""
    evs = sorted((e for e in events or [] if e.get("event_type") == WEEKEND_HAPPY_HOUR
                  and e.get("reward_pence") is not None),
                 key=lambda e: (e.get("start_at") or "", e.get("event_id") or 0))
    used, out = set(), {}
    cr = sorted((c for c in credits or [] if c.get("reason_code") == WEEKEND_HAPPY_HOUR and shown(c)),
                key=lambda c: (_made(c), c.get("posted_date") or "", str(c.get("id"))))
    for c in cr:
        made = _made(c)
        for e in evs:
            if e["event_id"] in used or e["reward_pence"] != c.get("gross_p"):
                continue
            if (e.get("end_at") or e.get("start_at") or "") > made:
                continue
            used.add(e["event_id"])
            out[c["id"]] = e
            break
    return out


def _local(utc_iso, tz):
    return datetime.fromisoformat(utc_iso).replace(tzinfo=timezone.utc).astimezone(tz)


def _day(d) -> str:
    return "%s %d %s" % (d.strftime("%a"), d.day, d.strftime("%b"))


def _date(iso_date: str) -> str:
    d = datetime.fromisoformat(iso_date[:10])
    return "%d %s" % (d.day, d.strftime("%b"))


def _hour_text(e, tz) -> str:
    s = _local(e["start_at"], tz)
    text = "%s, %s" % (_day(s), s.strftime("%H:%M"))
    if e.get("end_at"):
        text += "–" + _local(e["end_at"], tz).strftime("%H:%M")
    if e.get("energy_kwh") is not None:
        text += " · %.1f kWh" % float(e["energy_kwh"])
    return text


def _credit_text(c, event, tz) -> str:
    title = c.get("title") or "Credit"
    if c.get("reason_code") == WEEKEND_HAPPY_HOUR:
        if event:
            return "%s · %s" % (title, _hour_text(event, tz))
        return "%s · paid %s · hour not found" % (title, _date(c["posted_date"]))
    text = "%s · %s" % (title, _date(c["posted_date"]))
    note = " ".join((c.get("note") or "").split()).lstrip("-– ")
    if note:
        text += " — “%s”" % (note if len(note) <= _NOTE_MAX else note[:_NOTE_MAX - 1].rstrip() + "…")
    return text


def card_rows(credits, events, points, local_from: str, local_to: str, utc_from: str, utc_to: str, tz,
              currency: str = "£", bill_total=None) -> list:
    """The rows for the bill period [local_from, local_to) — local dates, YYYY-MM-DD, the end exclusive —
    and its UTC span [utc_from, utc_to). `points`: {points, worth_p} or None. `bill_total`: the card's Total
    Bill (£), for the bill after credits. [] where the period has no credit and no event."""
    paid = [c for c in credits or [] if shown(c) and local_from <= (c.get("posted_date") or "") < local_to]
    paid.sort(key=lambda c: (c["posted_date"], _made(c), str(c.get("id"))))
    took = [e for e in events or [] if e.get("event_type") in EVENT_LABELS
            and utc_from <= (e.get("start_at") or "") < utc_to]
    if not paid and not took:
        return []
    rows = []
    if paid:
        hours = match_happy_hours(credits, events)
        rows.append({"type": "title", "text": "Credits paid in this period", "mpan": None, "reads": None,
                     "indent": False})
        for c in paid:
            rows.append({"type": "line", "cls": "credit", "text": _credit_text(c, hours.get(c["id"]), tz),
                         "value": "%.2f" % (c["gross_p"] / 100.0)})
        total = sum(c["gross_p"] for c in paid) / 100.0
        rows.append({"type": "line", "cls": "channel-total", "text": "Credits", "value": "%s%.2f" % (currency, total)})
        if bill_total is not None:
            rows.append({"type": "line_block", "cls": "after-credits", "text": "Bill after credits",
                         "value": "%s%.2f" % (currency, float(bill_total) - total)})
    if took:
        if not paid:
            rows.append({"type": "title", "text": "Octoplus", "mpan": None, "reads": None, "indent": False})
        for typ, label in EVENT_LABELS.items():
            ev = [e for e in took if e["event_type"] == typ]
            if not ev:
                continue
            pts = sum(int(e["reward_points"]) for e in ev if e.get("reward_points") is not None)
            due = sum(1 for e in ev if e.get("reward_points") is None)
            if due == len(ev):                          # none calculated yet
                text = "%s in this period: %d · Octopoints to come" % (label, len(ev))
            else:
                text = "%s in this period: %d · %s Octopoints" % (label, len(ev), "{:,}".format(pts))
                if due:
                    text += ", %d to come" % due
            rows.append({"type": "line", "cls": "octoplus", "text": text, "value": ""})
    if points and points.get("points") is not None:
        worth = points.get("worth_p")
        rows.append({"type": "line", "cls": "octoplus",
                     "text": "Octopoints held now: %s%s" % ("{:,}".format(int(points["points"])),
                                                           " (worth %s%.2f)" % (currency, worth / 100.0)
                                                           if worth is not None else ""),
                     "value": ""})
    return rows
