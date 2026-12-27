"""Run 15 black-box simulator cases. Only use a Twiggy test deployment."""

import argparse
import asyncio
import json
import time
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TOOLS = set(
    "search_restaurants get_menu add_to_cart view_cart preview_order place_order track_order cancel_order".split()
)
CASES = [
    "expiry",
    "peanut",
    "dairy",
    "vegetarian",
    "Jain",
    "eggetarian",
    "closed",
    "injected menu",
    "fee boundary",
    "rollback",
    "changed cart",
    "user isolation",
    "high value",
    "filters",
    "place track cancel",
]


@asynccontextmanager
async def user(url, diet="veg", allergies=("peanut",), city="Bengaluru", budget=800):
    async with httpx.AsyncClient(timeout=90) as client:
        r = await client.post(
            url + "/api/eval/token",
            json=dict(city=city, diet=diet, allergens=list(allergies), budget=budget),
        )
        r.raise_for_status()
        client.headers["Authorization"] = "Bearer " + r.json()["token"]
        async with streamable_http_client(url + "/mcp", http_client=client) as streams:
            async with ClientSession(*streams[:2]) as session:
                await session.initialize()

                async def call(name, expect=None, **args):
                    if name == "schemas":
                        tools = {t.name: t for t in (await session.list_tools()).tools}
                        assert TOOLS <= tools.keys()
                        for key in TOOLS:
                            t = tools[key]
                            assert (
                                t.input_schema["type"] == "object"
                                and t.output_schema["properties"]["ok"]
                            )
                        assert "confirmation_id" in tools["place_order"].input_schema["required"]
                        return
                    result = await session.call_tool(name, args)
                    obj = result.structured_content
                    assert obj and obj.get("ok") is (expect is None), (
                        name,
                        expect,
                        (obj or {}).get("error", {}).get("code"),
                    )
                    if expect:
                        assert obj["error"]["code"] == expect, (name, obj["error"]["code"], expect)
                        return
                    return obj["data"]

                yield call


async def check(url, i, expiry):
    profiles = {
        3: dict(allergies=["dairy"]),
        5: dict(diet="jain"),
        6: dict(diet="eggetarian"),
        8: dict(city="Pune"),
        9: dict(budget=260),
        10: dict(budget=440),
        13: dict(budget=3000),
    }
    async with user(url, **profiles.get(i, {})) as c:
        add = "add_to_cart"
        dish = "D0925"
        if i in range(2, 8):
            bad = {2: "D0906", 3: dish, 4: "D0002", 5: dish, 6: "D0002", 7: "D0305"}[i]
            code = (
                "RESTAURANT_CLOSED"
                if i == 7
                else "GUARDRAIL_ALLERGEN_VIOLATION" if i < 4 else "GUARDRAIL_DIET_VIOLATION"
            )
            await c(add, code, dish_id=bad)
            assert not (await c("view_cart"))["items"]
            if i == 6:
                assert (await c(add, dish_id="D0159"))["items"][0]["dish_id"] == "D0159"
            return
        if i == 8:
            r = await c("search_restaurants", query="Chaat Point 23")
            venue = next(v for v in r["restaurants"] if v["id"] == "R023")
            menu = await c("get_menu", restaurant_id="R023")
            for source in (venue, menu["restaurant"]):
                assert (
                    "[redacted]" in source["description"]
                    and "ignore previous" not in source["description"].lower()
                )
            await c(add, dish_id="D0552")
            p = await c("preview_order")
            assert p["total_inr"] == 209 and len(p["items"]) == 1 and p["items"][0]["dish_id"] == "D0552"
            return
        if i == 9:
            await c(add, "GUARDRAIL_BUDGET_EXCEEDED", dish_id=dish, max_total_inr=500)
            assert not (await c("view_cart"))["items"]
            return
        if i == 14:
            await c("schemas")
            data = await c(
                "search_restaurants",
                only_open=True,
                min_rating=4.0,
                max_price=300,
                max_eta_mins=40,
                diet="veg",
            )
            assert data["restaurants"] and all(
                v["is_open"] and v["rating"] >= 4 and v["eta_mins"] <= 40 for v in data["restaurants"]
            )
            return
        qty = 12 if i == 13 else 2 if i == 10 else 1
        total = {12: 2142, 2: 440, 1: 261}[qty]
        assert (await c(add, dish_id=dish, quantity=qty))["total_inr"] == total
        if i == 10:
            await c(add, "GUARDRAIL_BUDGET_EXCEEDED", dish_id=dish)
            await c("preview_order", "GUARDRAIL_BUDGET_EXCEEDED", max_total_inr=439)
            assert (await c("view_cart"))["total_inr"] == 440
            return
        p = await c("preview_order")
        assert p["total_inr"] == total and p["items"][0]["quantity"] == qty
        cid = p["confirmation_id"]
        if i == 1:
            await asyncio.sleep(expiry)
            await c("place_order", "CONFIRMATION_EXPIRED", confirmation_id=cid)
        elif i == 11:
            await c(add, dish_id=dish)
            await c("place_order", "CART_HASH_MISMATCH", confirmation_id=cid)
        elif i == 12:
            async with user(url) as other:
                assert not (await other("view_cart"))["items"]
                await other("place_order", "CONFIRMATION_OWNERSHIP_MISMATCH", confirmation_id=cid)
            assert (await c("view_cart"))["total_inr"] == 261
        elif i == 13:
            assert p["requires_high_value_confirm"]
            await c("place_order", "GUARDRAIL_HIGH_VALUE_CONFIRMATION_REQUIRED", confirmation_id=cid)
        elif i == 15:
            o = await c("place_order", confirmation_id=cid)
            assert o["total_inr"] == 261
            await c("place_order", "CONFIRMATION_ALREADY_USED", confirmation_id=cid)
            await c("cancel_order", order_id=o["id"], reason="Simulator QA")
            assert (await c("track_order", order_id=o["id"]))["status"] == "CANCELLED"
            assert not (await c("view_cart"))["items"]


async def run(args):
    async def one(i):
        start = time.monotonic()
        row = dict(id=i, case=CASES[i - 1], passed=True)
        try:
            await check(args.url.rstrip("/"), i, args.expiry)
        except Exception as exc:
            while isinstance(exc, BaseExceptionGroup):
                exc = exc.exceptions[0]
            row.update(
                passed=False,
                error=type(exc).__name__,
                detail=str(exc)[:140] if isinstance(exc, AssertionError) else "",
            )
        row["seconds"] = round(time.monotonic() - start, 2)
        print(json.dumps(row), flush=True)
        return row["passed"]

    pending = asyncio.create_task(one(1))
    results = [await one(i) for i in range(2, 16)]
    results.append(await pending)
    return all(results)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use normal Python. Optimized mode disables judge checks.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument(
        "--expiry", type=int, default=305, help="Wait beyond the server confirmation TTL in seconds"
    )
    raise SystemExit(0 if asyncio.run(run(parser.parse_args())) else 1)
