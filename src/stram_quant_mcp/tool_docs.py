"""Caller-facing tool descriptions, rendered from one table so they cannot drift apart.

Each description tells a model or developer what the tool is for, what it is not for, the exact
input bounds, what comes back, and every failure it can return with the retry guidance for each.
"""

from __future__ import annotations

from dataclasses import dataclass

COMMON_ERRORS = (
    "Failures return isError=true and _meta['io.stram/error'] with code, category, retryable, "
    "reason and next_action:\n"
    "- invalid_request: an argument is wrong; the reason names the field. Fix it. Not retryable.\n"
    "- access_denied: the token lacks this tool's scope. Not retryable; ask the administrator.\n"
    "- unavailable: the Data Plane is down or paused. Retryable with backoff; honour "
    "retry_after_seconds.\n"
    "- overloaded: capacity or rate limit reached. Retryable after retry_after_seconds.\n"
    "- deadline_exceeded: too slow. Retry once with a narrower range or fewer series.\n"
    "- data_plane_error, service_credentials_rejected, data_plane_forbidden: a server-side fault. "
    "Not retryable; report the request_id."
)
EXTRA_ERRORS = {
    "not_found": "- not_found: no such entity. Check the id with a discovery tool. Not retryable.",
    "resource_limit": (
        "- resource_limit: the result is too large. Reduce limit, window or series. Not retryable "
        "unchanged."
    ),
}


@dataclass(frozen=True, slots=True)
class ToolDocs:
    """The facts a description is rendered from."""

    summary: str
    use_when: str
    avoid: str
    inputs: str
    returns: str
    extra_errors: tuple[str, ...] = ()

    def render(self) -> str:
        """Return the complete description text."""
        extras = "".join(f"\n{EXTRA_ERRORS[name]}" for name in self.extra_errors)
        return (
            f"{self.summary}\n\n"
            f"Use when: {self.use_when}\n"
            f"Do not use for: {self.avoid}\n"
            f"Inputs: {self.inputs}\n"
            f"Returns: {self.returns}\n"
            "Read-only and idempotent; safe to call again.\n\n"
            f"{COMMON_ERRORS}{extras}"
        )


TOOL_DOCS: dict[str, ToolDocs] = {
    "quant_list_series": ToolDocs(
        "List the quantitative series available in the read-only catalog.",
        "you need to discover which series keys, providers, units and coverage exist before "
        "querying data.",
        "reading observations (use quant_get_series).",
        "optional dataset (economic_observation, market_bar, positioning_report); limit 1-500, "
        "default 100; view raw|clean.",
        "catalog entries with dataset, provider, series key, unit, frequency, counts and "
        "coverage; limit_filled in the clean view means more entries may exist.",
    ),
    "quant_list_indicators": ToolDocs(
        "List the derived indicators and their coverage.",
        "you need a valid indicator_id for quant_get_derived or quant_list_indicator_subjects.",
        "reading indicator values (use quant_get_derived).",
        "none.",
        "indicators with id, description, formula, version and coverage.",
    ),
    "quant_list_indicator_subjects": ToolDocs(
        "List the subjects (for example symbols) available for one derived indicator.",
        "choosing the subject filter for quant_get_derived after quant_list_indicators.",
        "indicators without subjects; they return an empty list.",
        "indicator_id (1-100 characters).",
        "a list of subject keys.",
        ("not_found",),
    ),
    "quant_describe_availability": ToolDocs(
        "Describe the versioned historical-availability policies in force.",
        "you must understand what strict, estimated and ex_post mean for each dataset before "
        "interpreting results.",
        "reading data.",
        "none.",
        "each policy's dataset, version, evidence rules and known limitations.",
    ),
    "quant_get_freshness": ToolDocs(
        "Report how fresh each quantitative dataset is, with known limitations.",
        "you must check that data is current enough before relying on it.",
        "history; it reports recency only.",
        "none.",
        "per-dataset latest observation, ingestion time and caveats.",
    ),
    "quant_get_series": ToolDocs(
        "Read bounded quantitative series with revisions and availability semantics preserved.",
        "you need observations for known series_keys, indicator_ids or a provider over a date "
        "range.",
        "listing what exists (use quant_list_series) or computed indicators (use "
        "quant_get_derived).",
        "start_date and end_date (inclusive, at most 1830 days apart); at least one of "
        "series_keys, indicator_ids, provider; kinds; as_of; all_versions; limit 1-5000 (default "
        "100); order asc (default, oldest first) | desc (newest first); availability strict "
        "(default) | estimated | ex_post (hindsight-only, cannot be combined with as_of); view "
        "raw|clean. order=desc needs a Data Plane of version 1.15 or later.",
        "rows with value, unit, quality flags, known_since, revision and lineage ids, oldest first "
        "or, with order=desc, newest first; truncated=true means the limit cut the result (with "
        "order=asc it dropped the newest rows, with order=desc the oldest), so narrow the range "
        "or filters. To read history beyond 1830 days, call again with order=desc and end_date "
        "moved to the day before the oldest observed_on returned, and repeat while truncated is "
        "true (there is no cursor).",
        ("resource_limit",),
    ),
    "quant_get_derived": ToolDocs(
        "Read one bounded derived indicator with exact decimal values and lineage identifiers.",
        "you need computed indicators such as yield spreads over a date range.",
        "raw source observations (use quant_get_series).",
        "indicator_id; optional subject; start_date and end_date (at most 1830 days); as_of; "
        "limit 1-500; availability strict | estimated | ex_post; view raw|clean.",
        "rows with exact decimal strings, input event ids, availability basis and retraction "
        "state.",
        ("resource_limit",),
    ),
    "quant_get_lineage": ToolDocs(
        "Resolve the source observations behind one derived event identifier.",
        "you must audit where a derived value came from, using an event_id from quant_get_derived.",
        "searching; it needs an exact event id.",
        "event_id (UUID).",
        "the derived event with its input observations and batches.",
        ("not_found",),
    ),
    "quant_get_aligned_panel": ToolDocs(
        "Align up to 8 series on an explicit calendar with bounded gap handling.",
        "you need to compare series side by side on one calendar (union, intersection or "
        "first_column), optionally with forward fill.",
        "single-series reads (use quant_get_series).",
        "columns (1-8: name, series_key, optional indicator_id); start_date and end_date (at "
        "most 1830 days); calendar; fill none|forward; max_staleness_days 0-366; limit 1-500; "
        "availability; view raw|clean.",
        "a date-by-column table where every cell keeps its observation date, known_since, "
        "filled flag and stale_days.",
        ("resource_limit",),
    ),
    "quant_get_conditional_returns": ToolDocs(
        "Compute bounded forward returns after conditions became known, with a baseline.",
        "you need to study how a target symbol behaved after signal conditions on other series "
        "became known.",
        "forecasting; this is a historical study, not a prediction.",
        "target_symbol; conditions (operator gt|ge|lt|le|rising|falling with threshold); "
        "horizons; start_date and end_date (at most 1830 days); availability; view raw|clean.",
        "per-horizon outcome statistics beside a baseline, plus the contributing events with "
        "their lineage.",
        ("resource_limit",),
    ),
    "quant_get_fundamental_ratios": ToolDocs(
        "Read ratios worked out from reported company financials: growth, profitability, cash "
        "flow, liquidity, leverage and valuation.",
        "a question needs margins, returns, free cash flow, leverage, growth or valuation "
        "multiples, with the formula and inputs behind each.",
        "raw reported figures (use quant_get_fundamentals), forecasts or advice; a ratio that "
        "cannot be worked out is null with a reason in `note` and is never estimated. Financial "
        "companies get no margins or sales multiples, and valuation is for US-GAAP filers in USD.",
        "symbols (1-10 distinct uppercase symbols); as_of (optional ISO date: only filings on or "
        "before it count); groups (optional subset of growth, profitability, cash_flow, "
        "liquidity, leverage, valuation).",
        "one company per symbol in request order: each ratio has its value (or null), formula, "
        "basis, the inputs used with their periods and source concepts, and a note; or a reason "
        "there is nothing.",
    ),
    "quant_get_fundamentals": ToolDocs(
        "Read reported company financials from SEC XBRL filings, as filed by a date.",
        "a question needs revenue, net income, diluted EPS, operating cash flow, assets, "
        "liabilities, equity, cash, shares outstanding or a trailing P/E for a listed company.",
        "prices, estimates, forecasts or ratings; values are as reported, and P/E is given only "
        "for US-GAAP filers.",
        "symbols (1-10 distinct uppercase symbols); as_of (optional ISO date: only filings on or "
        "before it count); metrics (optional subset of revenue, net_income, eps_diluted, "
        "operating_cash_flow, total_assets, total_liabilities, shareholders_equity, cash, "
        "shares_outstanding).",
        "one company per symbol in request order: each metric's latest fiscal year or balance and, "
        "for flows, trailing twelve months, with period, SEC accession numbers and filed date; "
        "the last close and pe_ttm; or a reason there is nothing.",
    ),
    "quant_get_latest_quotes": ToolDocs(
        "Read the latest stored Alpaca IEX top-of-book quotes for a bounded symbol set.",
        "a screen or analysis needs fresh IEX bid and ask data with its exact event time and "
        "availability state.",
        "daily closes, trades, consolidated market data, or a last price; this tool returns "
        "only IEX quotes and never substitutes another value.",
        "symbols (1-30 distinct uppercase symbols using A-Z, digits, '.', '/' or '-'); max_age_ms "
        "1-15000, default 15000.",
        "one result per requested symbol in request order. Each result has status, reason, "
        "provenance and, only when fresh, bid and ask values.",
    ),
    "quant_dcf_sensitivity": ToolDocs(
        "Compute a deterministic 5-year Reverse DCF and 5x5 WACC vs terminal-growth matrix.",
        "valuation analysis needs the 5-year FCF growth rate implied by current enterprise value "
        "or an arithmetic sensitivity grid across discount and terminal-growth rates.",
        "price targets, buy/sell recommendations, or fetching raw financials (use "
        "quant_get_fundamentals first).",
        "symbol; free_cash_flow_usd (>0); market_cap_usd (>0); optional net_debt_usd, "
        "shares_outstanding, wacc_pct (4-25, default 9), terminal_growth_pct (0-8, default 3), "
        "and fcf_growth_pct (-30 to 80).",
        "implied_5y_fcf_cagr_pct, base_implied_equity_value_usd, optional "
        "base_implied_share_price_usd, and a 5x5 WACC x terminal-growth sensitivity matrix.",
    ),
    "quant_scenario_sensitivity": ToolDocs(
        "Run a deterministic financial sensitivity calculation across up to 12 companies.",
        "scenario analysis needs exact first-order revenue shock, margin bps, floating-rate debt, "
        "or FX translation sensitivity arithmetic from verified filing inputs.",
        "forecasts, equilibrium modeling, or fetching company disclosures.",
        "model (weighted_revenue_shock, margin_sensitivity, rate_debt_sensitivity, or "
        "fx_revenue_sensitivity); entities (1-12 objects with symbol and relevant exposure/revenue/"
        "debt fields); shocks (1-6 numbers); optional scenario_label.",
        "exact formula, unit, column labels, per-entity impact rows, numeric matrix, and "
        "explicit modeling assumptions.",
    ),
    "quant_portfolio_backtest": ToolDocs(
        "Backtest a buy-and-hold weighted portfolio against a benchmark from stored daily closes.",
        "a question asks for historical portfolio performance, cumulative/annualized return, "
        "volatility, max drawdown, Sharpe ratio, or a growth curve vs SPY.",
        "rebalanced strategies, dividend-reinvested total return, or forward return forecasts.",
        "weights (1-15 ticker-to-weight entries); start_date (YYYY-MM-DD); optional end_date, "
        "initial_amount_usd (default 10000), benchmark (default SPY), risk_free_rate_pct "
        "(default 4.0).",
        "portfolio and benchmark return/risk metrics, excess returns, and a downsampled "
        "growth_curve for chart plotting.",
    ),
    "quant_factor_attribution": ToolDocs(
        "Compute OLS market beta, alpha, R-squared, VaR/CVaR, and style factor correlations.",
        "risk or factor analysis needs historical market beta vs SPY, idiosyncratic variance, "
        "tail risk (95% daily VaR/CVaR), and correlations to QQQ, IWM, QUAL, MTUM, and VLUE.",
        "forward risk forecasts or live intraday quotes.",
        "symbol (one uppercase ticker); optional lookback_days (30-1260, default 252).",
        "market_beta_spy, annualized_alpha_pct, r_squared, annualized_volatility_pct, "
        "daily_var_95_pct, daily_cvar_95_pct, and style factor_correlations.",
    ),
    "quant_price_returns": ToolDocs(
        "Compute 1-, 3-, and 5-year price returns, CAGRs, invested values, and rate scenarios.",
        "a question asks how stocks performed over 1-5 years, what an investment became, or "
        "what equal-weight rate continuation scenarios yield.",
        "dividend-reinvested total return or forward price forecasts.",
        "symbols (1-10 uppercase tickers); optional amount_usd (>0); optional projection_years "
        "(1-10).",
        "per-symbol 1Y/3Y/5Y price changes and annualized rates, plus optional equal_split and "
        "rate_scenarios.",
    ),
    "quant_price_relationships": ToolDocs(
        "Compute 1Y/3M correlations, pairwise and SPY betas, next-day lag, and big-day co-moves.",
        "a question asks how 2 to 8 stocks move together, their pairwise betas, or whether big "
        "moves in one coincide with moves in the others.",
        "proving causal corporate relationships (use filing/KG tools for supply chains).",
        "symbols (2-8 uppercase tickers).",
        "per-symbol volatility and SPY beta, pairwise 1Y/3M correlations and lead-lag checks, "
        "and co-movement on each stock's 10 biggest days.",
    ),
    "quant_series_latest": ToolDocs(
        "Read the latest value, previous/YoY change, and recent history for macro and rate series.",
        "a question asks where Treasury yields, CPI, unemployment, Fed funds, VIX, or oil stand "
        "today and how they changed from the prior release and a year ago.",
        "long historical date-range downloads (use quant_get_series).",
        "series_keys (1-8 keys or common FRED aliases like DGS10, CPI, UNRATE, WTI); optional "
        "observations (1-24, default 6).",
        "each series' latest observation, change_from_previous, change_over_year, optional "
        "percent_change_over_year, and recent history newest first.",
    ),
}
