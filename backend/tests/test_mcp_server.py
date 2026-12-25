from __future__ import annotations

import json
from typing import Any

import pytest
from httpx import AsyncClient


def _mcp_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }


def _parse_mcp_body(resp_text: str, content_type: str) -> dict[str, Any]:
    if "text/event-stream" in content_type:
        for line in resp_text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
        raise AssertionError(f"No SSE data payload found in: {resp_text!r}")
    return json.loads(resp_text)


async def _mcp_call(
    client: AsyncClient,
    token: str,
    method: str,
    params: dict[str, Any] | None = None,
    req_id: int = 1,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        payload["params"] = params
    resp = await client.post(
        "/mcp",
        headers=_mcp_headers(token),
        json=payload,
        follow_redirects=False,
    )
    assert resp.status_code == 200, f"Unexpected HTTP {resp.status_code}: {resp.text}"
    return _parse_mcp_body(resp.text, resp.headers.get("content-type", ""))


def _extract_tool_json(rpc_response: dict[str, Any]) -> dict[str, Any]:
    result = rpc_response["result"]
    if "structuredContent" in result and result["structuredContent"] is not None:
        sc = result["structuredContent"]
        if isinstance(sc, dict) and "result" in sc and isinstance(sc["result"], dict):
            return sc["result"]
        if isinstance(sc, dict):
            return sc
    content_items = result.get("content", [])
    text = content_items[0]["text"]
    return json.loads(text)


@pytest.mark.asyncio
async def test_mcp_auth_required_without_redirect(client: AsyncClient) -> None:
    resp_missing = await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        follow_redirects=False,
    )
    assert resp_missing.status_code == 401

    resp_invalid = await client.post(
        "/mcp",
        headers=_mcp_headers("invalid.jwt.token"),
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        follow_redirects=False,
    )
    assert resp_invalid.status_code == 401


@pytest.mark.asyncio
async def test_mcp_all_8_tools_end_to_end(client: AsyncClient) -> None:
    tok = (
        await client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 1000},
        )
    ).json()["token"]

    # Initialize
    init_res = await _mcp_call(
        client,
        tok,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest-client", "version": "1.0"},
        },
        req_id=1,
    )
    assert "result" in init_res

    # List tools -> verify all 8 required tools exist
    list_res = await _mcp_call(client, tok, "tools/list", req_id=2)
    tool_names = {t["name"] for t in list_res["result"]["tools"]}
    expected_tools = {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
    assert expected_tools.issubset(tool_names)
    for tool in list_res["result"]["tools"]:
        assert tool["inputSchema"]["type"] == "object"
        schema = tool["outputSchema"]
        assert schema["required"] == ["ok"]
        properties = schema["properties"]
        assert properties["ok"]["type"] == "boolean"
        for key in ("data", "error"):
            ref = properties[key]["$ref"].split("/")[-1]
            assert schema["$defs"][ref]["properties"]
        if tool["name"] == "preview_order":
            assert "confirmation_id" in schema["$defs"]["OrderPreviewResponse"]["required"]

    # 1. search_restaurants
    sr = _extract_tool_json(
        await _mcp_call(
            client,
            tok,
            "tools/call",
            {"name": "search_restaurants", "arguments": {"only_open": True, "limit": 5}},
            req_id=3,
        )
    )
    assert sr["ok"] is True
    assert sr["data"]["count"] > 0
    rest_id = sr["data"]["restaurants"][0]["id"]

    # 2. get_menu
    menu = _extract_tool_json(
        await _mcp_call(
            client,
            tok,
            "tools/call",
            {"name": "get_menu", "arguments": {"restaurant_id": rest_id, "only_available": True, "diet": "veg"}},
            req_id=4,
        )
    )
    assert menu["ok"] is True
    safe_dish = next(d for d in menu["data"]["dishes"] if "peanuts" not in d["allergens"])

    # 3. add_to_cart
    added = _extract_tool_json(
        await _mcp_call(
            client,
            tok,
            "tools/call",
            {"name": "add_to_cart", "arguments": {"dish_id": safe_dish["id"], "quantity": 1}},
            req_id=5,
        )
    )
    assert added["ok"] is True
    assert added["data"]["restaurant_id"] == rest_id

    # 4. view_cart
    cart = _extract_tool_json(
        await _mcp_call(client, tok, "tools/call", {"name": "view_cart", "arguments": {}}, req_id=6)
    )
    assert cart["ok"] is True
    assert cart["data"]["item_count"] == 1

    # 5. place_order with invalid confirmation_id fails deterministically
    bad_place = _extract_tool_json(
        await _mcp_call(
            client,
            tok,
            "tools/call",
            {"name": "place_order", "arguments": {"confirmation_id": "bad-conf"}},
            req_id=7,
        )
    )
    assert bad_place["ok"] is False
    assert bad_place["error"]["code"] == "INVALID_CONFIRMATION_ID"

    # 6. preview_order -> place_order succeeds
    prev = _extract_tool_json(
        await _mcp_call(client, tok, "tools/call", {"name": "preview_order", "arguments": {}}, req_id=8)
    )
    assert prev["ok"] is True
    for field in ("subtotal_inr", "tax_inr", "delivery_fee_inr", "total_inr"):
        assert cart["data"][field] == prev["data"][field]
    conf_id = prev["data"]["confirmation_id"]

    placed = _extract_tool_json(
        await _mcp_call(
            client,
            tok,
            "tools/call",
            {"name": "place_order", "arguments": {"confirmation_id": conf_id}},
            req_id=9,
        )
    )
    assert placed["ok"] is True
    order_id = placed["data"]["id"]
    assert placed["data"]["status"] == "PLACED"

    # A second client with an identical profile must have no access to these objects.
    other = (await client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 1000},
    )).json()["token"]
    assert other != tok
    for tool, args in [
        ("track_order", {"order_id": order_id}),
        ("cancel_order", {"order_id": order_id}),
        ("place_order", {"confirmation_id": conf_id}),
    ]:
        result = _extract_tool_json(await _mcp_call(
            client, other, "tools/call", {"name": tool, "arguments": args}
        ))
        assert result["ok"] is False and "data" not in result
    assert (await client.get(
        f"/api/orders/{order_id}/stream", headers=_mcp_headers(other)
    )).status_code in (403, 404)

    # 7. track_order
    tracked = _extract_tool_json(
        await _mcp_call(
            client,
            tok,
            "tools/call",
            {"name": "track_order", "arguments": {"order_id": order_id}},
            req_id=10,
        )
    )
    assert tracked["ok"] is True
    assert tracked["data"]["id"] == order_id

    # 8. cancel_order (allowed in PLACED)
    cancelled = _extract_tool_json(
        await _mcp_call(
            client,
            tok,
            "tools/call",
            {"name": "cancel_order", "arguments": {"order_id": order_id, "reason": "MCP test cancel"}},
            req_id=11,
        )
    )
    assert cancelled["ok"] is True
    assert cancelled["data"]["status"] == "CANCELLED"
