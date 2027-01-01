"""
usage_view.py — the Usage Stats and Spiral data: per-day and per-half-hour rows.

Served by `/api/energy` (`include=stats`): day_stats for a range of local days, slot_stats for
the half-hours of a range. C step 1 (1 Oct 2026) moved this here, unchanged, from the two
routes that built it in web/server.py — `/api/charts/blocks-summary` (a day per row, all
history) and `/api/charts/blocks-day` (a half-hour per row, one day) — and then deleted them
once the Charts page read `/api/energy`. Before deletion both routes were byte-identical to
this code on real databases, and the day rows equal on every day.

The aggregation is `_aggregate_block_rows`: devices at their grid-attributed kWh (`imp_kwh_grid`),
the Direct import by direct_import's rule on each half-hour (main − Σ devices, floored, a credit
kept; it was the stored remainder in kWh and a per-bucket floor in £ until 6 Oct 2026), the
carbon apportioned to import and export, and the standing charge once per bucket. The EV split is display-only and leaves every row total untouched: from
completed dispatches for an account without sub-meters (`_dispatch_ev_split_by_bucket`), or
the hybrid fold for one with an EV meter (`_hybrid_ev_by_block`).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import car_first as _car_first
import chart_style as _chart_style
import direct_import as _direct
import ev_split as _evsplit

logger = logging.getLogger("usage_view")


def _aggregate_block_rows(raw_rows, bucket_of, standing_scope="bucket",
                          billing_day_fallback=1, export_g=None):
    """Billing-accurate per-block aggregation shared by the Usage Stats endpoints
    (/blocks-summary buckets by local day; /blocks-day by half-hour slot). Buckets
    by ``bucket_of(block_start)`` and applies the SAME rate-keyed direct-cost
    subtraction, sub-meter split and carbon apportioning as before — this is a pure
    extraction, so the day path is byte-identical (guarded by a golden-output check
    + test_usage_stats_vs_billing).

    ``standing_scope='bucket'`` books the standing charge as the first non-zero
    within EACH bucket (the daily rule). ``'global'`` books it once across ALL rows
    (used by the HH view, whose buckets are slots of one day, so the day's single
    standing charge lands on one slot and the slots still sum to it).

    Returns ``{bucket_key: agg}`` with main ``imp_cost`` already resolved. Row rows
    must carry: block_start, meter_id, is_sub_meter, imp_kwh, imp_kwh_grid,
    imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge, carbon_g (and optionally
    billing_day). The stored remainder is not read (step 5, 8 Oct 2026): Direct is
    direct_import's rule on the grid shares."""
    rows = []
    for _r in raw_rows:
        _k = _r.keys()
        _g = lambda c: _r[c] if c in _k else None     # a row may omit what its kind never reads
        rows.append((_r["block_start"], _g("meter_id"), _r["is_sub_meter"], _g("billing_day"),
                     _r["imp_kwh"], _g("imp_kwh_grid"), _r["imp_rate"],
                     _r["imp_cost"], _r["exp_kwh"], _r["exp_cost"], _r["standing_charge"],
                     _r["carbon_g"]))
    return _aggregate_tuples(rows, bucket_of, standing_scope, billing_day_fallback, export_g=export_g)


def _aggregate_tuples(rows, bucket_of, standing_scope="bucket", billing_day_fallback=1,
                      export_g=None):
    """`_aggregate_block_rows` over plain tuples — the one implementation of its rules.

    Each row is `(block_start, meter_id, is_sub_meter, billing_day, imp_kwh, imp_kwh_grid,
    imp_rate, imp_cost, exp_kwh, exp_cost, standing_charge, carbon_g)`.
    Split out for the all-days load (#47, 2 Oct 2026), which reads these columns as tuples
    (`_day_tuples`): over `sqlite3.Row`s, looked up by name a dozen times a block, the
    aggregation took 0.143 s on the dev database's 58k blocks; over tuples, about 0.07 s. SQLite's
    SUM was tried and rejected: it adds with error compensation, and moved 31 of 1,214 days by
    0.0001 on the production-like database. (The Direct import's move to a per-half-hour rule, 6
    Oct 2026, moved a handful of days by 0.0001 the same way: it sums per block, then per bucket.)"""
    _day_data = {}
    _global_sc_done = False
    # Each block's main and devices (kWh, £), for its Direct import (direct_import's rule,
    # per half-hour) — kept per block because the rows arrive in no order within one.
    _blocks = {}
    for (_bs, _mid, _is_sub, _bd_val, _ik, _ig, _irate, _ic, _ek, _ec, _sc,
         _cg) in rows:
        _bk = bucket_of(_bs)
        _dd = _day_data.get(_bk)
        if _dd is None:
            _dd = _day_data[_bk] = {
                "main":        {"imp_kwh": 0.0, "imp_cost": 0.0, "exp_kwh": 0.0, "exp_cost": 0.0,
                                "carbon_g": None, "cg_imp": None, "cg_exp": None,
                                "ci_abs_carbon": 0.0, "ci_abs_net_kwh": 0.0,
                                "_main_by_rate": {}, "_sub_by_rate": {}},
                "subs":        {},
                "standing":    0.0,
                "billing_day": int(_bd_val or billing_day_fallback),
            }
        _imp = float(_ik or 0)
        _exp = float(_ek or 0)
        _cost_imp = float(_ic or 0)
        _cost_exp = float(_ec or 0)
        _sc = float(_sc or 0)
        _cg = float(_cg) if _cg is not None else None
        _rate = round(float(_irate or 0), 6)
        _blk = _blocks.get(_bs)
        if _blk is None:
            _blk = _blocks[_bs] = [_bk, None, 0.0, 0.0]   # bucket, main (kWh, £), devices
        if not _is_sub:
            _m = _dd["main"]
            # The main's grid kWh. Its Direct is no longer the stored imp_kwh_remainder
            # (equal to the rule's on every real block measured, 6 Oct 2026; on the drop list).
            _m_imp = float(_ig) if _ig is not None else _imp
            _blk[1] = (_m_imp, _cost_imp) if _blk[1] is None else (
                _blk[1][0] + _m_imp, _blk[1][1] + _cost_imp)
            _br = _m["_main_by_rate"].get(_rate)
            if _br is None:
                _br = _m["_main_by_rate"][_rate] = {"kwh": 0.0, "cost": 0.0}
            _br["kwh"]  += _m_imp
            _br["cost"] += _cost_imp
            _m["exp_kwh"]  += _exp
            _m["exp_cost"] += _cost_exp
            if _sc > 0:
                if standing_scope == "global":
                    if not _global_sc_done:
                        _dd["standing"] = _sc
                        _global_sc_done = True
                elif not _dd["standing"]:
                    _dd["standing"] = _sc
            if _cg is not None:
                _m["carbon_g"] = (_m["carbon_g"] or 0.0) + _cg
                _b_net = _imp - _exp
                _e_grid = 0.0                    # the export's grams at the half-hour's grid average
                if _b_net != 0:
                    _b_int = abs(_cg / _b_net)
                    _m["cg_imp"] = (_m["cg_imp"] or 0.0) + _imp * _b_int
                    _e_grid = _exp * _b_int
                    _m["cg_exp"] = (_m["cg_exp"] or 0.0) + _e_grid
                    _m["ci_abs_carbon"]  += abs(_cg)
                    _m["ci_abs_net_kwh"] += abs(_b_net)
                elif _exp == 0:
                    _m["cg_imp"] = (_m["cg_imp"] or 0.0) + abs(_cg)
                    _m["ci_abs_carbon"]  += abs(_cg)
                    _m["ci_abs_net_kwh"] += _imp
                else:
                    _e_grid = abs(_cg)
                    _m["cg_exp"] = (_m["cg_exp"] or 0.0) + _e_grid
                    _m["ci_abs_carbon"]  += abs(_cg)
                    _m["ci_abs_net_kwh"] += _exp
                if export_g is not None and _exp > 0:
                    # Settings' custom displacement intensity: the export's grams at it, and the
                    # net (import − export) moved by the same amount, so Net = Import − Export holds
                    _d = _exp * export_g - _e_grid
                    _m["cg_exp"] = (_m["cg_exp"] or 0.0) + _d
                    _m["carbon_g"] -= _d
        else:
            _s = _dd["subs"].get(_mid)
            if _s is None:
                _s = _dd["subs"][_mid] = {"imp_kwh": 0.0, "imp_cost": 0.0, "exp_kwh": 0.0,
                                          "exp_cost": 0.0, "carbon_g": None}
            # Grid portion only; a real 0 (fully solar/battery-charged block) must
            # stay 0, not fall back to total consumption (see _aggregate_usage).
            _sub_imp = float(_ig) if _ig is not None else _imp
            _s["imp_kwh"]  += _sub_imp
            _s["imp_cost"] += _cost_imp
            _s["exp_kwh"]  += _exp
            _s["exp_cost"] += _cost_exp
            if _cg is not None:
                # The device's GRID carbon: its stored carbon (its own read × the half-hour's
                # intensity) scaled to its grid share — the kWh it is shown and priced on, and
                # what the house's remainder subtracts (27 Oct 2026, the user). What it drew from
                # the battery or solar carries no grid carbon here; Insights' device cards keep
                # the gross figure. Scaling keeps whatever the row stored (an import's decision).
                _s["carbon_g"] = (_s["carbon_g"] or 0.0) + (
                    _cg * (_sub_imp / _imp) if _imp > 1e-9 else 0.0)
            _sr = _dd["main"]["_sub_by_rate"].get(_rate)
            if _sr is None:
                _sr = _dd["main"]["_sub_by_rate"][_rate] = {"kwh": 0.0, "cost": 0.0}
            _sr["kwh"]  += _sub_imp
            _sr["cost"] += _cost_imp
            _blk[2] += _sub_imp
            _blk[3] += _cost_imp

    # The bucket's Direct import: direct_import's rule on each half-hour, summed. It was
    # floored per DAY here (kWh per half-hour, from the stored remainder), per half-hour on
    # the bill and per window on Live Power — three answers for one figure on a day the
    # devices out-read the main (6 Oct 2026). A genuinely negative main £ (an Agile plunge
    # credit) still passes through, as it did.
    for _bk, _main, _dk, _dc in _blocks.values():
        if _main is None:
            continue                               # devices with no main row
        _x = _day_data[_bk]["main"]
        _k, _c = _direct.direct(_main[0], _main[1], _dk, _dc)
        _x["imp_kwh"] += _k
        _x["imp_cost"] += _c
    for _ld, _dd in _day_data.items():
        _m = _dd["main"]
        _tot_main = sum(_mv["cost"] for _mv in (_m.get("_main_by_rate") or {}).values())
        # `imp_cost` is the DISPLAYED Direct/House line. `imp_cost_metered` is the MAIN
        # METER's cost, and what the row totals use: Direct + SUM(subs) followed the devices
        # on any day they out-read the main, which inflated one 4.5.14 report by £22.42 over
        # 29 days. The split clips each device's grid share to the main, so they cannot —
        # except on an unsettled gap block, until settlement re-clips it.
        _m["imp_cost_metered"] = _tot_main
    return _day_data


def _bucket_to_row_values(_dd):
    """The value fields of one aggregated bucket (from _aggregate_block_rows), in the
    shape barAggRows consumes. Pure extraction of the /blocks-summary row build, so
    it's byte-identical; each endpoint merges these with its own identity fields
    (year/month/day for the day view, slot/label for HH)."""
    _m = _dd["main"]
    _avg_intensity = (round(_m["ci_abs_carbon"] / _m["ci_abs_net_kwh"], 1)
                      if _m["ci_abs_net_kwh"] > 0 else None)
    # the house: the main's import carbon less the devices' GRID carbon (their grid shares), so
    # it cannot go below zero on a half-hour the devices drew from the battery or solar, and
    # house + devices is the grid's import carbon, as their kWh and £ are the grid's (27 Oct 2026;
    # until then the devices' gross carbon was subtracted — staging: 340 half-hours below zero)
    _sub_carbon_for_remainder = sum(
        float(st["carbon_g"]) for st in _dd["subs"].values()
        if st["carbon_g"] is not None and st["carbon_g"] != 0.0)
    _cg_imp = _m["cg_imp"]
    _main_carbon_remainder = (round(_cg_imp - _sub_carbon_for_remainder, 4)
                              if _cg_imp is not None else None)
    meters_out = {"electricity_main": {
        "imp_kwh":      round(_m["imp_kwh"],  4),
        "imp_cost":     round(_m["imp_cost"], 4),
        "exp_kwh":      round(_m["exp_kwh"],  4),
        "exp_cost":     round(_m["exp_cost"], 4),
        "carbon_g":     _main_carbon_remainder,
        "carbon_g_imp":  round(_cg_imp, 4) if _cg_imp is not None else None,
        "carbon_g_exp":  round(_m["cg_exp"], 4) if _m["cg_exp"] is not None else None,
    }}
    for _mid, _st in _dd["subs"].items():
        meters_out[_mid] = {
            "imp_kwh":  round(_st["imp_kwh"],  3),
            "imp_cost": round(_st["imp_cost"], 4),
            "exp_kwh":  round(_st["exp_kwh"],  3),
            "exp_cost": round(_st["exp_cost"], 4),
            "carbon_g": round(_st["carbon_g"], 4) if _st["carbon_g"] is not None and _st["carbon_g"] != 0.0 else None,
        }
    _main_imp_kwh  = round(_m["imp_kwh"],  4)
    _main_imp_cost = round(_m["imp_cost"], 4)
    _main_exp_kwh  = round(_m["exp_kwh"],  4)
    _main_exp_cost = round(_m["exp_cost"], 4)
    meters_out["electricity_main"]["imp_kwh"]  = _main_imp_kwh
    meters_out["electricity_main"]["imp_cost"] = _main_imp_cost
    meters_out["electricity_main"]["exp_kwh"]  = _main_exp_kwh
    meters_out["electricity_main"]["exp_cost"] = _main_exp_cost
    # Row totals price from the METERED main cost, not from the clamped Direct
    # line plus the sub-meters. `meters_out[...]["imp_cost"]` keeps the clamped
    # value because that is what the chart draws; only the totals differ, and only
    # on days where the clamp would have fired.
    _metered_imp_cost = round(_m.get("imp_cost_metered", _main_imp_cost + sum(
        m["imp_cost"] for mid, m in meters_out.items() if mid != "electricity_main")), 6)
    out = {
        # the day's £ to 6 dp, not to the penny: a client sums these, and a period is rounded once (1 Jan 2027)
        "standing":  round(_dd["standing"], 6),
        "meters":    meters_out,
        "imp_kwh":  round(_main_imp_kwh  + sum(m["imp_kwh"]  for mid, m in meters_out.items() if mid != "electricity_main"), 4),
        "exp_kwh":  round(_main_exp_kwh,  4),
        "imp_cost": _metered_imp_cost,
        "exp_cost": round(_m["exp_cost"], 6),
        "net_cost": round(
            _metered_imp_cost
            + round(_dd["standing"], 6)
            - round(_m["exp_cost"], 6),
            6),
        "carbon_g_net":   round(_m["carbon_g"], 4) if _m["carbon_g"] is not None else None,
        "carbon_g_total": round(_m["carbon_g"], 4) if _m["carbon_g"] is not None else None,
        "avg_intensity":  _avg_intensity,
    }
    return out


def _configured_ev_meter_id(cfg):
    """The configured EV sub-meter id, or None. The dispatch-derived EV device only
    applies when there's no real EV meter measuring it — so this gates the whole
    feature: any account WITH an EV sub-meter is unaffected (byte-identical)."""
    import meter_roles as _roles
    # Its type when it has one, else the words of its id (14 Nov 2026: a typed battery whose id
    # merely contained "ev" was taken for the EV).
    evs = _roles.meters_of(cfg, "ev", sub_meters_only=True)
    return evs[0] if evs else None


def _dispatch_derived_ev_kwh(dispatch_rows) -> dict:
    """EV kWh per half-hour slot reconstructed from COMPLETED dispatch deltas —
    Octopus's own per-slot EV energy. Excludes planned/started phantoms (a scheduled
    charge the car never took) and slots with no delivery. Validated ~99% against a
    real CT-clamp EV meter over 19 days (residual is clamp scatter, not missed
    energy). Returns {slot_start: kwh}. Pure — takes dispatch_history-shaped rows."""
    out: dict = {}
    for r in dispatch_rows:
        if r.get("kind") != "completed":
            continue
        e = r.get("energy_kwh")
        if e is None:
            continue
        v = abs(float(e))
        if v > 1e-9:
            out[r["slot_start"]] = out.get(r["slot_start"], 0.0) + v
    return out


def _ev_slot_share(slot, main_by_slot, ev_by_slot, stored_by_slot, bill_split_slots):
    """One half-hour's EV of an account with no EV device: (kWh, £, from_stored) or None — the
    rule `_dispatch_ev_split_by_bucket` explains below, for it and the rate brackets (Flow design
    §5, 4 Nov 2026), so the two cannot disagree. `from_stored`: the stored EV slices, scaled by
    kWh / their kWh (the clip to the meter), are the share; else a pro-rata carve at the
    half-hour's blended rate."""
    _e = ev_by_slot.get(slot, 0.0)
    _mk, _mc = main_by_slot.get(slot, (0.0, 0.0))
    _sv = stored_by_slot.get(slot)
    _bill_spoke = ((_sv is not None) if bill_split_slots is None
                   else (slot in bill_split_slots))
    if _bill_spoke:
        if _sv is None or _sv[0] <= 1e-9:
            return None                                   # the bill billed no EV this slot
        _ek = min(_sv[0], _mk) if _mk > 0 else 0.0
        _ec = _sv[1] * (_ek / _sv[0]) if _sv[0] > 0 else 0.0
        _stored = True
    else:
        if slot not in ev_by_slot:
            return None                                   # no dispatch -> no predicted EV
        if _sv is not None and _sv[0] > 1e-9:
            _ek = min(_sv[0], _mk) if _mk > 0 else 0.0
            _ec = _sv[1] * (_ek / _sv[0]) if _sv[0] > 0 else 0.0
            _stored = True
        else:
            _ek = min(_e, _mk) if _mk > 0 else 0.0        # can't exceed the grid that slot
            _ec = _mc * (_ek / _mk) if _mk > 0 else 0.0
            _stored = False
    if _ek <= 1e-9:
        return None
    return _ek, _ec, _stored


def _dispatch_ev_split_by_bucket(main_by_slot, ev_by_slot, bucket_fn,
                                 stored_by_slot=None, bill_split_slots=None,
                                 g_by_slot=None) -> dict:
    """Grid-clip the per-slot dispatch EV to that slot's main import and apportion its
    cost, then bucket to {bucket: {"kwh","cost"}}. Pure — `main_by_slot` is
    {slot: (imp_kwh, imp_cost)}, `ev_by_slot` is {slot: kwh}.

    `g_by_slot` ({slot: g/kWh}, the half-hour's import intensity, `_import_intensity`): the car's
    grams at it, as `carbon_g`, where a slot has carbon (9 Dec 2026: the car had none, and Direct
    kept it all, in CO₂). A bucket none of whose car slots has carbon has no `carbon_g`.

    BL-9: when `stored_by_slot` supplies a slot's STORED split ({slot: (ev_kwh,
    ev_cost)} — the bill-authoritative 4-rate figures), that is used in preference to
    the pro-rata carve, so this matches the billing summary on a capped account. Slots
    without a stored split (un-backfilled / older history) fall back to the pro-rata
    carve (EV at the block's own rate). On an uncapped account the two are identical, so
    the bucketed result is byte-identical there. The clip keeps house + EV == the slot's
    grid import, so a caller can split a chart segment without moving any total."""
    stored_by_slot = stored_by_slot or {}
    out: dict = {}
    # WHETHER THE BILL HAS SPOKEN picks the authority for a slot; the dispatch map is not
    # the index, and neither is settlement.
    #
    #   BILL HAS STATED THE SPLIT (a device breakdown is held for this half-hour) -> the
    #     BILL decides. Octopus has priced it into four buckets, so the stored split IS the
    #     answer and its ABSENCE is also an answer: the bill billed no EV here, and a
    #     dispatch row must not manufacture one. Such slots need no dispatch record at all,
    #     which is what makes imported history work — Octopus serves a short rolling
    #     dispatch window and keeps no history, so no historic slot has one.
    #   BILL SILENT -> DISPATCH decides: no completed dispatch, no EV. The stored column,
    #     where the live split already wrote one, is that same dispatch answer priced
    #     cap-aware across the bands, so it is preferred over re-deriving a pro-rata carve
    #     at the block's blended rate (BL-9 — unchanged behaviour).
    #
    # Keyed on the breakdown, NOT on `rate_source`: that records a settled COST, which is
    # equally true of a slot whose four buckets were never fetched. Reading the missing
    # split as a denial hid EV on half-hours with a completed dispatch proving otherwise.
    #
    # bill_split_slots=None means the caller cannot say; a stored split is then taken at
    # face value, which is the pre-existing behaviour. Sorted walk keeps sums order-stable.
    for _slot in sorted(set(ev_by_slot) | set(stored_by_slot)):
        _share = _ev_slot_share(_slot, main_by_slot, ev_by_slot, stored_by_slot, bill_split_slots)
        if _share is None:
            continue
        _ek, _ec, _stored = _share
        _b = bucket_fn(_slot)
        _acc = out.setdefault(_b, {"kwh": 0.0, "cost": 0.0})
        _acc["kwh"]  += _ek
        _acc["cost"] += _ec
        if g_by_slot and _slot in g_by_slot:
            _acc["carbon_g"] = _acc.get("carbon_g", 0.0) + _ek * g_by_slot[_slot]
    return out




def _apply_ev_split_to_summary_rows(rows, meters_list, ev_by_bucket,
                                    color="#8b5cf6", label="EV",
                                    key_fn=None) -> bool:
    """Split each row's electricity_main import segment into a derived EV slice + a
    reduced house slice, per {bucket: {"kwh","cost"}} from _dispatch_ev_split_by_bucket.
    DISPLAY-ONLY: the row's top-level imp_kwh/imp_cost/net_cost are never touched, so the
    chart totals, the data-table Totals row, and the bill stay byte-identical — only the
    'Direct' stack segment is subdivided. Appends an 'ev_dispatch' meter to meters_list
    when any row splits. Mutates in place; returns True if applied. Pure/testable.

    `key_fn(row)` maps a row to its bucket key — defaults to the local date (the daily /
    monthly / yearly views); the HH view passes `lambda r: r["slot"]` so the same carve
    lands on the half-hour bars."""
    def _date_key(_row):
        return "%04d-%02d-%02d" % (_row["year"], _row["month"], _row["day"])
    _key = key_fn or _date_key
    applied = False
    for _row in rows:
        _ev = ev_by_bucket.get(_key(_row))
        _mm = (_row.get("meters") or {}).get("electricity_main")
        if not _ev or not _mm:
            continue
        _evk, _evc = _ev["kwh"], _ev["cost"]
        if _mm["imp_kwh"] >= 0:            # don't over-split a normal day
            _evk = min(_evk, _mm["imp_kwh"])
        if _mm["imp_cost"] >= 0:           # a plunge-price CREDIT keeps its sign
            _evc = min(_evc, _mm["imp_cost"])
        if _evk <= 1e-9:
            continue
        # the car's grams, clipped with its kWh and to the house's, moved from Direct as its kWh are
        _evg = _ev.get("carbon_g")
        if _evg is not None and _mm.get("carbon_g") is not None:
            _evg *= _evk / _ev["kwh"] if _ev["kwh"] > 1e-9 else 0.0
            _evg = max(0.0, min(_evg, _mm["carbon_g"]))
            _mm["carbon_g"] = round(_mm["carbon_g"] - _evg, 4)
        else:
            _evg = None
        _mm["imp_kwh"]  = round(_mm["imp_kwh"]  - _evk, 4)
        _mm["imp_cost"] = round(_mm["imp_cost"] - _evc, 4)
        _row["meters"]["ev_dispatch"] = {
            "imp_kwh": round(_evk, 4), "imp_cost": round(_evc, 4),
            "exp_kwh": 0.0, "exp_cost": 0.0,
            "carbon_g": round(_evg, 4) if _evg is not None else None,
        }
        applied = True
    if applied:
        meters_list.append({"id": "ev_dispatch", "label": label,
                            "color": color, "is_sub": True})
    return applied




# ── The rows, for /api/energy and (until deleted) the two /api/charts routes ──────────

def _export_g(store):
    """Settings' custom export displacement intensity (g/kWh), or None for the grid average
    (carbon.export_g_per_kwh)."""
    import carbon as _carbon
    try:
        return _carbon.export_g_per_kwh(store.get_settings())
    except Exception:
        return None


def _main_meta(cfg) -> dict:
    """The first non-sub-meter's meta: currency, billing day, block size (the site's)."""
    for md in (cfg.get("meters") or {}).values():
        if not (md.get("meta") or {}).get("sub_meter"):
            return md.get("meta") or {}
    return {}


def page_meta(cfg) -> dict:
    """What the Usage Stats and Spiral pages draw with besides the rows: the meters in
    stack order with label, colour and whether each is a device; the export colour; the
    currency and block size; whether a postcode (regional carbon) is configured."""
    import energy_charts as _ec
    meta = _main_meta(cfg)
    colors = _ec.build_meter_colors_from_config(cfg)
    labels = {}
    for mid, mc in (cfg.get("meters") or {}).items():
        m = mc.get("meta") or {}
        labels[mid] = ((m.get("device") or m.get("site") or mid) if m.get("sub_meter") else "Direct")
    meters = [{"id": mid, "label": labels.get(mid, mid), "color": colors[mid],
               "is_sub": mid != "electricity_main"}
              for mid in colors if mid != "electricity_main_export"]
    postcode = ""
    for md in (cfg.get("meters") or {}).values():
        postcode = ((md.get("meta") or {}).get("postcode_prefix") or "").strip()
        if postcode:
            break
    return {"currency": meta.get("currency_symbol", "£"),
            "billing_day": int(meta.get("billing_day") or 1),
            "block_minutes": int(meta.get("block_minutes") or 30),
            "meters": meters,
            "export_color": colors.get("electricity_main_export", "#ff7f0e"),
            "has_postcode": bool(postcode),
            # the Solar yield view (the solar yield design, 29 Nov 2026): set from the store's arrays by
            # _solar_meta (the solar arrays design, 2 Dec 2026), which the config does not hold
            "has_solar": False}


def _credits_meta(store, periods, tz) -> dict:
    """`credits`: the supplier's credits by day (account_credits.usage_credits), all of them whatever the range
    asked for — absent where none are held. Beside the rows, not in them: a credit is no day's usage, and the
    rows' totals are the bill's before credits. `credits_color`: what they are drawn in (Bar colours). Never raises: no credits, the same charts."""
    try:
        credits = store.get_account_credits()
        if not credits:
            return {}
        import account_credits as _credits
        out = _credits.usage_credits(credits, store.get_account_statements(), periods, tz,
                                     today=datetime.now(tz).date().isoformat())
        return {"credits": out, "credits_color": _chart_style.credits_chosen(store) or _chart_style.CREDITS_COLOR} \
            if out else {}
    except Exception as e:
        logger.warning("day_stats: the account's credits could not be read: %s", e)
        return {}


def credits_between(store, tz_name, first_day, last_day):
    """The supplier's credits on the local days first_day..last_day (ISO, inclusive), as Usage Stats places them:
    {all, free} in £, `free` the free electricity sessions'; None where the account holds none at all, or they cannot
    be read."""
    try:
        if not store.get_account_credits():
            return None
        import energy_charts as _ec
        tz = ZoneInfo(tz_name)
        periods = [(ps.date().isoformat(), pe.date().isoformat()) for ps, pe in
                   _ec.get_billing_periods_from_config_periods(store.get_config_periods(), tz=tz)]
        held = _credits_meta(store, periods, tz).get("credits")
        if not held:
            return None
        at = [c for c in held if first_day <= c["day"] <= last_day]
        return {"all": round(sum(c["gbp"] for c in at), 2), "free": round(sum(c["gbp"] for c in at if c["free"]), 2),
                "kinds": any(c["free"] for c in held) and any(not c["free"] for c in held)}
    except Exception as e:
        logger.warning("credits_between: %s", e)
        return None


def _solar_meta(store) -> dict:
    """`has_solar` (an inverter with a yield figure) and `solar_arrays`: what Usage Stats stacks, in order —
    `{id, name, parent, combined, measured}` (the solar arrays design, inverters, 2 Dec 2026). Each inverter
    with a figure (its own yield sensor, or strings that have one), and under it only the strings with a yield
    sensor of their own: a string without one has no figure, and an inverter none of whose strings has one is
    `combined` False — drawn as its total alone. `measured` False for an inverter its strings are added up
    into. Never raises: no inverters, no view."""
    try:
        cfg = store.solar_config()
    except Exception as e:
        logger.debug("solar arrays: %s", e)
        return {"has_solar": False}
    own = {x["array_id"] for x in cfg["sensors"] if x["kind"] == "yield"}
    arrays = []
    tops = [a for a in cfg["arrays"] if a["parent_id"] is None]
    # an archived inverter (§6) after the live ones, named with its date; the page draws it only in a period
    # where it holds yield above 0, so a lifetime view shows old and new side by side
    tops.sort(key=lambda a: (a.get("archived_at") is not None, a.get("archived_at") or ""))
    tz = None
    for t in tops:
        kids = [k for k in cfg["arrays"] if k["parent_id"] == t["id"] and k["id"] in own]
        if t["id"] not in own and not kids:
            continue                                   # no figure at all
        name = t["name"]
        if t.get("archived_at"):
            from zoneinfo import ZoneInfo
            tz = tz or ZoneInfo(store.site_timezone() or "UTC")
            d = datetime.fromisoformat(t["archived_at"]).replace(tzinfo=timezone.utc).astimezone(tz)
            name = "%s (archived %d %s %d)" % (name, d.day, d.strftime("%b"), d.year)
        arrays.append({"id": t["id"], "name": name, "parent": None, "combined": bool(kids),
                       "measured": t["id"] in own, "archived": bool(t.get("archived_at"))})
        arrays.extend({"id": k["id"], "name": k["name"], "parent": t["id"], "combined": False, "measured": True}
                      for k in kids)
    return {"has_solar": True, "solar_arrays": arrays} if arrays else {"has_solar": False}


def _solar_by(store, utc_start, utc_end, key_of) -> dict:
    """The panels' yield over [utc_start, utc_end), summed by `key_of(half-hour start)`:
    `{key: [kWh, kWh estimated from HA's hours, {array id: kWh}]}` — the Site's, and each array's,
    worked out from each sensor's half-hours (solar_yield.resolve, the solar arrays design). Read from
    its own table, never a block: no device, bill or pricing figure includes it."""
    import solar_yield as _sy
    out = {}
    try:
        rows = store.solar_yield_rows(utc_start, utc_end)
        res = _sy.resolve(store.solar_config(), rows)
    except Exception as e:                    # an older store, mid-upgrade: no yield, not an error page
        logger.debug("solar yield: %s", e)
        return out
    for ps, (kwh, est) in res["site"].items():
        a = out.setdefault(key_of(ps), [0.0, 0.0, {}])
        a[0] += kwh
        a[1] += est
    for aid, got in res["arrays"].items():
        for ps, (kwh, _est) in got.items():
            a = out.setdefault(key_of(ps), [0.0, 0.0, {}])
            a[2][aid] = a[2].get(aid, 0.0) + kwh
    for aid, got in (res.get("unsplit") or {}).items():   # an inverter before its strings' sensors: "u<id>"
        for ps, (kwh, _est) in got.items():
            a = out.setdefault(key_of(ps), [0.0, 0.0, {}])
            a[2]["u%s" % aid] = a[2].get("u%s" % aid, 0.0) + kwh
    return out


def _put_solar(rows, solar, key_fn) -> None:
    """Each row's `solar_kwh` and `solar_est_kwh` — the Site's — and `solar` (`{array id: kWh}`, every
    inverter's total and string's, and `u<inverter id>`: an inverter's yield where none of its strings holds
    the half-hour), 4 dp, so the page sums across rows without per-row rounding error;
    None where no yield is held for it — "not known", not 0."""
    for r in rows:
        v = solar.get(key_fn(r))
        r["solar_kwh"] = round(v[0], 4) if v else None
        r["solar_est_kwh"] = round(v[1], 4) if v else None
        r["solar"] = {str(k): round(x, 4) for k, x in v[2].items()} if v else None


def _dev_cols(car):
    """SQL: a device row's grid kWh, rate and £ in the view the EV Split chooses (the car's share
    stored design §3.3) — on: Octopus's view where settle() wrote one (a half-hour Octopus has split,
    with an EV meter), else the stored share; off: the stored share, the charger's view. A main row
    has no Octopus view, so it reads as stored either way."""
    if _car_first.mode(car) == _car_first.METER:
        return "b.imp_kwh_grid", "b.imp_rate", "b.imp_cost"
    return ("COALESCE(b.imp_kwh_grid_oct, b.imp_kwh_grid)",
            "CASE WHEN b.imp_kwh_grid_oct IS NOT NULL AND b.imp_kwh_grid_oct > 1e-9 "
            "THEN b.imp_cost_oct / b.imp_kwh_grid_oct ELSE b.imp_rate END",
            "CASE WHEN b.imp_kwh_grid_oct IS NOT NULL THEN b.imp_cost_oct ELSE b.imp_cost END")


def _raw_rows(store, utc_start, utc_end, car=_car_first.OCTOPUS):
    """Every block in [utc_start, utc_end), with the meter's device flag from the ACTIVE
    config period (as the two routes always read it).

    Ordered by block, then insertion (`id`). Until #47 (2 Oct 2026) it said `ORDER BY
    block_start` alone, and the order of meters within a half-hour was the plan's. That
    order decides how two devices' costs in one half-hour interleave in a float sum, so
    the last bits of a day's total depended on the SQLite build: rowid order on the Mac,
    another on CI's Linux runners."""
    active = ("SELECT id FROM config_periods "
              "WHERE effective_to IS NULL ORDER BY effective_from DESC LIMIT 1")
    _gk, _gr, _gc = _dev_cols(car)
    return store._conn.execute(f"""
        SELECT b.block_start, b.meter_id, m.is_sub_meter, m.parent_meter_id,
               b.imp_kwh, {_gk} AS imp_kwh_grid,
               {_gr} AS imp_rate, {_gc} AS imp_cost, b.exp_kwh, b.exp_cost,
               {_evsplit.sql_kwh('b')} AS ev_kwh, {_evsplit.sql_cost('b')} AS ev_cost, b.rate_source, b.source,
               b.standing_charge, b.carbon_g,
               b.interpolated, cp.billing_day
        FROM blocks b
        JOIN config_periods cp ON b.config_period_id = cp.id
        LEFT JOIN meters m ON m.meter_id = b.meter_id
          AND m.config_period_id = ({active})
        WHERE b.block_start >= ? AND b.block_start < ?
        ORDER BY b.block_start, b.id
    """, (utc_start, utc_end)).fetchall()


_ACTIVE_PERIOD = ("SELECT id FROM config_periods "
                  "WHERE effective_to IS NULL ORDER BY effective_from DESC LIMIT 1")


def _day_tuples(store, utc_start, utc_end, car=_car_first.OCTOPUS):
    """`_raw_rows`' blocks as `_aggregate_tuples` rows: the columns the aggregation reads,
    as plain tuples, with no joins (#47, 2 Oct 2026).

    The two joins `_raw_rows` makes are resolved first and written into the query as
    CASEs: a meter's device flag in the ACTIVE config period (absent → not a device), and
    a config period's billing day. A block whose config period does not exist is left
    out, as the inner join left it out.

    Order: `_raw_rows`' order — by block, then insertion (`id`). It decides how two
    devices' costs in one half-hour interleave in a float sum: ordered by `meter_id`
    instead, 134 of 1,214 days on the production-like database moved in the last bits. The unary `+` keeps the
    planner on `idx_blocks_start`, which yields that order with no sort; with the period
    term indexable it chose `idx_blocks_period` and sorted. The covering index
    `idx_blocks_insights` was measured too, and was slower on the Mac (0.109 s against
    0.097 s, dev database): it needs a sort within each half-hour for the `id` tie-break."""
    c = store._conn
    act = c.execute(_ACTIVE_PERIOD).fetchone()
    subs = [r[0] for r in c.execute(
        "SELECT meter_id FROM meters WHERE config_period_id = ? AND is_sub_meter",
        (act[0] if act else None,))]
    periods = c.execute("SELECT id, billing_day FROM config_periods").fetchall()
    if not periods:
        return []
    sub_case = ("CASE WHEN b.meter_id IN (%s) THEN 1 ELSE 0 END" % ",".join("?" * len(subs))
                if subs else "0")
    bd_case = "CASE b.config_period_id %s END" % " ".join("WHEN ? THEN ?" for _ in periods)
    params = list(subs) + [x for p in periods for x in p] + [p[0] for p in periods] \
        + [utc_start, utc_end]
    cur = c.cursor()
    cur.row_factory = None
    _gk, _gr, _gc = _dev_cols(car)
    return cur.execute(f"""
        SELECT b.block_start, b.meter_id, {sub_case}, {bd_case},
               b.imp_kwh, {_gk}, {_gr}, {_gc},
               b.exp_kwh, b.exp_cost, b.standing_charge, b.carbon_g
        FROM blocks b
        WHERE +b.config_period_id IN ({",".join("?" * len(periods))})
          AND b.block_start >= ? AND b.block_start < ?
        ORDER BY b.block_start, b.id
    """, params).fetchall()


def _ev_rows(store, cfg, meters, utc_start, utc_end):
    """The blocks `_apply_ev` reads, and only those — never all history (#47).

    `_apply_ev` keys its maps by `block_start` and lets a later non-device row at the same
    instant overwrite an earlier one, so for each instant it reads, EVERY non-device row is
    returned, in block order. The instants are the ones that can carry EV: an EV split
    (ev_split), a completed dispatch, or, with an EV sub-meter, that meter's blocks."""
    # Octopus's car wherever no EV meter is configured, whatever other devices there are
    # (21 Nov 2026, as the day charts, the Overview and the bill's breakdown have it). With an EV
    # meter its own rows hold the car (the car's share stored design §3.3): nothing to read.
    if _configured_ev_meter_id(cfg) is not None:
        return []
    ev_mid, dispatch = None, True
    instants = _evsplit.sql_instants()
    params = [utc_start, utc_end]
    if dispatch:
        instants += (" UNION SELECT slot_start FROM dispatch_history WHERE kind = 'completed' "
                     "AND slot_start >= ? AND slot_start < ?")
        params += [utc_start, utc_end]
    own = ""
    if ev_mid is not None:
        own = "OR b.meter_id = ?"
        params.append(ev_mid)
    return store._conn.execute(f"""
        SELECT b.block_start, b.meter_id, m.is_sub_meter, b.imp_kwh, b.imp_kwh_grid,
               b.imp_cost, b.exp_kwh, b.carbon_g,
               CASE WHEN COALESCE(m.is_sub_meter, 0) = 0 THEN {_evsplit.sql_kwh('b')} END AS ev_kwh,
               CASE WHEN COALESCE(m.is_sub_meter, 0) = 0 THEN {_evsplit.sql_cost('b')} END AS ev_cost
        FROM blocks b
        JOIN config_periods cp ON b.config_period_id = cp.id
        LEFT JOIN meters m ON m.meter_id = b.meter_id
          AND m.config_period_id = ({_ACTIVE_PERIOD})
        WHERE b.block_start >= ? AND b.block_start < ?
          AND ((COALESCE(m.is_sub_meter, 0) = 0 AND b.block_start IN ({instants})) {own})
        ORDER BY b.block_start, b.id
    """, [utc_start, utc_end] + params).fetchall()


def _split_without_charger(store, ev_mid, utc_start, utc_end) -> dict:
    """{block_start: (kWh, £, g)}, g the car's grams at the half-hour's import intensity, None
    where it has no carbon: a charger account's half-hours where the charger has no row and the
    main has an EV split (the charger set up after Intelligent began, its history not brought from
    HA). settle() reserved the car there, as with no charger, so the other devices' stored shares
    leave it room; the car is the split (the car's share stored design §7, 28 Nov 2026) — as the
    Overview and Insights place it."""
    if ev_mid is None:
        return {}
    out = {}
    for bs, k, c, ik, ek, cg in store._conn.execute(
            "SELECT m.block_start, " + _evsplit.sql_kwh("m") + ", " + _evsplit.sql_cost("m") + ", "
            "m.imp_kwh, m.exp_kwh, m.carbon_g "
            "FROM blocks m WHERE m.meter_id = 'electricity_main' "
            "AND m.block_start >= ? AND m.block_start < ? "
            "AND m.block_start IN (" + _evsplit.sql_instants() + ") "
            "AND NOT EXISTS (SELECT 1 FROM blocks s WHERE s.block_start = m.block_start "
            "                AND s.meter_id = ?)",
            (utc_start, utc_end, utc_start, utc_end, ev_mid)):
        if k is not None and float(k) > 1e-9:
            g = (float(k) * _import_intensity(float(ik or 0.0), float(ek or 0.0), float(cg))
                 if cg is not None else None)
            out[bs] = (float(k), float(c or 0.0), g)
    return out


def _place_split_car(rows, ev_mid, split, bucket_of, key_fn) -> None:
    """Move each half-hour's split car (`_split_without_charger`) from Direct import into the EV
    meter's series, bucket by bucket. In place; a bucket's totals never move."""
    if not split:
        return
    acc: dict = {}
    for bs, (k, c, g) in split.items():
        a = acc.setdefault(bucket_of(bs), [0.0, 0.0, None])
        a[0] += k
        a[1] += c
        if g is not None:
            a[2] = (a[2] or 0.0) + g
    for row in rows:
        mv = acc.get(key_fn(row))
        _meters = row.get("meters")
        if not mv or _meters is None:
            continue
        ev = _meters.setdefault(ev_mid, {"imp_kwh": 0.0, "imp_cost": 0.0, "exp_kwh": 0.0,
                                         "exp_cost": 0.0, "carbon_g": None})
        ev["imp_kwh"] = round(float(ev.get("imp_kwh") or 0.0) + mv[0], 4)
        ev["imp_cost"] = round(float(ev.get("imp_cost") or 0.0) + mv[1], 4)
        main = _meters.get("electricity_main")
        if main is not None:
            main["imp_kwh"] = round(float(main.get("imp_kwh") or 0.0) - mv[0], 4)
            main["imp_cost"] = round(float(main.get("imp_cost") or 0.0) - mv[1], 4)
            # its grams too, as the car of an account with no charger (9 Dec 2026)
            if mv[2] is not None and main.get("carbon_g") is not None:
                g = max(0.0, min(mv[2], float(main["carbon_g"])))
                main["carbon_g"] = round(float(main["carbon_g"]) - g, 4)
                ev["carbon_g"] = round(float(ev.get("carbon_g") or 0.0) + g, 4)


def _ev_identity(meters_list, ev_meter_id, label="EV"):
    """The EV meter's series is labelled 'EV' on every surface, keeping its own legend colour (H6c:
    its palette index, not the synthetic purple, so it stays apart from the blue house line)."""
    for _m in meters_list:
        if _m.get("id") == ev_meter_id:
            _m["label"] = label
            break


def _apply_ev(store, cfg, raw, rows, meters, utc_start, utc_end, bucket_of, key_fn):
    """The display-only EV split onto `rows` (in place), bucketed by `bucket_of`: on an account with
    no EV meter, the car carved from Direct import; with one, its rows already hold the car."""
    if _configured_ev_meter_id(cfg) is None:
        # No EV meter: the car is Octopus's split, or a completed dispatch, beside any other device
        # (21 Nov 2026; it was shown only on an account with no devices at all, while the day
        # charts and the Overview showed it beside a battery — Direct import 128 kWh apart).
        try:
            drows = store._conn.execute(
                "SELECT slot_start, kind, energy_kwh FROM dispatch_history "
                "WHERE kind='completed' AND slot_start >= ? AND slot_start < ?",
                (utc_start, utc_end)).fetchall()
            ev_slot = _dispatch_derived_ev_kwh(
                [{"slot_start": r["slot_start"], "kind": r["kind"],
                  "energy_kwh": r["energy_kwh"]} for r in drows])
            main_slot, stored_slot, g_slot = {}, {}, {}
            for rr in raw:
                if rr["is_sub_meter"]:
                    continue
                main_slot[rr["block_start"]] = (float(rr["imp_kwh"] or 0), float(rr["imp_cost"] or 0))
                if rr["carbon_g"] is not None:
                    g_slot[rr["block_start"]] = _import_intensity(
                        float(rr["imp_kwh"] or 0), float(rr["exp_kwh"] or 0), float(rr["carbon_g"]))
                if rr["ev_kwh"] is not None:          # ev_split: the EV segments
                    stored_slot[rr["block_start"]] = (float(rr["ev_kwh"]),
                                                      float(rr["ev_cost"] or 0))
            # Slots the BILL has actually described — not merely cost-settled ones.
            bill_slot = store.slots_with_bill_split(utc_start, utc_end)
            by_bucket = _dispatch_ev_split_by_bucket(
                main_slot, ev_slot, bucket_of, stored_by_slot=stored_slot,
                bill_split_slots=bill_slot, g_by_slot=g_slot)
        except Exception:
            by_bucket = {}
        import energy_charts as _ec
        _apply_ev_split_to_summary_rows(rows, meters, by_bucket, key_fn=key_fn,
                                        color=_ec.ev_dispatch_style(store)["bar"])
    else:
        # An EV meter: its rows hold the car in the view the EV Split chose (the car's share stored
        # design §3.3) — nothing to move; the series is the one 'EV' identity. Where it has no row
        # and the main has an EV split, the split is the car (§7).
        ev_mid = _configured_ev_meter_id(cfg)
        _ev_identity(meters, ev_mid)
        _place_split_car(rows, ev_mid, _split_without_charger(store, ev_mid, utc_start, utc_end),
                         bucket_of, key_fn)





def _local_day_of(utc_start, utc_end, tz):
    """`bucket_of(block_start) -> local ISO date` for blocks in [utc_start, utc_end).

    Each local day's UTC start is worked out ONCE for the span; a block's day is then a
    binary search on its naive-UTC `block_start` string (same format, so string order is
    time order). Exact for any timezone — a 30- or 45-minute UTC offset included, which
    memoising by UTC hour would not be. It was a datetime parse + astimezone + strftime
    per block: 145,300 calls, 0.58 s of an all-history day_stats' 1.44 s on 138k blocks."""
    import bisect
    from datetime import timezone as _utc
    lo = datetime.fromisoformat(utc_start).replace(tzinfo=_utc.utc)
    hi = datetime.fromisoformat(utc_end).replace(tzinfo=_utc.utc)
    starts, names = [], []
    d = lo.astimezone(tz).date()
    while True:
        s0 = datetime(d.year, d.month, d.day, tzinfo=tz).astimezone(_utc.utc)
        if s0 >= hi:
            break
        starts.append(s0.replace(tzinfo=None).isoformat())
        names.append(d.isoformat())
        d += timedelta(days=1)
    utc = ZoneInfo("UTC")

    def _day(bs):
        i = bisect.bisect_right(starts, bs) - 1
        if i < 0:   # before the first day's start (outside the span) — compute it exactly
            return datetime.fromisoformat(bs).replace(tzinfo=utc).astimezone(tz).strftime("%Y-%m-%d")
        return names[i]
    return _day


def day_stats(store, cfg, tz_name, utc_start, utc_end, car=_car_first.OCTOPUS) -> dict:
    """One row per LOCAL day with blocks in [utc_start, utc_end) — what /blocks-summary
    returned for the whole history before it was deleted: `year`, `month`, `day`, the billing period the day
    falls in, and `_bucket_to_row_values`' figures, EV split applied. Plus page_meta."""
    import energy_charts as _ec
    meta = page_meta(cfg)
    tz = ZoneInfo(tz_name)
    utc = ZoneInfo("UTC")

    _day = _local_day_of(utc_start, utc_end, tz)

    data = _aggregate_tuples(_day_tuples(store, utc_start, utc_end, car), _day,
                             standing_scope="bucket", billing_day_fallback=meta["billing_day"],
                             export_g=_export_g(store))
    bp, periods = {}, []
    try:
        for ps, pe in _ec.get_billing_periods_from_config_periods(store.get_config_periods(), tz=tz):
            periods.append((ps.date().isoformat(), pe.date().isoformat()))
            d = ps.date()
            while d < pe.date():
                bp[d.isoformat()] = (ps.date().isoformat(), pe.date().isoformat())
                d += timedelta(days=1)
    except Exception as e:
        logger.warning("day_stats: billing period pre-compute failed: %s", e)
    rows = []
    for ds in sorted(data):
        dd, d = data[ds], datetime.strptime(ds, "%Y-%m-%d").date()
        e = bp.get(ds)
        # Kept at 4 dp so the page can sum across days without per-day rounding error.
        row = {"year": d.year, "month": d.month, "day": d.day,
               "billing_day": dd["billing_day"],
               "billing_period_start": e[0] if e else ds,
               "billing_period_end": e[1] if e else None}
        row.update(_bucket_to_row_values(dd))
        rows.append(row)
    _apply_ev(store, cfg, _ev_rows(store, cfg, meta["meters"], utc_start, utc_end), rows,
              meta["meters"], utc_start, utc_end, _day,
              key_fn=lambda r: "%04d-%02d-%02d" % (r["year"], r["month"], r["day"]))
    meta.update(_credits_meta(store, periods, tz))
    meta.update(_solar_meta(store))
    if meta["has_solar"]:
        _put_solar(rows, _solar_by(store, utc_start, utc_end, _day),
                   lambda r: "%04d-%02d-%02d" % (r["year"], r["month"], r["day"]))
    return dict(meta, rows=rows)


def slot_stats(store, cfg, tz_name, utc_start, utc_end, car=_car_first.OCTOPUS) -> dict:
    """One row per half-hour SLOT in [utc_start, utc_end), every slot present (zero-filled),
    keyed by its UTC start: `slot` (naive-UTC ISO) and `label` (local HH:MM). Keyed by the
    instant, a clock-change day has its 46 or 50 slots — /blocks-day keyed by local HH:MM, so
    the autumn change summed both 01:xx hours into one bar and spring showed an empty hour.
    The day's standing charge is booked once (on its first slot carrying one)."""
    meta = page_meta(cfg)
    bm = meta["block_minutes"]
    tz = ZoneInfo(tz_name)
    utc = ZoneInfo("UTC")
    raw = _raw_rows(store, utc_start, utc_end, car)
    data = _aggregate_block_rows(raw, lambda bs: bs, standing_scope="global",
                                 billing_day_fallback=meta["billing_day"],
                                 export_g=_export_g(store))
    rows = []
    t, end = datetime.fromisoformat(utc_start), datetime.fromisoformat(utc_end)
    while t < end:
        key = t.isoformat()
        label = t.replace(tzinfo=utc).astimezone(tz).strftime("%H:%M")
        if key in data:
            row = {"slot": key, "label": label}
            row.update(_bucket_to_row_values(data[key]))
        else:
            row = {"slot": key, "label": label, "standing": 0,
                   "imp_kwh": 0, "exp_kwh": 0, "imp_cost": 0, "exp_cost": 0,
                   "net_cost": 0, "carbon_g_net": None, "carbon_g_total": None,
                   "avg_intensity": None,
                   "meters": {"electricity_main": {"imp_kwh": 0, "imp_cost": 0,
                              "exp_kwh": 0, "exp_cost": 0, "carbon_g": None,
                              "carbon_g_imp": None, "carbon_g_exp": None}}}
        rows.append(row)
        t += timedelta(minutes=bm)
    _apply_ev(store, cfg, raw, rows, meta["meters"], utc_start, utc_end, lambda bs: bs,
              key_fn=lambda r: r.get("slot"))
    meta.update(_solar_meta(store))
    if meta["has_solar"]:
        # the yield is held by the half-hour: a shorter block takes its share of its half-hour
        n = max(1, 30 // bm) if bm < 30 else 1
        solar = {}
        for k, v in _solar_by(store, utc_start, utc_end, lambda ps: ps).items():
            t0 = datetime.fromisoformat(k)
            for i in range(n):
                solar[(t0 + timedelta(minutes=bm * i)).isoformat()] = [
                    v[0] / n, v[1] / n, {a: x / n for a, x in v[2].items()}]
        _put_solar(rows, solar, lambda r: r.get("slot"))
    return dict(meta, rows=rows)


# ── Rate brackets (rate brackets design, BL-93) ───────────────────────────────────────────────
# Where grid import fell by the price it was charged: 2.5p brackets of the inc-VAT rate, for the
# whole meter, the house and each device. One rule for every tariff — the rate already carries
# IOG's dispatches and cap, a time-of-use window and Agile's price; the stored band label is set
# only on Intelligent (design §2). Import, and the main's export as a series of its own (§3a); no
# standing charge or non-grid use. A negative price (an Agile plunge) has brackets below 0p.

RATE_BRACKET_P = 2.5            # pence; the bracket for rate r is [2.5·n, 2.5·(n+1))
METER_SERIES = "meter"          # the whole main meter; the house is "electricity_main" (Direct)
EXPORT_SERIES = "export"        # the main's export: kWh at its export rate, £ the credit


def rate_bracket(rate: float) -> int:
    """The bracket index `n` of a rate in £/kWh: [2.5·n, 2.5·(n+1)) pence. Rounded to 4 dp of a
    penny first, so a rate on an edge is not put in the bracket below by a float's last bit
    (0.575 × 100 is 57.49999999999999)."""
    import math
    return math.floor(round(float(rate) * 100.0, 4) / RATE_BRACKET_P)


EV_SERIES = "ev_dispatch"       # an account with no EV meter: Octopus's EV split, as the Devices view's


def _add(acc, n, k, c, g=0.0):
    v = acc.get(n)
    if v is None:
        acc[n] = [k, c, g]
    else:
        v[0] += k
        v[1] += c
        v[2] += g


def _import_intensity(imp, exp, cg):
    """g/kWh of a main half-hour from its stored NET carbon, as the day rows split it into import
    and export (`_aggregate_tuples`): |carbon| ÷ |import − export|, or all of it on the side that
    has kWh. 0 where the half-hour has no carbon."""
    if cg is None:
        return 0.0
    net = imp - exp
    if net != 0:
        return abs(cg / net)
    if exp == 0 and imp > 0:
        return abs(cg) / imp
    if imp == 0 and exp > 0:
        return abs(cg) / exp
    return 0.0


def _rate_brackets(store, utc_start, utc_end, bucket_of, car=_car_first.OCTOPUS) -> dict:
    """{bucket: {series: {n: [kWh, £, g]}}} over [utc_start, utc_end) (design §3):

    - `meter`: each of the main's import slices (`block_segments`) at its own rate — on IOG-SMB
      the car's and the house's rates in one half-hour stay apart;
    - a device: its grid kWh (`COALESCE(imp_kwh_grid, imp_kwh)`) at its stored rate, with its
      stored £, so its brackets sum to its device cost;
    - `ev_dispatch`, on an account with no EV meter: the car as the Devices view has it
      (`_ev_slot_share`) — its stored EV slices at their own rates, or a pro-rata share at the
      half-hour's blended rate (Flow design §5, 4 Nov 2026);
    - `electricity_main` (the house, Direct): per half-hour, the meter's bracket less the devices'
      (and the car's) in it, clipped at 0 where a device's one rate sits beside the meter's two;
    - `export`: the main's export kWh at its export rate, with its stored £ (the credit).

    `g`, the grams of CO₂ (Flow design §5): a main slice's and the export's at the half-hour's
    intensity (`_import_intensity`); a device's its stored carbon scaled to its grid share, as the
    day rows'; the car's its kWh at the half-hour's intensity. 0 where a half-hour has no carbon.

    The export's grams are at Settings' custom displacement intensity where chosen (`_export_g`).

    A negative rate keeps its sign through all of it: an Agile plunge's kWh earn a negative £."""
    c = store._conn
    export_g = _export_g(store)
    act = c.execute(_ACTIVE_PERIOD).fetchone()
    sub_rows = c.execute(
        "SELECT meter_id, meter_type FROM meters WHERE config_period_id = ? AND is_sub_meter ORDER BY id",
        (act[0] if act else None,)).fetchall()
    subs = [r[0] for r in sub_rows]
    # the EV meter, as the Devices view finds it in the config: its hybrid EV is the car's (below)
    ev_mid = _configured_ev_meter_id({"meters": {r[0]: {"meta": {"sub_meter": True, "meter_type": r[1]}}
                                                 for r in sub_rows}})
    intensity, main_slot, exp = {}, {}, {}
    for bs, ik, ic, ek, er, ec, cg in c.execute(
            "SELECT block_start, imp_kwh, imp_cost, exp_kwh, exp_rate, exp_cost, carbon_g FROM blocks "
            "WHERE meter_id = 'electricity_main' AND block_start >= ? AND block_start < ? "
            "ORDER BY block_start",
            (utc_start, utc_end)):
        ik, ek = float(ik or 0.0), float(ek or 0.0)
        g_per = _import_intensity(ik, ek, None if cg is None else float(cg))
        intensity[bs] = g_per
        main_slot[bs] = (ik, float(ic or 0.0))
        if ek > 0:
            cost = float(ec or 0.0)
            rate = float(er) if er is not None else cost / ek
            _add(exp.setdefault(bs, {}), rate_bracket(rate), ek, cost,
                 ek * (g_per if export_g is None else export_g))
    main: dict = {}
    ev_slices: dict = {}
    for bs, k, r, att in c.execute(
            "SELECT block_start, kwh, inc_rate, attribution FROM block_segments "
            "WHERE meter_id = 'electricity_main' AND channel = 'import' "
            "AND block_start >= ? AND block_start < ? ORDER BY block_start, seq",
            (utc_start, utc_end)):
        k = float(k or 0.0)
        if k <= 0.0:
            continue
        g_per = intensity.get(bs, 0.0)
        _add(main.setdefault(bs, {}), rate_bracket(r), k, k * float(r), k * g_per)
        if att == "ev":
            ev_slices.setdefault(bs, []).append((k, float(r)))
    devs: dict = {}
    if subs:
        # each device in the view the EV Split chooses (`_dev_cols`; the car's share stored design
        # §3.3). The car in Octopus's view is the main's EV legs, so it goes over their rates (two on
        # a capped half-hour) rather than in one bracket at their blend.
        _gk, _gr, _gc = _dev_cols(car)
        _oct = _car_first.mode(car) == _car_first.OCTOPUS
        for bs, mid, k, raw, r, cost, cg, has_oct in c.execute(
                "SELECT b.block_start, b.meter_id, COALESCE(%s, b.imp_kwh), b.imp_kwh, %s, %s, "
                "b.carbon_g, b.imp_kwh_grid_oct IS NOT NULL "
                "FROM blocks b WHERE b.meter_id IN (%s) AND b.block_start >= ? AND b.block_start < ? "
                "ORDER BY b.block_start, b.id" % (_gk, _gr, _gc, ",".join("?" * len(subs))),
                list(subs) + [utc_start, utc_end]):
            k = float(k or 0.0)
            if k <= 0.0:
                continue
            cost = float(cost or 0.0)
            rate = float(r) if r is not None else cost / k
            raw = float(raw or 0.0)
            g = float(cg) * (k / raw) if cg is not None and raw > 1e-9 else 0.0
            acc = devs.setdefault(bs, {}).setdefault(mid, {})
            sl = ev_slices.get(bs) or []
            sk = sum(x for x, _r in sl)
            if mid == ev_mid and _oct and has_oct and sk > 1e-9:
                sc = sum(x * y for x, y in sl)
                for x, y in sl:
                    _add(acc, rate_bracket(y), k * x / sk,
                         (cost * x * y / sc) if abs(sc) > 1e-12 else cost * x / sk, g * x / sk)
            else:
                _add(acc, rate_bracket(rate), k, cost, g)
        if ev_mid is not None:
            # a half-hour the charger has no row for: the car is the main's EV split (§7), over its
            # slices at their own rates
            for bs in _split_without_charger(store, ev_mid, utc_start, utc_end):
                g_per = intensity.get(bs, 0.0)
                acc = devs.setdefault(bs, {}).setdefault(ev_mid, {})
                for x, y in ev_slices.get(bs) or []:
                    _add(acc, rate_bracket(y), x, x * y, x * g_per)
    if ev_mid is None:
        # The car of an account with no EV meter, half-hour by half-hour as the Devices view splits
        # it (`_apply_ev`): its dispatches, its stored split, and whether the bill has spoken. Beside
        # any other device since 21 Nov 2026 (it was only where there were none).
        ev_by_slot = _dispatch_derived_ev_kwh([
            {"slot_start": r[0], "kind": r[1], "energy_kwh": r[2]} for r in c.execute(
                "SELECT slot_start, kind, energy_kwh FROM dispatch_history "
                "WHERE kind = 'completed' AND slot_start >= ? AND slot_start < ?",
                (utc_start, utc_end))])
        stored = {bs: (sum(k for k, _r in sl), sum(k * r for k, r in sl)) for bs, sl in ev_slices.items()}
        bill_slot = store.slots_with_bill_split(utc_start, utc_end)
        for bs in sorted(set(ev_by_slot) | set(stored)):
            share = _ev_slot_share(bs, main_slot, ev_by_slot, stored, bill_slot)
            if share is None:
                continue
            ek, ecost, from_stored = share
            g_per = intensity.get(bs, 0.0)
            acc = devs.setdefault(bs, {}).setdefault(EV_SERIES, {})
            if from_stored:
                f = ek / stored[bs][0]
                for k, r in ev_slices[bs]:
                    _add(acc, rate_bracket(r), k * f, k * r * f, k * f * g_per)
            else:
                _add(acc, rate_bracket(ecost / ek), ek, ecost, ek * g_per)
    out: dict = {}
    for bs in sorted(set(main) | set(devs) | set(exp)):
        b = out.setdefault(bucket_of(bs), {})
        m = main.get(bs) or {}
        d = devs.get(bs) or {}
        rest = {}
        for n, (k, cost, g) in m.items():
            _add(b.setdefault(METER_SERIES, {}), n, k, cost, g)
            dk = sum(x[n][0] for x in d.values() if n in x)
            dc = sum(x[n][1] for x in d.values() if n in x)
            dg = sum(x[n][2] for x in d.values() if n in x)
            rest[n] = (k - dk, cost - dc, max(0.0, g - dg))
        for n, (k, cost, g) in _house_brackets(rest).items():
            _add(b.setdefault("electricity_main", {}), n, k, cost, g)
        for mid, nb in d.items():
            for n, (k, cost, g) in nb.items():
                _add(b.setdefault(mid, {}), n, k, cost, g)
        for n, (k, cost, g) in (exp.get(bs) or {}).items():
            _add(b.setdefault(EXPORT_SERIES, {}), n, k, cost, g)
    return out




def _house_brackets(rest):
    """The house's brackets for one half-hour from {bracket: (meter − devices kWh, £, g)}. A bracket
    the devices overshoot (the charger's reading at the car's rate, beside Octopus's smaller car
    slice there) gives up its overshoot from the half-hour's other brackets, in proportion, so the
    house is the meter less the devices over the half-hour, floored — the Devices view's figure. It
    was floored bracket by bracket, the overshoot dropped (28 Nov 2026)."""
    pos = {n: v for n, v in rest.items() if v[0] > 1e-9}
    pk = sum(v[0] for v in pos.values())
    short = -sum(v[0] for v in rest.values() if v[0] <= 1e-9)
    if pk <= 1e-9:
        return {}
    if short <= 1e-9:
        return pos
    f = max(0.0, pk - short) / pk
    if f <= 1e-9:
        return {}
    pc = sum(v[1] for v in pos.values())
    allc = sum(v[1] for v in rest.values())
    fc = allc / pc if abs(pc) > 1e-12 else f
    return {n: (k * f, c * fc, g * f) for n, (k, c, g) in pos.items()}


def _bracket_values(b):
    return {s: {str(n): [round(v[0], 4), round(v[1], 4), round(v[2], 4)] for n, v in sorted(nb.items())}
            for s, nb in b.items()}


def day_brackets(store, tz_name, utc_start, utc_end, car=_car_first.OCTOPUS) -> dict:
    """The rate brackets per LOCAL day in [utc_start, utc_end): `rows` [{day, b: {series:
    {n: [kWh, £, g]}}}], `n` the bracket index (`width_p` × n pence and up), `g` grams of CO₂ (Flow
    design §5). Kept at 4 dp so the page sums days into months and years without per-day rounding."""
    data = _rate_brackets(store, utc_start, utc_end,
                          _local_day_of(utc_start, utc_end, ZoneInfo(tz_name)), car)
    return {"width_p": RATE_BRACKET_P, "meter_series": METER_SERIES, "export_series": EXPORT_SERIES,
            "ev_series": EV_SERIES,
            "rows": [{"day": d, "b": _bracket_values(data[d])} for d in sorted(data)]}


def slot_brackets(store, utc_start, utc_end, car=_car_first.OCTOPUS) -> dict:
    """The rate brackets per half-hour in [utc_start, utc_end), keyed by its naive-UTC start
    (`slot`, as slot_stats). Only half-hours with grid import appear."""
    data = _rate_brackets(store, utc_start, utc_end, lambda bs: bs, car)
    return {"width_p": RATE_BRACKET_P, "meter_series": METER_SERIES, "export_series": EXPORT_SERIES,
            "ev_series": EV_SERIES,
            "rows": [{"slot": s, "b": _bracket_values(data[s])} for s in sorted(data)]}
