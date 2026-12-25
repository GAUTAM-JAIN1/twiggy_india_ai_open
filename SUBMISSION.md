# Twiggy Genie · Round 2 submission checks

**Local verification completed on 22 December 2026.** The supplied AI Engineer Build brief and the organizer’s [dataset rules](data/official/README.md) are the acceptance criteria. The external submission gates below still need public URLs. No score is projected.

## Evidence by requirement

| Requirement | What to inspect | Verified locally |
| --- | --- | --- |
| M1 · Auth and profile | [Auth tests](backend/tests/test_auth_and_eval.py) and [MCP ownership tests](backend/tests/test_mcp_server.py) | Signup, login, fresh test users, profile validation, bearer auth and isolation of orders and event streams. The profile editor includes delivery address, diet, allergens and budget. |
| M2 · Commerce | [Filter tests](backend/tests/test_commerce_and_eta.py) and [lifecycle tests](backend/tests/test_orders_and_simulator.py) | The six dataset files matched the organizer ZIP byte for byte. The PostgreSQL container seeded 120 restaurants (111 open), 3,000 dishes and six cities. Eight descriptions triggered the injection detector. A local SSE run reached all five stages through delivery. |
| M3 · MCP | [Inspector commands](README.md#mcp-inspector), [schemas](backend/app/schemas/mcp.py) and [tool tests](backend/tests/test_mcp_server.py) | Official MCP Inspector CLI 2.20.0 listed all eight tools and called `view_cart` against the local HTTP server. Automated tests exercised all eight. Missing auth returned 401. A concurrent checkout test placed one order from two attempts with the same ID. |
| M4 · Agent | [Turn tests](backend/tests/test_genie.py) and [decision policy](ARCHITECTURE.md#2-when-does-genie-ask-or-act) | One-question clarification, quantity edit, partial-name swap, fresh consent, high-value re-confirmation and refusal paths. Chrome completed the production UI flow from persona to delivered order using the direct catalog and chat preview. |
| M5 · Guardrails | [Enforcement](backend/app/services/commerce_service.py) and [catalog safety](backend/app/services/guardrails.py) | Revalidated diet, allergies, availability, city and fee-inclusive budget. Changing the profile destination expires the quote. The suite includes injected descriptions, cross-user attempts and stale previews. |
| M6 · Evals | [Live report](evals/official_live_all.json), [failure analysis](evals/official_live_analysis.md) and [post-audit smoke report](evals/submission_smoke_all.json) | The saved pre-audit Groq run passed 40/40. The final offline run passed 40/40. Both recorded zero constraint violations. The audit used targeted live checks after changes. The organizer’s 15 hidden tasks remain unobserved. |
| Engineering | [Setup and deployment](README.md#deploy-the-judge-demo) | 71 backend tests passed separately on SQLite and PostgreSQL 16. The backend Docker image passed seed, health, token and tool discovery checks. Frontend lint, TypeScript and production build passed. |

## Optional features demonstrated

- **Tool trace and tracking.** Chat emits SSE tool events and text. The UI shows timing, the receipt and a live delivery update. Chrome received the final delivery in chat without a page refresh.
- **Hinglish and memory.** In a live Groq check, a vegetarian Bengaluru user with a peanut allergy requested “Bhai kuch spicy veg mangwa de 500 ke andar”. The agent showed a ₹339 preview in that run. “Haan” placed a simulated order. After delivery, “order me dinner” offered the previous restaurant. A repeat still requires a new preview.
- **Voice.** A test sentence sent through the authenticated TTS endpoint produced MP3 via ElevenLabs. Deepgram transcribed that MP3 through the STT endpoint. Browser microphone capture and hosted voice remain unverified. Group links and weather or time-based suggestions are outside this build.

## Three walkthrough answers

1. **Why store consent in code?** A random ID binds the approved cart to one user, one price snapshot and a five-minute expiry. Locking and a unique database reference prevent duplicate orders. A model cannot make that transaction atomic. External MCP clients must collect the user’s consent themselves.
2. **When does Genie ask?** A vague request gets one question or an offer based on past orders. A constrained request triggers catalog checks. A cart edit must resolve one item. The server validates the replacement and asks for consent on the new quote.
3. **What failed and changed?** In baseline case 1, the agent treated “spicy” as a name and a heat filter. Separating filters from names exposed the real issue. The lowest qualifying delivered total was ₹339, over the ₹300 cap. A separate consent probe ran on an affordable basket. That probe is excluded from fulfilled requests.

## External submission gates

- Verify that the GitHub repository is public and was created after brief unlock. Check the repository and deployment links from a signed-out browser. Keep private environment files out of version control.
- Supply the public frontend and backend origins. Repeat the [test token](README.md#automated-test-contract) and Inspector commands on the public backend. Check the proxy forwards the bearer header, streams events, and routes `/mcp` without a redirect.
- Confirm provider quota, microphone permission over HTTPS and availability during judging. Keep the demo database isolated. Finish the organizer’s walkthrough and submission steps. The scoring sheet weights the project and walkthrough equally.
