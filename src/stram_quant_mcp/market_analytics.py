"""Stateless market-data calculators hosted on Quant MCP.

Pure Python implementations using Data Plane series rows (zero external egress):
- ``quant_price_returns``: 1Y/3Y/5Y price returns, CAGR, invested value, equal-split & scenarios
- ``quant_price_relationships``: 1Y/3M correlation, pairwise/SPY beta, next-day lag, 10 big days
- ``quant_series_latest``: latest observation, prev/YoY change, and recent history per series
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from itertools import combinations, pairwise
from statistics import fmean
from typing import Any, Final

PERIOD_YEARS: Final = (1, 3, 5)
DEFAULT_HORIZONS: Final = (1, 3, 5)
RECENT_TRADING_DAYS: Final = 63
BIG_DAYS: Final = 10
MIN_RELATIONSHIP_DAYS: Final = 20
TRADING_DAYS_YEAR: Final = 252.0
YEAR_DELTA: Final = timedelta(days=365)
YEAR_TOLERANCE: Final = timedelta(days=20)
PERCENT_Q: Final = Decimal("0.01")
DOLLAR_Q: Final = Decimal("1")
VALUE_Q: Final = Decimal("0.0001")

RETURNS_BASIS: Final = (
    "Split-adjusted daily closes. Dividends are not included, so these are price returns, "
    "not total returns."
)
SCENARIO_NOTE: Final = (
    "What amount_usd split equally would become if each stock's past annual rate over the named "
    "period continued. Arithmetic from history, not a forecast."
)
RELATIONSHIPS_CAUTION: Final = (
    "Correlation and beta describe how prices moved together over the window; they do not show "
    "that one company drives another. A next-day effect is reported as reliable only beyond two "
    "standard errors of noise, and even then it is a pattern, not a rule."
)

SERIES_ALIASES: Final[Mapping[str, str]] = {
    "DGS1MO": "UST_1MONTH",
    "DGS3MO": "UST_3MONTH",
    "DGS6MO": "UST_6MONTH",
    "DGS1": "UST_1YEAR",
    "DGS2": "UST_2YEAR",
    "DGS5": "UST_5YEAR",
    "DGS10": "UST_10YEAR",
    "DGS20": "UST_20YEAR",
    "DGS30": "UST_30YEAR",
    "UNRATE": "LNS14000000",
    "DCOILWTICO": "PET.RWTC.D",
    "WTI": "PET.RWTC.D",
    "DCOILBRENTEU": "PET.RBRTE.D",
    "BRENT": "PET.RBRTE.D",
    "DFF": "EFFR",
    "VIX": "VIXCLS",
    "CPI": "CPIAUCSL",
    "CORE_CPI": "CPILFESL",
    "WCESTUS1": "PET.WCESTUS1.W",
}


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return day.replace(year=day.year - years, day=28)


def _amount(val: Decimal, unit: str, places: Decimal = PERCENT_Q) -> dict[str, Any]:
    q = val.quantize(places)
    return {"value": format(q, "f"), "unit": unit}


def _equal_split(entries: Sequence[dict[str, Any]], invested: Decimal) -> list[dict[str, Any]]:
    share = invested / len(entries)
    basket_name = "+".join(e["symbol"] for e in entries)
    splits: list[dict[str, Any]] = []
    for yrs in PERIOD_YEARS:
        found = [next(p for p in e["periods"] if p["years"] == yrs) for e in entries]
        if not all(p["available"] for p in found):
            continue
        total_now = sum(
            (share * (1 + Decimal(p["change_percent"]["value"]) / 100) for p in found),
            Decimal(0),
        )
        splits.append(
            {
                "subject": basket_name,
                "years": yrs,
                "amount_invested": _amount(invested, "usd", DOLLAR_Q),
                "value_now": _amount(total_now, "usd", DOLLAR_Q),
                "change_percent": _amount((total_now / invested - 1) * 100, "percent"),
            }
        )
    return splits


def _rate_scenarios(
    entries: Sequence[dict[str, Any]], invested: Decimal, projection_years: int | None
) -> list[dict[str, Any]]:
    horizons = sorted({1, projection_years}) if projection_years else list(DEFAULT_HORIZONS)
    share = invested / len(entries)
    basket_name = "+".join(e["symbol"] for e in entries)
    scenarios: list[dict[str, Any]] = []
    for rate_yrs in PERIOD_YEARS:
        found = [next(p for p in e["periods"] if p["years"] == rate_yrs) for e in entries]
        if not all(p["available"] for p in found):
            continue
        projected = [
            {
                "horizon_years": h,
                "value": _amount(
                    sum(
                        (
                            share
                            * Decimal(
                                str((1 + float(p["annualized_percent"]["value"]) / 100.0) ** h)
                            )
                            for p in found
                        ),
                        Decimal(0),
                    ),
                    "usd",
                    DOLLAR_Q,
                ),
            }
            for h in horizons
        ]
        scenarios.append(
            {
                "subject": basket_name,
                "based_on_past_years": rate_yrs,
                "note": SCENARIO_NOTE,
                "horizons": projected,
            }
        )
    return scenarios


def _returns_entry(
    sym: str, pts: Sequence[tuple[date, Decimal]], invested: Decimal | None
) -> dict[str, Any]:
    latest_day, latest = pts[-1]
    periods: list[dict[str, Any]] = []
    for yrs in PERIOD_YEARS:
        target = _years_before(latest_day, yrs)
        start = next((p for p in reversed(pts) if p[0] <= target), None)
        if start is None or start[1] <= 0:
            periods.append(
                {
                    "years": yrs,
                    "available": False,
                    "reason": f"history starts {pts[0][0].isoformat()}",
                }
            )
            continue
        growth = latest / start[1]
        annual = (Decimal(str(float(growth) ** (1.0 / yrs))) - 1) * 100
        item: dict[str, Any] = {
            "years": yrs,
            "available": True,
            "start_date": start[0].isoformat(),
            "start_close": _amount(start[1], "usd") | {"observed_on": start[0].isoformat()},
            "change_percent": _amount((growth - 1) * 100, "percent"),
            "annualized_percent": _amount(annual, "percent"),
        }
        if invested is not None:
            item["amount_invested"] = _amount(invested, "usd", DOLLAR_Q)
            item["value_now"] = _amount(invested * growth, "usd", DOLLAR_Q)
        periods.append(item)
    return {
        "symbol": sym,
        "as_of": latest_day.isoformat(),
        "latest": {"date": latest_day.isoformat(), "close": _amount(latest, "usd")},
        "history_starts": pts[0][0].isoformat(),
        "periods": periods,
    }


def compute_price_returns(
    *,
    symbols: Sequence[str],
    closes_by_symbol: Mapping[str, Mapping[date, float]],
    amount_usd: float | None = None,
    projection_years: int | None = None,
) -> dict[str, Any]:
    """Compute 1Y, 3Y, and 5Y price returns, CAGRs, invested values, and rate scenarios."""
    invested = Decimal(str(amount_usd)) if amount_usd is not None else None
    entries: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []
    for raw_sym in symbols:
        sym = raw_sym.strip().upper()
        pts = sorted(
            (d, Decimal(str(c))) for d, c in closes_by_symbol.get(sym, {}).items() if c > 0
        )
        if not pts:
            missing.append({"symbol": sym, "reason": "no daily closes stored yet"})
            continue
        entries.append(_returns_entry(sym, pts, invested))

    dates = [date.fromisoformat(e["as_of"]) for e in entries]
    out: dict[str, Any] = {
        "source": "stram_quant_mcp",
        "basis": RETURNS_BASIS,
        "as_of": max(dates).isoformat() if dates else None,
        "returns": entries,
    }
    if invested is not None and len(entries) > 1:
        splits = _equal_split(entries, invested)
        if splits:
            out["equal_split"] = splits
    if invested is not None and entries:
        scenarios = _rate_scenarios(entries, invested, projection_years)
        if scenarios:
            out["rate_scenarios"] = scenarios
    if missing:
        out["unavailable"] = missing
    return out


def _daily_rets(closes: Mapping[date, float]) -> dict[date, float]:
    days = sorted(closes)
    return {d2: (closes[d2] / closes[d1]) - 1.0 for d1, d2 in pairwise(days) if closes[d1] > 0}


def _corr(a: Mapping[date, float], b: Mapping[date, float]) -> float | None:
    common = sorted(set(a) & set(b))
    if len(common) < MIN_RELATIONSHIP_DAYS:
        return None
    xs, ys = [a[d] for d in common], [b[d] for d in common]
    mx, my = fmean(xs), fmean(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    return cov / math.sqrt(vx * vy)


def _beta(target: Mapping[date, float], driver: Mapping[date, float]) -> float | None:
    common = sorted(set(target) & set(driver))
    if len(common) < MIN_RELATIONSHIP_DAYS:
        return None
    ys, xs = [target[d] for d in common], [driver[d] for d in common]
    mx, my = fmean(xs), fmean(ys)
    vx = sum((x - mx) ** 2 for x in xs)
    if vx <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / vx


def _lead_lag(
    follower: Mapping[date, float], leader: Mapping[date, float]
) -> dict[str, Any] | None:
    days = sorted(leader)
    lagged = {d2: leader[d1] for d1, d2 in pairwise(days)}
    val = _corr(follower, lagged)
    if val is None:
        return None
    n = len(set(follower) & set(lagged))
    noise = 2.0 / math.sqrt(n)
    return {
        "correlation": round(val, 2),
        "days": n,
        "beyond_noise": abs(val) > noise,
    }


def compute_price_relationships(
    *,
    symbols: Sequence[str],
    closes_by_symbol: Mapping[str, Mapping[date, float]],
) -> dict[str, Any]:
    """Compute 1Y/3M correlations, pairwise & SPY betas, lead-lag checks, and big-day co-moves."""
    syms = [s.strip().upper() for s in symbols]
    rets = {s: _daily_rets(closes_by_symbol.get(s, {})) for s in syms}
    spy_rets = _daily_rets(closes_by_symbol.get("SPY", {}))
    all_days = sorted({d for r in rets.values() for d in r})
    as_of = all_days[-1].isoformat() if all_days else None

    per_symbol: list[dict[str, Any]] = []
    for s in syms:
        r = rets[s]
        if len(r) < MIN_RELATIONSHIP_DAYS:
            continue
        vals = list(r.values())
        m = fmean(vals)
        vol = math.sqrt(sum((v - m) ** 2 for v in vals) / max(len(vals) - 1, 1))
        spy_b = _beta(r, spy_rets) if spy_rets else None
        per_symbol.append(
            {
                "symbol": s,
                "days": len(r),
                "annualized_volatility_pct": round(vol * math.sqrt(TRADING_DAYS_YEAR) * 100.0, 1),
                "beta_to_spy": round(spy_b, 2) if spy_b is not None else None,
            }
        )

    pairs: list[dict[str, Any]] = []
    for a, b in combinations(syms, 2):
        ra, rb = rets[a], rets[b]
        common = sorted(set(ra) & set(rb))
        if len(common) < MIN_RELATIONSHIP_DAYS:
            continue
        recent_days = set(common[-RECENT_TRADING_DAYS:])
        ra_rec = {d: ra[d] for d in recent_days}
        rb_rec = {d: rb[d] for d in recent_days}
        c_yr = _corr(ra, rb)
        c_3m = _corr(ra_rec, rb_rec)
        ba_b = _beta(ra, rb)
        bb_a = _beta(rb, ra)
        pairs.append(
            {
                "pair": f"{a}/{b}",
                "days": len(common),
                "correlation_1y": round(c_yr, 2) if c_yr is not None else None,
                "correlation_3m": round(c_3m, 2) if c_3m is not None else None,
                "beta_first_to_second": round(ba_b, 2) if ba_b is not None else None,
                "beta_second_to_first": round(bb_a, 2) if bb_a is not None else None,
                "first_after_second": _lead_lag(ra, rb),
                "second_after_first": _lead_lag(rb, ra),
            }
        )

    big_day_moves: list[dict[str, Any]] = []
    for leader in syms:
        rl = rets[leader]
        if len(rl) < BIG_DAYS:
            continue
        top = sorted(rl.items(), key=lambda kv: abs(kv[1]), reverse=True)[:BIG_DAYS]
        top_days = [d for d, _ in top]
        others = {}
        for other in syms:
            if other == leader:
                continue
            ro = rets[other]
            same_sign = sum(1 for d in top_days if d in ro and ro[d] * rl[d] > 0)
            avg_abs = fmean([abs(ro[d]) * 100.0 for d in top_days if d in ro] or [0.0])
            others[other] = {
                "same_direction_days": same_sign,
                "out_of": sum(1 for d in top_days if d in ro),
                "avg_move_pct": round(avg_abs, 2),
            }
        big_day_moves.append({"leader": leader, "others": others})

    return {
        "source": "stram_quant_mcp",
        "as_of": as_of,
        "caution": RELATIONSHIPS_CAUTION,
        "symbols": per_symbol,
        "pairs": pairs,
        "on_biggest_days": big_day_moves,
    }


def _round_num(value: Any, places: Decimal = VALUE_Q) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        return None
    try:
        num = Decimal(str(value)).quantize(places).normalize()
    except InvalidOperation:
        return None
    if not num.is_finite():
        return None
    return float(num)


def _is_percent(unit: str | None) -> bool:
    txt = (unit or "").lower()
    return "percent" in txt or "%" in txt


def compute_series_latest(
    *,
    requested_keys: Sequence[tuple[str, str]],
    rows_by_key: Mapping[str, Sequence[tuple[date, float, str | None, str | None, str | None]]],
    observations: int = 6,
) -> dict[str, Any]:
    """Compute latest value, prev/YoY changes, and recent history for each requested series."""
    series_out: list[dict[str, Any]] = []
    unavailable: list[dict[str, str]] = []
    latest_dates: list[date] = []

    for asked, stored in requested_keys:
        raw = sorted(rows_by_key.get(stored, ()), key=lambda r: r[0])
        if not raw:
            unavailable.append({"series_key": stored, "reason": "no observations found"})
            continue
        unit = raw[-1][2]
        kind = raw[-1][3]
        provider = raw[-1][4]
        places = PERCENT_Q if _is_percent(unit) else VALUE_Q
        hist: list[tuple[date, float]] = []
        for d, v, _, _, _ in raw:
            rv = _round_num(v, places)
            if rv is not None:
                hist.append((d, rv))
        if not hist:
            unavailable.append({"series_key": stored, "reason": "no numeric observations"})
            continue
        last_day, last_val = hist[-1]
        latest_dates.append(last_day)
        entry: dict[str, Any] = {
            "series_key": stored,
            "kind": kind,
            "provider": provider,
            "unit": unit,
            "latest": {"observed_on": last_day.isoformat(), "value": last_val},
            "recent": [
                {"observed_on": d.isoformat(), "value": v}
                for d, v in reversed(hist[-observations:])
            ],
        }
        if asked != stored:
            entry["asked_as"] = asked
        if len(hist) > 1:
            prev_day, prev_val = hist[-2]
            entry["change_from_previous"] = {
                "observed_on": last_day.isoformat(),
                "from_date": prev_day.isoformat(),
                "value": _round_num(Decimal(str(last_val)) - Decimal(str(prev_val)), places),
                "unit": "percentage points" if _is_percent(unit) else unit,
            }
        target = last_day - YEAR_DELTA
        near = [p for p in hist if abs(p[0] - target) <= YEAR_TOLERANCE]
        if near:
            yr_day, yr_val = min(near, key=lambda p: abs(p[0] - target))
            entry["change_over_year"] = {
                "observed_on": last_day.isoformat(),
                "from_date": yr_day.isoformat(),
                "value": _round_num(Decimal(str(last_val)) - Decimal(str(yr_val)), places),
                "unit": "percentage points" if _is_percent(unit) else unit,
            }
            if not _is_percent(unit) and yr_val != 0:
                entry["percent_change_over_year"] = {
                    "observed_on": last_day.isoformat(),
                    "from_date": yr_day.isoformat(),
                    "value": _round_num(
                        (Decimal(str(last_val)) / Decimal(str(yr_val)) - 1) * 100, PERCENT_Q
                    ),
                    "unit": "percent",
                }
        series_out.append(entry)

    return {
        "source": "stram_quant_mcp",
        "as_of": max(latest_dates).isoformat() if latest_dates else None,
        "series": series_out,
        "unavailable": unavailable,
    }
