"""Data Plane replies and tool envelopes are validated before they reach a client."""

from __future__ import annotations

import httpx
import pytest

from stram_quant_mcp import errors
from stram_quant_mcp.http_backend import HttpDataBackend
from stram_quant_mcp.tool_registry import TOOLS_BY_NAME
from tests.support.fake_data_plane import FakeDataPlane

LEAK = "/internal/lake/path"


def _reply(plane: FakeDataPlane, path: str, content: bytes) -> None:
    plane.script(lambda r: httpx.Response(200, content=content) if r.url.path == path else None)


@pytest.mark.asyncio
async def test_a_reply_that_drifted_from_the_contract_is_a_named_non_retryable_failure(
    backend: HttpDataBackend, data_plane: FakeDataPlane
) -> None:
    _reply(data_plane, "/v1/catalog", b'[{"dataset": "market_bar", "unexpected": 1}]')

    with pytest.raises(errors.ToolUpstreamError) as raised:
        await backend.call("quant_list_series", {"limit": 1}, "req-1", 5.0)

    assert raised.value.retryable is False
    assert "reviewed contract" in raised.value.reason
    assert "incompatible version" in raised.value.reason


@pytest.mark.asyncio
async def test_a_non_json_reply_is_rejected_without_echoing_it(
    backend: HttpDataBackend, data_plane: FakeDataPlane
) -> None:
    _reply(data_plane, "/v1/freshness", f"<html>{LEAK}</html>".encode())

    with pytest.raises(errors.ToolUpstreamError) as raised:
        await backend.call("quant_get_freshness", {}, "req-1", 5.0)

    assert LEAK not in raised.value.caller_text


@pytest.mark.asyncio
async def test_latest_quotes_rejects_reordered_data_plane_rows(
    backend: HttpDataBackend, data_plane: FakeDataPlane
) -> None:
    data_plane.script(
        lambda request: (
            data_plane.quote_response(("AAPL", "SPY"))
            if request.url.path == "/v1/market/quotes"
            else None
        )
    )

    with pytest.raises(errors.ToolUpstreamError) as raised:
        await backend.call("quant_get_latest_quotes", {"symbols": ["SPY", "AAPL"]}, "req-1", 5.0)

    assert "requested order" in raised.value.reason


@pytest.mark.asyncio
async def test_ratios_reject_reordered_data_plane_companies(
    backend: HttpDataBackend, data_plane: FakeDataPlane
) -> None:
    data_plane.script(
        lambda request: (
            data_plane.ratios_response(("MSFT", "AAPL"))
            if request.url.path == "/v1/fundamentals/ratios"
            else None
        )
    )

    with pytest.raises(errors.ToolUpstreamError) as raised:
        await backend.call(
            "quant_get_fundamental_ratios", {"symbols": ["AAPL", "MSFT"]}, "req-1", 5.0
        )

    assert "requested order" in raised.value.reason


@pytest.mark.asyncio
async def test_unknown_tools_and_extra_arguments_never_reach_the_data_plane(
    backend: HttpDataBackend, data_plane: FakeDataPlane
) -> None:
    before = len(data_plane.requests)

    with pytest.raises(errors.ToolInputError):
        await backend.call("quant_drop_everything", {}, "req-1", 5.0)
    with pytest.raises(errors.ToolInputError) as raised:
        await backend.call("quant_list_series", {"limit": 1, "sql": "select 1"}, "req-1", 5.0)

    assert "sql" in raised.value.reason
    assert len(data_plane.requests) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", sorted(TOOLS_BY_NAME))
async def test_every_successful_envelope_round_trips_its_declared_output_model(
    backend: HttpDataBackend, tool: str
) -> None:
    examples: dict[str, dict[str, object]] = {
        "quant_list_indicator_subjects": {"indicator_id": "treasury_10y_minus_2y"},
        "quant_get_series": {
            "series_keys": ["SPY"],
            "kinds": ["market_bar"],
            "start_date": "2026-10-01",
            "end_date": "2026-10-02",
        },
        "quant_get_derived": {
            "indicator_id": "treasury_10y_minus_2y",
            "start_date": "2026-10-01",
            "end_date": "2026-10-01",
        },
        "quant_get_aligned_panel": {
            "start_date": "2026-10-01",
            "end_date": "2026-10-02",
            "columns": [{"name": "spy", "series_key": "SPY"}],
        },
        "quant_get_conditional_returns": {
            "target_symbol": "SPY",
            "conditions": [{"series_key": "UST_10YEAR", "operator": "gt", "threshold": 0.0}],
            "start_date": "2026-10-01",
            "end_date": "2026-10-02",
            "horizons": [1],
        },
        "quant_get_latest_quotes": {"symbols": ["SPY"]},
        "quant_get_fundamentals": {"symbols": ["AAPL"]},
        "quant_get_fundamental_ratios": {"symbols": ["AAPL", "SPY"]},
        "quant_dcf_sensitivity": {
            "symbol": "AAPL",
            "free_cash_flow_usd": 100_000_000_000,
            "market_cap_usd": 3_000_000_000_000,
        },
        "quant_scenario_sensitivity": {
            "model": "weighted_revenue_shock",
            "entities": [{"symbol": "CHD", "exposure_pct": 23.0}],
            "shocks": [-10, -20],
        },
        "quant_portfolio_backtest": {
            "weights": {"SPY": 1.0},
            "start_date": "2026-10-01",
            "end_date": "2026-10-02",
        },
        "quant_factor_attribution": {"symbol": "SPY", "lookback_days": 30},
        "quant_price_returns": {"symbols": ["SPY"], "amount_usd": 10000},
        "quant_price_relationships": {"symbols": ["AAPL", "SPY"]},
        "quant_series_latest": {"series_keys": ["UST_10YEAR"], "observations": 3},
    }
    if tool == "quant_get_lineage":
        derived = await backend.call("quant_get_derived", examples["quant_get_derived"], "seed", 5)
        event_id = derived["data"]["rows"][0]["event_id"]  # type: ignore[index]
        arguments: dict[str, object] = {"event_id": event_id}
    else:
        arguments = examples.get(tool, {})

    payload = await backend.call(tool, arguments, "round-trip", 20.0)

    validated = TOOLS_BY_NAME[tool].output_model.model_validate(payload)
    assert validated.model_dump(mode="json") == payload
