# Free-Tier Production Deployment Guide — Twiggy Genie

Zero-cost deployment stack:
- **Database**: Neon Free PostgreSQL
- **Backend + ML + MCP + Voice**: Render Free (`512 MB RAM`, single worker) *or* Hugging Face Spaces Free (`16 GB RAM`, port `7860`)
- **Frontend**: Vercel Free (Next.js 15)

The backend Docker image bakes both trained CPU-only scikit-learn artifacts (`injection_clf.joblib` + `nlu_bundle.joblib`, `~3 MB` total) at build time, runs `--workers 1` to stay well inside `512 MB RAM`, and automatically seeds all 120 official restaurants & 3,000 dishes on first boot when `AUTO_SEED_IF_EMPTY=true`.

---

## 1. Neon Free PostgreSQL

1. Create a free project at https://neon.tech.
2. Copy the PostgreSQL connection string from the dashboard.
3. Convert the URL scheme for async SQLAlchemy (`asyncpg`) and SSL:
   ```text
   postgresql+asyncpg://<USER>:<PASSWORD>@<HOST>/<DB>?ssl=require
   ```
   *(Replace `sslmode=require` with `ssl=require` and drop `channel_binding=require` if present.)*

---

## 2. Backend Deployment

### Option A: Render Free (`render.yaml`)
1. Push the repository to GitHub (never commit `.env`).
2. In Render, click **New → Blueprint** and select this repository. Render automatically picks up `render.yaml`.
3. Fill in the `sync: false` secrets:
   - `DATABASE_URL`: your Neon `postgresql+asyncpg://...` URL
   - `JWT_SECRET_KEY`: random 32+ byte secret (`python -c "import secrets; print(secrets.token_urlsafe(48))"`)
   - `CORS_ORIGINS`: your Vercel frontend URL (e.g., `https://twiggy-genie.vercel.app`)
   - `GROQ_API_KEY`: Groq API key (fallback LLM & Whisper STT fallback)
   - `DEEPGRAM_API_KEY`: Deepgram API key (primary STT `nova-3` → `nova-2`)
   - `ELEVENLABS_API_KEY`: ElevenLabs API key (primary TTS)
   - `ELEVENLABS_VOICE_ID`: ElevenLabs voice ID
4. Confirm defaults: `APP_ENV=production`, `AUTO_INIT_DB=true`, `AUTO_SEED_IF_EMPTY=true`, `EDGE_TTS_VOICE=hi-IN-SwaraNeural`.
5. Deploy and note the Render URL (e.g., `https://twiggy-genie-backend.onrender.com`).

### Option B: Hugging Face Spaces Free (16 GB RAM alternative)
1. Create a new Space at https://huggingface.co/spaces with SDK **Docker** (Blank).
2. Point it to this repo (or push the repo) with `backend/Dockerfile` at the root or via a thin root `Dockerfile` copying/running the same build steps.
3. In **Settings → Variables and secrets**, set:
   - `PORT=7860`
   - `APP_ENV=production`
   - `AUTO_INIT_DB=true`
   - `AUTO_SEED_IF_EMPTY=true`
   - `DATABASE_URL`, `JWT_SECRET_KEY`, `CORS_ORIGINS`, `GROQ_API_KEY`, `DEEPGRAM_API_KEY`, `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID`
   - `EDGE_TTS_VOICE=hi-IN-SwaraNeural`

---

## 3. Vercel Free Frontend

1. Import the GitHub repo at https://vercel.com/new.
2. Set **Root Directory** to `frontend`.
3. Add Environment Variable:
   - `NEXT_PUBLIC_API_URL=https://<YOUR_BACKEND_URL>` *(no trailing slash)*
4. Deploy. Once live, copy the Vercel domain and add it to `CORS_ORIGINS` on Render/HF Spaces (then redeploy the backend if needed).

---

### Optional: Render Free Keep-Alive Ping
Render Free spins down after 15 minutes of inactivity. Point a free monitor (e.g., cron-job.org or UptimeRobot) at `GET https://<YOUR_BACKEND_URL>/health` every 10 minutes to keep the server and Neon connection warm.

---

## 4. Post-Deploy Smoke Verification

Replace `BACKEND` with your deployed backend URL:

```bash
# 1. Health & auto-seeded catalog counts (expect restaurants: 120, dishes: 3000, ml_ready: true)
curl -s https://BACKEND/health

# 2. Live trained ML status & real validation metrics
curl -s https://BACKEND/api/ml/status

# 3. Issue an isolated eval token and test MCP Streamable HTTP tools/list
TOKEN=$(curl -s -X POST https://BACKEND/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"city":"Bengaluru","diet":"jain","allergens":["peanuts"],"budget":500}' \
  | python -c "import sys,json; print(json.load(sys.stdin)['token'])")

curl -s -X POST https://BACKEND/mcp \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```

### Live Voice Check
1. Open the Vercel URL in Chrome/Edge with speakers/headphones connected.
2. Create or select a persona, click **Live Voice**, and say:
   - `"बताओ खाने में क्या क्या है?"` (expect Roman Hinglish category question with 0 Groq calls)
   - `"breakfast"` → `"healthy"` → `"mild"` (expect 3 safe diverse options highlighted on the 3D map)
   - `"pehle wala kar do"` (expect inline confirmation card, no premature order placement)
   - `"haan confirm kar do"` (expect order placed + live tracking stream)
