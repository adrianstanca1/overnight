# Viralio — real image, video, and chat backend

A mobile-first Viralio interface with a Python backend that creates real images
and videos and answers chat with a language model. The interface is a prototype
of the agent app; the generation, upload, history, credit, chat, account, and
legal-page paths are functional.

This build has no real payments and no legal advice. Legal pages are review
templates, and checkout is deliberately not configured.

## Configuration status

| Area | Status | What is needed next |
|---|---|---|
| Images | Live through Pollinations free tier | A Pollinations API key or another provider for higher quota |
| Video | Local ffmpeg fallback works; the fal key is present but out of credits | Fund the fal account or replace the key |
| Background removal | Live through local rembg U2-Net | Nothing on this deployment |
| Chat | Live through Pollinations | Optional API key for quota |
| Accounts | Local signup/login; the SendGrid key is present but out of credits | Fund SendGrid and add a verified sender in `MAIL_FROM` |
| Checkout | Not configured; no card data is collected | A payment provider secret key, plan price IDs, and a webhook |
| TLS | Not enabled on port 8002 | A domain and a TLS reverse proxy |
| Database | JSON files | Optional SQLite migration for a larger deployment |
| Backups and health | Live through `viralio-ops.sh` and cron | An off-site backup target and monitoring |

Rate limits are per IP: 240 API requests per minute, plus tighter limits for
signup, login, reset, resend, generation, and checkout. Session and guest cookies
are marked `Secure` when the request arrives over HTTPS (or with
`X-Forwarded-Proto: https`); over plain HTTP they stay usable for the prototype.

## Run it

The app is served on port 8002:

- `http://85.190.122.27:8002/` (public address of this machine)
- `http://127.0.0.1:8002/` (local shell)

If the server is not running:

```bash
cd /var/lib/openbot/craft/viralio-app
./backend-supervisor.sh
```

Or run it directly:

```bash
cd /var/lib/openbot/craft/viralio-app
python3 backend.py
```

The supervisor restarts the backend if it exits, appends to `server.log`, and a
`@reboot` cron hook starts it after a reboot. `viralio-ops.sh` adds a daily
backup and a five-minute health check that restarts the service if it is down.

Requirements: Python 3, `ffmpeg`/`ffprobe` on PATH, and outbound HTTPS access to
Pollinations for image/text generation. There are no pip dependencies for the
base app. Background removal uses a local rembg install in `.venv` (present on
this deployment). On a fresh copy, install it with the CLI extra:

```bash
cd /path/to/viralio-app
python3 -m venv .venv
.venv/bin/pip install "rembg[cpu,cli]" onnxruntime
```

The first background-removal run downloads the U2-Net model (about 168 MB) to
`~/.rembg/models/u2net/u2net.onnx`. Without rembg, the tool reports 501 with
install instructions and does not charge credits. Set `VIRALIO_REMBG_BIN` to a
different rembg executable if needed.

The app uses a guest cookie (`viralio_sid`) and stores each browser's credits and
jobs in `data/users/<sid>.json`; generated files go to `data/generated/`.
Accounts and sessions live in `data/accounts.json` and `data/sessions.json`.
These runtime folders are not part of the ZIP.

For a public production deployment, put the app behind a TLS reverse proxy and
use real accounts, billing, backups, and monitoring. The current public URL is
plain HTTP on port 8002.

## What is real

- **All In One pipeline**: text or an uploaded image -> generate an image -> make
  a 5-15 second video from that image -> upscale the video to a 3840 long edge.
  Three real steps, 8 credits, the final MP4 in `data/generated/`, and a full
  refund plus a clear error if any step fails. The job records `pipeline` and
  `pipelineSource` so the UI does not claim a generated base image when an upload
  was used.
- **Image generation** from text through Pollinations, with 9:16, 1:1, and 16:9
  formats and Low/Medium/High quality.
- **Video from an image** through a local ffmpeg Ken Burns zoom (5-15 seconds,
  9:16, 1:1, or 16:9).
- **Clip from an uploaded image or video**: image inputs become a 5-15 second
  zoompan clip; video inputs are trimmed and scaled to the chosen format.
- **Upscale to 4K** with a local ffmpeg Lanczos resize (long edge 3840).
- **Background removal** through a local rembg U2-Net model, returning a
  transparent PNG. Enabled on this deployment by `.venv/bin/rembg`; a fresh copy
  needs the install above.
- **Burned-in subtitle cleanup (limited)**: ffmpeg `delogo` on a fixed area. By
  default it clears the bottom 20% band; `POST /api/generate` accepts
  `regions:[{x,y,width,height}]` for exact input-pixel areas. There is no
  automatic text detection.
- **Chat** through Pollinations text generation, with the reply shown in the UI.
- **Accounts**: local signup and login with a salted PBKDF2 password hash, an
  HttpOnly session cookie, a profile, and an explicit guest-to-account transfer
  of credits and history. New accounts start unverified; signup sends a
  verification link through SendGrid and login is blocked until the link is
  opened. A resend control is available. Password reset sends a one-time link
  to `/reset-password`, updates the password, and revokes that account's
  sessions. The guest flow still works when no account is used.
  Email delivery needs a SendGrid key with credits and a verified sender in
  `MAIL_FROM`; if the mail service is unavailable, signup still creates the
  account and reports `verification_sent: false`, and resend returns a clear
  provider error. There is no real identity proof.
- **Guest credits**: 26 per new browser cookie. Each generation deducts its tool
  cost; a failed generation refunds the credit. `/api/history` and `/api/balance`
  return that browser's or account's jobs and balance.
- **History** stores real file URLs and metadata; image thumbs load from the
  backend, video items open the MP4, and the result card shows the generated file.
- **Tool status**: implemented tools say `Available in Create`; unsupported tools
  say why and disable the use button.

## Accounts and commerce

- **Accounts** are local to this deployment: signup/login with a hashed password,
  a session cookie, a profile, and a transfer action that moves the current
  guest's credits and history into the account. Sessions last 30 days. Signup
  is unverified until the SendGrid link is opened; reset uses a one-time token
  and revokes the account's sessions. Rate limits are now enforced per IP, and
  cookies are marked Secure over HTTPS. Public use still needs TLS, a real
  identity/email provider, and funded email/video providers. The saved SendGrid key is
  authenticated but out of credits, so real emails are paused until the account
  is funded; the flows were tested with injected links.
- **Legal pages** (`/terms`, `/privacy`, `/cookies`) are clearly marked review
  templates with placeholders and a publication checklist. They are not legal
  advice and need lawyer review before publication.
- **Checkout** (`/checkout`) is an adapter seam: `POST /api/checkout/session`
  returns 501 `checkout_not_configured`, creates no session, and collects no card
  data. Choosing a plan in the pricing modal does not charge anything.

## What is not included

- Real AI video uses fal.ai Kling image-to-video when `FAL_API_KEY` is present;
  `/api/health` reports `ai_video: fal`. If the provider is unavailable or out
  of credits, All In One falls back to a local zoom and marks the job
  `fallback: true` with a note; it does not silently claim a model video. The
  saved fal key is authenticated but out of credits, so this deployment currently
  produces the local fallback until the account is funded. Clips from video are
  still trims/scales, not model-generated motion.
- Email delivery uses SendGrid when `SENDGRID_API_KEY` is present; `/api/health`
  reports `email: sendgrid`. The saved key is authenticated but out of credits,
  so verification and reset emails are paused until the account is funded.
  Delivery also needs a verified sender in `MAIL_FROM`.
- No automatic burned-in subtitle detection. Cleanup uses a fixed area, so it can
  blur real picture content inside that area. It is a limited adapter, not an OCR
  or inpainting model.
- Background removal needs the rembg CLI extra (`rembg[cpu,cli]`); without it
  the tool reports 501 and does not charge.
- No real payment processing, checkout, subscriptions, invoices, or legal advice.
  The pricing modal is informational; choosing a plan does not charge or create
  an account.
- No HTTPS/TLS on the public URL, no real database beyond JSON files, no
  off-site backups, no monitoring, and no rate-limit/auth controls beyond the
  guest cookie and local sessions.
- The Explore catalog is decorative marketing content; only the Tools page and
  the Create actions are wired.
- The free Pollinations image tier is limited to roughly one image per 45 seconds
  per IP. The backend retries up to three times using the provider's advertised
  wait, so a generation can take tens of seconds. A production deployment should
  use a Pollinations API key or another image provider.
- No photos, videos, or logos were copied. Media are generated files or CSS
  placeholders. Brand and content remain the property of their owners; publish
  only if you have the rights.

## Files

- `index.html` — app shell, six screens, Create prompt/upload/result card, chat,
  account modal, tool modal, pricing modal, legal/checkout links.
- `styles.css` — dark theme, phone frame, responsive rules, legal/checkout and
  account-modal styles.
- `app.js` — routing, real generate/chat flows, uploads, history, credits,
  accounts, tool modal, and status.
- `backend.py` — stdlib server, guest and account credits, Pollinations calls,
  ffmpeg processing, fal.ai video, SendGrid mail, verification/reset tokens,
  history, sessions, and static routes.
- `backend-supervisor.sh` — restart loop for the backend; included in the ZIP.
- `terms.html`, `privacy.html`, `cookies.html` — legal review templates.
- `checkout.html`, `checkout.js`, `checkout-page.js` — checkout adapter page and
  not-configured flow.
- `reset.html` — password-reset page reached from the emailed link.
- `README.md` — this file.
- `server.log` — runtime log (not part of the ZIP).
- `data/` — guest users, accounts, sessions, generated files, and temp files
  (not part of the ZIP).

## Backend API

`backend.py` serves the app and these JSON endpoints. CORS is allowed only for
the origins listed in `backend.py`; HEAD is supported; security headers are set
on every response.

| Endpoint | Request | Response |
| --- | --- | --- |
| `GET /api/health` | none | `status: ok`, `demo: false`, provider names, `ai_video` state, time |
| `GET /api/tools` | none | eight tool records with `implemented`, `reason`, credits |
| `GET /api/history` | guest or account cookie | this browser's or account's jobs, newest first, plus credits |
| `GET /api/balance` | guest or account cookie | credit balance |
| `GET /api/me` | session cookie | signed-in account or guest profile with credits and history |
| `POST /api/signup` | `{email, password}` | creates an unverified account, transfers guest credits, sends a verification link; returns `verification_sent` and does not set a session |
| `POST /api/login` | `{email, password}` | verifies the password and sets a session; 403 `email_not_verified` until the account is verified |
| `GET /api/verify/<token>` | token | confirms a single-use 24-hour verification token and returns a HTML page |
| `POST /api/resend-verification` | `{email}` | sends a new verification link; 200 `sent`, 429 cooldown, 502 provider error |
| `POST /api/forgot-password` | `{email}` | always 200 with a generic message and `sent`; creates a one-hour reset token |
| `POST /api/reset-password` | `{token, password}` | updates the password, revokes that account's sessions, 200; 400 invalid/expired token |
| `POST /api/logout` | none | clears the session cookie |
| `POST /api/account/transfer` | none | moves the current guest credits/history into the signed-in account |
| `POST /api/checkout/session` | `{plan}` | 501 `checkout_not_configured`; no session and no charge |
| `POST /api/generate` | `{idea, mode, tool, image?, format, quality, length, regions?}` | completed job with `file`, dimensions, duration, credits used; 400/402/501/502 errors |
| `POST /api/chat` | `{message}` | `reply` from the language model; 400/502 errors |
| `GET /files/<name>` | generated filename | the generated image/video |

`image` is an optional base64 data URL (image or video, up to 12 MB). The app
sends `tool` values: `image`, `short-clip`, `clip-from-image`, `upscale-4k`,
`clips-long`, `all-in-one`, `remove-background`, and `subtitles`; `video` is
treated as `short-clip`. Unsupported tools return 501. Credit costs are 2 for
Image and background removal, 3 for video/short clip/upscale/subtitles, 4 for
clip-from-image, and 8 for All In One. A job stores the final file in
`data/generated/` with a job-specific name; the temporary working directory is
removed.

`all-in-one` accepts text or an image and always produces an MP4 whose long edge
is 3840. It charges 8 credits before starting, refunds all 8 if any step fails,
and returns a 502 error that names the failed step. `subtitles` accepts an
optional `regions` list in input pixels; without it, the backend uses the bottom
20% band. `remove-background` returns 501 before charging when rembg is not
installed.

## Interactions

- The Home prompt sends the idea to Create and generates immediately. The Create
  prompt and Generate button do the same.
- Create switches Video/Image, updates the prompt hint and fields, and shows a
  result card with an image or video player after a real job.
- The upload area accepts an image or video up to 12 MB. With no tool chosen, an
  image upload defaults to Upscale to 4K and a video upload defaults to Short
  clip. A tool modal's `Use in Create` selects the tool, switches mode, and opens
  Create. All In One shows 8 credits and a 3-step label; the Create cost line
  updates to the selected tool.
- All In One accepts text or an uploaded image, respects the chosen format and
  5-15 second length, and shows the final 3840-long-edge video in the result card
  and history. With `FAL_API_KEY` it uses fal.ai Kling (5 or 10 seconds); if the
  provider is unavailable or out of credits it falls back to a local zoom and
  records `fallback: true` plus a note on the job. Long jobs use a longer browser
  timeout.
- Background removal and subtitle cleanup are enabled only when their backend is
  really available; background removal reports install instructions when rembg
  is missing. Subtitle cleanup clears the fixed bottom band by default.
- The account modal signs in or creates an account, shows the profile, and offers
  an explicit guest-to-account transfer. New accounts show a verification panel
  with a resend control; the reset tab sends a password-reset link. Logging out
  returns to the guest flow.
- Chat sends the message to `/api/chat` and renders the model reply; failures
  show the backend error, not a scripted fallback.
- History renders the browser's or account's real jobs. Empty state says no
  generations yet.
- Upgrade opens the pricing modal; choosing a plan says checkout is not configured
  and guest credits remain.
- Legal links open the review templates; checkout shows the not-configured banner
  and a disabled start action.
- Escape closes the drawer or modal; hash links and browser back/forward work.

## Checked

- `python3 -m py_compile backend.py`; `bash -n backend-supervisor.sh`;
  `node --check app.js`; HTML parser checks IDs and tag balance; secret scan.
- API on a test port: real image job, All In One job (5 s, 2160x3840 MP4, 8
  credits, pipeline recorded), real background removal (640x360 RGBA PNG with
  163,667 transparent pixels, 2 credits), file downloads with correct content
  types, history and credits, a real Romanian chat reply, and 501 for an
  unsupported tool.
- Accounts on a test port: guest 26; signup creates an unverified account,
  transfers the guest balance, does not set a session, and returns
  `verification_sent: false` while SendGrid is out of credits; login returns 403
  `email_not_verified`; resend returns 502 in that state; an injected verification
  link returns 200 and login then succeeds; a reset link updates the password, the
  new password signs in, and the old one returns 401; cleanup removes the test
  account. Invalid verification and reset tokens return 400; `/reset-password`
  returns 200.
- Live app after restart: `/api/health` reports `ai_video: fal` and
  `email: sendgrid`; All In One uses the fal adapter and, while the fal balance
  is zero, falls back with `fallback: true` and `videoEngine: local-fallback`
  instead of failing or silently claiming a model video.
- Browser smoke on the live app at desktop width: the account modal opens with
  Intră / Creează cont / Resetare parolă; the reset tab shows the email field
  and "Trimite link de resetare"; submitting returns the provider/reset message.
  The API flow verified the logged-in panel after an injected verification link.
- Browser at 330-345px: the account modal opens, the logged-in panel shows
  transfer/logout, transfer updates the counter, logout shows Guest 26, All In
  One modal shows 8 credits and 3 steps, `Use in Create` switches to Create with
  the 8-credit cost, and there is no horizontal overflow.
- Visual parity against the ten screenshots: home, create, styles, and tools
  were checked in 1280x900 screenshots with no text overlap, cut-off controls,
  or layout problems; Explore was checked by its rendered text and element
  list. The style preview is explicitly static, and the Explore catalog and
  pricing remain prototype content.
- Live: HTTP 200, supervisor auto-restart, `@reboot` cron hook, backup and health
  cron, ZIP with all source files including `reset.html`, and an extracted ZIP
  run with the supervisor on a test port.
- Security headers: COOP is sent only over HTTPS, so the plain-HTTP page no
  longer logs an ignored-header error in the browser console.