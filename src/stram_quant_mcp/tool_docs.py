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
    "quant_related_companies": ToolDocs(
        "Read direct 1-hop related companies (customers, suppliers, competitors, partners, "
        "investors) from STRAM's Neo4j Financial Knowledge Graph.",
        "a question asks who supplies, buys from, competes with, partners with, or invests in "
        "a company based on SEC filing disclosures.",
        "multi-hop supply chain chains (use quant_kg_supply_chain_paths) or sector-level "
        "category shocks (use quant_kg_sector_exposure).",
        "symbol (1 uppercase ticker symbol).",
        "own_filing_links and cross_filing_links with counterparty, relationship_type, "
        "signed_weight, weight_basis, and SEC filing accession.",
    ),
    "quant_kg_supply_chain_paths": ToolDocs(
        "Traverse 1-to-3 hop economic dependency paths in STRAM's Neo4j Financial Knowledge Graph.",
        "tracing Tier-2 or Tier-3 upstream suppliers, downstream customers, partnerships, "
        "strategic investments, or acquisitions.",
        "single-hop competitor lists (use quant_related_companies) or financial obligations "
        "(use quant_kg_exposures_and_arrangements).",
        "symbol (1 uppercase ticker); optional max_hops (1-3, default 2); optional direction "
        "(upstream, downstream, or both, default both).",
        "ranked multi-hop paths with chain nodes, per-hop edge types, signed weights, and "
        "citing SEC filing accessions.",
    ),
    "quant_kg_sector_exposure": ToolDocs(
        "Query blast-radius and sector cohort exposure across STRAM's 12 shared "
        ":ExperimentalCategory hubs.",
        "identifying which filers are exposed to a sector category (for example Chip & "
        "Semiconductor Manufacturers or Hyperscale Cloud Providers) or which categories a "
        "company operates in or depends on.",
        "bilateral company-to-company contracts (use quant_related_companies).",
        "symbol (optional uppercase ticker) and/or category (optional category id or name "
        "substring); provide at least one.",
        "operates_in_categories, exposed_to_categories, and category_cohort with operator and "
        "exposed filer ticker lists.",
    ),
    "quant_kg_exposures_and_arrangements": ToolDocs(
        "Read Item 8 financial arrangements, debt facilities, guarantees, leases, PartySlot "
        "concentrations, RPO/backlog, M&A, and litigation from STRAM's Neo4j Knowledge Graph.",
        "inspecting disclosed financial obligations, credit facilities, customer/supplier "
        "concentrations, or legal/M&A claims for a company.",
        "reported XBRL income statement or balance sheet figures (use quant_get_fundamentals).",
        "symbol (1 uppercase ticker); optional include_conditional (boolean, default false); "
        "optional concept_id (uppercase ontology concept filter).",
        "factual SEC filing claims with concept_id, assertion_status, claim_text, "
        "financial_attributes, accession, doc_type, filing_date, and counter_party.",
    ),
}
