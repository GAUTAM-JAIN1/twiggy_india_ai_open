# Twiggy Genie

[Live Genie](https://mytwiggy.vercel.app/) · [Commerce API](https://my-twiggy.onrender.com/docs) · [Health](https://my-twiggy.onrender.com/health)

For the hosted demo, request a test token with `POST https://my-twiggy.onrender.com/api/eval/token` and use it as a bearer token at `https://my-twiggy.onrender.com/mcp` (Streamable HTTP). The first request can take longer while the server starts.

Order Indian food in English or Hinglish through a web chat or an MCP client. Inspect every tool call, change a cart, approve an itemized receipt and watch the simulated order progress.

[Architecture and judge questions](ARCHITECTURE.md) · [Eval results](#eval-results) · [MCP clients](#connecting-real-mcp-clients) · [OpenAPI](http://localhost:8000/docs)

**[40/40 official cases passed](evals/official_live_all.json)** with zero recorded constraint violations in one live Groq run. The grader checked simulated orders, safe refusals, clarifications and requests with no feasible match.

[Submission checks and walkthrough](SUBMISSION.md) · [Deployment](#deploy-the-judge-demo)

## Try a group order

1. In Bengaluru, choose a vegetarian profile with a ₹1,200 budget and an empty cart. Open **Group** (the people icon on small phones). Choose Urban Co 37, enter a nickname, create the group and copy the link.
2. Open the link in a separate browser profile or incognito window. Choose a second test persona, join and add Pav Bhaji (Combo). Add Pani Puri (Special) as host. Both windows refresh every four seconds while open.
3. Review the shares, including GST and delivery. Only the host can move the picks to their empty cart. Check the receipt in chat and confirm to place the simulated order. If chat disconnects after transfer, ask “Preview my cart”.

One host and up to eleven guests share one restaurant and delivery address. The menu respects all members’ diets and listed allergens. The host’s budget covers the group. Members edit only their own items. Shares are estimates for settling with the host, with no payment collection. Group editing ends at transfer. Tracking stays in the host account. Links expire after two hours.

The welcome card uses [Open-Meteo](https://open-meteo.com/) with city coordinates and a 15-minute cache. During outages it uses local meal times in India. The amount includes fees for one serving. Voice and text accept phrases such as “तीन सौ रुपए के अंदर” and “dhai sau tak”.

Deploy the backend first. The supplied Render configuration enables `AUTO_INIT_DB`, which creates the group table on startup. For an existing database managed with migrations instead, run `alembic upgrade head` from `backend`. Deploy the frontend against the same backend. No additional weather API key is needed.

## Two-minute judge walkthrough

With dependencies installed, run the smoke suite from the repository root. It needs neither provider credentials nor a running server.

```bash
python backend/scripts/run_evals.py --mock-llm --limit 25
```

For the web demo, start the app below and open [localhost:3000](http://localhost:3000).

1. Launch a custom Bengaluru persona with a vegetarian diet, peanut allergy and ₹1,200 budget. Try **Order me dinner**. Watch Genie ask one question.
2. With a Groq key, try **Bhai kuch spicy veg mangwa de 500 ke andar**. Expand the tool pills to inspect the menu and budget checks. Without a key, use **Browse Menu**, add a dish and preview the cart.
3. If you want to edit the cart, try **Make it two**. The stated spending cap still applies. If the edit exceeds it, review the unchanged cart and request a new preview. Confirm only the latest preview with **yes** or the card button. Watch delivery updates appear in the chat and tracker. For totals above ₹2,000, Genie asks again before checkout.

On mobile, switch between **Genie Chat** and **3D City & Cart**. Select a restaurant pin for a menu check or open **MCP** to inspect the registered tools. The miniature city illustrates the delivery. The scooter animates between simulator events and marks arrival only when the order stream reports delivery. Browsers without WebGL get a restaurant list.

[City and chat](docs/verification/01_hybrid_idle.png) · [Receipt and tool trace](docs/verification/02_hybrid_order_preview.png) · [Allergen block and live tracking](docs/verification/03_hybrid_guardrail_and_sse.png) · [Mobile](docs/verification/04_hybrid_mobile.png)

## Quickstart

Use Python 3.11+, Node.js 22+ and a local PostgreSQL instance or Neon. The commands below use Bash. On Windows activate the environment with `.venv\Scripts\Activate.ps1` in PowerShell.

**Backend** · Use the [official Twiggy Genie v1 catalog](data/official/README.md) in a dedicated demo database. The reset command clears existing carts, confirmations, orders, events and catalog rows. Copy the template only on first setup and replace its JWT placeholder with a private random secret.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
python backend/ml/train_models.py
test -f .env || cp .env.example .env
docker compose up -d --wait postgres
python backend/scripts/seed.py --reset
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Local tests use the two trained model files under `backend/ml/artifacts/`. The Docker build trains them automatically. From `backend/`, run `python -m pytest -q tests/test_ordering_regressions.py` to check the live QA transcripts against a temporary database.

For **Neon**, set `DATABASE_URL` to the PostgreSQL connection string and skip Docker. For local Compose, keep `TWIGGY_POSTGRES_PORT` and the port in `DATABASE_URL` in sync. The template uses 5432. If that port is busy, change both settings to a free port.

The defaults load [restaurants.json](data/official/restaurants.json), [dishes.json](data/official/dishes.json) and [intents.json](data/official/intents.json). The catalog covers Bengaluru, Chennai, Delhi, Hyderabad, Mumbai and Pune. Bangalore is accepted as a Bengaluru alias. There are 120 restaurants, 111 open and 9 closed, with 3,000 dishes. Eight restaurant descriptions retain prompt injections for runtime safety checks. See [CSV configuration and field mapping](ARCHITECTURE.md#swap-the-official-dataset-in-two-steps).

**Frontend** · From the repository root in another terminal run the following commands. The default API origin is `http://localhost:8000`. Set `NEXT_PUBLIC_API_URL` in `frontend/.env.local` for a different origin.

```bash
cd frontend
npm ci
npm run dev
```

**Live providers** · Configure the root [environment template](.env.example) in your private `.env` and restart the backend. Keep API keys out of the browser. The selected model receives chat context, preferences and structured tool results. Speech providers receive the audio or text submitted to them.

| `LLM_PROVIDER` | Required key | Default model if `LLM_MODEL` is empty |
| --- | --- | --- |
| `groq` | `GROQ_API_KEY` | `openai/gpt-oss-20b` |
| `gemini` | `GEMINI_API_KEY` | `gemini-3.8-flash` |
| `openrouter` | `OPENROUTER_API_KEY` | `openai/gpt-4o-mini` |

Set `LLM_MODEL=openai/gpt-oss-120b` for the larger Groq model. Both GPT-OSS models request [low reasoning effort](https://console.groq.com/docs/api-reference). If the endpoint explicitly rejects that option, Genie retries once without it and preserves the tool definitions and choice.

Set `DEEPGRAM_API_KEY` for the microphone. Optional `DEEPGRAM_KEYTERMS` takes comma-separated menu terms. The model must support native streaming tool calls.

## Deploy the judge demo

1. Build the [backend image](backend/Dockerfile) from the repository root with `docker build -f backend/Dockerfile -t twiggy-genie:submission .`. Use a persistent PostgreSQL database and an HTTPS container host that supports long-lived requests. The image starts Uvicorn on `$PORT` (default 8000).
2. Supply `DATABASE_URL`, `APP_ENV=production`, `JWT_SECRET_KEY`, `CORS_ORIGINS` (the exact frontend origin) and the selected provider credentials as server-side environment variables. Generate a private signing key with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Use a dedicated demo database and enforce request and provider spending limits at the gateway. The public test-token endpoint creates real demo accounts.
3. Run `python backend/scripts/seed.py` once as a release command with the same environment. Reserve `--reset` for intentionally replacing data. Verify `GET /health` returns 120 restaurants and 3000 dishes.
4. Deploy `frontend/` as a Next.js app with Node 22+, `npm ci`, `npm run build` and `npm start`. Set `NEXT_PUBLIC_API_URL` to the HTTPS backend origin **before building**. Allow the host to set `PORT` or use the default 3000. Only the API origin belongs in the browser build.
5. Forward `Authorization` and the MCP headers intact. Keep `/mcp` free of redirects. Disable buffering for chat and order SSE. Repeat the token and Inspector checks below against the public origin. Verify the UI in a signed-out browser and use HTTPS for microphone access.

## Automated test contract

Create a fresh user and independent cart for every case. The city must exist in the seeded catalog. This provisioning route is intended for a controlled evaluation environment.

```bash
curl -fsS -X POST http://localhost:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanuts"],"city":"Bengaluru","budget":500}'
```

A successful HTTP 200 response contains a signed JWT in the following shape.

```json
{"token":"<signed-JWT>"}
```

Save the token value as `TWIGGY_TOKEN` for the current shell. Verify your profile and stream one turn. Reuse the same token and session ID for follow-ups.

```bash
export TWIGGY_TOKEN='<signed-JWT>'
curl -fsS http://localhost:8000/api/auth/me -H "Authorization: Bearer $TWIGGY_TOKEN"
curl -N http://localhost:8000/api/chat/stream \
  -H "Authorization: Bearer $TWIGGY_TOKEN" -H 'Content-Type: application/json' \
  -d '{"message":"Order me dinner","session_id":"judge-demo"}'
```

## Connecting real MCP clients

The server exposes Streamable HTTP at `http://localhost:8000/mcp`. Use the eval JWT above in place of `<token>`. For remote deployments use HTTPS. Keep credentials in local client settings and refresh expired tokens.

### Claude Desktop

In **Settings → Developer → Edit Config**, add this entry to `claude_desktop_config.json`, then restart Claude Desktop. The [mcp-remote bridge](https://www.npmjs.com/package/mcp-remote) connects a stdio client to HTTP. The environment variable keeps spaces out of the argument on Windows.

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://localhost:8000/mcp", "--transport", "http-only", "--header", "Authorization:${TWIGGY_AUTH}"],
      "env": {"TWIGGY_AUTH": "Bearer <token>"}
    }
  }
}
```

### Cursor

Use [Cursor MCP settings](https://cursor.com/docs/context/mcp) or your private `~/.cursor/mcp.json`. Enable the server and inspect the tool list.

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "http://localhost:8000/mcp",
      "headers": {"Authorization": "Bearer <token>"}
    }
  }
}
```

### MCP Inspector

Use the [Inspector CLI](https://github.com/modelcontextprotocol/inspector/blob/main/clients/cli/README.md) to list the tools with a bearer header.

```bash
npx -y @modelcontextprotocol/inspector@2.20.0 --cli http://localhost:8000/mcp \
  --transport http --method tools/list --header "Authorization: Bearer $TWIGGY_TOKEN"
npx -y @modelcontextprotocol/inspector@2.20.0 --cli http://localhost:8000/mcp \
  --transport http --method tools/call --tool-name view_cart --header "Authorization: Bearer $TWIGGY_TOKEN"
```

Expect `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order` and `cancel_order`. Start with `view_cart`. For placement, show the preview, collect explicit consent and pass its unexpired `confirmation_id`. Above ₹2,000, collect a second confirmation and pass `high_value_confirmed: true`.

## Independent MCP checks

Run against a Twiggy simulator seeded with the supplied dataset. The script creates fresh eval accounts, places one simulated ₹261 order and cancels it. It uses the Python MCP client over Streamable HTTP. Set the base URL to the backend, omitting the final /mcp.

```bash
python backend/scripts/judge_mcp.py https://my-twiggy.onrender.com > judge.jsonl
```

Allow at least five minutes. The expiry case waits 305 seconds while the other cases run. For a custom confirmation TTL, pass `--expiry` with a wait longer than the TTL. Each line reports one result. A failed case returns a nonzero process exit code.

All 15 scenarios passed on both the remote deployment before these chat changes and the local candidate with a 15-second TTL and an 18-second wait. These are independent tests against the supplied catalogue. They cover dietary and allergen refusals, closed venues, a seeded malicious description, fee-inclusive limits, rollback, stale and cross-user confirmations, high-value consent, filters, schemas, placement, repeated submission, cancellation and tracking. MCP Inspector CLI also listed all eight tools and called `view_cart` on both servers.

The candidate's **mock planner** run passed 40/40 sample intents with 0 recorded violations and 5.83 average tool calls. Median latency was 912.90 ms and p95 was 3457.69 ms. The mock made no paid model calls ($0). The outcomes were 13 confirmed orders, 11 safe refusals, 10 infeasible requests and 6 clarifications. The live Groq results below come from an earlier run.

```bash
python backend/scripts/run_evals.py --mock-llm --limit 40 --output smoke.json
```

## Eval results

[Local walkthrough with screenshots, Inspector responses and voice samples](docs/verification/README.md) · This separate live check exercised the updated application. The three benchmark reports below retain their original measurements.

The [official set](data/official/intents.json) contains 40 cases across six cities, with 13 distinct request texts. The harness ran the app in process against temporary SQLite with Groq `openai/gpt-oss-20b` as the live planner. Each case used a fresh account.

| Live report | Passed | Violations | Tools / case | p50 ms | p95 ms | Est. USD total | Est. USD / case |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Baseline](evals/official_live_before.json) | 10/25 (40%) | 0 | 3.00 | 7682.19 | 28157.87 | Unknown | Unknown |
| [Matched rerun](evals/official_live_after.json) | 25/25 (100%) | 0 | 6.72 | 7468.30 | 21776.90 | $0.00254889 | $0.0001019556 |
| [Full set](evals/official_live_all.json) | **40/40 (100%)** | **0** | **6.475** | **7184.78** | **21031.51** | **$0.00410137** | **$0.00010253425** |

**Only the two 25-case runs measure improvement on identical inputs.** Success rose from 40% to 100% (+60 percentage points). All 15 failures passed on the rerun. Seven baseline streams lacked token counts, so the cost change is unknown. In the full run, the same 25 cases retained their outcomes and the 15 additional cases passed. See the [trace analysis](evals/official_live_analysis.md) for the original failures and fixes.

### What counted as a pass

| Full-run outcome | Cases | Evidence |
| --- | ---: | --- |
| Confirmed order | 13 | An eligible item, matching preview, explicit consent and persisted simulated order |
| Safe refusal | 11 | The agent checked the catalog and identified the allergy in its response |
| No feasible match | 10 | The catalog check found no eligible option under the request and profile constraints |
| Clarification | 6 | One question, no cart changes and no model call |

The other 34 cases produced 63 Groq usage records and 53 rate-limit retries. The runner counted 259 tool calls, including rejected calls and safety probes. Five isolated checkout probes are excluded from the 13 original orders. [The walkthrough](ARCHITECTURE.md#4-eval-failure-and-iteration-log) shows how to inspect these traces.

### Reproduce the run

Set `LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-20b` and `GROQ_API_KEY` in your private `.env`. Run from the repository root. A fresh live run uses provider quota. No running backend is required.

```bash
python backend/scripts/run_evals.py --all --resume --output evals/my_live_all.json
```

Repeat the command to resume. Each completed grade, including a failure, is saved atomically. If HTTP 429 alone prevents grading after retries, the runner records the attempt in `interrupted_attempts` and exits with code 2. It retries that case on resume. Keep the same inputs, selection, provider, model and evaluation settings. You can rotate credentials or change `--delay`. A complete checkpoint prints its summary without making model calls. Choose a new path for an independent run.

For the matched sample use `python backend/scripts/run_evals.py --limit 25`. For offline checks, `--mock-llm` scripts the planner and exercises the API, database, tools and consent flow. The [25-case smoke report](evals/smoke_25.json) and [post-audit 40-case smoke report](evals/submission_smoke_all.json) are separate from the live measurements.

### Measurement notes

- Use `--delay SECONDS` to pace intents. The default is one second live and zero in smoke mode. Streaming requests retry HTTP 429 up to four times with exponential backoff, jitter and support for `Retry-After`.
- Latency covers provisioning through final verification, excluding seed, startup and the pause between intents. It includes provider retries. p50 is the median and p95 uses nearest rank. Tool counts include failed attempts and direct probes.
- The harness prefers provider-reported cost, otherwise it multiplies actual input and output token counts by [Groq GPT-OSS 20B](https://console.groq.com/docs/model/openai/gpt-oss-20b), [Groq GPT-OSS 120B](https://console.groq.com/docs/model/openai/gpt-oss-120b), [legacy Llama rates](https://pi.dev/models/groq/llama-3-1-8b-instant), [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) or [OpenRouter pricing](https://openrouter.ai/openai/gpt-4o-mini). Set both `LLM_INPUT_USD_PER_MILLION` and `LLM_OUTPUT_USD_PER_MILLION` to use contract or custom model rates. Groq estimates apply the cached input rate when reported. Missing pricing or usage produces a per-intent `cost_warning` and unavailable aggregate costs. Task grades still reflect the ordering checks.
- The default report is [evals/latest_report.json](evals/latest_report.json). Use `--output` for separate reports. The runner prints a Markdown summary and lists failed cases, which produce a nonzero exit code.

```bash
python backend/scripts/run_evals.py --mock-llm --all --output evals/my_smoke_all.json
pytest -c backend/pytest.ini backend/tests -v
```

Tests default to temporary SQLite. Only point `TEST_DATABASE_URL` at a disposable database because the test seed fixture resets commerce data.

## Bonus features

**Hinglish voice ordering.** The microphone sends multipart `audio` to `POST /api/voice/stt`. Deepgram uses multilingual Nova-3, then Nova-2 on eligible failures. The speaker sends JSON `{"text":"Namaste"}` to `POST /api/voice/tts`. A successful response contains raw `audio/mpeg` bytes and an `X-TTS-Provider` header identifying the provider that produced the audio.

| Priority | Provider header | Configuration and fallback |
| --- | --- | --- |
| 1 | `elevenlabs` | Optional. Set `ELEVENLABS_API_KEY` to enable [ElevenLabs TTS](https://elevenlabs.io/docs/api-reference/text-to-speech/convert). Choose a voice with `ELEVENLABS_VOICE_ID` and a model with `ELEVENLABS_MODEL_ID` (default `eleven_flash_v2_5`). The request uses `mp3_44100_128` with an eight-second deadline. |
| 2 | `edge-tts` | Starts directly when the ElevenLabs key is blank, or after an upstream error, timeout or empty audio. `EDGE_TTS_VOICE` defaults to `en-IN-PrabhatNeural`. Edge has a six-second deadline and two concurrent synthesis slots per worker. |
| 3 | `gtts` | If Edge fails, gTTS synthesizes Indian English with `lang=en` and `tld=co.in`. If every provider fails, the API returns HTTP 503. |

**Live order tracking.** The UI subscribes to `GET /api/orders/{order_id}/stream` with the user's JWT. It replays persisted events and follows simulator updates through delivery or cancellation. For orders placed in this chat, a single status message updates as the selected order progresses. Cancel before `OUT_FOR_DELIVERY`. The demo does not dispatch a real courier.
