#!/usr/bin/env python3
"""
A one-off, read-only probe (10 Dec 2026): what Octopus's API says about the credits on an account —
Octopoints turned into credit, free electricity, referrals, goodwill — and the Octopoints ledger, so a
design can be written from real titles and reason codes rather than guessed ones.

It asks Octopus these questions, each on its own so one refusal does not hide the others:
  1. viewer { id }                      — the signed-in user, which the points ledger is keyed by
  2. account.transactions              — every transaction over the last ~13 months (the filter takes
                                          charge categories, not "credit"), the credits kept by type
  3. loyaltyPointLedgers                — every Octopoints entry: points in or out, and why
  4. loyaltyPointsBalance               — the points held now and what they are worth
  5. account.campaigns                  — the campaigns the account is in (Weekend Happy Hour?)
  6. customerFlexibilityCampaignEvents  — each campaign's events, start and end, per electricity meter
                                          point (the MPANs are asked, used and not written)
  7. savingSessions.account.joinedEvents — on Octopus's backend (api.backend.octopus.energy), with the
                                          same token: every Saving Session, Power Up and Weekend Happy
                                          Hour joined, its start, end and reward

It writes nothing to EMT and sends nothing anywhere but Octopus. The answers go to one local JSON file
(the account number is not asked for in the answers, and the key never leaves this process), and a
summary is printed: each distinct credit title and reason code with its count and total.

Run it yourself, from the repository root:

    OCTOPUS_API_KEY=sk_live_… OCTOPUS_ACCOUNT=A-0000ABC7 python3 .build/probe_account_credits.py

(or leave either unset to be asked; the key is read without echo). Optional: --out <path>
(default account-credits-probe.json in the current directory), --days <n> (default 400).
"""
import argparse
import asyncio
import getpass
import json
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kraken_api_client import KrakenAPIClient          # noqa: E402

Q_VIEWER = "query { viewer { id } }"

Q_CREDITS = """
query credits($acc: String!, $from: Date!, $after: String) {
  account(accountNumber: $acc) {
    transactions(fromDate: $from, first: 100, after: $after) {
      totalCount
      pageInfo { hasNextPage endCursor }
      edges { node {
        __typename
        id postedDate createdAt title note reasonCode isReversed isIssued
        amounts { netDetails { amountAsMinorUnits } taxDetails { amountAsMinorUnits }
                  grossDetails { amountAsMinorUnits } }
      } }
    }
  }
}"""

Q_POINTS = """
query points($user: ID!) {
  loyaltyPointLedgers(input: {accountUserId: $user}) {
    id ledgerType value balanceBroughtForward balanceCarriedForward reasonCode postedAt
  }
}"""

Q_CAMPAIGNS = """
query campaigns($acc: String!) {
  account(accountNumber: $acc) { campaigns { name slug startDate expiryDate campaignExpiryDate } }
}"""

Q_MPANS = """
query mpans($acc: String!) {
  account(accountNumber: $acc) { properties { electricityMeterPoints { mpan } } }
}"""

Q_EVENTS = """
query events($acc: String!, $mpan: String!, $slug: String!, $after: String) {
  customerFlexibilityCampaignEvents(accountNumber: $acc, supplyPointIdentifier: $mpan, campaignSlug: $slug,
                                    first: 100, after: $after) {
    pageInfo { hasNextPage endCursor }
    edges { node { name code startAt endAt isEventParticipant } }
  }
}"""

# Octopus's own backend (not the Kraken API EMT uses): the events the account has joined — Saving Sessions
# (TURN_DOWN), Power Ups (TURN_UP) and Weekend Happy Hours — each with its start, end and reward. It issues no
# token of its own: the Kraken token is carried over, as the Home Assistant integration does with an API key.
BACKEND = "https://api.backend.octopus.energy/v1/graphql/"
Q_JOINED = """
query joined($acc: String!) {
  savingSessions { account(accountNumber: $acc) {
    hasJoinedCampaign tokenBalance
    joinedEvents { eventId eventType startAt endAt eventStatus resultsStatus rewardGivenInPence
                   rewardGivenInOctoPoints energyUsedInKwh }
  } }
}"""

Q_BALANCE = """
query balance($acc: String!) {
  loyaltyPointsBalance(input: {accountNumber: $acc}) {
    loyaltyPoints totalMonetaryAmountDetails { amountAsMinorUnits }
  }
}"""

MAX_CREDIT_PAGES = 5


async def _ask(client, name, query, variables, out):
    try:
        data = await client._graphql(query, variables)
        out[name] = {"ok": True, "data": data}
        return data
    except Exception as e:
        out[name] = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
        return None


async def probe(key, account, days):
    out = {"asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "days": days}
    async with KrakenAPIClient(key, account) as c:
        v = await _ask(c, "viewer", Q_VIEWER, None, out)
        frm = (date.today() - timedelta(days=days)).isoformat()
        nodes, after = [], None
        for page in range(MAX_CREDIT_PAGES):
            d = await _ask(c, "credits_page_%d" % page, Q_CREDITS, {"acc": account, "from": frm, "after": after}, out)
            t = (((d or {}).get("account") or {}).get("transactions")) or {}
            nodes += [e["node"] for e in t.get("edges") or [] if e.get("node")]
            info = t.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                break
            after = info.get("endCursor")
        out["transactions"] = nodes
        out["credits"] = [n for n in nodes if n.get("__typename") == "Credit"]
        user = ((v or {}).get("viewer") or {}).get("id")
        if user:
            await _ask(c, "points", Q_POINTS, {"user": user}, out)
        else:
            out["points"] = {"ok": False, "error": "no viewer id"}
        await _ask(c, "balance", Q_BALANCE, {"acc": account}, out)
        # the joined events, from the backend with the same token
        # the header both ways: EMT's "JWT <token>" (refused, OE-0102, 10 Dec 2026), and the token alone (taken)
        tok = None
        try:
            tok = await c._get_gql_token()
        except Exception as e:
            out["joined"] = {"ok": False, "error": "no token: %s: %s" % (type(e).__name__, e)}
        for label, header in (("joined", "JWT %s"), ("joined_bare", "%s")):
            if tok is None:
                break
            try:
                async with c._ensure_session().post(BACKEND, json={"query": Q_JOINED, "variables": {"acc": account}},
                                                    headers={"Authorization": header % tok}) as resp:
                    body = await resp.json(content_type=None)
                if body.get("errors"):
                    out[label] = {"ok": False, "error": "HTTP %s: %s" % (resp.status, "; ".join(
                        "%s %s" % ((e.get("extensions") or {}).get("errorCode") or "", e.get("message", ""))
                        for e in body["errors"]))}
                else:
                    out[label] = {"ok": True, "data": body.get("data")}
                    out["joined"] = out[label]
                    break
            except Exception as e:
                out[label] = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
        # the campaigns, and each one's events: the weekends a credit was for (10 Dec 2026)
        cd = await _ask(c, "campaigns", Q_CAMPAIGNS, {"acc": account}, out)
        # the meter points the events are asked by: used, not written (only their count is)
        mp = {}
        md = await _ask(c, "mpans", Q_MPANS, {"acc": account}, mp)
        out["mpans"] = {"ok": mp["mpans"]["ok"], "error": mp["mpans"].get("error", "")}
        mpans = [m.get("mpan") for p in (((md or {}).get("account") or {}).get("properties") or [])
                 for m in (p.get("electricityMeterPoints") or []) if m.get("mpan")]
        out["mpan_count"] = len(mpans)
        out["events"] = {}
        for camp in (((cd or {}).get("account") or {}).get("campaigns")) or []:
            slug = camp.get("slug")
            if not slug:
                continue
            ev = []
            for i, mpan in enumerate(mpans):
                after = None
                for page in range(MAX_CREDIT_PAGES):
                    d = await _ask(c, "events_%s_mpan%d_%d" % (slug, i + 1, page), Q_EVENTS,
                                   {"acc": account, "mpan": mpan, "slug": slug, "after": after}, out)
                    conn = (d or {}).get("customerFlexibilityCampaignEvents") or {}
                    ev += [dict(e["node"], mpan_no=i + 1) for e in conn.get("edges") or [] if e.get("node")]
                    if not (conn.get("pageInfo") or {}).get("hasNextPage"):
                        break
                    after = conn["pageInfo"].get("endCursor")
            out["events"][slug] = ev
    return out


def _pence(node):
    try:
        return int(node["amounts"]["grossDetails"]["amountAsMinorUnits"])
    except Exception:
        return 0


def summary(out):
    print("asked at %s, credits since %d days ago" % (out["asked_at"], out["days"]))
    for k in sorted(out):
        if isinstance(out[k], dict) and "ok" in out[k]:
            print("  %-16s %s" % (k, "ok" if out[k]["ok"] else "REFUSED — " + out[k]["error"][:160]))
    groups = defaultdict(lambda: [0, 0, None, None])
    for n in out.get("credits") or []:
        g = groups[(n.get("title") or "", n.get("reasonCode") or "", n.get("__typename") or "")]
        g[0] += 1
        g[1] += _pence(n)
        d = n.get("postedDate")
        g[2] = d if g[2] is None or (d and d < g[2]) else g[2]
        g[3] = d if g[3] is None or (d and d > g[3]) else g[3]
    kinds = defaultdict(int)
    for n in out.get("transactions") or []:
        kinds[n.get("__typename") or "?"] += 1
    print("\ntransactions by type: %s" % dict(kinds))
    print("credits: %d" % len(out.get("credits") or []))
    for (title, reason, typ), (n, p, first, last) in sorted(groups.items(), key=lambda kv: -kv[1][0]):
        print("  %3d × %-44s reason=%-28s %s  £%.2f  %s → %s" % (n, title[:44], reason[:28], typ, p / 100.0, first, last))
    pts = (out.get("points") or {}).get("data") or {}
    entries = pts.get("loyaltyPointLedgers") or []
    print("\nOctopoints entries: %d" % len(entries))
    by = defaultdict(lambda: [0, 0])
    for e in entries:
        b = by[(e.get("ledgerType") or "", e.get("reasonCode") or "")]
        b[0] += 1
        try:
            b[1] += int(float(e.get("value") or 0))
        except ValueError:
            pass
    for (lt, rc), (n, v) in sorted(by.items(), key=lambda kv: -kv[1][0]):
        print("  %3d × %-7s %-36s %d points" % (n, lt, rc, v))
    camps = (((out.get("campaigns") or {}).get("data") or {}).get("account") or {}).get("campaigns") or []
    print("\ncampaigns: %d" % len(camps))
    for cp in camps:
        ev = (out.get("events") or {}).get(cp.get("slug")) or []
        took = [e for e in ev if e.get("isEventParticipant")]
        print("  %-40s slug=%-32s %s → %s  events %d (took part %d)%s" % (
            (cp.get("name") or "")[:40], cp.get("slug"), cp.get("startDate"), cp.get("expiryDate"), len(ev), len(took),
            ("  first %s, last %s" % (ev[0].get("startAt"), ev[-1].get("startAt"))) if ev else ""))
    acct = ((((out.get("joined") or {}).get("data") or {}).get("savingSessions") or {}).get("account")) or {}
    ev = acct.get("joinedEvents") or []
    print("\njoined events: %d (Weekend Happy Hour tokens now: %s)" % (len(ev), acct.get("tokenBalance")))
    for e in sorted(ev, key=lambda e: e.get("startAt") or ""):
        print("  %-18s %s → %s  %-10s %-12s %sp  %s pts  %s kWh" % (
            e.get("eventType"), e.get("startAt"), (e.get("endAt") or "")[11:16], e.get("eventStatus"),
            e.get("resultsStatus"), e.get("rewardGivenInPence"), e.get("rewardGivenInOctoPoints"), e.get("energyUsedInKwh")))
    bal = ((out.get("balance") or {}).get("data") or {}).get("loyaltyPointsBalance") or {}
    if bal:
        m = (bal.get("totalMonetaryAmountDetails") or {}).get("amountAsMinorUnits")
        print("\npoints now: %s (worth £%.2f)" % (bal.get("loyaltyPoints"), (int(m) if m is not None else 0) / 100.0))


async def statements(key, account):
    """What EMT itself would show (10 Dec 2026): its own client's statements and credits, placed by its own
    code, a bill at a time. Dates, counts and whether each credit names a statement held: no amounts."""
    import account_credits as ac
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/London")
    async with KrakenAPIClient(key, account) as c:
        credits = await c.get_account_credits((date.today() - timedelta(days=1000)).isoformat())
        first = min((x["posted_date"] for x in credits), default=date.today().isoformat())
        st = await c.get_statements((date.fromisoformat(first) - timedelta(days=31)).isoformat())
    ids = {s["id"] for s in st}
    print("credits %d, statements %d; credits naming a statement held: %d" % (
        len(credits), len(st), sum(str(x.get("billing_document_id")) in ids for x in credits)))
    on = defaultdict(list)
    for x in credits:
        s = ac.statement_of(x, st, tz)
        by_rule = ac.statement_of(dict(x, billing_document_id=None), st, tz)
        on[s["id"] if s else None].append((x, (s or {}).get("id") == (by_rule or {}).get("id")))
    for s in sorted(st, key=lambda s: s["issued_date"]):
        here = on.get(s["id"]) or []
        print("  issued %s  own days %s to %s  charges for %s to %s  -> the bill holding %s: %d credits%s" % (
            s["issued_date"], s["from_date"], s["to_date"], s["charged_from"], s["charged_to"], ac.charged_day(s),
            len(here), "" if all(ok for _, ok in here) else "  (the date rule would differ)"))
    print("  on no statement: %d" % len(on.get(None) or []))


def main():
    ap = argparse.ArgumentParser(description="Read-only probe of an account's credits and Octopoints")
    ap.add_argument("--out", default="account-credits-probe.json")
    ap.add_argument("--days", type=int, default=400)
    ap.add_argument("--statements", action="store_true",
                    help="only the statements and the credits on each, as EMT places them; writes no file")
    a = ap.parse_args()
    key = os.environ.get("OCTOPUS_API_KEY") or getpass.getpass("Octopus API key (not shown): ")
    account = os.environ.get("OCTOPUS_ACCOUNT") or input("Account number (A-…): ").strip()
    if not key or not account:
        sys.exit("an API key and an account number are needed")
    if a.statements:
        asyncio.run(statements(key, account))
        return
    out = asyncio.run(probe(key, account, a.days))
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    summary(out)
    print("\nwritten: %s" % os.path.abspath(a.out))


if __name__ == "__main__":
    main()
