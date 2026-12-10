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
                              ends in it, with its credits and corrections; in the period holding today, the
                              credits not on a statement yet; their total and the bill after them; the events
                              taken part in during the period, with their Octopoints; the points held now.
                              Rows of the card's own kinds, every figure formatted, so the page, the PDF and
                              the copy print them as they print the rest. With no statement held (none
                              fetched yet), the credits by the date they were posted, as first built;
  * without_account_numbers — a referral credit's title names the other customer's account: never stored.
"""
import re
from datetime import datetime, timezone

WEEKEND_HAPPY_HOUR = "WEEKEND_HAPPY_HOUR"
REBILL_REASONS = frozenset({"REVERSED_ACCOUNT_CHARGE"})
# titles as the statement prints them, where Octopus's own differ (§4a)
STATEMENT_TITLES = {"REFERRAL_REWARD": "Referral reward", "REVERSED_ACCOUNT_CHARGE": "Reversed account charge"}
_ACCOUNT = re.compile(r"\bA-[0-9A-F]{8}\b")
# the events shown with their points, by type; a Weekend Happy Hour is shown by its credit
EVENT_LABELS = {"TURN_DOWN": "Saving Sessions", "TURN_UP": "Power Ups"}
_NOTE_MAX = 60


def without_account_numbers(text):
    """`text` with any account number (A- and eight hex digits) replaced; None stays None."""
    return _ACCOUNT.sub("A-…", text) if text else text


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


def statement_of(c: dict, statements: list):
    """The statement `c` was issued on (a statements row), or None."""
    by_id = {str(st["id"]): st for st in statements or []}
    doc = c.get("billing_document_id")
    if doc is not None and str(doc) in by_id:
        return by_id[str(doc)]
    made = _made(c)[:10]
    for st in sorted(statements or [], key=lambda x: (x.get("issued_date") or "", str(x.get("id")))):
        if (st.get("issued_date") or "") >= made:
            return st
    return None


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
    if note:
        if len(note) > _NOTE_MAX:                   # to the last whole word within the limit
            cut = note[:_NOTE_MAX - 1]
            note = (cut[:cut.rfind(" ")] if " " in cut else cut).rstrip() + "…"
        text += " — “%s”" % note
    return text


def _span(st) -> str:
    """'7 Dec (3 Nov – 2 Dec)': a statement's issue date and its own period."""
    out = _date(st["issued_date"])
    if st.get("from_date") and st.get("to_date"):
        out += " (%s – %s)" % (_date(st["from_date"]), _date(st["to_date"]))
    return out


def _sort(cs):
    return sorted(cs, key=lambda c: (c.get("posted_date") or "", _made(c), str(c.get("id"))))


def card_rows(credits, events, points, local_from: str, local_to: str, utc_from: str, utc_to: str, tz,
              currency: str = "£", bill_total=None, statements=None, today: str = None) -> list:
    """The rows for the bill period [local_from, local_to) — local dates, YYYY-MM-DD, the end exclusive —
    and its UTC span [utc_from, utc_to). `statements`: the statements held ([] or None: none fetched yet — the
    credits by their posted date, as first built). `today`: the local date, for the credits not on a statement
    yet. `points`: {points, worth_p} or None. `bill_total`: the card's Total Bill (£), for the bill after
    credits. [] where the period has no credit and no event."""
    groups = []                                     # [(heading, credits, correction heading)]
    if statements:
        on = {}
        for c in credits or []:
            st = statement_of(c, statements)
            on.setdefault(str(st["id"]) if st else None, []).append(c)
        for st in sorted(statements, key=lambda x: (x.get("issued_date") or "", str(x.get("id")))):
            end = st.get("to_date") or st["issued_date"]
            if local_from <= end < local_to and on.get(str(st["id"])):
                groups.append(("Credits on your statement of " + _span(st), on[str(st["id"])],
                               "Corrections on this statement"))
        if today and local_from <= today < local_to and on.get(None):
            groups.append(("Not on a statement yet", on[None], "Corrections"))
    else:
        paid = [c for c in credits or [] if local_from <= (c.get("posted_date") or "") < local_to]
        if paid:
            groups.append(("Credits paid in this period", paid, "Corrections"))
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
                         "value": "%s%.2f" % (currency, float(bill_total) - total / 100.0)})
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
