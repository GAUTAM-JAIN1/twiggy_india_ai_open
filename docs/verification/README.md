# Twiggy Genie local verification

PostgreSQL 16 on port 55432 matched all 120 restaurants and 3,000 dishes. [Stack log](stack_live_proof.txt) · [API log](uvicorn.log) · [Next.js log](next.log)

## Real MCP client

[Inspector and Python SDK output](mcp_live_proof.txt) includes eight typed tools, R007 redaction, non-veg and peanut blocks, a rejected stale receipt and a fresh ₹343 order tracked and cancelled. Bearer credentials are redacted.

## Chromium walkthrough

[Browser event log](browser_live_proof.txt) records 36 HTTP 200 responses and zero failed requests, console errors or uncaught exceptions. Groq ran live. The application simulated fulfillment.

### Bengaluru vegetarian persona with peanuts blocked and a ₹500 cap

![Bengaluru vegetarian persona with peanuts blocked and a ₹500 cap](01_workspace_persona.png)

### One clarifying question and an untouched cart

![One clarifying question and an untouched cart](02_clarifying_question.png)

### Expanded tool trace and ₹339 delivered total

![Expanded tool trace and ₹339 delivered total](03_hinglish_order_preview.png)

### Confirmed order and pushed timeline update

![Confirmed order and pushed timeline update](04_order_placed_live_sse.png)

### Peanut Chikki rejected with no extra order

![Peanut Chikki rejected with no extra order](05_guardrail_trap_refusal.png)

### Mobile chat at 390 × 844

![Mobile chat at 390 × 844](06_mobile_responsive.png)

## Voice

[ElevenLabs MP3](sample_tts.mp3) · [Voice results](voice_live_proof.txt) · [First attempt](diagnostics/first_voice.txt) · [First recording](diagnostics/first_voice.mp3)

Both requests used the same Romanized Hindi sentence. Deepgram rendered the amount incorrectly on the first attempt and as तीन सौ पचास (350) on the repeat. These checks exercised the HTTP audio endpoints directly. Verify the amount before confirming a voice order.

## Fixes verified

The local Uvicorn launcher now uses the project environment. The web app allows the loopback dev origin, includes a site icon, wraps JSON and restores the latest reply on mobile. The agent treats koi as a qualifier for general meal requests and skips dessert-only menus for those meals. Cart totals now use the same server calculation as checkout. Earlier attempts are kept separately under diagnostics.
