from datetime import datetime, timedelta, timezone
from collections import defaultdict
import logging

import chart_style as _chart_style

logger = logging.getLogger("energy_charts")


# ─────────────────────────────────────────────────────────────
# Timezone helpers (credit: KShips)
# ─────────────────────────────────────────────────────────────

# ── Billing arithmetic lives in billing.py (deconstruction step 2) ───────────
# Re-exported so every existing caller — `_ec.calculate_billing_summary_for_period`
# and friends in web/server.py — keeps working unchanged through the demolition.
# This module is presentation; `billing` is the domain it draws. The dependency
# runs one way only: the six presentation functions below call INTO billing, and
# billing never calls back.
from billing import (                                     # noqa: F401
    _utc_to_local,
    _parse_block_start,
    get_billing_periods_from_config_periods,
    calculate_billing_summary_for_period,
    summarise_bill_rows,
)




# ─────────────────────────────────────────────────────────────
# Colour helpers
# ─────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────
# Meter colour palette
# ─────────────────────────────────────────────────────────────

COLOR_PALETTE = _chart_style.PALETTE


def build_meter_colors(blocks):
    """Build meter colour map from a list of blocks (legacy — misses meters not active on sampled day)."""
    all_meters = []
    for block in blocks:
        meters = block.get("meters", {}) or {}
        if "electricity_main" not in all_meters:
            all_meters.append("electricity_main")
        for meter_name, meter in meters.items():
            if (meter or {}).get("meta", {}).get("sub_meter") and meter_name not in all_meters:
                all_meters.append(meter_name)
        main = meters.get("electricity_main", {}) or {}
        export = (main.get("channels", {}) or {}).get("export", {}) or {}
        if (export.get("kwh") or 0.0) > 0 and "electricity_main_export" not in all_meters:
            all_meters.append("electricity_main_export")
    return {m: COLOR_PALETTE[i % len(COLOR_PALETTE)] for i, m in enumerate(all_meters)}


def build_meter_styles(cfg: dict) -> dict:
    """{meter: {"bar": colour, "rate": rate line colour, "dashed": bool, "hidden": bool}} for every
    meter that draws: electricity_main (the main meter's import), each sub-meter, and
    electricity_main_export. A channel's chosen style (chart_style.py) wins; unset, the bar is the
    palette colour by position (`build_meter_colors_from_config`'s order), the rate line is
    dashed for export only, and it is shown (`hidden`: it starts hidden on the Billing charts)."""
    palette = _palette_by_position(cfg)
    chans = {}
    for meter_id, meter_cfg in (cfg.get("meters") or {}).items():
        ch = meter_cfg.get("channels") or {}
        if (meter_cfg.get("meta") or {}).get("sub_meter"):
            chans[meter_id] = ch.get("import") or {}
        elif "electricity_main" not in chans:
            chans["electricity_main"] = ch.get("import") or {}
            chans["electricity_main_export"] = ch.get("export") or {}
    out = {}
    for m, default in palette.items():
        c = chans.get(m) or {}
        bar = _chart_style.clean_color(c.get("bar_color")) or default
        line = _chart_style.clean_rate_line(c.get("rate_line")) or (
            "dashed" if m == "electricity_main_export" else "solid")
        out[m] = {"bar": bar, "rate": _chart_style.rate_line_color(bar), "dashed": line == "dashed",
                  "hidden": c.get("rate_hidden") is True}
    return out


# BL-97 (1 Nov 2026): the EV an account with no EV device draws (`ev_dispatch` — Octopus's split of
# the bill, or a completed dispatch where the bill has not said yet) has no meter, so no channel to
# keep a style on: it is kept in the store's meta, `ev_style` {bar_color, rate_line, rate_hidden}, chosen on its
# own Settings tab. The config is stored as columns, which would drop a key of its own on the meter.
EV_DISPATCH_COLOR = "#8b5cf6"


def ev_dispatch_style(store) -> dict:
    """{"bar", "rate", "dashed", "hidden"} for `ev_dispatch`: the chosen style, else the purple it always
    had, its rate line shown."""
    try:
        st = (store.get_meta("ev_style") if store is not None else None) or {}
    except Exception:
        st = {}
    if not isinstance(st, dict):
        st = {}
    bar = _chart_style.clean_color(st.get("bar_color")) or EV_DISPATCH_COLOR
    line = _chart_style.clean_rate_line(st.get("rate_line")) or "solid"
    return {"bar": bar, "rate": _chart_style.rate_line_color(bar), "dashed": line == "dashed",
            "hidden": st.get("rate_hidden") is True}


def has_had_ev(store) -> bool:
    """BL-97: whether the account has ever had an EV — a stored EV share of a half-hour, or a
    completed dispatch (`dispatch_history` is kept for good; nothing prunes it). Either alone: an
    imported history has EV shares and no dispatches, and a dispatch can precede its bill's split."""
    try:
        return bool(store._conn.execute(
            "SELECT EXISTS (SELECT 1 FROM block_segments WHERE attribution = 'ev' AND kwh > 0) "
            "OR EXISTS (SELECT 1 FROM dispatch_history WHERE kind = 'completed' "
            "AND ABS(COALESCE(energy_kwh, 0)) > 0)").fetchone()[0])
    except Exception:
        return False


def build_meter_colors_from_config(cfg: dict) -> dict:
    """{meter: bar colour} — `build_meter_styles`' bars: the colour the user chose on Settings,
    or the palette colour by position."""
    return {m: st["bar"] for m, st in build_meter_styles(cfg).items()}


def _palette_by_position(cfg: dict) -> dict:
    """
    Build meter colour map from the config dict rather than from blocks.
    This ensures all configured sub-meters get a colour even if they were
    added after the first block date and would be absent from a sampled day.
    Order: electricity_main, sub-meters (in config order),
           electricity_main_export (always last).
    """
    all_meters = ["electricity_main"]
    for meter_id, meter_cfg in (cfg.get("meters") or {}).items():
        meta = (meter_cfg.get("meta") or {})
        if meta.get("sub_meter") and meter_id not in all_meters:
            all_meters.append(meter_id)
    # Export gets a slot whether or not there is export data
    for meter_id, meter_cfg in (cfg.get("meters") or {}).items():
        if not (meter_cfg.get("meta") or {}).get("sub_meter"):
            if "export" in (meter_cfg.get("channels") or {}):
                if "electricity_main_export" not in all_meters:
                    all_meters.append("electricity_main_export")
    return {m: COLOR_PALETTE[i % len(COLOR_PALETTE)] for i, m in enumerate(all_meters)}


# ─────────────────────────────────────────────────────────────
# Billing period helpers
# ─────────────────────────────────────────────────────────────















# ─────────────────────────────────────────────────────────────
# Rate-row thresholds
# ─────────────────────────────────────────────────────────────

# bill_card owns the card's rows (C, 30 Sep 2026); these names stay for the day
# panel's collapse below and for Usage Insights (server._collapse_rate_tiers).
import bill_card as _bc
import car_first as _car_first
import direct_import as _direct
import ev_split as _evsplit
import meter_roles as _roles
_MAX_RATE_ROWS = _bc.MAX_RATE_ROWS
_SPLIT_BAND_EPS = _bc.SPLIT_BAND_EPS


def _collapse_rate_kwh(rate_kwh):
    """Side-panel rate breakdown collapse. `rate_kwh` is a {rate: kwh} mapping (the
    day chart's `summary_rates[meter]`). Returns a list of (kwh, rate, n) tuples to
    render: one per rate normally, or a SINGLE kWh-weighted-average tuple (with n =
    the rate count) when there are more than _MAX_RATE_ROWS non-trivial rates — the
    same threshold as the billing summary's bill_card.rate_rows, so the side panel's
    Direct-import and per-device lines fold the same way on Agile. Weighting is by
    kWh (Σ rate·kwh ÷ Σ kwh) since only kWh is available here; that equals cost ÷ kWh
    when cost = rate·kwh, so it agrees with the summary's cost-weighted average. Only
    rates with kwh > 0.0001 are counted (matching the renderers' own filter), and rates within
    bill_card.RATE_MERGE_EPS are one line; n counts the rates themselves."""
    kept = {r: k for r, k in rate_kwh.items() if k > 0.0001}
    to = _bc.merge_near_rates(kept)
    merged = defaultdict(float)
    for r, k in kept.items():
        merged[to[r]] += k
    items = [(k, r) for r, k in sorted(merged.items())]
    if len(items) > _MAX_RATE_ROWS:
        tot_kwh = sum(k for k, _ in items)
        avg = (sum(r * k for k, r in items) / tot_kwh) if tot_kwh else 0.0
        return [(tot_kwh, avg, len(kept))]
    return [(k, r, None) for k, r in items]










def _bill_method_breakdown(blocks, period_vat=None, standing_inc_by_day=None, vat_at=None,
                           statement_import=None):
    """BL-24: ex-VAT bill-method breakdown for a period — import energy by rate band, plus
    ex-VAT standing, a VAT row and the inc total. Matches how Octopus actually reconciles
    (verified against a real bill): the per-half-hour figures are summed RAW and rounding
    happens only at the SUBTOTAL — NOT per half-hour (that destroys the many sub-0.01 kWh
    peak slots) and NOT the 1dp kWh the bill shows for display. Ex-VAT cost is the stored
    exc where captured, else the billed inc ÷ (1+VAT) — same for standing, so the standing
    charge still lands before ex-VAT capture. Returns a dict or None.

    VAT is PER DATE (1 Oct 2026; v4 4.5.19). A half-hour's VAT is its own inc/exc pair (snapped
    0/5/20%), else `vat_at(start)` — the VAT calendar; a standing-charge day's is
    `vat_at(day)`. Without `vat_at` every date falls back to one period rate: the first
    real pair, else `period_vat` — which is what the pre-render did for every period, so a bill
    period spanning 1 Oct 2026's change to 0% took 1 Oct's standing charge ÷ 1.05,
    labelled the VAT "@ 5%", and showed 1 Oct's ex-VAT rows twice. Rows are grouped by
    their ex-VAT rate (the table's own basis); the VAT line names each rate in force.

    An Agile half-hour is the exception to "summed raw" (26 Nov 2026): its statement prices it at
    the rate × its kWh to 0.01, half to even (statement_kwh). `statement_import` is the predicate on
    a half-hour's start that says it is on Agile (billing_context), None for no Agile; such a
    half-hour's kWh, £ ex VAT and £ inc VAT are taken at that kWh. Every other half-hour — an
    Intelligent statement charges Octopus's own cost, unrounded — is summed as stored."""
    from collections import defaultdict as _dd
    import vat_calendar as _vc
    _local_day = _vc.local_day_fn()     # 17,520 half-hours a year (#48, 2 Oct 2026)
    blocks = list(blocks or [])

    def _snap(x):
        return min((0.0, 0.05, 0.20), key=lambda r: abs(r - x))

    # ── Pass 1: the period fallback rate — a real inc/exc pair, else the default ──
    raw_vat = None
    for b in blocks:
        imp = (((b or {}).get("meters") or {}).get("electricity_main") or {})
        imp = (imp.get("channels") or {}).get("import") or {}
        c, ce = imp.get("cost"), imp.get("cost_exc")
        if c and ce and ce != 0:
            raw_vat = float(c) / float(ce) - 1.0
            break
    _default_vat = 0.05 if period_vat is None else float(period_vat)
    vat = _default_vat if raw_vat is None else _snap(raw_vat)

    def _vat_of(when):
        return float(vat_at(when)) if vat_at is not None else vat

    vat_by_day = {}                      # local day → VAT in force (for the label)
    # ── Pass 2: raw ex-VAT sums per (band, VAT) + ex-VAT standing per local day ──
    bands = _dd(lambda: {"kwh": 0.0, "exc": 0.0, "inc": 0.0})
    tot_kwh = with_exc = 0.0
    stand_exc_day = {}   # local day → (ex-VAT standing, VAT) — first non-zero
    for b in blocks:
        m = ((b or {}).get("meters") or {}).get("electricity_main") or {}
        imp = (m.get("channels") or {}).get("import") or {}
        start = b.get("start") or ""
        d = _local_day(start) if start else ""
        if d and d not in stand_exc_day:
            # The standing charge ex-VAT is derived: inc ÷ (1 + the day's VAT). The stored
            # standing_charge_exc was always that to 4e-7 on every real database, and it goes
            # with the importer (step 5, 8 Oct 2026).
            sc = m.get("standing_charge") or 0
            if sc:
                dv = _vat_of(d)
                stand_exc_day[d] = (float(sc) / (1.0 + dv), dv)
        kwh = imp.get("kwh") or 0
        if not kwh:
            continue
        _scale, _rawk = None, float(kwh)
        if statement_import is not None and statement_import(start):
            import statement_kwh as _sk
            _k2 = _sk.statement_kwh(kwh)
            _scale = _k2 / _rawk               # the stored £ are the rate × the raw kWh
            kwh = _k2
        tot_kwh += kwh
        inc_rate = imp.get("rate")
        c, ce = imp.get("cost"), imp.get("cost_exc")
        bvat = _snap(float(c) / float(ce) - 1.0) if (c and ce) else _vat_of(start)
        if d:
            vat_by_day.setdefault(d, bvat)
        if ce is not None:
            with_exc += kwh
        # Raw ex-VAT cost for this half-hour: the billed cost, ex-VAT.
        if ce is not None:
            xc = float(ce)
        elif c is not None:
            xc = float(c) / (1.0 + bvat)
        elif inc_rate is not None:
            xc = _rawk * (float(inc_rate) / (1.0 + bvat))
        else:
            continue
        # Inc cost for this slot — paired with xc so the VAT amount is inc − exc (exact
        # for any mix of rates across a period).
        if c is not None:
            ic = float(c)
        elif inc_rate is not None:
            ic = _rawk * float(inc_rate)
        else:
            ic = xc * (1.0 + bvat)
        if _scale is not None:
            xc *= _scale
            ic *= _scale
        # Band by the CLEAN inc-rate tariff band (not the per-slot derived exc rate, which
        # jitters with Octopus's per-slot rounding) — WITH its VAT, so the displayed exc
        # rate is inc ÷ (1 + that half-hour's VAT).
        if inc_rate is not None:
            band_key = round(float(inc_rate), 6)
        else:
            band_key = round(xc / float(kwh) * (1.0 + bvat), 6)
        band = bands[(band_key, bvat)]
        band["kwh"] += kwh
        band["exc"] += xc
        band["inc"] += ic
    if not bands:
        return None
    # B2: cluster adjacent band keys within _SPLIT_BAND_EPS (per VAT rate) before emitting
    # rows, so cost÷kWh jitter doesn't show one tariff as two rows; a genuine in-period
    # rate change (≥ pence) stays its own row.
    _clusters = []
    for _k in sorted(bands, key=lambda kv: (kv[1], kv[0])):
        if _clusters and _k[1] == _clusters[-1][-1][1] and (_k[0] - _clusters[-1][-1][0]) <= _SPLIT_BAND_EPS:
            _clusters[-1].append(_k)
        else:
            _clusters.append([_k])
    by_exc, energy_raw, energy_inc = {}, 0.0, 0.0
    for _cl in _clusters:
        bk = sum(bands[k]["kwh"] for k in _cl)
        be = sum(bands[k]["exc"] for k in _cl)
        bi = sum(bands[k]["inc"] for k in _cl)
        energy_raw += be
        energy_inc += bi
        # Displayed exc rate = the cluster's kWh-weighted inc-scale rate ÷ (1+its VAT).
        _wk = (sum(k[0] * bands[k]["kwh"] for k in _cl) / bk) if bk > 1e-12 else _cl[0][0]
        rx = round(_wk / (1.0 + _cl[0][1]), 4)
        # The table is ex-VAT: one row per ex-VAT rate, so the same tariff band either
        # side of a VAT change (5.493 inc at 5%, 5.2314 inc at 0%) is ONE 5.2314 row.
        r = by_exc.setdefault(rx, {"rate_exc": rx, "kwh": 0.0, "cost_exc": 0.0})
        r["kwh"] += bk
        r["cost_exc"] += be
    rows = [{"rate_exc": r["rate_exc"], "kwh": round(r["kwh"], 3), "cost_exc": round(r["cost_exc"], 3)}
            for _, r in sorted(by_exc.items())]
    # Collapse a long rate list (Agile) into ONE kWh-weighted average row.
    if len(rows) > _MAX_RATE_ROWS:
        _tot_kwh = sum(bands[k]["kwh"] for k in bands)
        _avg_exc = (energy_raw / _tot_kwh) if _tot_kwh else 0.0
        rows = [{"rate_exc": round(_avg_exc, 4), "kwh": round(_tot_kwh, 3),
                 "cost_exc": round(energy_raw, 3),
                 "collapsed": True, "n_rates": len(bands)}]

    def _group_standing(day_exc):
        # {day: ex-VAT amount} → one row per DISTINCT ex-VAT daily rate, so a mid-period
        # standing change shows as separate lines (and a VAT change alone does not).
        by_rate: dict = {}
        for _d, _amt in day_exc.items():
            g = by_rate.setdefault(round(_amt, 6), [0, 0.0])
            g[0] += 1
            g[1] += _amt
        return [{"days": g[0], "rate_exc": round(k, 4), "cost_exc": round(g[1], 2)}
                for k, g in sorted(by_rate.items())]

    # Standing: prefer the summary's per-LOCAL-day inc figure (correct day count across the
    # BST midnight boundary), ex-VAT at THAT day's VAT. Fall back to the block-derived exc.
    if standing_inc_by_day:
        _inc = {str(d)[:10]: a for d, a in standing_inc_by_day.items()}   # keys may be dates
        _vd = {d: _vat_of(d) for d in _inc}
        day_exc = {d: a / (1.0 + _vd[d]) for d, a in _inc.items()}
        standing_inc_raw = sum(standing_inc_by_day.values())
    else:
        _vd = {d: v for d, (_x, v) in stand_exc_day.items()}
        day_exc = {d: x for d, (x, _v) in stand_exc_day.items()}
        standing_inc_raw = sum(x * (1.0 + v) for x, v in stand_exc_day.values())
    for d, v in _vd.items():
        vat_by_day.setdefault(d, v)
    standing_days = len(day_exc)
    standing_raw = sum(day_exc.values())
    standing_rows = _group_standing(day_exc)
    standing_rate = round(standing_raw / standing_days, 4) if standing_days else 0.0
    subtotal_raw  = energy_raw + standing_raw            # ex-VAT subtotal
    inc_raw       = energy_inc + standing_inc_raw        # inc-VAT subtotal
    subtotal = round(subtotal_raw, 2)
    # VAT amount as inc − exc — exact for any mix of rates across the period.
    vat_amount = round(inc_raw - subtotal_raw, 2)
    # Label: each VAT rate in force, in date order, with the day it changes.
    spans = []
    for d in sorted(vat_by_day):
        if not spans or spans[-1][1] != vat_by_day[d]:
            spans.append([d, vat_by_day[d], d])
        else:
            spans[-1][2] = d
    if len(spans) <= 1:
        _v = spans[0][1] if spans else vat
        vat_label = f"VAT @ {_v * 100:.0f}%"
        vat_rate = _v
    else:
        from datetime import date as _date
        _f = lambda s: _date.fromisoformat(s).strftime("%-d %b")
        vat_label = "VAT @ " + ", ".join(
            f"{v * 100:.0f}% " + (f"to {_f(e)}" if i == 0 else
                                  f"from {_f(s)}" if i == len(spans) - 1 else
                                  f"{_f(s)}–{_f(e)}")
            for i, (s, v, e) in enumerate(spans))
        vat_rate = None
    return {
        "rows": rows,
        "energy_exc":        round(energy_raw, 2),
        "standing_days":     standing_days,
        "standing_rate_exc": standing_rate,
        "standing_rows":     standing_rows,
        "standing_exc":      round(standing_raw, 2),
        "subtotal_exc":      subtotal,
        "vat_rate":          vat_rate,
        "vat_label":         vat_label,
        "vat_amount":        vat_amount,
        "inc_total":         round(inc_raw, 2),
        "coverage":          round(with_exc / tot_kwh, 3) if tot_kwh else 0.0,
    }


def _ev_meter_id(cfg):
    """The configured physical EV-charger meter_id (meter_type 'ev_charger', or an
    'ev'/'charger' id), or None. Used for the coverage-based synthetic-EV gate."""
    # Its type when it has one, else the words of its id (meter_roles): a battery whose id
    # merely contains "ev" (`battery_level`) was taken for the EV until 14 Nov 2026.
    evs = _roles.meters_of(cfg, "ev")
    return evs[0] if evs else None


def _has_stored_split(b):
    """True when this block carries a bill-authoritative EV split of its own (ev_split: its EV
    segments; a block with no segments at all, its kwh_ev column) — independent of any
    dispatch row."""
    imp = (((b.get("meters") or {}).get("electricity_main") or {})
           .get("channels", {}) or {}).get("import", {}) or {}
    _sp = _evsplit.from_channel(imp)
    return _sp is not None and _sp[0] > 1e-9


def _dispatch_ev_slot_map(store, blocks, cfg, gated=True):
    """{slot_start(UTC ISO): {"kwh","cost","rate"}} — per-slot EV reconstructed from
    COMPLETED dispatches (Octopus's own per-slot EV energy), grid-clipped to that slot's
    main import and cost-apportioned from the slot's import cost. Gated by the EV meter's own coverage (below), not by other
    devices. Empty when gated off / no store / no dispatch. This is the display-only
    source for the derived-EV billing breakdown; it never affects a bill total."""
    if store is None or not blocks:
        return {}
    # Coverage-based gate: synthesise EV only for slots the PHYSICAL EV device doesn't
    # already have a block for. An active EV meter covers every slot (synthetic stays
    # off, as before); a retired/decommissioned one stops writing blocks, so the
    # synthetic takes over from the cutover automatically. A battery or other sub-meter
    # never blocks the EV synthetic — only the EV device's OWN coverage does.
    _evm = _ev_meter_id(cfg)
    covered = ({b["start"] for b in blocks
                if b and b.get("start") and _evm in (b.get("meters") or {})}
               if (_evm and gated) else set())
    starts = [b["start"] for b in blocks if b and b.get("start")]
    if not starts:
        return {}
    try:
        drows = store._conn.execute(
            "SELECT slot_start, energy_kwh FROM dispatch_history "
            "WHERE kind='completed' AND slot_start >= ? AND slot_start <= ?",
            (min(starts), max(starts))).fetchall()
    except Exception:
        return {}
    # Slots for which Octopus's own device breakdown is held, i.e. the bill has actually
    # STATED the split. Not the same as "settled" — see BlockStore.slots_with_bill_split.
    try:
        bill_slots = store.slots_with_bill_split(min(starts), max(starts))
    except Exception:
        bill_slots = set()
    ev_raw = {}
    for r in drows:
        e = r["energy_kwh"]
        if e is None:
            continue
        v = abs(float(e))
        if v > 1e-9:
            ev_raw[r["slot_start"]] = ev_raw.get(r["slot_start"], 0.0) + v
    out = {}
    for b in blocks:
        slot = (b or {}).get("start")
        if not slot or slot in covered:
            continue
        # WHETHER THE BILL HAS SPOKEN picks the authority. Where Octopus supplied a device
        # breakdown, that half-hour is the bill's to describe: its stored/segmented split is
        # the answer and needs no dispatch row (imported history never has one — Octopus
        # serves a short rolling window and keeps no history), while the ABSENCE of a split
        # means the bill billed no EV, so a stray dispatch row must not manufacture one.
        # Where no breakdown was ever retrieved the bill has said nothing, and dispatch
        # remains the gate exactly as before. Keyed on the breakdown and not on settlement:
        # `rate_source` records a settled COST, which is equally true of a slot whose four
        # buckets were never fetched, so reading its missing split as a denial hid EV on
        # half-hours a completed dispatch proves the car charged through.
        if slot in bill_slots:
            if not _has_stored_split(b):
                continue
        elif slot not in ev_raw:
            continue
        imp = (((b.get("meters") or {}).get("electricity_main") or {})
               .get("channels", {}) or {}).get("import", {}) or {}
        try:
            mk = float(imp.get("kwh_total", imp.get("kwh")) or 0.0)
            mc = float(imp.get("cost") or 0.0)
            rate = round(float(imp.get("rate_used", imp.get("rate")) or 0.0), 4)
        except Exception:
            continue
        if mk <= 0:
            continue
        # The block's own EV split where it has one — ev_split's: its EV segments, the
        # bill-authoritative figures (BL-9, BL-27), or for a block with no segments at all its
        # imp_*_ev columns (LEGACY). Step 5 (8 Oct 2026): a block with house-only segments no
        # longer falls to its columns. Else the dispatch-derived pro-rata carve (EV at the
        # block's own rate). On an uncapped account the two agree (EV and house share the rate).
        _sp = _evsplit.from_channel(imp)
        if _sp is not None and _sp[0] > 1e-9:
            _spk, _spc, _spr = _sp
            ek = min(_spk, mk)
            ec = _spc * (ek / _spk)
            rate = round(_spr, 4) if _spr else (round(ec / ek, 4) if ek else rate)
        else:
            if slot not in ev_raw:                 # settled slots never reach here
                continue
            ek = min(ev_raw[slot], mk)
            if ek <= 1e-9:
                continue
            ec = mc * (ek / mk)
        if ek <= 1e-9:
            continue
        out[slot] = {"kwh": ek, "cost": ec, "rate": rate}
    return out


def _hybrid_ev_slot_map(store, blocks, cfg):
    """Per-slot HYBRID EV for the billing breakdown on a has-EV-meter account: SYNTHETIC
    (dispatch / the block's EV split, ev_split — bill-authoritative) wherever it exists,
    else the RECORDED physical EV sub-meter's own metered slot. One continuous EV. The
    synthetic map is taken UNGATED (the coverage gate is what kept it off for an active
    meter); the recorded fallback fills the pre-seam slots. Total-safety is the caller's
    (fold the physical EV line into the remainder before carving this out)."""
    out = dict(_dispatch_ev_slot_map(store, blocks, cfg, gated=False))   # synthetic, all slots
    evm = _ev_meter_id(cfg)
    if evm:
        for b in blocks:
            slot = (b or {}).get("start")
            if not slot or slot in out:                    # synthetic already owns this slot
                continue
            ch = (((b.get("meters") or {}).get(evm) or {}).get("channels", {}) or {}).get("import", {}) or {}
            try:
                k = float(ch.get("kwh_total", ch.get("kwh")) or 0.0)
                c = float(ch.get("cost") or 0.0)
                r = round(float(ch.get("rate_used", ch.get("rate")) or 0.0), 4)
            except Exception:
                continue
            if k > 1e-9:
                out[slot] = {"kwh": k, "cost": c, "rate": r}   # recorded physical (pre-seam)
    return out


def _fold_ev_submeter_into_remainder(summary, ev_devices):
    """Move the physical EV sub-meter line(s) back into the main-import remainder so the
    hybrid EV can be carved from it. TOTAL-SAFE: energy only moves between the EV line and
    the remainder, so Total Import / total_cost are untouched. Matches sub-meter lines by
    device name (or an ev/charger keyword). Returns True if anything folded."""
    totals = summary.get("totals") or {}
    meters = summary.get("meters") or {}
    meta   = summary.get("meter_meta") or {}
    rem_key = next((k for k in totals
                    if k.endswith("/ Import") and not totals[k].get("is_submeter")), None)
    if not rem_key:
        return False
    rem = meters.setdefault(rem_key, {})
    def _is_ev_line(k):
        d = str((meta.get(k, {}) or {}).get("device") or "")
        return (d in ev_devices) or ("charger" in d.lower()) or ("charger" in k.lower())
    folded = False
    for key in [k for k in list(totals)
                if totals[k].get("is_submeter") and k.endswith("/ Import") and _is_ev_line(k)]:
        for rate, v in (meters.get(key) or {}).items():
            _r = rem.setdefault(rate, {"kwh": 0.0, "cost": 0.0, "read_start": None, "read_end": None})
            _r["kwh"]  = round(_r.get("kwh", 0.0)  + (v.get("kwh")  or 0.0), 3)
            _r["cost"] = round(_r.get("cost", 0.0) + (v.get("cost") or 0.0), 2)
        rt, rtr = totals[key], totals[rem_key]
        rtr["kwh"]  = round(rtr["kwh"]  + rt["kwh"],  3)
        rtr["cost"] = round(rtr["cost"] + rt["cost"], 2)
        meters.pop(key, None); totals.pop(key, None); meta.pop(key, None)
        folded = True
    return folded


def _inject_ev_breakdown_into_summary(summary, period_blocks, ev_slot_map,
                                      label="EV", fold_devices=None):
    """Split the 'Direct import' remainder in a billing summary into a reduced house
    slice + a synthetic '<label> / Import' sub-meter, from ev_slot_map. DISPLAY-ONLY:
    main_import_raw ('Import — total grid'), standing, and total_cost are untouched, so
    the bill stays byte-identical — only the 'Breakdown by meter' section subdivides.
    Whatever EV is added is subtracted from the remainder, so the two always sum back to
    the original Direct import. Beside other devices too (21 Nov 2026): it was a no-op where
    any sub-meter existed, so an account with a battery and no EV sensor kept the car in Direct
    here while the day charts and the Overview carved it out. The split reserves the car's share
    before the devices' (`settle.device_grid_shares`), so it is within the remainder. No-op if
    there's no remainder key or no EV. Mutates summary in place; returns True if applied."""
    if not summary or not ev_slot_map:
        return False
    totals = summary.get("totals") or {}
    if fold_devices:                              # hybrid: fold the physical EV line into remainder,
        _fold_ev_submeter_into_remainder(summary, fold_devices)   # then carve the hybrid EV from it
    remainder_key = next((k for k in totals
                          if k.endswith("/ Import") and not totals[k].get("is_submeter")), None)
    if not remainder_key:
        return False
    ev_by_rate = defaultdict(lambda: {"kwh": 0.0, "cost": 0.0})
    for b in period_blocks:
        slot = (b or {}).get("start")
        ev = ev_slot_map.get(slot) if slot else None
        if not ev:
            continue
        ev_by_rate[ev["rate"]]["kwh"]  += ev["kwh"]
        ev_by_rate[ev["rate"]]["cost"] += ev["cost"]
    if not ev_by_rate:
        return False
    rem_channels = summary["meters"][remainder_key]
    ev_channels = {}
    ev_tot_k = ev_tot_c = 0.0
    for rate, v in ev_by_rate.items():
        ek = round(v["kwh"], 3)
        ec = round(v["cost"], 2)
        # The section totals add the UNROUNDED figures and round once (6 Oct 2026): summed
        # from per-rate figures each rounded to the penny, they drifted on Agile's hundreds of
        # rates — an EV month read £24.35 here against £24.33 on the Overview and Usage Stats.
        raw_k, raw_c = v["kwh"], v["cost"]
        if ek <= 0:
            continue
        rem = rem_channels.get(rate)
        if rem is not None and 0.0 <= rem["kwh"] < ek:
            # #31 (3 Oct 2026): the carve would take more kWh than this rate's remainder
            # holds. Floored separately, kWh clamped to 0 and the cost survived — a
            # "0.000 kWh" row with a cost, and a breakdown summing past the bill. kWh and
            # cost move TOGETHER instead: the EV takes the whole remainder at this rate,
            # so the remainder row is 0/0 and the two still sum to the original. A small
            # excess is CT-clamp noise (device sensors and the meter disagree a little);
            # a large one is worth a line in the log — it is how a device priced at a
            # different rate from its main shows up (the 1 Oct 2026 VAT case).
            short = ek - rem["kwh"]
            if short > max(0.05, 0.05 * ek):
                logger.info("EV carve at rate %s exceeds the Direct remainder by %.3f kWh "
                            "(remainder %.3f, dispatch %.3f) — capped at the remainder",
                            rate, short, rem["kwh"], ek)
            ek, ec = round(rem["kwh"], 3), round(rem["cost"], 2)
            raw_k, raw_c = rem["kwh"], rem["cost"]
            if ek <= 0 and abs(ec) < 0.005:
                continue
        ev_channels[rate] = {"kwh": ek, "cost": ec, "read_start": None, "read_end": None}
        ev_tot_k += raw_k
        ev_tot_c += raw_c
        if rem is not None:
            _rk = rem["kwh"] - ek
            _rc = rem["cost"] - ec
            rem["kwh"]  = round(_rk if rem["kwh"] < 0 else max(0.0, _rk), 3)
            rem["cost"] = round(_rc if rem["cost"] < 0 else max(0.0, _rc), 2)
    if not ev_channels:
        return False
    ev_key = f"{label} / Import"
    summary["meters"][ev_key] = ev_channels
    summary["totals"][ev_key] = {"kwh": round(ev_tot_k, 3), "cost": round(ev_tot_c, 2),
                                 "is_submeter": True, "read_start": None, "read_end": None}
    rt = summary["totals"][remainder_key]
    _rtk = rt["kwh"] - ev_tot_k
    _rtc = rt["cost"] - ev_tot_c
    rt["kwh"]  = round(_rtk if rt["kwh"] < 0 else max(0.0, _rtk), 3)
    rt["cost"] = round(_rtc if rt["cost"] < 0 else max(0.0, _rtc), 2)
    summary.setdefault("meter_meta", {})[ev_key] = {
        "site": None, "device": label, "mpan": None, "tariff": None, "is_submeter": True}
    return True


# ─────────────────────────────────────────────────────────────
# Daily chart builder (returns HTML string for one day)
# ─────────────────────────────────────────────────────────────

def _day_segment_split(main_import, meters):
    """BL-27: on a CAPPED block (EV pushed to PEAK, or straddling the cap boundary) return
    the per-meter slot values driven by the block's dispatch SEGMENTS — the physical EV
    device on the EV bands (grid-clipped dispatch: off-peak within cap, peak beyond), house
    sub-devices at the house band rate, and 'Direct import' the house-segment remainder. So
    the house stays cleanly off-peak and the EV carries the peak, with no metered-vs-dispatch
    residual. Returns {meter_id: {"kwh","cost","rate"}} (incl. 'electricity_main' for the
    house remainder), or None — uncapped blocks (EV off-peak == house) and sensor-less
    accounts keep the column / synthetic paths, so they're byte-identical. Requires a
    physical EV sub-meter to attribute the EV bands onto."""
    segs = main_import.get("segments")
    if not segs:
        return None
    if not any(s.get("attribution") == "ev" and s.get("band") in ("peak", "mixed")
               for s in segs):
        return None
    _v = lambda x: float(x or 0.0)
    ev_k = sum(_v(s.get("kwh")) for s in segs if s.get("attribution") == "ev")
    ev_c = sum(_v(s.get("kwh")) * _v(s.get("inc_rate")) for s in segs if s.get("attribution") == "ev")
    ho_k = sum(_v(s.get("kwh")) for s in segs if s.get("attribution") != "ev")
    ho_c = sum(_v(s.get("kwh")) * _v(s.get("inc_rate")) for s in segs if s.get("attribution") != "ev")
    house_rate = (ho_c / ho_k) if ho_k > 1e-9 else 0.0
    ev_dev = None
    house_devs = []
    for _mn, _m in (meters or {}).items():
        if not (((_m or {}).get("meta", {}) or {}).get("sub_meter")):
            continue
        _mt = (((_m.get("meta") or {}).get("meter_type")) or "").lower()
        if _mt in ("ev", "ev_charger") or any(k in _mn.lower() for k in ("ev", "charger")):
            ev_dev = _mn
        else:
            house_devs.append((_mn, _m))
    if ev_dev is None or ev_k <= 1e-9:
        return None                      # no physical EV to carry the bands → leave as-is
    # The EV BAR is the physical charger's METERED grid kWh (the bar the user recognises);
    # its COST/RATE come from the dispatch split (ev_c / dispatch rate). The house remainder
    # absorbs the metered-vs-dispatch kWh difference, so Σ device kWh == grid import and the
    # remainder can never go negative from dispatch over-attributing the grid (design:
    # device-pricing "physical-EV-device question").
    _evsub = ((meters.get(ev_dev, {}).get("channels", {}) or {}).get("import", {}) or {})
    dev_ev = _v(_evsub.get("kwh_grid", _evsub.get("kwh"))) or ev_k   # metered; else dispatch
    grid_k = ev_k + ho_k                                             # block grid import (Σ seg)
    out = {ev_dev: {"kwh": round(dev_ev, 6), "cost": round(ev_c, 6),
                    "rate": round(ev_c / ev_k, 6)}}
    hk_used = hc_used = 0.0
    for _mn, _m in house_devs:
        _sub = ((_m.get("channels", {}) or {}).get("import", {}) or {})
        _gk = _v(_sub.get("kwh_grid", _sub.get("kwh")))
        _c = round(_gk * house_rate, 6)
        out[_mn] = {"kwh": round(_gk, 6), "cost": _c, "rate": round(house_rate, 6)}
        hk_used += _gk
        hc_used += _c
    out["electricity_main"] = {"kwh": round(grid_k - dev_ev - hk_used, 6),
                               "cost": round(ho_c - hc_used, 6),
                               "rate": round(house_rate, 6)}
    return out


# Below this an EV half-hour outside a dispatch is idle on the rate line: engine's
# _BILL_SPLIT_EMT_MIN_KWH, "no evidence of a charge" (a test keeps the two equal; the chart
# module does not import the engine at load).
_EV_IDLE_KWH = 0.05


def _is_capped_day(day, cap_from) -> bool:
    """Whether the 6-hour cap's rate-line rules apply to `day`. `cap_from` is
    engine._chart_cap_from's [[from_day, to_day | None]] — one per IOG-SMB agreement, to_day
    exclusive (capped pricing by agreement design §4) — or a single start date (every day from
    it), or None (no capped days)."""
    if isinstance(cap_from, (list, tuple)):
        return any(str(day) >= str(f) and (t is None or str(day) < str(t)) for f, t in cap_from)
    return bool(cap_from) and str(day) >= str(cap_from)


def day_chart_data(day, day_blocks, meter_colors, *, cap_from, import_schedule, timezone_name, block_minutes=30, currency='£', ev_slot_map=None, bill_rounding=False, fallback_vat=0.05, ev_fold_meter=None, ev_label=None, store=None, rate_dashed=None, rate_hidden=None, car="octopus"):
    """Everything one day's billing chart shows, as DATA — no markup.

    Returns {"chart": ..., "panel": ...}. `chart` is exactly the JSON the pre-rendered
    page embedded per day (`data_chart_<day>`): per-meter half-hourly kWh, cost and the
    charged-rate step series, plus the total-import rows the data table uses. `panel` is
    the side column: day totals, export credit, and the per-meter breakdown with its
    rate rows (already collapsed by _collapse_rate_kwh).

    Split out of build_day_chart_html (C, 30 Sep 2026) so /api/energy
    (`resolution=day&include=billing`) and the pre-rendered page are ONE derivation;
    build_day_chart_html now only formats what this returns. The rate lines' context —
    cap date, import schedule, timezone — is REQUIRED here (C rule 2): None is a valid
    answer for the first two, but the caller must give it.
    """
    slots = 1440 // block_minutes
    meter_kwh    = defaultdict(lambda: [0.0] * slots)
    meter_rate   = defaultdict(lambda: [0.0] * slots)
    meter_cost   = defaultdict(lambda: [0.0] * slots)
    slot_ti_kwh  = [0.0] * slots
    slot_ti_cost = [0.0] * slots
    slot_ti_rate = [0.0] * slots
    # BL-24 data table (opt-in): a per-slot ex-VAT/inc ratio so every IMPORT column
    # can show Cost (exc) alongside Cost (inc). Sourced from the block's stored ex-VAT
    # rate (authoritative for the main import after the 4.2 backfill); a slot with no
    # captured exc falls back to inc ÷ (1+VAT) and is flagged approximate. Only emitted
    # when the setting is on, so the default data table JSON is byte-identical.
    slot_exc_ratio = [None] * slots
    slot_exc_approx = [False] * slots
    summary_kwh  = defaultdict(float)
    summary_cost = defaultdict(float)
    summary_rates = defaultdict(lambda: defaultdict(float))
    meter_display_name = {}
    _meter_meta = {}          # meter id -> its meta, for its role (meter_roles)

    def _f(v, default=0.0):
        try:
            return float(v) if v is not None else default
        except (TypeError, ValueError):
            return default

    for hh, block in day_blocks:
        try:
            meters = block.get("meters", {}) or {}
            main   = meters.get("electricity_main", {}) or {}
            main_import = (main.get("channels", {}) or {}).get("import", {}) or {}
            main_export = (main.get("channels", {}) or {}).get("export", {}) or {}

            # Direct import: direct_import's rule, per half-hour (step 5, 8 Oct 2026) — the
            # main's kWh and £ less every device's grid share and £, floored, a plunge credit
            # kept. It was the stored remainder in kWh (its own subtraction in £), or the same
            # subtraction where no remainder was stored: a fifth copy of the rule.
            # The car's share stored design §3.3: with the EV Split on, a half-hour Octopus has
            # split reads every device's share in Octopus's view (settle() wrote it); else, and with
            # the switch off, the stored shares — the charger's view.
            _oct = car == _car_first.OCTOPUS and any(
                "kwh_grid_oct" in (((m or {}).get("channels") or {}).get("import") or {})
                for m in meters.values() if ((m or {}).get("meta") or {}).get("sub_meter"))
            # A charger account's half-hour with no charger row (the charger set up later, its history
            # not brought from HA): settle() reserved the car there as it does with no charger, so the
            # car is the main's EV split, under the charger's own series — as the Overview and
            # Insights place it (the car's share stored design §7, 28 Nov 2026).
            _car_split = None
            if ev_fold_meter and ev_fold_meter not in meters:
                _segs = main_import.get("segments") or []
                _ck = sum(_f(x.get("kwh")) for x in _segs if x.get("attribution") == "ev")
                if _ck > 1e-9:
                    _car_split = (_ck, sum(_f(x.get("kwh")) * _f(x.get("inc_rate"))
                                           for x in _segs if x.get("attribution") == "ev"))
            _dev_k, _dev_c = _car_split if _car_split else (0.0, 0.0)
            for meter_name, meter in meters.items():
                if (meter or {}).get("meta", {}).get("sub_meter"):
                    sub = ((meter.get("channels", {}) or {}).get("import", {}) or {})
                    if _oct and "kwh_grid_oct" in sub:
                        _dev_k += _f(sub.get("kwh_grid_oct"))
                        _dev_c += _f(sub.get("cost_oct"))
                        continue
                    _dev_k += _f(sub.get("kwh_grid", sub.get("kwh")))
                    _dev_c += _f(sub.get("cost"))
            main_kwh, main_cost = _direct.direct(
                _f(main_import.get("kwh_total", main_import.get("kwh"))),
                _f(main_import.get("cost")), _dev_k, _dev_c)
            main_rate = _f(main_import.get("rate_used", main_import.get("rate")))
            # BL-27: applied after exc; not in Octopus's view, which settle() priced by its legs
            _seg_split = None if _oct else _day_segment_split(main_import, meters)

            # Per-slot ex-VAT ratio for the opt-in data-table Cost (exc) column.
            if bill_rounding:
                # The stored ex-VAT COST is the authority (step 5, 8 Oct 2026); the stored
                # rate is not read. On every real block that has both they agree but for
                # 6-dp rounding.
                _ratio = None
                _ce, _ci = main_import.get("cost_exc"), main_import.get("cost")
                if _ce is not None and _ci not in (None, 0):
                    _ratio = _f(_ce) / _f(_ci)
                if _ratio is None:
                    # No captured exc → fall back to the period's statutory VAT rate
                    # (from the calendar), NOT a hardcoded 1.05, so a 0%/20% period is right.
                    slot_exc_ratio[hh]  = round(1.0 / (1.0 + fallback_vat), 8)
                    slot_exc_approx[hh] = True
                else:
                    slot_exc_ratio[hh]  = round(_ratio, 8)

            if _seg_split is not None:                      # BL-27: house from house segments
                _hh = _seg_split["electricity_main"]
                main_kwh, main_cost = _hh["kwh"], _hh["cost"]
                main_rate = _hh["rate"] or main_rate

            meter_kwh["electricity_main"][hh]  = main_kwh
            meter_rate["electricity_main"][hh] = main_rate
            meter_cost["electricity_main"][hh] = main_cost
            summary_kwh["electricity_main"]   += main_kwh
            summary_cost["electricity_main"]  += main_cost
            summary_rates["electricity_main"][round(main_rate, 4)] += main_kwh
            if "electricity_main" not in meter_display_name:
                meter_display_name["electricity_main"] = "Direct import"

            # Total import: use kwh_total from engine if available (authoritative),
            # otherwise sum remainder + sub-meter grid portions only.
            ti_kwh_has_total = "kwh_total" in main_import
            ti_kwh  = _f(main_import.get("kwh_total")) if ti_kwh_has_total else main_kwh
            ti_cost = main_cost  # remainder cost; sub-meter costs added below

            # Each device's grid share as stored, or in Octopus's view (`_oct`; BL-27: on a capped
            # block in the charger's view, the EV on the dispatch bands and the house devices on
            # the house band).
            _subs = {}
            for meter_name, meter in meters.items():
                if (meter or {}).get("meta", {}).get("sub_meter"):
                    sub = ((meter.get("channels", {}) or {}).get("import", {}) or {})
                    _sk = _f(sub.get("kwh_grid", _f(sub.get("kwh"))))
                    _sc, _sr = _f(sub.get("cost")), _f(sub.get("rate"))
                    if _oct and "kwh_grid_oct" in sub:
                        _sk, _sc = _f(sub.get("kwh_grid_oct")), _f(sub.get("cost_oct"))
                        _sr = (_sc / _sk) if _sk > 1e-9 else _sr
                    elif _seg_split is not None and meter_name in _seg_split:
                        _sv = _seg_split[meter_name]
                        _sk, _sc, _sr = _sv["kwh"], _sv["cost"], _sv["rate"]
                    _subs[meter_name] = [_sk, _sc, _sr]
            for meter_name, meter in meters.items():
                _meter_meta.setdefault(meter_name, (meter or {}).get("meta") or {})
                if meter_name in _subs:
                    sub_kwh_grid, sub_cost, sub_rate = _subs[meter_name]
                    meter_kwh[meter_name][hh]  = sub_kwh_grid  # grid-attributed, matches usage stats
                    meter_rate[meter_name][hh] = sub_rate
                    meter_cost[meter_name][hh] = sub_cost
                    summary_kwh[meter_name]   += sub_kwh_grid
                    summary_cost[meter_name]  += sub_cost
                    summary_rates[meter_name][round(sub_rate, 4)] += sub_kwh_grid
                    if meter_name not in meter_display_name:
                        meta = (meter or {}).get("meta", {}) or {}
                        label = meta.get("device") or meter_name.replace("_", " ").title()
                        meter_display_name[meter_name] = label
                    if not ti_kwh_has_total:
                        ti_kwh += sub_kwh_grid
                    ti_cost += sub_cost
            if _car_split:
                _ck, _cc = _car_split
                meter_kwh[ev_fold_meter][hh]  = _ck
                meter_rate[ev_fold_meter][hh] = _cc / _ck
                meter_cost[ev_fold_meter][hh] = _cc
                summary_kwh[ev_fold_meter]   += _ck
                summary_cost[ev_fold_meter]  += _cc
                summary_rates[ev_fold_meter][round(_cc / _ck, 4)] += _ck
                _meter_meta.setdefault(ev_fold_meter, {"sub_meter": True, "meter_type": "ev_charger"})
                meter_display_name.setdefault(ev_fold_meter, ev_label or "EV")
                if not ti_kwh_has_total:
                    ti_kwh += _ck
                ti_cost += _cc

            slot_ti_kwh[hh]  = ti_kwh
            slot_ti_cost[hh] = ti_cost
            slot_ti_rate[hh] = main_rate

            # ── Derived-EV split (display-only; see _dispatch_ev_slot_map) ──────
            # Re-partition the house slot into house + EV AFTER the total-import (ti)
            # figures are set, so the grid total is untouched — this only subdivides
            # the 'Direct import' segment. No-op unless an ev_slot_map is supplied
            # (none where an EV meter covers the slot; see _dispatch_ev_slot_map).
            if ev_slot_map:
                _ev = ev_slot_map.get(block.get("start"))
                _mk = meter_kwh["electricity_main"][hh]
                if _ev and _mk > 0:
                    _ek = min(_ev["kwh"], _mk)
                    if _ek > 1e-9:
                        _mc = meter_cost["electricity_main"][hh]
                        # BL-9: EV cost from the (bill-authoritative) ev_slot_map cost,
                        # clipped consistently with _ek, so the EV bar, rate line and cost
                        # all match the bill on a capped account; house = main − EV keeps
                        # the grid total untouched. Uncapped → ev_slot_map cost == the
                        # pro-rata carve, so byte-identical. Fall back to pro-rata if the
                        # map somehow lacks kWh.
                        _evk_map = _f(_ev.get("kwh"))
                        _ec = (_f(_ev.get("cost")) * (_ek / _evk_map)
                               if _evk_map > 1e-9 else _mc * (_ek / _mk))
                        _r4 = round(main_rate, 4)
                        # The EV rate LINE follows the EV split's own rate (ev_split: the
                        # EV segments; LEGACY imp_rate_ev where a block has no segments), so it
                        # DIVERGES from the house line once the 6-h cap pushes EV charging to
                        # peak (the 4-rate rule); uncapped, it sits on the house line. Energy and
                        # cost stay on the synthetic split above; only the line's rate changes.
                        # No split → main_rate. Step 5: house-only segments no longer fall to
                        # the column.
                        _sp = _evsplit.from_channel(main_import)
                        _evr = ((_sp[2] if _sp is not None and _sp[0] > 1e-9 else None)
                                or main_rate)
                        _r4e = round(_evr, 4)
                        meter_kwh["electricity_main"][hh]  = _mk - _ek
                        meter_cost["electricity_main"][hh] = _mc - _ec
                        meter_kwh["ev_dispatch"][hh]  = _ek
                        meter_cost["ev_dispatch"][hh] = _ec
                        meter_rate["ev_dispatch"][hh] = _evr
                        summary_kwh["electricity_main"]  -= _ek
                        summary_cost["electricity_main"] -= _ec
                        summary_kwh["ev_dispatch"]  += _ek
                        summary_cost["ev_dispatch"] += _ec
                        summary_rates["electricity_main"][_r4] -= _ek
                        summary_rates["ev_dispatch"][_r4e]     += _ek
                        meter_display_name.setdefault("ev_dispatch", "EV")

            if main_export:
                exp_kwh  = abs(_f(main_export.get("kwh")))
                exp_cost = abs(_f(main_export.get("cost")))
                exp_rate = abs(_f(main_export.get("rate")))
                exp_name = "electricity_main_export"
                meter_kwh[exp_name][hh]  = -exp_kwh
                meter_rate[exp_name][hh] = exp_rate
                meter_cost[exp_name][hh] = exp_cost
                summary_kwh[exp_name]   += exp_kwh
                summary_cost[exp_name]  += exp_cost
                summary_rates[exp_name][round(exp_rate, 4)] += exp_kwh

        except Exception:
            pass

    # ── BL-27: the rate LINES come from the day-level emit (chart_emit.day_rate_series) —
    # ONE tested place for "what rate applies each half-hour"; the chart only plots it: it owns
    # how a line is drawn, never what its value is (v4 4.4.0's read contract).
    import chart_emit
    # Cap gating: the 6-h-cap held-peak / noon-reset rules apply only to days within the
    # capped IOG-SMB era (cap_from = the SMB agreement's start). Pre-cap days follow uncapped
    # TOU -- EV shows its charged rate where charging, else tracks the house line.
    _capped_day = _is_capped_day(day, cap_from)
    # Authoritative per-slot house TOU from the tariff schedule, so the house rate line never
    # trusts an unreliable stored rate on a 0-kWh / seam-mis-priced block. resolve() is the
    # base tariff (dispatch overlays don't affect it); schedule is pence -> £.
    _house_tou = None
    if import_schedule is not None:
        _house_tou = [None] * slots
        # Resolve the tariff TOU for EVERY slot (not just slots with a block), so the house
        # rate line follows the day/night TOU across idle / no-usage slots instead of clinging
        # to a stale stored rate. Derive each slot's naive-UTC timestamp from the hh<->UTC
        # mapping the day's blocks give us (tz-agnostic; blocks are consecutive half-hours).
        from datetime import datetime as _dt_ht, timedelta as _td_ht
        _base_ht = None
        for _hh, _b in day_blocks:
            _bs = (_b or {}).get("start")
            if _bs:
                try:
                    _base_ht = _dt_ht.fromisoformat(_bs) - _td_ht(minutes=_hh * block_minutes)
                    break
                except Exception:
                    pass
        if _base_ht is not None:
            for _hh in range(slots):
                try:
                    _r = import_schedule.resolve(
                        (_base_ht + _td_ht(minutes=_hh * block_minutes)).isoformat())
                    if _r is not None:
                        _house_tou[_hh] = _r / 100.0
                except Exception:
                    pass
    # Authoritative held-peak signal for the EV line: over_cap[hh] True where the 6-hour
    # cap is EXCEEDED at this slot (at/after its noon->noon cap-day boundary). The boundary
    # comes from store.cap_day_boundary, which EXCLUDES bump/boost energy — so a bump or an
    # out-of-dispatch peak charge never latches the line (4-rate rules); only a genuine
    # over-cap smart-charge does. None on a pre-cap day / no store (chart_emit → no hold).
    _over_cap = None
    if _capped_day and store is not None:
        try:
            import iog_cap as _iogc
            from datetime import datetime as _dt_oc, timedelta as _td_oc
            _base_oc = None
            for _hh, _b in day_blocks:
                _bs = (_b or {}).get("start")
                if _bs:
                    try:
                        _base_oc = _dt_oc.fromisoformat(_bs) - _td_oc(minutes=_hh * block_minutes)
                        break
                    except Exception:
                        pass
            if _base_oc is not None:
                _over_cap = [False] * slots
                _bcache = {}
                for _hh in range(slots):
                    _ts = (_base_oc + _td_oc(minutes=_hh * block_minutes)).isoformat()
                    _k = _iogc.cap_day_key(_ts, timezone_name)
                    if _k not in _bcache:
                        import engine as _eng_oc       # the cap's one rule (engine.cap_excluded)
                        _bcache[_k] = store.cap_day_boundary(
                            _ts, timezone_name, exclude=lambda s: _eng_oc.cap_excluded(s, store))
                    # < 1.0: boundary slot (blend) and every slot after it in the cap-day.
                    if _iogc._within_cap_frac(_ts, _bcache[_k]) < 1.0:
                        _over_cap[_hh] = True
        except Exception:
            _over_cap = None
    _series = chart_emit.day_rate_series(day_blocks, slots=slots, block_minutes=block_minutes, capped=_capped_day, house_tou=_house_tou, ev_slot_rate=meter_rate.get("ev_dispatch"), over_cap=_over_cap)
    _ev_fb = _series.get("ev_fallback")
    for _mid in list(meter_rate.keys()):
        if _mid.endswith("_export"):
            continue
        # Every EV meter by its role (meter_roles: its type, else its id's words), not its id: a
        # meter the setup wizard made is `sub_meter_<n>`, which the old id tests missed, and its
        # line took the house curve — the house's peak over every idle half-hour (14 Nov 2026,
        # the user). `ev_dispatch`, the synthetic EV, has no meta and is the EV by its words.
        _is_ev = ((ev_fold_meter is not None and _mid == ev_fold_meter)
                  or _roles.role(_mid, _meter_meta.get(_mid)) == "ev")
        _curve = _series["ev"] if _is_ev else _series["house"]
        for hh in range(slots):
            if _curve[hh] is None:
                continue
            # BL-27 hardening: never let day_rate_series' off/held FALLBACK guess override a
            # real dispatch-derived per-slot EV rate. A slot with EV energy but no stored EV
            # segment (late-attributed / manually-corrected block) already carries the bar's
            # rate in meter_rate here; keep the line on it so line and bar agree.
            _keep = (_is_ev and _ev_fb is not None and _ev_fb[hh]
                     and meter_rate[_mid][hh])
            # 4.5.7: on a capped (IOG-SMB) day, do NOT preserve a physical EV device's own
            # stored rate on an IDLE (0-kWh) slot — that value is the stale plain-TOU rate the
            # sub-meter carries where the car isn't charging, and it's the ONLY EV surface not
            # already on the synthetic/hybrid path (bars, Usage Stats, Insights, bill all are).
            # Let the slot fall through to the synthetic curve (off-peak baseline within cap,
            # held-peak on a genuine over_cap break, noon reset), matching every other surface.
            # Charging slots (real EV kWh) still keep the bar's rate, so line and bar agree.
            # Idle is below the engine's "no evidence of a charge" floor, not just 0 kWh: a
            # charger's register ticks while no car charges (a Zappi's 0.01 kWh step), and each
            # tick spiked the line to the house's peak in a half-hour with no charge (#277).
            if _keep and _capped_day and meter_kwh.get(_mid, [0.0] * slots)[hh] < _EV_IDLE_KWH:
                _keep = False
            if _keep:
                continue
            meter_rate[_mid][hh] = _curve[hh]

    # ── x axis labels — outside the loop ──
    total_hh_kwh = [sum(meter_kwh[m][i] for m in meter_kwh if not m.endswith('_export')) for i in range(slots)]
    x_labels = []
    x_ranges = []
    for i in range(slots):
        minutes_start = i * block_minutes
        h_s, m_s = divmod(minutes_start, 60)
        minutes_end = minutes_start + block_minutes
        h_e, m_e = divmod(minutes_end % 1440, 60)
        x_labels.append(f"{h_s:02d}:{m_s:02d}")
        x_ranges.append(f"{h_s:02d}:{m_s:02d} - {h_e:02d}:{m_e:02d}")

    # ── Summary panel ──
    # H6b: one continuous 'EV' identity on a has-EV-meter account (matches Usage Stats).
    if ev_fold_meter and ev_label and ev_fold_meter in meter_display_name:
        meter_display_name[ev_fold_meter] = ev_label
    sub_meter_names = [k for k in summary_kwh if k not in ("electricity_main", "electricity_main_export")]

    total_import      = sum(v for k, v in summary_kwh.items()  if not k.endswith("_export") and v > 0)
    total_import_cost = sum(v for k, v in summary_cost.items() if not k.endswith("_export") and summary_kwh.get(k, 0) > 0)

    house_kwh  = summary_kwh.get("electricity_main", 0.0)
    exp_kwh    = summary_kwh.get("electricity_main_export", 0.0)
    exp_cost   = summary_cost.get("electricity_main_export", 0.0)

    main_color   = meter_colors.get("electricity_main", "#1f77b4")
    export_color = meter_colors.get("electricity_main_export", "#ff7f0e")

    def _rates(meter_key):
        return [[kwh, rate, n] for kwh, rate, n in _collapse_rate_kwh(summary_rates[meter_key])]

    # ── Per-meter totals rounded to display precision ──────────────────────
    # Sum per-slot values at display precision (3dp kWh, 4dp cost) so the
    # sidebar, data table totals row, and any future views all use the same
    # single rounding path.
    meter_totals = {}
    for meter in meter_kwh:
        kwh_sum  = sum(abs(v) for v in meter_kwh[meter])
        # Import cost is summed SIGNED so an Agile plunge-price credit (negative
        # cost) reduces the total instead of being flipped positive; export is kept
        # as a magnitude (its sign is applied at display). No-op on positive days.
        _is_exp  = str(meter).lower().endswith("export")
        cost_sum = (sum(abs(v) for v in meter_cost[meter]) if _is_exp
                    else sum(meter_cost[meter]))
        meter_totals[meter] = {
            "kwh":  round(kwh_sum, 3),
            "cost": round(cost_sum, 4),
        }

    house_cost = meter_totals.get("electricity_main", {}).get("cost", 0.0)
    ti_total = {
        "kwh":  round(sum(meter_totals[m]["kwh"]  for m in meter_totals if not m.endswith("_export")), 3),
        "cost": round(sum(meter_totals[m]["cost"] for m in meter_totals if not m.endswith("_export")), 4),
    }
    # BL-24 (opt-in): the ex-VAT import total for the side panel, from the same per-slot
    # exc ratio the data table uses (so the two agree). Only when the setting is on.
    _import_exc_display = None
    if bill_rounding:
        _inv = 1.0 / (1.0 + fallback_vat)
        _import_exc_display = round(sum(
            slot_ti_cost[_h] * (slot_exc_ratio[_h] if slot_exc_ratio[_h] is not None else _inv)
            for _h in range(slots)), 2)

    # ── Side panel, as data ──
    # The breakdown lists the house remainder then each sub-meter, each only above
    # 0.0001 kWh, and only when the day has sub-meters at all. Colours travel with it:
    # rate rows are drawn in the meter's rate line colour (chart_style.rate_line_color).
    breakdown = []
    if sub_meter_names:
        if house_kwh > 0.0001:
            breakdown.append({"meter": "electricity_main",
                              "label": meter_display_name.get("electricity_main", "Direct import"),
                              "kwh": house_kwh, "cost": house_cost, "color": main_color,
                              "rate_color": _chart_style.rate_line_color(main_color),
                              "rates": _rates("electricity_main")})
        for meter_name in sub_meter_names:
            sub_kwh  = summary_kwh.get(meter_name, 0.0)
            sub_cost = meter_totals.get(meter_name, {}).get("cost", 0.0)
            if sub_kwh > 0.0001:
                sub_color = meter_colors.get(meter_name, "#e377c2")
                breakdown.append({"meter": meter_name,
                                  "label": meter_display_name.get(meter_name, meter_name.replace("_", " ").title()),
                                  "kwh": sub_kwh, "cost": sub_cost, "color": sub_color,
                                  "rate_color": _chart_style.rate_line_color(sub_color),
                                  "rates": _rates(meter_name)})
    panel = {
        "total_import":    total_import,
        "import_cost":     ti_total["cost"],
        "import_cost_exc": _import_exc_display,
        "export_kwh":      exp_kwh,
        "export_cost":     exp_cost,
        "export_rates":    _rates("electricity_main_export") if exp_kwh > 0 else [],
        "main_color":      main_color,
        "export_color":    export_color,
        "breakdown":       breakdown,
    }

    # ── Chart series ──
    meters_data = {}
    for meter in sorted(meter_kwh.keys()):
        bar_color  = meter_colors.get(meter, "#333333")
        line_color = _chart_style.rate_line_color(bar_color)
        if meter == "electricity_main_export":
            nice_name = meter_display_name.get(meter, "Grid Export")
        else:
            nice_name = meter_display_name.get(
                meter,
                meter.replace("_", " ")
                     .replace("electricity main", "Direct import")
                     .replace("export", "Grid Export")
                     .title()
            )
        raw_rates = meter_rate[meter]
        last_nonzero = max((i for i, v in enumerate(raw_rates) if v != 0.0), default=None)
        if last_nonzero is not None:
            truncated_rates = raw_rates[:last_nonzero + 1] + [raw_rates[last_nonzero]]
            trunc_x_line    = [i - 0.5 for i in range(last_nonzero + 2)]
        else:
            truncated_rates = raw_rates + [raw_rates[-1]]
            trunc_x_line    = [i - 0.5 for i in range(slots + 1)]
        meters_data[meter] = {
            "y":            meter_kwh[meter],
            "cost":         meter_cost[meter],
            "rate":         truncated_rates,
            "rate_x":       trunc_x_line,
            "has_rate":     any(v != 0.0 for v in raw_rates),
            "bar_color":    bar_color,
            "line_color":   line_color,
            "rate_dashed":  (rate_dashed or {}).get(meter, meter.endswith("_export")),
            "nice_name":    nice_name,
            "is_export":    meter.endswith("_export"),
        }
        # Its rate line starts hidden on the Billing chart, in the legend until clicked (Bar colours'
        # switch, 3 Dec 2026). Only where chosen: a meter shown keeps the series as it was.
        if (rate_hidden or {}).get(meter):
            meters_data[meter]["rate_hidden"] = True

    chart_data = {
        "x_labels":      x_labels,
        "x_ranges":      x_ranges,
        "slots":         slots,
        "block_minutes": block_minutes,
        "currency":      currency,
        "meters":        meters_data,
        "ti_kwh":        slot_ti_kwh,
        "ti_cost":       slot_ti_cost,
        "ti_rate":       slot_ti_rate,
        "meter_totals":  meter_totals,
        "ti_total":      ti_total,
    }
    # Opt-in only — keep the default JSON byte-identical for users who haven't
    # enabled Bill Rounding.
    if bill_rounding:
        chart_data["bill_rounding"]  = True
        chart_data["exc_ratio"]      = slot_exc_ratio
        chart_data["exc_approx"]     = slot_exc_approx
        chart_data["fallback_invat"] = round(1.0 / (1.0 + fallback_vat), 8)
    return {"chart": chart_data, "panel": panel}


# ─────────────────────────────────────────────────────────────
# Billing context and period summary — shared by the pre-render and /api/energy
# ─────────────────────────────────────────────────────────────

def group_blocks_by_day(blocks, tz, block_minutes):
    """{local day ISO: [(slot index, block), …]} — how the Billing view groups blocks.

    The slot is the local clock position, so the repeated hour of a clocks-back day
    lands on slots it already used. day_chart_data ASSIGNS per-slot series (the bars and
    `meter_totals` keep the later block) but ACCUMULATES `summary_kwh` (the side panel
    counts both) — so on that one day a year the two disagree. Inherited from v4;
    kept as-is here, where the pre-render and the API must stay identical."""
    days_map = defaultdict(list)
    for block in blocks:
        try:
            if not block or not block.get("start"):
                continue
            start = _parse_block_start(block["start"], tz)
            day   = start.date().isoformat()
            hh    = (start.hour * 60 + start.minute) // block_minutes
            days_map[day].append((hh, block))
        except Exception:
            pass
    return days_map


def billing_context(cfg, store, blocks, has_exc=None):
    """What every period summary and day chart of one Billing view shares.

    Split out of generate_daily_import_export_charts (C, 30 Sep 2026) so
    /api/energy?include=billing builds the same thing from a period's blocks:

      * the EV identity — a has-EV-meter account gets one continuous 'EV' line
        (hybrid: synthetic post-seam, recorded physical pre-seam, H6); a no-EV-meter
        account the display-only dispatch split 'EV' (BL-22; 'EV (from dispatch)' until BL-97);
      * the per-slot EV map for that. Every rule in it is per SLOT, so building it from
        one period's blocks gives the same entries as building it from all of history;
      * meter colours (EV dispatch purple when the map has entries);
      * BL-24 bill rounding: the statement's method, gated on EMT holding a captured ex-VAT
        figure ANYWHERE — not merely in these blocks. `has_exc` lets a caller holding
        one period answer that for the whole store (the API asks SQL); omitted, it is
        read from `blocks`, which is all of history for the pre-render;
      * the learned VAT calendar (vat_at).
    """
    _styles = build_meter_styles(cfg) if cfg else None
    meter_colors = ({m: st["bar"] for m, st in _styles.items()} if _styles
                    else build_meter_colors(blocks))
    meter_rate_dashed = {m: st["dashed"] for m, st in (_styles or {}).items()}
    meter_rate_hidden = {m: True for m, st in (_styles or {}).items() if st["hidden"]}

    # Derived-EV split (display-only; BL-22): where no EV meter covers a half-hour, whatever
    # other devices there are (21 Nov 2026). Gives the Billing tab an "EV"
    # breakdown line + per-day trace without moving any bill total.
    # Hybrid EV for the billing breakdown (H6): a has-EV-meter account gets one continuous
    # 'EV' line (synthetic post-seam, recorded physical pre-seam) via the fold-back; a no-EV-
    # meter account keeps the display-only dispatch split, labelled 'EV' too (BL-97).
    _ev_phys_id = _ev_meter_id(cfg)
    if _ev_phys_id:
        _ev_slot_map = _hybrid_ev_slot_map(store, blocks, cfg)
        _ev_fold_devices = [((cfg.get("meters", {}).get(_ev_phys_id, {}).get("meta") or {}).get("device")
                             or _ev_phys_id)]
        _ev_label = "EV"
    else:
        _ev_slot_map = _dispatch_ev_slot_map(store, blocks, cfg)
        _ev_fold_devices = None
        _ev_label = "EV"                   # BL-97: Octopus's split, not only the dispatches
    # Day tables: has-EV-meter accounts fold the metered EV line to the SYNTHETIC segment
    # value in-place (ev_fold_meter) rather than carving a separate dispatch line, so the EV
    # bar matches Usage Stats. No-EV-meter accounts keep the dispatch carve. Grid totals hold.
    _ev_day_map = None if _ev_phys_id else _ev_slot_map
    if _ev_slot_map:
        _ev_st = ev_dispatch_style(store)          # BL-97: chosen on its Settings tab
        meter_colors["ev_dispatch"] = _ev_st["bar"]
        meter_rate_dashed["ev_dispatch"] = _ev_st["dashed"]
        if _ev_st["hidden"]:
            meter_rate_hidden["ev_dispatch"] = True
    # H6c: the EV line keeps its DEVICE-INDEX palette colour (the colour the physical meter
    # had before), synthetic or recorded — not the synthetic purple — so it stays distinct
    # from the blue house line (accessibility — see roadmap BL-29).

    # BL-24: the bill summary uses Octopus's statement method — ex-VAT summed raw, rounded at the
    # subtotal, VAT on top — wherever EMT holds ex-VAT figures. It was an opt-in until 28 Oct 2026
    # (the user: on by default, then the switch removed): since engine step 4 a half-hour with kWh
    # has an ex-VAT figure (staging, 28 Oct 2026: all but 1 of 37,869).
    _bill_rounding = True
    _vat_learned = []
    try:
        if store is not None:
            _vat_learned = store.get_vat_calendar()
    except Exception:
        pass
    # Gate on capability: ex-VAT is only meaningful where EMT can capture a real exc
    # figure (API/tariff). A CAD/cost-sensor-only user has no exc source at all, so we
    # never show it — the fallback would only ever be inc ÷ (1+VAT), a bare assumption.
    # Proxy "has API" by "any captured exc present in the data".
    if _bill_rounding:
        if has_exc is None:
            has_exc = any(
                ((((b or {}).get("meters") or {}).get("electricity_main") or {})
                 .get("channels", {}).get("import", {}) or {}).get("cost_exc") is not None
                for b in (blocks or []))
        if not has_exc:
            _bill_rounding = False

    # An Agile statement prices each half-hour's kWh to 0.01, half to even (statement_kwh): the
    # agreements on Agile, import and export, for the statement method only.
    import agile_bill as _ab
    _agile = _ab.agile_predicates(store) if _bill_rounding else {"import": None, "export": None}

    return {"meter_colors": meter_colors, "meter_rate_dashed": meter_rate_dashed,
            "meter_rate_hidden": meter_rate_hidden,
            "ev_phys_id": _ev_phys_id,
            "ev_slot_map": _ev_slot_map, "ev_fold_devices": _ev_fold_devices,
            "ev_label": _ev_label, "ev_day_map": _ev_day_map,
            "bill_rounding": _bill_rounding, "vat_learned": _vat_learned,
            "agile_import": _agile["import"], "agile_export": _agile["export"]}


def _statement_split(store):
    """ev_split.statement_split over the store's agreements and bills; None, every half-hour may be
    split, with no store or if they can't be read."""
    if store is None:
        return None
    try:
        import ev_split as _es
        agr = store.get_tariff_agreements(store.get_kraken_state("kraken_account_number"))
        held = [(vf, vt) for vf, vt, _code in _es.agreement_windows(agr)]
        return _es.statement_split(agr, store.first_split_outside(held))
    except Exception as e:
        logger.warning("reading which half-hours the statement splits failed: %s", e)
        return None


def vat_at(ctx, when):
    """Statutory VAT rate at a date from the seed + learned calendar — the fallback
    rate used where no per-slot inc/exc pair exists (replaces the hardcoded 1.05)."""
    import vat_calendar as _vc
    return _vc.resolve_vat(when, ctx["vat_learned"])


def period_summary(ctx, blocks_for_calc, period_blocks, period_start, period_end, *, store, tz_name,
                   bill_rows=None):
    """calculate_billing_summary_for_period + the display-only derived-EV split, and
    (opt-in) the bill-method figure. Both are additive: the bill anchors / Total Bill
    stay byte-identical (see _inject_ev_breakdown_into_summary / _bill_method_summary).

    `blocks_for_calc` may be wider than the period (the summary filters by local time);
    `period_blocks` must be the period's own blocks — the EV split and the bill method
    sum over them unfiltered. `bill_rows`, BlockStore.get_bill_rows' `(rows, segments)`,
    is the summary's input in place of `blocks_for_calc` when given (#48)."""
    # an Agile export's credit as the statement prices it (statement_kwh); the statement method only
    _rx = ctx.get("agile_export") if ctx.get("bill_rounding") else None
    _split = _statement_split(store)
    if bill_rows is not None:
        _sm = summarise_bill_rows(*bill_rows, period_start, period_end,
                                  store=store, tz_name=tz_name, statement_export=_rx,
                                  statement_split=_split)
    else:
        _sm = calculate_billing_summary_for_period(
            blocks_for_calc, period_start, period_end, store=store, tz_name=tz_name,
            statement_export=_rx, statement_split=_split)
    if ctx["ev_slot_map"]:
        _inject_ev_breakdown_into_summary(_sm, period_blocks, ctx["ev_slot_map"],
                                          label=ctx["ev_label"], fold_devices=ctx["ev_fold_devices"])
    if ctx["bill_rounding"]:
        import vat_calendar as _vcal
        # `vat_at(ctx, w)` per slot, with the calendar merged once (#48, 2 Oct 2026).
        _bm = _bill_method_breakdown(period_blocks, period_vat=vat_at(ctx, period_start),
                                     standing_inc_by_day=_sm.get("standing"),
                                     vat_at=_vcal.rate_lookup(ctx["vat_learned"]),
                                     statement_import=ctx.get("agile_import"))
        if _bm:
            _sm["bill_method"] = _bm
    return _sm
