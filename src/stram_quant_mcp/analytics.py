"""Deterministic quantitative calculators hosted on Quant MCP.

Pure Python implementations (zero LLM math, zero external network egress):
- ``quant_dcf_sensitivity``: Reverse DCF & 5x5 WACC x Terminal Growth matrix
- ``quant_scenario_sensitivity``: 4-model financial sensitivity calculator
- ``quant_portfolio_backtest``: buy-and-hold portfolio backtest & growth curve
- ``quant_factor_attribution``: OLS market beta, alpha, R^2, VaR/CVaR, style correlations
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any, Final, Literal

PROJECTION_YEARS: Final = 5
TRADING_DAYS_PER_YEAR: Final = 252.0
MAX_CURVE_POINTS: Final = 32
MIN_BACKTEST_SESSIONS: Final = 2
MIN_OLS_SAMPLES: Final = 5
MIN_FACTOR_SESSIONS: Final = 20

DCF_BASIS: Final = (
    "Deterministic 5-year FCFF discounted cash flow arithmetic using Gordon Growth terminal "
    "value (FCF_5 * (1 + g) / (WACC - g)). Reverse DCF solves for the 5-year FCF CAGR that "
    "equates DCF enterprise value to current enterprise value (market cap + net debt). "
    "Arithmetic sensitivity only, not a price target or investment advice."
)
BACKTEST_BASIS: Final = (
    "Computed in Python from split-adjusted daily closes using fractional shares and zero "
    "transaction costs. Annualized return uses calendar days / 365.25; volatility and Sharpe "
    "ratio use 252 trading days/year. Price-return basis (dividends not reinvested)."
)
FACTOR_BASIS: Final = (
    "Computed in Python from split-adjusted daily closes. Market beta, annualized alpha, and "
    "R-squared are OLS regressions of daily stock returns against SPY over the lookback window; "
    "95% daily VaR and CVaR are historical empirical quantiles. Historical attribution only."
)
FACTOR_PROXIES: Final[tuple[tuple[str, str], ...]] = (
    ("SPY", "Market (S&P 500)"),
    ("QQQ", "Growth / Tech (Nasdaq-100)"),
    ("IWM", "Small Cap (Russell 2000)"),
    ("QUAL", "Quality Factor"),
    ("MTUM", "Momentum Factor"),
    ("VLUE", "Value Factor"),
)

ScenarioModelName = Literal[
    "weighted_revenue_shock",
    "margin_sensitivity",
    "rate_debt_sensitivity",
    "fx_revenue_sensitivity",
]


def _dcf_ev(fcf: float, growth: float, wacc: float, term_g: float) -> float:
    if wacc <= term_g + 0.0025:
        return math.nan
    pv = 0.0
    cur = fcf
    for yr in range(1, PROJECTION_YEARS + 1):
        cur *= 1.0 + growth
        pv += cur / ((1.0 + wacc) ** yr)
    terminal = (cur * (1.0 + term_g)) / (wacc - term_g)
    pv += terminal / ((1.0 + wacc) ** PROJECTION_YEARS)
    return pv


def _solve_implied_growth(target_ev: float, fcf: float, wacc: float, term_g: float) -> float | None:
    if target_ev <= 0 or fcf <= 0 or wacc <= term_g + 0.0025:
        return None
    lo, hi = -0.50, 1.50
    for _ in range(60):
        mid = (lo + hi) / 2.0
        if _dcf_ev(fcf, mid, wacc, term_g) < target_ev:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def compute_dcf_sensitivity(  # noqa: PLR0913
    *,
    symbol: str,
    free_cash_flow_usd: float,
    market_cap_usd: float,
    net_debt_usd: float = 0.0,
    shares_outstanding: float | None = None,
    wacc_pct: float = 9.0,
    terminal_growth_pct: float = 3.0,
    fcf_growth_pct: float | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Compute Reverse DCF implied 5-year FCF CAGR and a 5x5 WACC x terminal-growth grid."""
    sym = symbol.strip().upper()
    today = as_of or datetime.now(UTC).date()
    current_ev = market_cap_usd + net_debt_usd
    wacc = wacc_pct / 100.0
    term_g = terminal_growth_pct / 100.0
    implied = _solve_implied_growth(current_ev, free_cash_flow_usd, wacc, term_g)
    used_growth = (
        fcf_growth_pct / 100.0
        if fcf_growth_pct is not None
        else (implied if implied is not None else 0.10)
    )
    wacc_grid = [round(wacc_pct + d, 2) for d in (-2.0, -1.0, 0.0, 1.0, 2.0)]
    g_grid = [round(max(0.5, terminal_growth_pct + d), 2) for d in (-1.0, -0.5, 0.0, 0.5, 1.0)]
    rows: list[dict[str, Any]] = []
    for w_pct in wacc_grid:
        cells: list[str] = []
        for g_pct in g_grid:
            ev = _dcf_ev(free_cash_flow_usd, used_growth, w_pct / 100.0, g_pct / 100.0)
            if math.isnan(ev):
                cells.append("N/A")
                continue
            eq = max(0.0, ev - net_debt_usd)
            if shares_outstanding:
                cells.append(f"${round(eq / shares_outstanding, 2):,.2f}")
            else:
                cells.append(f"${round(eq / 1e9, 1):,.1f}B")
        rows.append({"label": f"{w_pct:.1f}%", "cells": cells})

    base_ev = _dcf_ev(free_cash_flow_usd, used_growth, wacc, term_g)
    base_eq = max(0.0, base_ev - net_debt_usd) if not math.isnan(base_ev) else 0.0
    return {
        "symbol": sym,
        "subject": sym,
        "observed_on": today.isoformat(),
        "basis": DCF_BASIS,
        "inputs": {
            "free_cash_flow_usd": free_cash_flow_usd,
            "market_cap_usd": market_cap_usd,
            "enterprise_value_usd": current_ev,
            "net_debt_usd": net_debt_usd,
            "wacc_pct": wacc_pct,
            "terminal_growth_pct": terminal_growth_pct,
            "modeled_5y_fcf_cagr_pct": round(used_growth * 100.0, 2),
        },
        "implied_5y_fcf_cagr_pct": round(implied * 100.0, 2) if implied is not None else None,
        "base_implied_equity_value_usd": round(base_eq, 2),
        "base_implied_share_price_usd": (
            round(base_eq / shares_outstanding, 2) if shares_outstanding else None
        ),
        "sensitivity_matrix": {
            "row_label": "WACC (%)",
            "col_label": "Terminal Growth (%)",
            "cols": [f"{g:.1f}%" for g in g_grid],
            "rows": rows,
            "base_row": 2,
            "base_col": 2,
        },
    }


def compute_scenario_sensitivity(
    *,
    model: ScenarioModelName,
    entities: list[dict[str, Any]],
    shocks: list[float],
    scenario_label: str = "",
    as_of: date | None = None,
) -> dict[str, Any]:
    """Run one deterministic financial sensitivity model across the supplied entities."""
    today = as_of or datetime.now(UTC).date()
    rows: list[dict[str, Any]] = []
    matrix: list[list[float]] = []

    if model == "weighted_revenue_shock":
        formula = "delta_total_revenue_pct = exposure_pct * shock_pct / 100"
        unit = "percent"
        col_labels = [f"{s:+.0f}% shock" for s in shocks]
        assumptions = (
            "Hypothetical first-order linear shock—not a forecast. Assumes non-exposed revenue "
            "stays constant and excludes substitution, pricing offsets, or margin mix."
        )
        for ent in entities:
            sym = str(ent["symbol"]).strip().upper()
            exp = float(ent.get("exposure_pct") or 0.0)
            rev = ent.get("revenue_usd")
            vals = [round((exp * s) / 100.0, 2) for s in shocks]
            matrix.append(vals)
            row: dict[str, Any] = {
                "symbol": sym,
                "exposure_pct": round(exp, 2),
                "impacts_pct": dict(zip(col_labels, vals, strict=True)),
            }
            if isinstance(rev, int | float) and rev > 0:
                row["impacts_usd"] = {
                    lbl: round(float(rev) * (v / 100.0), 2)
                    for lbl, v in zip(col_labels, vals, strict=True)
                }
            if ent.get("evidence_ref"):
                row["evidence_ref"] = str(ent["evidence_ref"])
            rows.append(row)
    elif model == "fx_revenue_sensitivity":
        formula = "delta_reported_revenue_pct = fx_exposure_pct * fx_shock_pct / 100"
        unit = "percent"
        col_labels = [f"{s:+.0f}% FX" for s in shocks]
        assumptions = (
            "Hypothetical translation sensitivity—excludes FX hedges, natural cost offsets, and "
            "local-currency pricing adjustments."
        )
        for ent in entities:
            sym = str(ent["symbol"]).strip().upper()
            exp = float(ent.get("exposure_pct") or 0.0)
            vals = [round((exp * s) / 100.0, 2) for s in shocks]
            matrix.append(vals)
            rows.append(
                {
                    "symbol": sym,
                    "fx_exposure_pct": round(exp, 2),
                    "impacts_pct": dict(zip(col_labels, vals, strict=True)),
                }
            )
    elif model == "margin_sensitivity":
        formula = "delta_ebit_usd = revenue_usd * (margin_delta_bps / 10000)"
        unit = "USD"
        col_labels = [f"{s:+.0f} bps" for s in shocks]
        assumptions = (
            "Hypothetical operating-margin shift holding revenue constant; excludes tax, "
            "operating-leverage nonlinearities, and cost-cutting responses."
        )
        for ent in entities:
            sym = str(ent["symbol"]).strip().upper()
            rev = float(ent.get("revenue_usd") or 0.0)
            vals = [round(rev * (s / 10_000.0), 2) for s in shocks]
            matrix.append(vals)
            rows.append(
                {
                    "symbol": sym,
                    "revenue_usd": round(rev, 2),
                    "impacts_usd": dict(zip(col_labels, vals, strict=True)),
                }
            )
    else:
        formula = "delta_interest_usd = floating_debt_usd * (rate_delta_bps / 10000)"
        unit = "USD"
        col_labels = [f"{s:+.0f} bps" for s in shocks]
        assumptions = (
            "Hypothetical annualized interest-expense shift on floating-rate debt; excludes "
            "interest-rate swaps, caps, refinancing timing, and tax shield."
        )
        for ent in entities:
            sym = str(ent["symbol"]).strip().upper()
            debt = float(ent.get("floating_debt_usd") or 0.0)
            vals = [round(debt * (s / 10_000.0), 2) for s in shocks]
            matrix.append(vals)
            rows.append(
                {
                    "symbol": sym,
                    "floating_debt_usd": round(debt, 2),
                    "impacts_usd": dict(zip(col_labels, vals, strict=True)),
                }
            )

    return {
        "source": "stram_quant_mcp",
        "as_of": today.isoformat(),
        "model": model,
        "scenario_label": scenario_label or model.replace("_", " "),
        "formula": formula,
        "unit": unit,
        "shocks": shocks,
        "columns": col_labels,
        "rows": rows,
        "matrix": matrix,
        "assumptions": assumptions,
    }


def _series_metrics(
    dates: list[date], values: list[float], risk_free_rate_pct: float
) -> dict[str, Any]:
    start_val, end_val = values[0], values[-1]
    cum_ret = (end_val / start_val) - 1.0
    years = max((dates[-1] - dates[0]).days, 1) / 365.25
    cagr = (1.0 + cum_ret) ** (1.0 / years) - 1.0 if cum_ret > -1.0 else -1.0
    daily_rets = [
        (values[i] / values[i - 1]) - 1.0 for i in range(1, len(values)) if values[i - 1] > 0
    ]
    n = len(daily_rets)
    if n >= MIN_BACKTEST_SESSIONS:
        mean_r = sum(daily_rets) / n
        std_r = math.sqrt(sum((r - mean_r) ** 2 for r in daily_rets) / (n - 1))
        ann_vol = std_r * math.sqrt(TRADING_DAYS_PER_YEAR)
        rf_daily = (risk_free_rate_pct / 100.0) / TRADING_DAYS_PER_YEAR
        sharpe = (
            math.sqrt(TRADING_DAYS_PER_YEAR) * ((mean_r - rf_daily) / std_r) if std_r > 0 else 0.0
        )
    else:
        ann_vol, sharpe = 0.0, 0.0
    peak, max_dd = values[0], 0.0
    for v in values:
        peak = max(peak, v)
        if peak > 0:
            max_dd = min(max_dd, (v - peak) / peak)
    return {
        "initial_value_usd": round(start_val, 2),
        "ending_value_usd": round(end_val, 2),
        "cumulative_return_pct": round(cum_ret * 100.0, 2),
        "annualized_return_pct": round(cagr * 100.0, 2),
        "annualized_volatility_pct": round(ann_vol * 100.0, 2),
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "sharpe_ratio": round(sharpe, 2),
    }


def _downsample_curve(
    dates: list[date], port_vals: list[float], bench_vals: list[float]
) -> list[dict[str, Any]]:
    total = len(dates)
    if total <= MAX_CURVE_POINTS:
        indices = list(range(total))
    else:
        step = (total - 1) / (MAX_CURVE_POINTS - 1)
        indices = sorted({round(i * step) for i in range(MAX_CURVE_POINTS)})
        if indices[-1] != total - 1:
            indices.append(total - 1)
    return [
        {
            "date": dates[i].isoformat(),
            "portfolio": round(port_vals[i], 2),
            "benchmark": round(bench_vals[i], 2),
        }
        for i in indices
    ]


def compute_portfolio_backtest(
    *,
    weights: Mapping[str, float],
    closes_by_symbol: Mapping[str, Mapping[date, float]],
    initial_amount_usd: float = 10000.0,
    benchmark: str = "SPY",
    risk_free_rate_pct: float = 4.0,
) -> dict[str, Any]:
    """Compute buy-and-hold portfolio metrics and a downsampled growth curve vs benchmark."""
    bench = benchmark.strip().upper()
    total_w = sum(weights.values())
    norm_weights = {k.strip().upper(): v / total_w for k, v in weights.items()}
    all_symbols = list(dict.fromkeys([*norm_weights.keys(), bench]))
    missing = [s for s in all_symbols if len(closes_by_symbol.get(s, {})) < MIN_BACKTEST_SESSIONS]
    if missing:
        return {
            "error": f"Insufficient daily close history for: {', '.join(missing)}",
            "missing_symbols": missing,
            "source": "stram_quant_mcp",
            "basis": BACKTEST_BASIS,
        }
    common_dates = sorted(set.intersection(*(set(closes_by_symbol[s].keys()) for s in all_symbols)))
    if len(common_dates) < MIN_BACKTEST_SESSIONS:
        return {
            "error": "Fewer than 2 overlapping trading sessions across portfolio and benchmark.",
            "source": "stram_quant_mcp",
            "basis": BACKTEST_BASIS,
        }
    d0 = common_dates[0]
    shares = {
        sym: (initial_amount_usd * w) / closes_by_symbol[sym][d0] for sym, w in norm_weights.items()
    }
    bench_shares = initial_amount_usd / closes_by_symbol[bench][d0]
    port_vals = [
        sum(shares[sym] * closes_by_symbol[sym][d] for sym in norm_weights) for d in common_dates
    ]
    bench_vals = [bench_shares * closes_by_symbol[bench][d] for d in common_dates]
    p_metrics = _series_metrics(common_dates, port_vals, risk_free_rate_pct)
    b_metrics = _series_metrics(common_dates, bench_vals, risk_free_rate_pct)
    last_day = common_dates[-1]
    return {
        "source": "stram_quant_mcp",
        "basis": BACKTEST_BASIS,
        "observed_on": last_day.isoformat(),
        "start_date": d0.isoformat(),
        "end_date": last_day.isoformat(),
        "trading_sessions": len(common_dates),
        "initial_amount_usd": round(initial_amount_usd, 2),
        "risk_free_rate_pct": round(risk_free_rate_pct, 2),
        "weights": {sym: round(w * 100.0, 2) for sym, w in norm_weights.items()},
        "benchmark_symbol": bench,
        "portfolio": {"subject": "PORTFOLIO", "observed_on": last_day.isoformat(), **p_metrics},
        "benchmark": {"subject": bench, "observed_on": last_day.isoformat(), **b_metrics},
        "excess_cumulative_return_pct": round(
            p_metrics["cumulative_return_pct"] - b_metrics["cumulative_return_pct"], 2
        ),
        "excess_annualized_return_pct": round(
            p_metrics["annualized_return_pct"] - b_metrics["annualized_return_pct"], 2
        ),
        "growth_curve": _downsample_curve(common_dates, port_vals, bench_vals),
    }


def _daily_returns(series: Mapping[date, float], dates: list[date]) -> list[float]:
    return [
        (series[dates[i]] / series[dates[i - 1]]) - 1.0
        for i in range(1, len(dates))
        if series[dates[i - 1]] > 0
    ]


def _ols(y: list[float], x: list[float]) -> tuple[float, float, float, float]:
    n = min(len(y), len(x))
    if n < MIN_OLS_SAMPLES:
        return 0.0, 0.0, 0.0, 0.0
    mx, my = sum(x[:n]) / n, sum(y[:n]) / n
    cov = sum((x[i] - mx) * (y[i] - my) for i in range(n))
    vx = sum((x[i] - mx) ** 2 for i in range(n))
    vy = sum((y[i] - my) ** 2 for i in range(n))
    if vx <= 0 or vy <= 0:
        return 0.0, 0.0, 0.0, 0.0
    beta = cov / vx
    corr = cov / math.sqrt(vx * vy)
    return beta, (my - beta * mx) * TRADING_DAYS_PER_YEAR * 100.0, corr * corr, corr


def compute_factor_attribution(
    *,
    symbol: str,
    closes_by_symbol: Mapping[str, Mapping[date, float]],
    lookback_days: int = 252,
) -> dict[str, Any]:
    """Compute OLS market beta, annualized alpha, R-squared, VaR/CVaR, and style correlations."""
    sym = symbol.strip().upper()
    stock_rows = closes_by_symbol.get(sym, {})
    spy_rows = closes_by_symbol.get("SPY", {})
    common = sorted(set(stock_rows) & set(spy_rows))[-lookback_days - 1 :]
    if len(common) < MIN_FACTOR_SESSIONS:
        return {
            "error": f"Insufficient daily bar history for {sym} and SPY.",
            "symbol": sym,
            "source": "stram_quant_mcp",
            "basis": FACTOR_BASIS,
        }
    y = _daily_returns(stock_rows, common)
    x_spy = _daily_returns(spy_rows, common)
    beta, ann_alpha_pct, r2, spy_corr = _ols(y, x_spy)
    mean_y = sum(y) / len(y)
    std_y = math.sqrt(sum((r - mean_y) ** 2 for r in y) / max(len(y) - 1, 1))
    ann_vol_pct = std_y * math.sqrt(TRADING_DAYS_PER_YEAR) * 100.0
    sorted_y = sorted(y)
    var_idx = max(0, int(0.05 * len(sorted_y)) - 1)
    var_95_pct = sorted_y[var_idx] * 100.0
    tail = sorted_y[: var_idx + 1]
    cvar_95_pct = (sum(tail) / len(tail)) * 100.0 if tail else var_95_pct

    correlations: list[dict[str, Any]] = []
    for proxy, label in FACTOR_PROXIES:
        if proxy == "SPY":
            correlations.append(
                {
                    "factor": label,
                    "proxy": proxy,
                    "correlation": round(spy_corr, 2),
                    "beta": round(beta, 2),
                }
            )
            continue
        p_rows = closes_by_symbol.get(proxy, {})
        p_common = sorted(set(stock_rows) & set(p_rows))[-lookback_days - 1 :]
        if len(p_common) < MIN_FACTOR_SESSIONS:
            continue
        p_beta, _, _, p_corr = _ols(
            _daily_returns(stock_rows, p_common), _daily_returns(p_rows, p_common)
        )
        correlations.append(
            {
                "factor": label,
                "proxy": proxy,
                "correlation": round(p_corr, 2),
                "beta": round(p_beta, 2),
            }
        )
    last_day = common[-1]
    return {
        "symbol": sym,
        "subject": sym,
        "observed_on": last_day.isoformat(),
        "start_date": common[0].isoformat(),
        "end_date": last_day.isoformat(),
        "sessions": len(common) - 1,
        "source": "stram_quant_mcp",
        "basis": FACTOR_BASIS,
        "market_beta_spy": round(beta, 2),
        "annualized_alpha_pct": round(ann_alpha_pct, 2),
        "r_squared": round(r2, 2),
        "idiosyncratic_variance_pct": round((1.0 - r2) * 100.0, 1),
        "annualized_volatility_pct": round(ann_vol_pct, 2),
        "daily_var_95_pct": round(var_95_pct, 2),
        "daily_cvar_95_pct": round(cvar_95_pct, 2),
        "factor_correlations": correlations,
    }
