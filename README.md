# Uzzal X Cheats 🔐

একটা **subscription-gated link vault**। মালিক (আপনি) admin panel থেকে link save করেন।
যে কেউ link নিতে চাইলে আগে আপনার YouTube channel-এ **subscribe করার screenshot** upload করবে —
Google AI Studio-র **Gemini API** সেই screenshot দেখে confirm করবে (YouTube screenshot? subscribed state?
channel match? confidence?)। পাস করলে links unlock, না করলে reason সহ fail।

- **Backend:** Python + Flask (Vercel-এ zero-config Python runtime, root `app.py`)
- **Frontend:** vanilla HTML/CSS/JS + **three.js 3D scene** (CDN থেকে, কোনো build step নেই)
- **AI check:** Gemini REST API (`generateContent`, structured JSON output)
- **Storage:** Upstash Redis REST (Vercel-এ persistent) অথবা local JSON file (dev)

---

## 1) Folder structure

```
Website/
├─ app.py                  # Flask app — সব API + static serving (Vercel entrypoint)
├─ requirements.txt        # flask, python-dotenv
├─ vercel.json             # maxDuration + security headers + CSP
├─ .python-version         # 3.12
├─ .env.example            # env variable template — copy to .env
├─ .vercelignore
├─ data/links.json         # local dev-এর sample store (admin panel থেকে edit হবে)
├─ public/                 # static frontend (Vercel CDN serve করে)
│  ├─ index.html           # landing + verify + vault
│  ├─ admin.html           # owner panel
│  ├─ favicon.ico          # 16/32/48 channel logo (Uzzal X Cheats emblem)
│  ├─ favicon-32.png
│  ├─ apple-touch-icon.png
│  ├─ icon-192.png · icon-512.png · site.webmanifest   # PWA icon + manifest
│  ├─ img/logo.png · logo-256.png                      # header + channel card logo
│  ├─ css/style.css
│  └─ js/
│     ├─ scene.js          # three.js 3D backdrop (crystal core, rings, nodes, particles)
│     ├─ app.js            # visitor flow: upload → compress → verify → unlock → render
│     └─ admin.js          # owner flow: token login → add/edit/delete links
└─ tests/test_app.py       # ৩৫টি in-process smoke test (fake Gemini verdict)
```

---

## 2) Local setup (Windows PowerShell)

```powershell
cd "C:\Users\Uzzal C. Ray\Desktop\Website"

# venv (একবারই)
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1

# dependencies
pip install -r requirements.txt

# env file
Copy-Item .env.example .env
notepad .env      # নিচের ভ্যালুগুলো বসান

# run
python app.py     # → http://127.0.0.1:5000  , admin → http://127.0.0.1:5000/admin
```

`.env`-এ অবশ্যই বসাতে হবে (minimum):

| Variable | কী |
|---|---|
| `GEMINI_API_KEY` | Google AI Studio key — নিচে ধাপ ৩ |
| `CHANNEL_NAME` | আপনার YouTube channel-এর নাম (screenshot-এ এই নামটাই খুঁজবে) — default `Uzzal X Cheats` |
| `CHANNEL_HANDLE` | `@uzzalxcheats` (default-ই এটাই locked) |
| `CHANNEL_URL` | `https://www.youtube.com/@uzzalxcheats` (default) |
| `ADMIN_TOKEN` | admin panel-এর password (লম্বা random string) |
| `SECRET_KEY` | unlock cookie sign করার key (লম্বা random string) |

Random secret বানানোর এক লাইন:

```powershell
py -c "import secrets; print(secrets.token_urlsafe(48))"
```

---

## 3) Google AI Studio (Gemini) API key

1. যান → <https://aistudio.google.com/apikey>
2. **Create API key** → key copy করুন
3. `.env` (local) বা Vercel → Environment Variables-এ `GEMINI_API_KEY` = key বসান
4. (Optional) model বদলাতে: `GEMINI_MODEL` — default `gemini-helium` (Gemini 4 flash-class, vision)।
   অন্য option: `gemini-4-neon`, `gemini-3.5-flash-lite`।

API call হয় এখানে: `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`
header `x-goog-api-key`, body-তে screenshot (`inlineData`) + strict system instruction +
`responseSchema` — তাই model সবসময় JSON-ই ফেরত দেয়:
`{is_youtube_screenshot, subscribed, channel_matched, confidence, visible_channel, evidence, reason}`।

> AI Studio-র free tier-এ per-minute/per-day limit আছে। বেশি ভিজিটর এলে billing enable করতে হবে।

---

## 4) Admin panel দিয়ে link manage

- Local: `http://127.0.0.1:5000/admin` (বা `/admin.html`)
- Deployed: `https://<your-project>.vercel.app/admin`

`ADMIN_TOKEN` দিয়ে Connect → link add / edit / delete। URL অবশ্যই `http://` বা `https://` দিয়ে শুরু হবে
(না দিলে panel নিজেই `https://` যোগ করে)। Sample link দুটো Delete করে আপনার আসল link বসান।

### Short link (share করার জন্য)

প্রতিটা link save করলে তার একটা **short link** তৈরি হয়: `https://<your-project>.vercel.app/s/<6-char-code>`
(যেমন `/s/pneypx` — `0/o/1/l/i` বাদ দিয়ে বানানো, তাই ভুল পড়ার ভুল কম)। Panel-এর Saved links লিস্টে প্রতিটার নিচে
short link আর **Copy** বাটন থাকে; add করার পর note-এও short link দেখায়।

Flow:
1. কেউ short link-এ click করে (Telegram/WhatsApp/anywhere থেকে share করা)।
2. **আগে unlock করা না থাকলে** → gate page খোলে (`/?s=<code>`) — উপরে notice: "A shared link is waiting…" —
   subscribe screenshot দিয়ে verify করে।
3. Verify পাস হলে → আবার `/s/<code>`-এ ফেরত → server visitor-কে আসল URL-এ **302 redirect** করে।
4. যার unlock cookie আছে (ইতিমধ্যে verify করা) → short link click করলেই **সাথে সাথে** আসল URL-এ redirect।
5. ভুল/ডিলিট হওয়া code → "Link not found" page। কোনো অবস্থাতেই cookie ছাড়া আসল URL leak হয় না
   (`/s/<code>` কখনো target URL response-এ দেখায় না, শুধু redirect করে)।

URL নিজে থেকে ডোমেইন বোঝে (`request.host_url`) — আলাদা কিছু config লাগে না। চাইলে `PUBLIC_BASE_URL`
env দিয়ে short URL-এর base ঠিক করা যায় (যেমন custom domain: `https://links.example.com`)।

---

## 5) Vercel-এ deploy

### Option A — Git (recommended)

1. এই folder-টা একটা GitHub repo-তে push করুন (`.venv/`, `.env` `.gitignore`-এ already আছে)
2. Vercel → **Add New… → Project** → repo import করুন
3. Framework Preset: auto-detect হবে (Flask) — Build Command / Output Directory কিছু দিতে হবে না
4. **Environment Variables**-এ সব বসান (production + preview):

   ```
   GEMINI_API_KEY=...
   CHANNEL_NAME=Uzzal X Cheats
   CHANNEL_HANDLE=@uzzalxcheats
   CHANNEL_URL=https://www.youtube.com/@uzzalxcheats
   ADMIN_TOKEN=...
   SECRET_KEY=...
   MIN_CONFIDENCE=70
   SESSION_HOURS=24
   ```
5. Deploy চাপুন। যেহেতু Vercel zero-config Flask (root `app.py`) support করে, `public/` static CDN থেকে যাবে
   আর বাকি সব route (`/api/*`, `/admin`) Flask function-এ যাবে। Verified visitor cookie `HttpOnly; Secure; SameSite=Lax`.

### Option B — Vercel CLI

```powershell
npm i -g vercel
vercel login
vercel            # preview deploy
vercel --prod     # production
```

### Storage: Vercel-এ link টিকে থাকতে হলে **Upstash Redis** লাগবে

Vercel-এর function-এর disk ephemeral — `/tmp` cold start-এ মুছে যায়। তাই:

1. Vercel Dashboard → আপনার project → **Storage** (Marketplace) → **Upstash for Redis** → free plan → Connect
2. Connect করলেই env auto-add হয়: `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`
   (পুরোনো `KV_REST_API_URL` / `KV_REST_API_TOKEN` নামও কোড accept করে)
3. Redeploy করুন

এরপর admin panel-এর pill-এ **`storage: upstash · persistent storage`** দেখাবে। Upstash না থাকলে
Vercel-এ pill warning দেখাবে (`ephemeral`) — তখন link গুলো `/tmp`-এ থাকবে, cold start-এ হারাবে।

`DEFAULT_LINKS_JSON` env দিয়ে seed করা যায় (store খালি থাকলে প্রথমবার এগুলোই দেখাবে):

```
DEFAULT_LINKS_JSON=[{"title":"My link","url":"https://example.com","description":"","tag":"general"}]
```

---

## 6) Verification flow (কীভাবে কাজ করে)

```
Visitor → screenshot upload (browser-এ auto-compress: max 1400px JPEG q0.9, ~<1.5 MB)
   → POST /api/verify (multipart "screenshot")
       • rate limit: 8 attempt / 10 min / IP
       • magic bytes check: JPEG / PNG / WebP only, max 4 MB
       • Gemini generateContent → structured verdict
       • pass = youtube_ui && subscribed && (channel_matched || match-check off) && confidence >= MIN_CONFIDENCE
   → pass: HMAC-signed cookie "vault_pass" (HttpOnly, Secure, SameSite=Lax, SESSION_HOURS)
   → GET /api/links → link list
```

- **অন্য channel-এর screenshot চলবে না:** target locked `@uzzalxcheats`-এ (`REQUIRE_CHANNEL_MATCH=1`)। Screenshot-এ অন্য কোনো `@handle` দেখা গেলে server নিজেই `channel_matched=false` করে দেয় (Gemini ভুল করলেও), আর prompt-এও স্পষ্ট বলা আছে অন্য channel-এর "Subscribed" বাটন গ্রহণযোগ্য না।
- **Fail হলে** visitor দেখে: কোন check পাস/ফেল, AI confidence, AI-র দেওয়া evidence, আর কী করতে হবে।
- **Cookie expire** হলে আবার verify করতে হবে। "Lock again" চাপলে cookie clear হয়।
- **Admin API**: `GET/POST /api/admin/links`, `PUT/DELETE /api/admin/links/<id>`, header `X-Admin-Token`
  (বা `Authorization: Bearer <token>`), wrong token → 20 fail / 10 min / IP পর 429।

### Env variables — full list

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | — | **required** AI Studio key |
| `GEMINI_MODEL` | `gemini-helium` | vision-capable Gemini model |
| `CHANNEL_NAME` | `Uzzal X Cheats` | channel name visitors must be subscribed to |
| `CHANNEL_HANDLE` | `@uzzalxcheats` | `@handle` (shown in UI, checked in prompt, enforced on `visible_channel`) |
| `CHANNEL_URL` | `https://www.youtube.com/@uzzalxcheats` | Subscribe button target |
| `MIN_CONFIDENCE` | `70` | 0–100, minimum AI confidence to pass |
| `REQUIRE_CHANNEL_MATCH` | `1` | `0` দিলে যেকোনো channel-এর subscribed screenshot চলবে |
| `SESSION_HOURS` | `24` | unlock কত ঘণ্টা থাকবে |
| `SECRET_KEY` | — | **Vercel-এ required**, cookie HMAC key |
| `ADMIN_TOKEN` | — | **required**, admin panel password |
| `SITE_NAME` | `Uzzal X Cheats` | UI-তে দেখানো নাম |
| `UPSTASH_REDIS_REST_URL/TOKEN` | — | persistent store (Vercel) |
| `KV_REST_API_URL/TOKEN` | — | পুরোনো Vercel KV নাম (fallback) |
| `LINKS_FILE` | `data/links.json` | local file store path |
| `DEFAULT_LINKS_JSON` | — | store খালি থাকলে seed list |
| `COOKIE_SECURE` | auto | `1` দিলে cookie-তে Secure force |
| `PUBLIC_BASE_URL` | request host | short link-এর base (যেমন `https://links.example.com`) |

### API quick reference

| Method | Path | Auth | Response |
|---|---|---|---|
| GET | `/api/config` | — | public config (channel, limits, ai/storage status) |
| GET | `/api/session` | cookie | `{verified, expires_at}` |
| POST | `/api/session/clear` | — | clears unlock cookie |
| POST | `/api/verify` | — | multipart `screenshot` → verdict JSON অথবা error |
| GET | `/api/links` | unlock cookie | `{links[], count, expires_at}` — প্রতিটা link-এ `slug`, `short_path`, `short_url` |
| GET | `/api/admin/links` | `X-Admin-Token` | all links (short URL সহ) |
| POST | `/api/admin/links` | `X-Admin-Token` | `{title, url, description?, tag?}` → 201, নতুন `slug` + `short_url` সহ |
| PUT | `/api/admin/links/<id>` | `X-Admin-Token` | partial update |
| DELETE | `/api/admin/links/<id>` | `X-Admin-Token` | delete |
| GET | `/s/<slug>` | unlock cookie (redirect-এর জন্য) | verified → 302 target URL; না হলে 302 `/?s=<slug>`; অজানা code → 404 page |
| GET | `/api/health` | — | `{ok, time}` |

---

## 7) Limits & notes (জেনে রাখুন)

- **Vercel request body limit ~4.5 MB** — browser screenshot upload-এর আগে compress করে, তাই সাধারণত সমস্যা হয় না।
- **Rate limit in-memory** — serverless-এ instance-প্রতি; atomic না, কিন্তু casual abuse ঠেকায়।
- Screenshot Gemini-তে যায়, এই server-এ **store হয় না** (শুধু verdict + reason save হয় না কোথাও)।
- AI verdict 100% নিখুঁত না — গুরুত্বপূর্ণ হলো screenshot-এ channel-এর নাম + subscribed button স্পষ্ট থাকা।
- Gemini API key server-side env-এ থাকে, browser-এ কখনো যায় না।
- `tests/test_app.py` চালাতে (real Gemini key লাগে না, verdict stub করা):

```powershell
.\.venv\Scripts\python.exe tests\test_app.py
```

---

## 8) Troubleshooting

| সমস্যা | কারণ / fix |
|---|---|
| Panel-এ "The AI verifier is not switched on" | `GEMINI_API_KEY` set করা হয়নি / redeploy করা হয়নি |
| Verify-এ `ai_unavailable` (502) | key ভুল, model name ভুল, quota শেষ, বা Gemini down — Vercel → Logs দেখুন |
| Vercel-এ "storage: ephemeral" | Upstash Redis connect করুন (Marketplace) |
| Verify-এর পরও `/api/links` 401 | Cookie block হচ্ছে (third-party/blocked cookies) বা `SECRET_KEY` বদলেছে |
| Screenshot সবসময় fail | `CHANNEL_NAME`/`CHANNEL_HANDLE` ঠিক আছে কিনা; screenshot-এ channel নাম আর "Subscribed" state দেখা যাচ্ছে কিনা |
| Local-এ port 5000 busy | `$env:PORT="5001"; python app.py` |
