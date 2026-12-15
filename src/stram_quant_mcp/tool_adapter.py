"""Thin delegation from validated tool contracts to the public Data Interface."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import cast

from pydantic import BaseModel, ValidationError
from stram_data.data_interface import (
    INTERFACE_VERSION,
    Condition,
    ConditionalReturnsQuery,
    ConditionalReturnsResult,
    DerivedQuery,
    DerivedResult,
    FundamentalRatiosQuery,
    FundamentalsQuery,
    MarketDataBatchQuery,
    PanelColumn,
    PanelQuery,
    PanelResult,
    SeriesQuery,
    SeriesResult,
)

from stram_quant_mcp.analytics import (
    FACTOR_PROXIES,
    compute_dcf_sensitivity,
    compute_factor_attribution,
    compute_portfolio_backtest,
    compute_scenario_sensitivity,
)
from stram_quant_mcp.clean_views import (
    clean_catalog,
    clean_conditional_returns,
    clean_derived,
    clean_panel,
    clean_series,
)
from stram_quant_mcp.data_gateway import DataGateway
from stram_quant_mcp.errors import ToolInputError, ToolUpstreamError
from stram_quant_mcp.input_validation import describe_validation_error
from stram_quant_mcp.market_analytics import (
    SERIES_ALIASES,
    compute_price_relationships,
    compute_price_returns,
    compute_series_latest,
)
from stram_quant_mcp.tool_models import (
    AvailabilityPoliciesData,
    CatalogData,
    CatalogInput,
    ConditionalReturnsInput,
    DcfSensitivityData,
    DcfSensitivityInput,
    DerivedInput,
    FactorAttributionData,
    FactorAttributionInput,
    FundamentalRatiosData,
    FundamentalRatiosInput,
    FundamentalsData,
    FundamentalsInput,
    IndicatorsData,
    IndicatorSubjectsData,
    IndicatorSubjectsInput,
    LatestQuotesData,
    LatestQuotesInput,
    LineageInput,
    PanelInput,
    PortfolioBacktestData,
    PortfolioBacktestInput,
    PriceRelationshipsData,
    PriceRelationshipsInput,
    PriceReturnsData,
    PriceReturnsInput,
    ScenarioSensitivityData,
    ScenarioSensitivityInput,
    SeriesInput,
    SeriesLatestData,
    SeriesLatestInput,
)
from stram_quant_mcp.tool_registry import TOOLS_BY_NAME
from stram_quant_mcp.version import __version__

Handler = Callable[[BaseModel, float], Awaitable[BaseModel]]


class QuantToolAdapter:
    """Execute reviewed tool calls over the Data Plane without adding quantitative behavior."""

    def __init__(self, gateway: DataGateway, *, policy_version: str, service_version: str) -> None:
        """Serve tools through ``gateway``, labelling envelopes with the versions given."""
        self._gateway = gateway
        self._policy_version = policy_version
        self._service_version = service_version

    @property
    def policy_version(self) -> str:
        return self._policy_version

    async def execute(
        self, tool_name: str, arguments: object, request_id: str, deadline_seconds: float
    ) -> BaseModel:
        """Validate the input, call the Data Plane, and validate the complete envelope.

        Raises:
            ToolInputError: The arguments, or the Data Plane, rejected the request; the reason
                names the field and rule.
            QuantToolError: Any classified Data Plane failure, unchanged.
        """
        spec = TOOLS_BY_NAME.get(tool_name)
        if spec is None:
            raise ToolInputError(f"{tool_name[:60]!r} is not a tool of this service.") from None
        try:
            request = spec.input_model.model_validate(arguments)
        except ValidationError as error:
            raise ToolInputError(describe_validation_error(error)) from None
        try:
            data = await self._dispatch(tool_name, request, deadline_seconds)
        except ValidationError as error:
            raise ToolInputError(describe_validation_error(error)) from None
        # Warnings come from the raw result, so both views carry the same ones.
        warnings = _warnings(data)
        try:
            if getattr(request, "view", "raw") == "clean":
                data = _clean(data, request)
            return spec.output_model.model_validate(
                {
                    "tool_version": __version__,
                    "stram_data_version": self._service_version,
                    "interface_version": INTERFACE_VERSION,
                    "policy_version": self._policy_version,
                    "request_id": request_id,
                    "data": data,
                    "warnings": warnings,
                }
            )
        except ValidationError as error:
            raise ToolUpstreamError(
                "The result could not be shaped into the reviewed output schema "
                f"({describe_validation_error(error)})."
            ) from None

    async def _dispatch(
        self, tool_name: str, request: BaseModel, deadline_seconds: float
    ) -> BaseModel:
        handler = self._handlers().get(tool_name)
        if handler is None:
            raise ToolInputError(f"{tool_name[:60]!r} has no Data Plane route.") from None
        return await handler(request, deadline_seconds)

    def _handlers(self) -> dict[str, Handler]:
        return {
            "quant_list_series": self._catalog,
            "quant_list_indicators": self._indicators,
            "quant_list_indicator_subjects": self._subjects,
            "quant_describe_availability": self._policies,
            "quant_get_freshness": self._freshness,
            "quant_get_series": self._series,
            "quant_get_derived": self._derived,
            "quant_get_lineage": self._lineage,
            "quant_get_aligned_panel": self._panel,
            "quant_get_conditional_returns": self._conditional_returns,
            "quant_get_latest_quotes": self._latest_quotes,
            "quant_get_fundamentals": self._fundamentals,
            "quant_get_fundamental_ratios": self._fundamental_ratios,
            "quant_dcf_sensitivity": self._dcf_sensitivity,
            "quant_scenario_sensitivity": self._scenario_sensitivity,
            "quant_portfolio_backtest": self._portfolio_backtest,
            "quant_factor_attribution": self._factor_attribution,
            "quant_price_returns": self._price_returns,
            "quant_price_relationships": self._price_relationships,
            "quant_series_latest": self._series_latest,
        }

    async def _catalog(self, request: BaseModel, deadline: float) -> BaseModel:
        catalog = cast(CatalogInput, request)
        entries = await self._gateway.get_catalog(
            dataset=catalog.dataset, limit=catalog.limit, deadline_seconds=deadline
        )
        return CatalogData(entries=entries)

    async def _indicators(self, _request: BaseModel, deadline: float) -> BaseModel:
        return IndicatorsData(
            indicators=await self._gateway.list_indicators(deadline_seconds=deadline)
        )

    async def _subjects(self, request: BaseModel, deadline: float) -> BaseModel:
        indicator = cast(IndicatorSubjectsInput, request).indicator_id
        found = await self._gateway.list_indicator_subjects(indicator, deadline_seconds=deadline)
        return IndicatorSubjectsData(subjects=found)

    async def _policies(self, _request: BaseModel, deadline: float) -> BaseModel:
        policies = await self._gateway.describe_availability_policies(deadline_seconds=deadline)
        return AvailabilityPoliciesData(policies=policies)

    async def _freshness(self, _request: BaseModel, deadline: float) -> BaseModel:
        return await self._gateway.get_freshness(deadline_seconds=deadline)

    async def _series(self, request: BaseModel, deadline: float) -> BaseModel:
        series = cast(SeriesInput, request)
        query = SeriesQuery.model_validate(series.model_dump(exclude={"view"}))
        return await self._gateway.get_series(query, deadline_seconds=deadline)

    async def _derived(self, request: BaseModel, deadline: float) -> BaseModel:
        derived = cast(DerivedInput, request)
        query = DerivedQuery.model_validate(derived.model_dump(exclude={"view"}))
        return await self._gateway.get_derived(query, deadline_seconds=deadline)

    async def _lineage(self, request: BaseModel, deadline: float) -> BaseModel:
        event_id = str(cast(LineageInput, request).event_id)
        return await self._gateway.get_lineage(event_id, deadline_seconds=deadline)

    async def _panel(self, request: BaseModel, deadline: float) -> BaseModel:
        query = _panel_query(cast(PanelInput, request))
        return await self._gateway.get_aligned_panel(query, deadline_seconds=deadline)

    async def _conditional_returns(self, request: BaseModel, deadline: float) -> BaseModel:
        query = _conditional_query(cast(ConditionalReturnsInput, request))
        return await self._gateway.get_conditional_returns(query, deadline_seconds=deadline)

    async def _fundamentals(self, request: BaseModel, deadline: float) -> BaseModel:
        wanted = cast(FundamentalsInput, request)
        result = await self._gateway.get_fundamentals(
            FundamentalsQuery(symbols=wanted.symbols, as_of=wanted.as_of, metrics=wanted.metrics),
            deadline_seconds=deadline,
        )
        if tuple(company.symbol for company in result.companies) != wanted.symbols:
            raise ToolUpstreamError(
                "The Data Plane returned companies that do not match the requested order."
            )
        return FundamentalsData(
            as_of=result.as_of,
            companies=result.companies,
            availability_note=result.availability_note,
        )

    async def _fundamental_ratios(self, request: BaseModel, deadline: float) -> BaseModel:
        wanted = cast(FundamentalRatiosInput, request)
        result = await self._gateway.get_fundamental_ratios(
            FundamentalRatiosQuery(
                symbols=wanted.symbols, as_of=wanted.as_of, groups=wanted.groups
            ),
            deadline_seconds=deadline,
        )
        if tuple(company.symbol for company in result.companies) != wanted.symbols:
            raise ToolUpstreamError(
                "The Data Plane returned companies that do not match the requested order."
            )
        return FundamentalRatiosData(
            as_of=result.as_of,
            companies=result.companies,
            availability_note=result.availability_note,
        )

    async def _latest_quotes(self, request: BaseModel, deadline: float) -> BaseModel:
        latest = cast(LatestQuotesInput, request)
        quotes = await self._gateway.get_latest_quotes(
            MarketDataBatchQuery(symbols=latest.symbols, max_age_ms=latest.max_age_ms),
            deadline_seconds=deadline,
        )
        if tuple(quote.symbol for quote in quotes) != latest.symbols:
            raise ToolUpstreamError(
                "The Data Plane returned quote symbols that do not match the requested order."
            )
        return LatestQuotesData(quotes=quotes)

    async def _dcf_sensitivity(self, request: BaseModel, _deadline: float) -> BaseModel:
        req = cast(DcfSensitivityInput, request)
        if req.wacc_pct <= req.terminal_growth_pct + 0.5:
            raise ToolInputError("wacc_pct must be at least 0.5% above terminal_growth_pct.")
        payload = compute_dcf_sensitivity(
            symbol=req.symbol,
            free_cash_flow_usd=req.free_cash_flow_usd,
            market_cap_usd=req.market_cap_usd,
            net_debt_usd=req.net_debt_usd,
            shares_outstanding=req.shares_outstanding,
            wacc_pct=req.wacc_pct,
            terminal_growth_pct=req.terminal_growth_pct,
            fcf_growth_pct=req.fcf_growth_pct,
            as_of=req.as_of,
        )
        return DcfSensitivityData.model_validate(payload)

    async def _scenario_sensitivity(self, request: BaseModel, _deadline: float) -> BaseModel:
        req = cast(ScenarioSensitivityInput, request)
        payload = compute_scenario_sensitivity(
            model=req.model,
            entities=[e.model_dump(exclude_none=True) for e in req.entities],
            shocks=list(req.shocks),
            scenario_label=req.scenario_label,
            as_of=req.as_of,
        )
        return ScenarioSensitivityData.model_validate(payload)

    async def _load_daily_closes(
        self,
        symbols: list[str],
        start_date: date,
        end_date: date,
        deadline: float,
        *,
        as_of: date | None = None,
    ) -> dict[str, dict[date, float]]:
        closes: dict[str, dict[date, float]] = {s: {} for s in symbols}
        # Batch up to 10 series_keys per SeriesQuery (Data Interface limit).
        for idx in range(0, len(symbols), 10):
            batch = tuple(symbols[idx : idx + 10])
            result = await self._gateway.get_series(
                SeriesQuery(
                    series_keys=batch,
                    start_date=start_date,
                    end_date=end_date,
                    as_of=as_of,
                    kinds=("market_bar",),
                    limit=5000,
                ),
                deadline_seconds=deadline,
            )
            for obs in result.rows:
                if obs.value is None or obs.observed_on is None:
                    continue
                val = float(obs.value)
                if val <= 0:
                    continue
                sym = (obs.series_key or "").strip().upper()
                if sym in closes:
                    closes[sym][obs.observed_on] = val
        return closes

    async def _portfolio_backtest(self, request: BaseModel, deadline: float) -> BaseModel:
        req = cast(PortfolioBacktestInput, request)
        end = req.end_date or datetime.now(UTC).date()
        if end <= req.start_date:
            raise ToolInputError("end_date must be after start_date.")
        norm_syms = [k.strip().upper() for k in req.weights]
        bench = req.benchmark.strip().upper()
        all_syms = list(dict.fromkeys([*norm_syms, bench]))
        closes = await self._load_daily_closes(all_syms, req.start_date, end, deadline)
        payload = compute_portfolio_backtest(
            weights=req.weights,
            closes_by_symbol=closes,
            initial_amount_usd=req.initial_amount_usd,
            benchmark=bench,
            risk_free_rate_pct=req.risk_free_rate_pct,
        )
        return PortfolioBacktestData.model_validate(payload)

    async def _factor_attribution(self, request: BaseModel, deadline: float) -> BaseModel:
        req = cast(FactorAttributionInput, request)
        sym = req.symbol.strip().upper()
        end = req.as_of or datetime.now(UTC).date()
        start = end - timedelta(days=int(req.lookback_days * 1.65) + 15)
        all_syms = list(dict.fromkeys([sym, *(p[0] for p in FACTOR_PROXIES)]))
        closes = await self._load_daily_closes(all_syms, start, end, deadline, as_of=req.as_of)
        payload = compute_factor_attribution(
            symbol=sym,
            closes_by_symbol=closes,
            lookback_days=req.lookback_days,
        )
        return FactorAttributionData.model_validate(payload)

    async def _price_returns(self, request: BaseModel, deadline: float) -> BaseModel:
        req = cast(PriceReturnsInput, request)
        end = req.as_of or datetime.now(UTC).date()
        # Data Interface SeriesQuery caps each window at 1,830 days (~5 years).
        start = end - timedelta(days=1829)
        syms = [s.strip().upper() for s in req.symbols]
        closes = await self._load_daily_closes(syms, start, end, deadline, as_of=req.as_of)
        payload = compute_price_returns(
            symbols=syms,
            closes_by_symbol=closes,
            amount_usd=req.amount_usd,
            projection_years=req.projection_years,
        )
        return PriceReturnsData.model_validate(payload)

    async def _price_relationships(self, request: BaseModel, deadline: float) -> BaseModel:
        req = cast(PriceRelationshipsInput, request)
        end = req.as_of or datetime.now(UTC).date()
        start = end - timedelta(days=400)
        syms = [s.strip().upper() for s in req.symbols]
        all_syms = list(dict.fromkeys([*syms, "SPY"]))
        closes = await self._load_daily_closes(all_syms, start, end, deadline, as_of=req.as_of)
        payload = compute_price_relationships(symbols=syms, closes_by_symbol=closes)
        return PriceRelationshipsData.model_validate(payload)

    async def _series_latest(self, request: BaseModel, deadline: float) -> BaseModel:
        req = cast(SeriesLatestInput, request)
        end = req.as_of or datetime.now(UTC).date()
        start = end - timedelta(days=400)
        requested: list[tuple[str, str]] = []
        seen: set[str] = set()
        for raw in req.series_keys:
            asked = raw.strip()
            stored = SERIES_ALIASES.get(asked.upper(), asked)
            if stored not in seen:
                seen.add(stored)
                requested.append((asked, stored))
        rows_by_key: dict[str, list[tuple[date, float, str | None, str | None, str | None]]] = {
            stored: [] for _, stored in requested
        }
        for _, stored in requested:
            result = await self._gateway.get_series(
                SeriesQuery(
                    series_keys=(stored,),
                    start_date=start,
                    end_date=end,
                    as_of=req.as_of,
                    limit=500,
                ),
                deadline_seconds=deadline,
            )
            for obs in result.rows:
                if obs.value is None or obs.observed_on is None:
                    continue
                rows_by_key[stored].append(
                    (obs.observed_on, float(obs.value), obs.unit, obs.kind, obs.provider)
                )
        payload = compute_series_latest(
            requested_keys=requested,
            rows_by_key=rows_by_key,
            observations=req.observations,
        )
        return SeriesLatestData.model_validate(payload)


def _panel_query(request: PanelInput) -> PanelQuery:
    payload = request.model_dump(exclude={"columns", "view"})
    payload["columns"] = tuple(
        PanelColumn.model_validate(column.model_dump()) for column in request.columns
    )
    return PanelQuery.model_validate(payload)


def _conditional_query(request: ConditionalReturnsInput) -> ConditionalReturnsQuery:
    payload = request.model_dump(exclude={"conditions", "view"})
    payload["conditions"] = tuple(
        Condition.model_validate(condition.model_dump()) for condition in request.conditions
    )
    return ConditionalReturnsQuery.model_validate(payload)


def _clean(data: BaseModel, request: BaseModel) -> BaseModel:
    """Reshape a raw result into its clean view; values are copied, never computed."""
    if isinstance(data, CatalogData):
        return clean_catalog(data, cast(CatalogInput, request).limit)
    if isinstance(data, SeriesResult):
        return clean_series(data)
    if isinstance(data, DerivedResult):
        return clean_derived(data)
    if isinstance(data, PanelResult):
        return clean_panel(data)
    if isinstance(data, ConditionalReturnsResult):
        return clean_conditional_returns(data)
    raise ToolInputError("This tool has no clean view; use view='raw'.") from None


def _warnings(data: BaseModel) -> tuple[str, ...]:
    warnings: list[str] = []
    truncated = getattr(data, "truncated", False)
    if truncated:
        warnings.append("Result is truncated; narrow the date range or filters.")
    availability = getattr(data, "availability", None)
    if availability is not None:
        if availability.hindsight_only:
            warnings.append("Result uses ex_post availability and is hindsight-only.")
        warnings.extend(availability.warnings)
        if availability.uncovered:
            warnings.append("Some rows are outside covered availability policies.")
    return tuple(dict.fromkeys(warnings))
