"""
account_credits.py — the account's credits and Octoplus events on the bill
(docs/design/EMT-v5_account_credits_design.md, 10 Dec 2026; by statement, revised the same evening). Pure:
no store, no clock.

  * counted(credit)         — a credit the bill card counts: a positive gross, not reversed, not a re-bill
                              entry. The rest are corrections (REVERSED_ACCOUNT_CHARGE, a negative or
                              reversed credit): listed as the statement lists them, not counted (§3);
  * statement_of(...)       — the statement a credit was issued on: the one its billing_document_id names,
                              else the first issued on or after the day it was made — the rule that matched
                              every statement tried (§2a); else None, not on a statement yet;
  * match_happy_hours(...)  — each Weekend Happy Hour credit, oldest first, to the oldest joined
                              WEEKEND_HAPPY_HOUR event not yet paid with the same reward that ended before
                              the credit was made — Octopus pays them in order (§5). No match, no hour:
                              never guessed;
  * card_rows(...)          — the rows bill_card's card gains for a bill period: each statement whose period
                              ends in it, with its credits and corrections; the credits not on a statement
                              yet, by credit_day; their total and the bill after them; the events
                              taken part in during the period, with their Octopoints; the points held now.
                              Rows of the card's own kinds, every figure formatted, so the page, the PDF and
                              the copy print them as they print the rest. With no statement held (none
                              fetched yet), the credits by the date they were posted, as first built;
  * credit_day(...)         — the one day a credit counts on, in every view: its own date, kept inside the bill
                              the card lists it on;
  * credits_by_period(...)  — what each of several periods' cards counts, in pence, for the totals quoted
                              away from the card (the period picker, the Overview's cards);
  * usage_credits(...)      — the counted credits as Usage Stats draws them: each on its credit_day, and whether it is free electricity;
  * without_account_numbers — a referral credit's title names the other customer's account: never stored.
"""
import re
from datetime import datetime, timedelta, timezone

from bill_card import money

WEEKEND_HAPPY_HOUR = "WEEKEND_HAPPY_HOUR"
REBILL_REASONS = frozenset({"REVERSED_ACCOUNT_CHARGE"})
# titles as the statement prints them, where Octopus's own differ (§4a)
STATEMENT_TITLES = {"REFERRAL_REWARD": "Referral reward", "REVERSED_ACCOUNT_CHARGE": "Reversed account charge"}
_ACCOUNT = re.compile(r"\bA-[0-9A-F]{8}\b")
# the events shown with their points, by type; a Weekend Happy Hour is shown by its credit
EVENT_LABELS = {"TURN_DOWN": "Saving Sessions", "TURN_UP": "Power Ups"}
_NOTE_MAX = 60
# a note that is the supplier's own code, not words: EDF's SMART_CHARGING_SAVINGSDECEMBER26 (28 Dec 2026)
_CODE_NOTE = re.compile(r"[A-Z0-9]+(?:_[A-Z0-9]+)+")
# a credit for free electricity, by its reason code or title: Octopus's WEEKEND_HAPPY_HOUR and
# FREE_ELECTRICITY_REWARD, EDF's POWER_PERKS_FREE_ELECTRICITY, and the schemes named but not seen yet
_FREE = re.compile(r"free electric|free energy|happy hour|power perks|power up|weekend saver|sunday saver", re.I)


def without_account_numbers(text):
    """`text` with any account number (A- and eight hex digits) replaced; None stays None."""
    return _ACCOUNT.sub("A-…", text) if text else text


def _made_day(c: dict, tz=None) -> str:
    """The local day a credit was made: a statement's dates are local."""
    made = _made(c)
    return _local(made, tz).date().isoformat() if tz is not None and c.get("created_at") else made[:10]


def counted(c: dict) -> bool:
    return ((c.get("gross_p") or 0) > 0 and not c.get("is_reversed")
            and (c.get("reason_code") or "") not in REBILL_REASONS)


def correction(c: dict) -> bool:
    """A re-bill entry with an amount: listed, not counted. A zero credit is neither."""
    return not counted(c) and bool(c.get("gross_p"))


shown = counted      # the name the first build used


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


def charged_day(st: dict) -> str:
    """The day that says which bill a statement belongs to: a fortnight before the last day it charges for,
    or its first where that is later — inside the bill's own days, whether the page shows bills, months or
    years, and not moved by an earlier month billed again on it. A statement's own days run from the last
    statement to this one, a few days into the next bill, so they cannot say it (10 Dec 2026); they stand in,
    taken the same way, where what it charges for is not given — which is most statements."""
    first, last = (st.get("charged_from"), st.get("charged_to"))
    if not last:
        first, last = st.get("from_date"), st.get("to_date") or st["issued_date"]
    day = (datetime.fromisoformat(last[:10]) - timedelta(days=14)).date().isoformat()
    return max(day, first[:10]) if first else day


def before_statements(c: dict, statements: list, tz=None) -> bool:
    """Whether `c` was made before the oldest statement held began: its statement is not one of them."""
    starts = [st.get("from_date") or st.get("issued_date") for st in statements or []]
    return bool(starts) and _made_day(c, tz) < min(starts)


def statement_of(c: dict, statements: list, tz=None):
    """The statement `c` was issued on (a statements row), or None."""
    by_id = {str(st["id"]): st for st in statements or []}
    doc = c.get("billing_document_id")
    if doc is not None and str(doc) in by_id:
        return by_id[str(doc)]
    if before_statements(c, statements, tz):
        return None
    made = _made_day(c, tz)
    for st in sorted(statements or [], key=lambda x: (x.get("issued_date") or "", str(x.get("id")))):
        if (st.get("issued_date") or "") >= made:
            return st
    return None


def placed_day(c: dict, statements: list, tz=None, today: str = None):
    """The local day that says which period's card lists `c`: its statement's charged_day; `today` where it is on
    no statement yet; its posted date where it is older than every statement held, or none is held."""
    if statements:
        st = statement_of(c, statements, tz)
        if st:
            return charged_day(st)
        if not before_statements(c, statements, tz):
            return today
    return (c.get("posted_date") or "")[:10]


def credit_day(c: dict, statements: list, bills, tz=None, today: str = None):
    """The local day `c` counts on, in every view: its posted date, moved to the nearest day of the bill that lists
    it where that date is outside it. So a bill holds its card's credits, and a month or a year those dated in it.
    The bill is placed_day's; but one on no statement yet stays in the bill it is dated in until a statement issued
    after that bill ended is held without it, and only then is it the current bill's. By `today` alone a December
    credit counted in the new year from 1 January, and in January's bill until December's statement came (1 Jan
    2027, the user). `bills`: the bill periods, [(first day, day after the last)], ISO; with none, placed_day."""
    at, day = placed_day(c, statements, tz, today), (c.get("posted_date") or "")[:10]
    if not bills:
        return at
    if statements and not statement_of(c, statements, tz):
        end = next((to for frm, to in bills if frm <= day < to), None)
        if end and not any((st.get("issued_date") or "") >= end for st in statements):
            return day
    for frm, to in bills:
        if at and frm <= at < to:
            return min(max(day, frm), (datetime.fromisoformat(to) - timedelta(days=1)).date().isoformat())
    return day


def credits_by_period(credits, statements, periods, tz=None, today: str = None, bills=None) -> list:
    """The counted credits of each period, pence — the "Credits" line card_rows gives it. `periods`:
    [(first day, day after the last)], ISO, in any order; they may overlap (a bill and its year). `bills`: credit_day's."""
    days = [(credit_day(c, statements, bills, tz, today), c["gross_p"]) for c in credits or [] if counted(c)]
    return [sum(p for d, p in days if d and frm <= d < to) for frm, to in periods]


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
    title = STATEMENT_TITLES.get(c.get("reason_code") or "") or without_account_numbers(c.get("title")) or "Credit"
    if c.get("reason_code") == WEEKEND_HAPPY_HOUR:
        if event:
            return "%s · %s" % (title, _hour_text(event, tz))
        return "%s · paid %s · hour not found" % (title, _date(c["posted_date"]))
    text = "%s · %s" % (title, _date(c["posted_date"]))
    note = " ".join((without_account_numbers(c.get("note")) or "").split()).lstrip("-– ")
    if note and not _CODE_NOTE.fullmatch(note):
        if len(note) > _NOTE_MAX:                   # to the last whole word within the limit
            cut = note[:_NOTE_MAX - 1]
            note = (cut[:cut.rfind(" ")] if " " in cut else cut).rstrip() + "…"
        text += " — “%s”" % note
    return text


def is_free_electricity(c: dict) -> bool:
    return any(_FREE.search((t or "").replace("_", " ")) for t in (c.get("reason_code"), c.get("title")))


def usage_credits(credits, statements, periods, tz=None, today: str = None) -> list:
    """[{day, free, title, gbp}] for Usage Stats, oldest first: each counted credit on its posted date, moved to
    the nearest day of the bill period card_rows lists it in where that date is outside it — so a bill's bars and
    its card hold the same credits. Neither supplier says which day a credit's electricity was used (27 Dec 2026).
    `periods`: the bill periods, [(first day, day after the last)], ISO; `today`: for a credit on no statement yet
    (credit_day)."""
    out = []
    for c in _sort([c for c in credits or [] if counted(c)]):
        out.append({"day": credit_day(c, statements, periods, tz, today) if periods else c["posted_date"][:10],
                    "free": is_free_electricity(c), "gbp": round(c["gross_p"] / 100.0, 2),
                    "title": STATEMENT_TITLES.get(c.get("reason_code") or "")
                    or without_account_numbers(c.get("title")) or "Credit"})
    return out


def _span(st) -> str:
    """'7 Dec': a statement's issue date. The card's own heading has the days it charges for."""
    return _date(st["issued_date"])


def _sort(cs):
    return sorted(cs, key=lambda c: (c.get("posted_date") or "", _made(c), str(c.get("id"))))


def card_rows(credits, events, points, local_from: str, local_to: str, utc_from: str, utc_to: str, tz,
              currency: str = "£", bill_total=None, statements=None, today: str = None, bills=None) -> list:
    """The rows for the bill period [local_from, local_to) — local dates, YYYY-MM-DD, the end exclusive —
    and its UTC span [utc_from, utc_to). `statements`: the statements held ([] or None: none fetched yet — the
    credits by their posted date, as first built). `today`: the local date, for the credits not on a statement
    yet. `bills`: credit_day's, so that a month or a year lists those dated in it. `points`: {points, worth_p} or None. `bill_total`: the card's Total Bill (£), for the bill after
    credits. [] where the period has no credit and no event."""
    groups = []                                     # [(heading, credits, correction heading)]
    if statements:
        on = {}
        for c in credits or []:
            if not local_from <= (credit_day(c, statements, bills, tz, today) or "") < local_to:
                continue
            st = statement_of(c, statements, tz)
            on.setdefault(str(st["id"]) if st else "before" if before_statements(c, statements, tz) else None,
                          []).append(c)
        for st in sorted(statements, key=lambda x: (x.get("issued_date") or "", str(x.get("id")))):
            if on.get(str(st["id"])):
                groups.append(("Credits on your statement of " + _span(st), on[str(st["id"])],
                               "Corrections on this statement"))
        if on.get("before"):                        # older than any statement held: by its own date
            groups.append(("Credits dated in this period", on["before"], "Corrections"))
        if on.get(None):
            groups.append(("Not on a statement yet", on[None], "Corrections"))
    else:
        paid = [c for c in credits or [] if local_from <= (c.get("posted_date") or "") < local_to]
        if paid:
            # said, as the placement is only near: a credit's date can belong to another statement
            groups.append(("Credits dated in this period (your statements are not read yet)", paid, "Corrections"))
    took = [e for e in events or [] if e.get("event_type") in EVENT_LABELS
            and utc_from <= (e.get("start_at") or "") < utc_to]
    groups = [(h, [c for c in cs if counted(c) or correction(c)], ch) for h, cs, ch in groups]
    groups = [g for g in groups if g[1]]
    if not groups and not took:
        return []
    rows, total, any_counted = [], 0, False
    hours = match_happy_hours(credits, events) if groups else {}
    for heading, cs, corr_heading in groups:
        rows.append({"type": "title", "text": heading, "mpan": None, "reads": None, "indent": False})
        for c in _sort([c for c in cs if counted(c)]):
            rows.append({"type": "line", "cls": "credit", "text": _credit_text(c, hours.get(c["id"]), tz),
                         "value": "%.2f" % (c["gross_p"] / 100.0)})
            total += c["gross_p"]
            any_counted = True
        corr = _sort([c for c in cs if correction(c)])
        if corr:
            rows.append({"type": "line", "cls": "credit-sub", "text": corr_heading + " — not counted", "value": ""})
            for c in corr:
                rows.append({"type": "line", "cls": "correction", "text": _credit_text(c, None, tz),
                             "value": "%.2f" % (c["gross_p"] / 100.0)})
    if any_counted:
        rows.append({"type": "line", "cls": "channel-total", "text": "Credits",
                     "value": "%s%.2f" % (currency, total / 100.0)})
        if bill_total is not None:
            rows.append({"type": "line_block", "cls": "after-credits", "text": "Bill after credits",
                         "value": money(float(bill_total) - total / 100.0, currency)})
    if took:
        if not groups:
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
