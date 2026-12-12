#!/usr/bin/env python3
"""Viralio real backend: static app plus real image, video and chat generation.

Image and text generation go to Pollinations; video and resizing are processed
locally with ffmpeg. Each browser gets a guest credit balance stored in a
cookie-backed JSON file under data/users. Accounts are local; payment processing
is not configured.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import html
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from functools import lru_cache
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import media_ai

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
GENERATED_DIR = DATA_DIR / "generated"
USERS_DIR = DATA_DIR / "users"
TMP_DIR = DATA_DIR / "tmp"
LOCK = threading.RLock()
STATE_LOCK = threading.Lock()
ALLOWED_ORIGINS = {
    "http://127.0.0.1:8002",
    "http://localhost:8002",
    "http://85.190.122.27:8002",
    "https://cortexbuildpro.com",
    "https://85.190.122.27",
}
SID_COOKIE = "viralio_sid"
MAX_BODY = 25 * 1024 * 1024
MAX_MEDIA = 12 * 1024 * 1024
STARTING_CREDITS = 26
SID_RE = re.compile(r"^[0-9a-f]{32}$")
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")

STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/styles.css": "styles.css",
    "/app.js": "app.js",
    "/README.md": "README.md",
    "/terms": "terms.html",
    "/terms.html": "terms.html",
    "/privacy": "privacy.html",
    "/privacy.html": "privacy.html",
    "/cookies": "cookies.html",
    "/cookies.html": "cookies.html",
    "/checkout": "checkout.html",
    "/checkout.html": "checkout.html",
    "/checkout.js": "checkout.js",
    "/checkout-page.js": "checkout-page.js",
    "/reset-password": "reset.html",
}

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".ico": "image/x-icon",
}

TOOLS = [
    {
        "key": "remove-background",
        "name": "Remove background",
        "desc": "Elimină fondul dintr-o imagine și lăsă un fundal transparent.",
        "features": ["Real U2-Net model (local)", "Export transparent PNG", "Needs rembg installed"],
        "credits": "2 credits",
        "implemented": True,
        "reason": "Local rembg U2-Net model.",
    },
    {
        "key": "upscale-4k",
        "name": "Upscale to 4K",
        "desc": "Crește rezoluția unei imagini sau a unui clip până la 4K.",
        "features": ["High-quality resize", "Raport de aspect păstrat", "Export 4K"],
        "credits": "3 credits",
        "implemented": True,
        "reason": "Local ffmpeg Lanczos resize.",
    },
    {
        "key": "subtitles",
        "name": "Remove burned-in subtitles",
        "desc": "Detectează automat zona de subtitrări arse în video și o curăță; poți trimite și regiuni manuale.",
        "features": ["Auto VLM/CV detection", "Custom regions via API", "Bottom-band fallback"],
        "credits": "3 credits",
        "implemented": True,
        "reason": "Automatic detection uses NVIDIA VLM when configured, local CV fallback, then fixed bottom band.",
    },
    {
        "key": "image",
        "name": "Image",
        "desc": "Generează imagini din text sau dintr-o poză.",
        "features": ["Text to image", "Image to image", "Stiluri și proporții"],
        "credits": "2 credits",
        "implemented": True,
        "reason": "Pollinations text-to-image.",
    },
    {
        "key": "short-clip",
        "name": "Short clip",
        "desc": "Creează un Reel scurt dintr-un video mai lung.",
        "features": ["Taie o secvență", "Format 9:16 sau 16:9", "Export MP4"],
        "credits": "3 credits",
        "implemented": True,
        "reason": "Local ffmpeg trim and scale.",
    },
    {
        "key": "clip-from-image",
        "name": "Clip from your image",
        "desc": "Transformă o poză într-un clip animat.",
        "features": ["Moviment de cameră", "5-10 secunde", "Export MP4"],
        "credits": "4 credits",
        "implemented": True,
        "reason": "Local ffmpeg zoompan from a still image.",
    },
    {
        "key": "clips-long",
        "name": "Clips from long videos",
        "desc": "Extrage clipuri scurte din video-uri lungi.",
        "features": ["Taie din video lung", "Format 9:16 sau 16:9", "Export MP4"],
        "credits": "3 credits",
        "implemented": True,
        "reason": "Local ffmpeg trim and scale.",
    },
    {
        "key": "all-in-one",
        "name": "All In One",
        "desc": "Text or an image → generate an image → make a 5-15 second video → upscale it to a 3840 long edge.",
        "features": ["Image generation", "AI video (fal/HF LTX) with local fallback", "3840 long edge upscale"],
        "stat": "3 steps",
        "credits": "8 credits",
        "implemented": True,
        "reason": "Image generation, AI video via fal/HF LTX when available, then a 4K upscale; falls back to local motion with an honest note.",
    },
]

TOOL_BY_KEY = {tool["key"]: tool for tool in TOOLS}

ACCOUNTS_PATH = DATA_DIR / "accounts.json"
SESSIONS_PATH = DATA_DIR / "sessions.json"
SESSION_COOKIE = "viralio_session"
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SESSION_SECONDS = 30 * 24 * 60 * 60
TOKENS_PATH = DATA_DIR / "tokens.json"
VERIFY_TTL = 24 * 60 * 60
RESET_TTL = 60 * 60
RESEND_COOLDOWN = 60
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://85.190.122.27:8002")
MAIL_FROM = os.environ.get("MAIL_FROM", "onboarding@sendgrid.dev")
VAULT_DIR = Path(
    "/var/lib/openbot/.config/OpenBot/agent-api-keys/.vault/"
    "agent-80dc0c79-26cf-463c-ae1d-cef4a8ebdc49"
)
FAL_MODEL = "fal-ai/kling-video/v2/master/image-to-video"
FAL_QUEUE = "https://queue.fal.run/" + FAL_MODEL


def _read_json_file(path: Path, default: dict) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else default
    except (OSError, ValueError):
        return default


def _write_json_file(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200000)
    return salt.hex(), digest.hex()


def _verify_password(password: str, salt_hex: str, digest_hex: str) -> bool:
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200000)
    return hmac.compare_digest(actual, expected)


def _read_secret(env_name: str, path: Path) -> str | None:
    value = os.environ.get(env_name)
    if value and value.strip():
        return value.strip()
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def _fal_key() -> str | None:
    return _read_secret("FAL_API_KEY", VAULT_DIR / "FAL_API_KEY")


def _sendgrid_key() -> str | None:
    return _read_secret("SENDGRID_API_KEY", VAULT_DIR / "SENDGRID_API_KEY")


def _download(url: str, path: Path, timeout: int = 180) -> None:
    request = Request(url, headers={"User-Agent": "Viralio/1.0"})
    with urlopen(request, timeout=timeout) as response:
        path.write_bytes(response.read())


def _make_video_with_fal(
    image_path: Path,
    output_path: Path,
    duration: int,
    fmt: str,
    job_id: str,
) -> None:
    key = _fal_key()
    if not key:
        raise RuntimeError("FAL_API_KEY is not set")
    extension = image_path.suffix.lower() or ".png"
    if extension not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise RuntimeError("fal.ai needs a PNG, JPG or WEBP image")
    input_name = job_id + "-input" + extension
    public_input = GENERATED_DIR / input_name
    shutil.copyfile(image_path, public_input)
    try:
        lowered = fmt.lower()
        aspect = (
            "9:16"
            if ("9:16" in lowered or "vertical" in lowered)
            else ("1:1" if ("1:1" in lowered or "square" in lowered) else "16:9")
        )
        model_duration = "10" if duration >= 8 else "5"
        body = json.dumps(
            {
                "image_url": PUBLIC_BASE_URL + "/files/" + input_name,
                "duration": model_duration,
                "aspect_ratio": aspect,
                "negative_prompt": "blurry, distorted, low quality",
                "cfg_scale": 0.5,
            }
        ).encode()
        request = Request(
            FAL_QUEUE,
            data=body,
            headers={"Authorization": "Key " + key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=30) as response:
                submit = json.loads(response.read().decode())
        except HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:500]
            if any(word in detail.lower() for word in ("balance", "credit", "locked")):
                raise RuntimeError("fal.ai needs a funded balance or credits") from exc
            raise RuntimeError("fal.ai request failed: " + detail[:300]) from exc
        request_id = submit.get("request_id")
        if not request_id:
            video = submit.get("video") or {}
            url = video.get("url")
            if not url:
                raise RuntimeError("fal.ai returned no video URL")
            _download(url, output_path)
            return
        response_url = submit.get("response_url") or (
            FAL_QUEUE.rsplit("/", 1)[0] + "/requests/" + request_id
        )
        status_url = submit.get("status_url") or (response_url.rstrip("/") + "/status")
        deadline = time.time() + 180
        while time.time() < deadline:
            try:
                with urlopen(Request(status_url, headers={"Authorization": "Key " + key}), timeout=20) as response:
                    status = json.loads(response.read().decode())
                state = str(status.get("status", "")).lower()
                if state == "completed":
                    with urlopen(Request(response_url, headers={"Authorization": "Key " + key}), timeout=30) as response:
                        result = json.loads(response.read().decode())
                    video = result.get("video") or {}
                    url = video.get("url")
                    if not url:
                        raise RuntimeError("fal.ai returned no video URL")
                    _download(url, output_path)
                    return
                if state in {"failed", "error", "cancelled"}:
                    raise RuntimeError("fal.ai video generation failed")
            except HTTPError as exc:
                detail = exc.read().decode(errors="replace")[:300]
                if exc.code == 404:
                    raise RuntimeError("fal.ai request expired") from exc
                # A status check can report that the request is still running
                # with a 4xx; keep polling until the deadline.
                time.sleep(2)
                continue
            time.sleep(3)
        raise RuntimeError("fal.ai video generation timed out")
    finally:
        try:
            public_input.unlink()
        except OSError:
            pass


def _send_email(to: str, subject: str, html_body: str, text_body: str) -> None:
    key = _sendgrid_key()
    if not key:
        raise RuntimeError("SENDGRID_API_KEY is not set")
    body = {
        "personalizations": [{"to": [{"email": to}]}],
        "from": {"email": MAIL_FROM, "name": "Viralio"},
        "subject": subject,
        "content": [
            {"type": "text/plain", "value": text_body},
            {"type": "text/html", "value": html_body},
        ],
    }
    request = Request(
        "https://api.sendgrid.com/v3/mail/send",
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            response.read()
    except HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        if any(word in detail.lower() for word in ("credits", "balance", "quota")):
            raise RuntimeError("SendGrid needs credits or a higher quota") from exc
        raise RuntimeError("SendGrid request failed: " + detail[:300]) from exc


def _load_tokens() -> dict:
    return _read_json_file(TOKENS_PATH, {})


def _save_tokens(tokens: dict) -> None:
    _write_json_file(TOKENS_PATH, tokens)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _create_token(kind: str, email: str, ttl: int) -> str:
    token = secrets.token_urlsafe(32)
    tokens = _load_tokens()
    tokens[_token_hash(token)] = {
        "kind": kind,
        "email": email,
        "expiresAt": time.time() + ttl,
        "created": now_iso(),
        "usedAt": None,
    }
    _save_tokens(tokens)
    return token


def _consume_token(token: str, kind: str) -> str | None:
    if not token or len(token) > 200:
        return None
    tokens = _load_tokens()
    record = tokens.get(_token_hash(token))
    if not record or record.get("kind") != kind:
        return None
    if float(record.get("expiresAt", 0)) < time.time() or record.get("usedAt"):
        return None
    record["usedAt"] = now_iso()
    _save_tokens(tokens)
    return record.get("email")


_SEND_COOLDOWNS: dict[str, float] = {}


def _take_cooldown(key: str, seconds: int = RESEND_COOLDOWN) -> bool:
    now = time.time()
    last = _SEND_COOLDOWNS.get(key, 0)
    if now - last < seconds:
        return False
    _SEND_COOLDOWNS[key] = now
    return True


def _account_is_verified(account: dict) -> bool:
    return bool(account.get("verified", True))


def _page(title: str, message: str) -> bytes:
    safe_title = html.escape(title)
    safe_message = html.escape(message)
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{safe_title}</title></head>"
        "<body style=\"font-family:system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1rem\">"
        f"<h1>{safe_title}</h1><p>{safe_message}</p>"
        "<p><a href=\"/\">Back to Viralio</a></p></body></html>"
    ).encode("utf-8")


def _send_verification_email(email: str, token: str) -> None:
    link = PUBLIC_BASE_URL + "/api/verify/" + token
    _send_email(
        email,
        "Confirm your Viralio email",
        f"<p>Confirm your Viralio email:</p><p><a href=\"{html.escape(link)}\">Confirm my email</a></p>"
        "<p>This link expires in 24 hours. If you did not create an account, ignore this message.</p>",
        f"Confirm your Viralio email: {link}\n\nThis link expires in 24 hours. "
        "If you did not create an account, ignore this message.",
    )


def _send_reset_email(email: str, token: str) -> None:
    link = PUBLIC_BASE_URL + "/reset-password?token=" + token
    _send_email(
        email,
        "Reset your Viralio password",
        f"<p>Reset your Viralio password:</p><p><a href=\"{html.escape(link)}\">Choose a new password</a></p>"
        "<p>This link expires in 1 hour. If you did not ask for this, ignore this message.</p>",
        f"Reset your Viralio password: {link}\n\nThis link expires in 1 hour. "
        "If you did not ask for this, ignore this message.",
    )


def _account_sid(account_id: str) -> str:
    return hashlib.sha256(("viralio-account:" + account_id).encode("utf-8")).hexdigest()[:32]


def _load_accounts() -> dict:
    return _read_json_file(ACCOUNTS_PATH, {})


def _save_accounts(accounts: dict) -> None:
    _write_json_file(ACCOUNTS_PATH, accounts)


def _load_sessions() -> dict:
    return _read_json_file(SESSIONS_PATH, {})


def _save_sessions(sessions: dict) -> None:
    _write_json_file(SESSIONS_PATH, sessions)


def _cookie_value(handler: "Handler", name: str) -> str | None:
    raw = handler.headers.get("Cookie")
    if not raw:
        return None
    jar = SimpleCookie()
    jar.load(raw)
    morsel = jar.get(name)
    return morsel.value if morsel else None


def _session_account(token: str | None) -> dict | None:
    if not token or not SESSION_RE.fullmatch(token):
        return None
    sessions = _load_sessions()
    record = sessions.get(token)
    if not record:
        return None
    if float(record.get("expiresAt", 0)) < time.time():
        sessions.pop(token, None)
        _save_sessions(sessions)
        return None
    return _load_accounts().get(record.get("email", ""))


def _account_user(account_id: str) -> dict:
    return _load_user(_account_sid(account_id))


def _set_session(handler: "Handler", token: str) -> None:
    handler.extra_headers = getattr(handler, "extra_headers", [])
    suffix = _secure_cookie(handler)
    handler.extra_headers.append(
        ("Set-Cookie", SESSION_COOKIE + "=" + token + "; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax" + suffix)
    )


def _clear_session(handler: "Handler") -> None:
    handler.extra_headers = getattr(handler, "extra_headers", [])
    suffix = _secure_cookie(handler)
    handler.extra_headers.append(("Set-Cookie", SESSION_COOKIE + "=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax" + suffix))


def _clear_guest(handler: "Handler") -> None:
    handler.extra_headers = getattr(handler, "extra_headers", [])
    suffix = _secure_cookie(handler)
    handler.extra_headers.append(("Set-Cookie", SID_COOKIE + "=; Path=/; Max-Age=0; SameSite=Lax" + suffix))


def _handle_signup(handler: "Handler", payload: dict) -> None:
    email = str(payload.get("email") or "").strip().lower()
    password = str(payload.get("password") or "")
    if not EMAIL_RE.fullmatch(email) or len(password) < 8:
        handler._send_json(
            HTTPStatus.BAD_REQUEST,
            {"error": "invalid_credentials", "message": "Use a valid email and a password of at least 8 characters."},
        )
        return
    with STATE_LOCK:
        accounts = _load_accounts()
        if email in accounts:
            handler._send_json(HTTPStatus.CONFLICT, {"error": "email_exists", "message": "An account with this email already exists."})
            return
        salt, digest = _hash_password(password)
        account = {
            "id": secrets.token_hex(8),
            "email": email,
            "salt": salt,
            "pw_hash": digest,
            "verified": False,
            "created": now_iso(),
        }
        accounts[email] = account
        _save_accounts(accounts)
        account_sid = _account_sid(account["id"])
        user = _load_user(account_sid)
        user["credits"] = 0
        user["jobs"] = []
        _save_user(user)
        guest = _load_user(handler.sid)
        if guest["sid"] != account_sid:
            # Hand the current guest balance and history to the new account.
            user["credits"] = guest["credits"]
            user["jobs"] = list(guest["jobs"])
            _save_user(user)
            _clear_guest(handler)
        verification_token = _create_token("verify", email, VERIFY_TTL)
        email_sent = True
        try:
            _send_verification_email(email, verification_token)
        except Exception as exc:  # noqa: BLE001 - the account stays usable for a resend
            email_sent = False
            print("verification email failed:", exc, flush=True)
        handler._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "logged_in": False,
                "email": email,
                "verified": False,
                "verification_sent": email_sent,
                "message": (
                    "Account created. Check your email to confirm it."
                    if email_sent
                    else "Account created, but the verification email could not be sent. "
                    "Sign in and ask for a new verification email."
                ),
            },
        )


def _handle_login(handler: "Handler", payload: dict) -> None:
    email = str(payload.get("email") or "").strip().lower()
    password = str(payload.get("password") or "")
    with STATE_LOCK:
        account = _load_accounts().get(email)
        if not account or not _verify_password(password, account.get("salt", ""), account.get("pw_hash", "")):
            handler._send_json(HTTPStatus.UNAUTHORIZED, {"error": "invalid_credentials", "message": "Email or password is wrong."})
            return
        if not _account_is_verified(account):
            handler._send_json(
                HTTPStatus.FORBIDDEN,
                {
                    "error": "email_not_verified",
                    "message": "Confirm your email before signing in. You can request a new verification email.",
                    "email": email,
                },
            )
            return
        token = secrets.token_urlsafe(32)
        sessions = _load_sessions()
        sessions[token] = {
            "email": email,
            "account_id": account["id"],
            "expiresAt": time.time() + SESSION_SECONDS,
        }
        _save_sessions(sessions)
        _set_session(handler, token)
        user = _account_user(account["id"])
        handler._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "logged_in": True,
                "email": email,
                "credits": user["credits"],
                "history": list(reversed(user["jobs"])),
            },
        )


def _handle_verify(handler: "Handler", token: str) -> None:
    email = _consume_token(token, "verify")
    if not email:
        handler._send_html(
            HTTPStatus.BAD_REQUEST,
            _page("Link not valid", "This confirmation link is invalid or has expired."),
        )
        return
    accounts = _load_accounts()
    account = accounts.get(email)
    if not account:
        handler._send_html(
            HTTPStatus.BAD_REQUEST,
            _page("Link not valid", "This account no longer exists."),
        )
        return
    account["verified"] = True
    _save_accounts(accounts)
    handler._send_html(
        HTTPStatus.OK,
        _page("Email confirmed", "Your email is confirmed. You can return to Viralio and sign in."),
    )


def _handle_resend_verification(handler: "Handler", payload: dict) -> None:
    email = str(payload.get("email") or "").strip().lower()
    account = _load_accounts().get(email)
    if not account or _account_is_verified(account):
        handler._send_json(
            HTTPStatus.OK,
            {"ok": True, "sent": False, "message": "If that account needs verification, we can send a new email."},
        )
        return
    if not _take_cooldown("resend:" + email):
        handler._send_json(
            HTTPStatus.TOO_MANY_REQUESTS,
            {"error": "too_many_requests", "message": "Wait a minute before requesting another email."},
        )
        return
    token = _create_token("verify", email, VERIFY_TTL)
    try:
        _send_verification_email(email, token)
    except Exception as exc:  # noqa: BLE001 - report the real provider problem
        print("resend verification failed:", exc, flush=True)
        handler._send_json(
            HTTPStatus.BAD_GATEWAY,
            {
                "error": "email_failed",
                "message": "We could not send the verification email. The email service may be out of credits; try again later.",
            },
        )
        return
    handler._send_json(HTTPStatus.OK, {"ok": True, "sent": True, "message": "Verification email sent."})


def _handle_forgot_password(handler: "Handler", payload: dict) -> None:
    email = str(payload.get("email") or "").strip().lower()
    account = _load_accounts().get(email)
    sent = False
    if account and _take_cooldown("reset:" + email):
        token = _create_token("reset", email, RESET_TTL)
        try:
            _send_reset_email(email, token)
            sent = True
        except Exception as exc:  # noqa: BLE001 - keep the response generic
            print("password reset email failed:", exc, flush=True)
    handler._send_json(
        HTTPStatus.OK,
        {
            "ok": True,
            "sent": sent,
            "message": (
                "If that email has an account, we sent a reset link."
                if sent
                else "If that email has an account, we can send a reset link. Check your spam folder or try again in a minute."
            ),
        },
    )


def _handle_reset_password(handler: "Handler", payload: dict) -> None:
    token = str(payload.get("token") or "")
    password = str(payload.get("password") or "")
    if len(password) < 8:
        handler._send_json(
            HTTPStatus.BAD_REQUEST,
            {"error": "invalid_password", "message": "Use a password of at least 8 characters."},
        )
        return
    email = _consume_token(token, "reset")
    if not email:
        handler._send_json(
            HTTPStatus.BAD_REQUEST,
            {"error": "invalid_token", "message": "This reset link is invalid or has expired."},
        )
        return
    accounts = _load_accounts()
    account = accounts.get(email)
    if not account:
        handler._send_json(
            HTTPStatus.BAD_REQUEST,
            {"error": "invalid_token", "message": "This reset link is invalid or has expired."},
        )
        return
    salt, digest = _hash_password(password)
    account["salt"] = salt
    account["pw_hash"] = digest
    account["password_reset_at"] = now_iso()
    _save_accounts(accounts)
    sessions = _load_sessions()
    for session_token, record in list(sessions.items()):
        if record.get("account_id") == account["id"]:
            sessions.pop(session_token, None)
    _save_sessions(sessions)
    handler._send_json(
        HTTPStatus.OK,
        {"ok": True, "message": "Password updated. Sign in with your new password."},
    )


def _handle_logout(handler: "Handler") -> None:
    token = _cookie_value(handler, SESSION_COOKIE)
    if token:
        sessions = _load_sessions()
        if sessions.pop(token, None) is not None:
            _save_sessions(sessions)
    _clear_session(handler)
    handler._send_json(HTTPStatus.OK, {"ok": True, "logged_in": False})


def _handle_transfer(handler: "Handler", payload: dict) -> None:
    account = _session_account(_cookie_value(handler, SESSION_COOKIE))
    if not account:
        handler._send_json(HTTPStatus.UNAUTHORIZED, {"error": "not_signed_in", "message": "Sign in first."})
        return
    with STATE_LOCK:
        account_sid = _account_sid(account["id"])
        user = _load_user(account_sid)
        guest_sid = _cookie_value(handler, SID_COOKIE)
        if guest_sid and SID_RE.fullmatch(guest_sid) and guest_sid != account_sid:
            guest = _load_user(guest_sid)
            if guest["credits"] or guest["jobs"]:
                seen = {job.get("id") for job in user["jobs"] if isinstance(job, dict)}
                for job in guest["jobs"]:
                    if not isinstance(job, dict):
                        continue
                    if job.get("id") not in seen:
                        user["jobs"].append(job)
                        seen.add(job.get("id"))
                user["credits"] += guest["credits"]
                _save_user(user)
                try:
                    _user_path(guest_sid).unlink()
                except OSError:
                    pass
                _clear_guest(handler)
        handler._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "logged_in": True,
                "email": account.get("email"),
                "credits": user["credits"],
                "history": list(reversed(user["jobs"])),
            },
        )


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _ensure_dirs() -> None:
    for path in (DATA_DIR, GENERATED_DIR, USERS_DIR, TMP_DIR):
        path.mkdir(parents=True, exist_ok=True)


def _load_json(path: Path, default: dict) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(default)
    return data if isinstance(data, dict) else dict(default)


def _save_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _user_path(sid: str) -> Path:
    return USERS_DIR / (sid + ".json")


def _load_user(sid: str) -> dict:
    with LOCK:
        path = _user_path(sid)
        if path.exists():
            user = _load_json(path, {"credits": STARTING_CREDITS, "jobs": []})
        else:
            user = {"credits": STARTING_CREDITS, "jobs": []}
            _save_json(path, user)
        if not isinstance(user.get("jobs"), list):
            user["jobs"] = []
        if not isinstance(user.get("credits"), int) or user["credits"] < 0:
            user["credits"] = STARTING_CREDITS
        user["sid"] = sid
        return user


def _save_user(user: dict) -> None:
    # The caller holds STATE_LOCK; the path is derived from the sid.
    sid = user.get("sid")
    if not sid:
        raise ValueError("missing sid")
    _save_json(_user_path(sid), user)


def _credit_cost(tool_key: str, mode: str) -> int:
    tool = TOOL_BY_KEY.get(tool_key)
    if not tool:
        return 2 if mode == "image" else 3
    match = re.match(r"(\d+)", tool.get("credits", "0"))
    return int(match.group(1)) if match else (2 if mode == "image" else 3)


def _parse_media(value) -> tuple[bytes, str] | None:
    if not isinstance(value, str) or not value.startswith("data:"):
        return None
    match = re.match(r"^data:([^;]+);base64,(.*)$", value, re.S)
    if not match:
        return None
    mime = match.group(1).split(",")[0]
    if mime not in {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/gif",
        "video/mp4",
        "video/webm",
        "video/quicktime",
    }:
        return None
    try:
        data = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(data) > MAX_MEDIA:
        return None
    return data, mime


def _extension(mime: str) -> str:
    return {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "video/quicktime": ".mov",
    }.get(mime, ".bin")


def _ffprobe_size(path: Path) -> tuple[int | None, int | None]:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        line = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
        width, height = line.split(",")[:2]
        return int(width), int(height)
    except (ValueError, IndexError, subprocess.SubprocessError, OSError):
        return None, None


def _ffprobe_duration(path: Path) -> float | None:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return round(float(result.stdout.strip()), 1)
    except (ValueError, subprocess.SubprocessError, OSError):
        return None


def _is_video(path: Path) -> bool:
    width, height = _ffprobe_size(path)
    return width is not None and height is not None


def _ffmpeg(args: list[str], timeout: int = 180) -> None:
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "ffmpeg failed")[-1200:])
    if not Path(args[-1]).exists() or Path(args[-1]).stat().st_size == 0:
        raise RuntimeError("ffmpeg produced no output")


def _pollinations_image(idea: str, width: int, height: int, timeout: int = 120) -> tuple[bytes, str]:
    url = (
        "https://image.pollinations.ai/prompt/"
        + quote(idea, safe="")
        + f"?width={width}&height={height}&nologo=true&enhance=true"
    )
    request = Request(url, headers={"User-Agent": "ViralioDemo/1.0"})
    last_error: Exception | None = None
    for _attempt in range(3):
        try:
            with urlopen(request, timeout=timeout) as response:
                content_type = response.headers.get_content_type()
                data = response.read()
            if not data:
                raise RuntimeError("image provider returned an empty body")
            if not content_type.startswith("image/"):
                raise RuntimeError(f"image provider returned {content_type}")
            return data, content_type
        except HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
            if exc.code in {402, 429, 503} or "FREE_LIMIT" in body:
                match = re.search(r"Retry after (\d+)s", body)
                wait = int(match.group(1)) if match else 20
                last_error = RuntimeError(f"image provider rate limit: {body[:300]}")
                time.sleep(min(max(wait, 5), 60))
                continue
            last_error = RuntimeError(f"image provider failed: HTTP {exc.code}: {body[:300]}")
            break
        except Exception as exc:  # noqa: BLE001 - surfaced to the client as a generation error
            last_error = RuntimeError(f"image provider failed: {exc}")
            break
    raise last_error or RuntimeError("image provider failed")


def _pollinations_text(prompt: str, timeout: int = 45) -> str:
    url = "https://text.pollinations.ai/" + quote(prompt, safe="")
    request = Request(url, headers={"User-Agent": "ViralioDemo/1.0"})
    try:
        with urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", errors="replace").strip()
    except Exception as exc:  # noqa: BLE001 - surfaced to the client as a chat error
        raise RuntimeError(f"chat provider failed: {exc}") from exc
    if not text:
        raise RuntimeError("chat provider returned an empty reply")
    return text[:4000]


def _video_dimensions(fmt: str) -> tuple[int, int]:
    value = (fmt or "").lower()
    if "9:16" in value or "vertical" in value:
        return 1080, 1920
    if "1:1" in value or "square" in value:
        return 1080, 1080
    return 1280, 720


def _image_dimensions(fmt: str, quality: str) -> tuple[int, int]:
    value = (fmt or "").lower()
    if "9:16" in value or "vertical" in value:
        base_w, base_h = 720, 1280
    elif "1:1" in value or "square" in value:
        base_w, base_h = 1024, 1024
    else:
        base_w, base_h = 1280, 720
    if (quality or "").lower() == "low":
        return max(320, base_w // 2), max(240, base_h // 2)
    if (quality or "").lower() == "medium":
        return max(480, base_w * 3 // 4), max(360, base_h * 3 // 4)
    return base_w, base_h


def _make_video_from_image(
    image_path: Path,
    output_path: Path,
    width: int,
    height: int,
    duration: int,
) -> None:
    frames = max(25, int(duration * 25))
    _ffmpeg(
        [
            "-loop",
            "1",
            "-i",
            str(image_path),
            "-vf",
            (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
                f"zoompan=z=1.08:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                f"d={frames}:s={width}x{height}:fps=25"
            ),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-t",
            str(duration),
            str(output_path),
        ],
        timeout=240,
    )


def _upscale_image(image_path: Path, output_path: Path) -> None:
    width, height = _ffprobe_size(image_path)
    if width is None or height is None:
        width, height = 1024, 1024
    if width >= height:
        vf = "scale=3840:-2:flags=lanczos"
    else:
        vf = "scale=-2:3840:flags=lanczos"
    _ffmpeg(["-i", str(image_path), "-vf", vf, "-q:v", "2", str(output_path)], timeout=240)


def _upscale_video(video_path: Path, output_path: Path) -> None:
    width, height = _ffprobe_size(video_path)
    if width is not None and height is not None and height > width:
        vf = "scale=-2:3840:flags=lanczos"
    elif width is not None and height is not None and abs(width - height) <= 2:
        vf = "scale=3840:3840:flags=lanczos"
    else:
        vf = "scale=3840:-2:flags=lanczos"
    _ffmpeg(
        [
            "-i",
            str(video_path),
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        timeout=900,
    )


def _refund_credits(sid: str, cost: int) -> None:
    with STATE_LOCK:
        user = _load_user(sid)
        user["credits"] += cost
        user["sid"] = sid
        _save_user(user)


def _charge_credits(sid: str, cost: int) -> tuple[bool, int]:
    """Deduct credits once. Returns (charged, balance)."""
    with STATE_LOCK:
        user = _load_user(sid)
        if cost > user["credits"]:
            return False, user["credits"]
        user["credits"] -= cost
        user["sid"] = sid
        _save_user(user)
        return True, user["credits"]


@lru_cache(maxsize=1)
def _rembg_bin() -> str | None:
    """Find a working rembg command-line install, if one is configured."""
    configured = os.environ.get("VIRALIO_REMBG_BIN", "").strip()
    candidates = [configured] if configured else []
    candidates.append(str(BASE_DIR / ".venv" / "bin" / "rembg"))
    found = shutil.which("rembg")
    if found:
        candidates.append(found)
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate or candidate in seen or not Path(candidate).exists():
            continue
        seen.add(candidate)
        try:
            check = subprocess.run(
                [candidate, "--version"],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if check.returncode == 0:
            return candidate
    return None


def _remove_background(image_path: Path, output_path: Path) -> None:
    rembg = _rembg_bin()
    if not rembg:
        raise RuntimeError(
            "Background removal is not configured. Install it once next to backend.py with "
            "python3 -m venv .venv && .venv/bin/pip install rembg onnxruntime, "
            "or set VIRALIO_REMBG_BIN to that rembg executable."
        )
    result = subprocess.run(
        [rembg, "i", str(image_path), str(output_path), "-m", "u2net"],
        capture_output=True,
        text=True,
        timeout=900,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "rembg failed")[-1200:])
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError("Background removal produced no output")


def _parse_regions(value, width: int, height: int) -> list[dict]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("regions must be a list of {x, y, width, height} objects")
    regions: list[dict] = []
    for item in value[:20]:
        if not isinstance(item, dict):
            raise ValueError("Each region must be an object with x, y, width, height")
        try:
            x = int(item["x"])
            y = int(item["y"])
            region_w = int(item["width"])
            region_h = int(item["height"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("Each region needs integer x, y, width, height values") from None
        if region_w < 2 or region_h < 2:
            raise ValueError("Each region must be at least 2x2 pixels")
        if x < 0 or y < 0 or x + region_w > width or y + region_h > height:
            raise ValueError(f"Region {x},{y},{region_w},{region_h} is outside the {width}x{height} video")
        # delogo needs a one-pixel border inside the frame, and even-sized boxes.
        x = max(1, x)
        y = max(1, y)
        region_w = min(region_w, width - x - 1)
        region_h = min(region_h, height - y - 1)
        region_w -= region_w % 2
        region_h -= region_h % 2
        if region_w < 2 or region_h < 2:
            raise ValueError(f"Region {x},{y} leaves no usable area inside the {width}x{height} video")
        regions.append({"x": x, "y": y, "width": region_w, "height": region_h})
    return regions


def _remove_subtitle_regions(
    video_path: Path,
    output_path: Path,
    regions: list[dict],
    width: int,
    height: int,
) -> None:
    filters = [
        f"delogo=x={region['x']}:y={region['y']}:w={region['width']}:h={region['height']}"
        for region in regions
    ]
    _ffmpeg(
        [
            "-i",
            str(video_path),
            "-vf",
            ",".join(filters),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            str(output_path),
        ],
        timeout=600,
    )


def _generate_all_in_one(
    payload: dict,
    sid: str,
    cost: int,
    media: tuple[bytes, str] | None,
    idea: str,
) -> dict:
    fmt = payload.get("format") or "9:16 vertical"
    duration = max(5, min(15, _duration_from(payload.get("length"), 5)))
    if media and not media[1].startswith("image/"):
        return {"error": "All In One accepts an image upload, not a video.", "status": 400}
    charged, credits_left = _charge_credits(sid, cost)
    if not charged:
        return {
            "error": "Not enough guest credits.",
            "status": 402,
            "credits": credits_left,
            "creditsLeft": credits_left,
        }
    job_id = "job-" + str(int(time.time() * 1000)) + "-" + secrets.token_hex(4)
    tmp = TMP_DIR / job_id
    tmp.mkdir(parents=True, exist_ok=True)
    final_path: Path | None = None
    try:
        if media:
            data, mime = media
            if not mime.startswith("image/"):
                raise RuntimeError("upload an image, not a video")
            input_path = tmp / ("input" + _extension(mime))
            input_path.write_bytes(data)
            pipeline = ["uploaded-image", "video-fal", "upscale-3840"]
        else:
            if not idea:
                raise RuntimeError("an idea or an image is required")
            width, height = _image_dimensions(fmt, "High")
            image_bytes, image_mime = _pollinations_image(idea, width, height)
            input_path = tmp / ("base" + _extension(image_mime))
            input_path.write_bytes(image_bytes)
            pipeline = ["image", "video-fal", "upscale-3840"]

        video_path = tmp / "video.mp4"
        width, height = _video_dimensions(fmt)
        def _fal_fn(prompt, image_path, output_path, duration, fmt, job_id):
            _make_video_with_fal(Path(image_path), Path(output_path), duration, fmt, job_id)
            return output_path
        engine, fallback, note = media_ai.generate_ai_video(
            prompt=idea or "cinematic motion",
            image_path=str(input_path),
            output_path=str(video_path),
            duration=duration,
            fmt=fmt,
            job_id=job_id,
            fal_fn=_fal_fn if _fal_key() else None,
        )
        pipeline = [pipeline[0], f"video-{engine}", "upscale-3840"]

        output_path = tmp / "output.mp4"
        _upscale_video(video_path, output_path)
        width_out, height_out = _ffprobe_size(output_path)
        if max(width_out or 0, height_out or 0) != 3840:
            raise RuntimeError(f"upscaled long edge is {width_out}x{height_out}, expected 3840")

        final_path = GENERATED_DIR / (job_id + ".mp4")
        shutil.copyfile(output_path, final_path)
        fmt_l = fmt.lower()
        label = "9:16" if ("9:16" in fmt_l or "vertical" in fmt_l) else ("1:1" if ("1:1" in fmt_l or "square" in fmt_l) else "16:9")
        source = "uploaded image" if media else "generated image"
        job = {
            "id": job_id,
            "title": idea[:80] or "All In One from uploaded image",
            "kind": "Video",
            "detail": f"All In One · {label} · {duration}s · {width_out}x{height_out}",
            "credits": "8 credits",
            "creditsUsed": cost,
            "mode": "video",
            "status": "completed",
            "file": "/files/" + final_path.name,
            "fileName": final_path.name,
            "mime": "video/mp4",
            "size": final_path.stat().st_size,
            "width": width_out,
            "height": height_out,
            "duration": duration,
            "tool": "all-in-one",
            "pipeline": pipeline,
            "pipelineSource": source,
            "videoEngine": engine,
            "fallback": fallback,
            "note": note,
            "created": now_iso(),
            "demo": False,
        }
        with STATE_LOCK:
            user = _load_user(sid)
            user["jobs"] = ([job] + user["jobs"])[:200]
            user["sid"] = sid
            _save_user(user)
        return job
    except Exception as exc:  # noqa: BLE001 - refund and return a real error
        if final_path and final_path.exists():
            final_path.unlink(missing_ok=True)
        _refund_credits(sid, cost)
        return {"error": f"All In One failed: {exc}", "status": 502}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _generate_remove_background(
    payload: dict,
    sid: str,
    cost: int,
    media: tuple[bytes, str] | None,
    idea: str,
) -> dict:
    fmt = payload.get("format") or "1:1 square"
    if media and not media[1].startswith("image/"):
        return {"error": "Background removal needs an image upload, not a video.", "status": 400}
    charged, credits_left = _charge_credits(sid, cost)
    if not charged:
        return {
            "error": "Not enough guest credits.",
            "status": 402,
            "credits": credits_left,
            "creditsLeft": credits_left,
        }
    job_id = "job-" + str(int(time.time() * 1000)) + "-" + secrets.token_hex(4)
    tmp = TMP_DIR / job_id
    tmp.mkdir(parents=True, exist_ok=True)
    final_path: Path | None = None
    try:
        if media:
            data, mime = media
            if not mime.startswith("image/"):
                raise RuntimeError("background removal needs an image upload, not a video")
            input_path = tmp / ("input" + _extension(mime))
            input_path.write_bytes(data)
        else:
            if not idea:
                raise RuntimeError("an idea or an image is required")
            width, height = _image_dimensions(fmt, "High")
            image_bytes, image_mime = _pollinations_image(idea, width, height)
            input_path = tmp / ("base" + _extension(image_mime))
            input_path.write_bytes(image_bytes)

        output_path = tmp / "output.png"
        _remove_background(input_path, output_path)
        final_path = GENERATED_DIR / (job_id + ".png")
        shutil.copyfile(output_path, final_path)
        width_out, height_out = _ffprobe_size(output_path)
        job = {
            "id": job_id,
            "title": idea[:80] or "Remove background",
            "kind": "Image",
            "detail": f"Remove background · {width_out}x{height_out} · transparent PNG",
            "credits": "2 credits",
            "creditsUsed": cost,
            "mode": "image",
            "status": "completed",
            "file": "/files/" + final_path.name,
            "fileName": final_path.name,
            "mime": "image/png",
            "size": final_path.stat().st_size,
            "width": width_out,
            "height": height_out,
            "duration": None,
            "tool": "remove-background",
            "created": now_iso(),
            "demo": False,
        }
        with STATE_LOCK:
            user = _load_user(sid)
            user["jobs"] = ([job] + user["jobs"])[:200]
            user["sid"] = sid
            _save_user(user)
        return job
    except Exception as exc:  # noqa: BLE001 - refund and return a real error
        if final_path and final_path.exists():
            final_path.unlink(missing_ok=True)
        _refund_credits(sid, cost)
        return {"error": f"Background removal failed: {exc}", "status": 502}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _default_subtitle_regions(width: int, height: int) -> list[dict]:
    """A fixed bottom band, inset by two pixels so delogo stays inside the frame."""
    band = max(24, int(round(height * 0.20)))
    band = min(band - (band % 2), max(2, height - 4))
    return [
        {
            "x": 2,
            "y": max(0, height - band - 2),
            "width": max(2, (width - 4) - ((width - 4) % 2)),
            "height": band,
        }
    ]


def _generate_subtitles(
    payload: dict,
    sid: str,
    media: tuple[bytes, str] | None,
    idea: str,
) -> dict:
    if not media or not media[1].startswith("video/"):
        return {
            "error": "Upload a video with burned-in subtitles. Automatic text detection is not available.",
            "status": 400,
        }
    job_id = "job-" + str(int(time.time() * 1000)) + "-" + secrets.token_hex(4)
    tmp = TMP_DIR / job_id
    tmp.mkdir(parents=True, exist_ok=True)
    final_path: Path | None = None
    deducted = False
    cost = _credit_cost("subtitles", "video")
    try:
        data, mime = media
        input_path = tmp / ("input" + _extension(mime))
        input_path.write_bytes(data)
        width, height = _ffprobe_size(input_path)
        if width is None or height is None:
            return {"error": "That file is not a readable video.", "status": 400}
        try:
            regions = _parse_regions(payload.get("regions"), width, height)
        except ValueError as exc:
            return {"error": str(exc), "status": 400}
        custom_regions = bool(regions)
        region_mode = "custom"
        if not regions:
            detected, region_mode = media_ai.detect_subtitle_regions(input_path, width, height)
            regions = detected
        if not regions:
            regions = _default_subtitle_regions(width, height)
            region_mode = "default-bottom-band"

        charged, credits_left = _charge_credits(sid, cost)
        if not charged:
            return {
                "error": "Not enough guest credits.",
                "status": 402,
                "credits": credits_left,
                "creditsLeft": credits_left,
            }
        deducted = True

        output_path = tmp / "output.mp4"
        _remove_subtitle_regions(input_path, output_path, regions, width, height)
        final_path = GENERATED_DIR / (job_id + ".mp4")
        shutil.copyfile(output_path, final_path)
        width_out, height_out = _ffprobe_size(final_path)
        area_label = f"{len(regions)} custom area(s)" if custom_regions else f"{region_mode} ({len(regions)} area(s))"
        job = {
            "id": job_id,
            "title": idea[:80] or "Remove burned-in subtitles",
            "kind": "Video",
            "detail": f"Remove subtitles · {area_label} · {width_out}x{height_out}",
            "regionMode": region_mode,
            "detectedRegions": regions,
            "credits": "3 credits",
            "creditsUsed": cost,
            "mode": "video",
            "status": "completed",
            "file": "/files/" + final_path.name,
            "fileName": final_path.name,
            "mime": "video/mp4",
            "size": final_path.stat().st_size,
            "width": width_out,
            "height": height_out,
            "duration": None,
            "tool": "subtitles",
            "created": now_iso(),
            "demo": False,
        }
        with STATE_LOCK:
            user = _load_user(sid)
            user["jobs"] = ([job] + user["jobs"])[:200]
            user["sid"] = sid
            _save_user(user)
        return job
    except Exception as exc:  # noqa: BLE001 - refund and return a real error
        if deducted:
            _refund_credits(sid, cost)
        if final_path and final_path.exists():
            final_path.unlink(missing_ok=True)
        return {"error": f"Subtitle removal failed: {exc}", "status": 502}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _trim_video(video_path: Path, output_path: Path, width: int, height: int, duration: int) -> None:
    _ffmpeg(
        [
            "-ss",
            "0",
            "-t",
            str(duration),
            "-i",
            str(video_path),
            "-vf",
            (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
            ),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        timeout=600,
    )


def _duration_from(value, default: int = 5) -> int:
    match = re.search(r"(\d+)", str(value or ""))
    if not match:
        return default
    try:
        seconds = int(match.group(1))
    except ValueError:
        return default
    return max(2, min(15, seconds))


def _generate(payload: dict, sid: str) -> dict:
    idea = str(payload.get("idea") or "").strip()[:500]
    style = str(payload.get("style") or "").strip()[:120]
    model = str(payload.get("model") or "").strip()[:120]
    if style:
        # prepend style cleanly (avoid duplication)
        if style.lower() not in idea.lower():
            idea = f"{style} style. {idea}".strip() if idea else f"{style} style"
        idea = idea[:500]
    mode = payload.get("mode") if payload.get("mode") in {"video", "image"} else "video"
    tool_key = payload.get("tool") or ("image" if mode == "image" else "video")
    if tool_key == "video":
        tool_key = "short-clip"
    tool = TOOL_BY_KEY.get(tool_key)
    if not tool:
        return {"error": "Unknown tool", "status": 404}
    if not tool.get("implemented"):
        return {"error": tool.get("reason") or "This tool is not implemented yet.", "status": 501}

    media = _parse_media(payload.get("image"))
    if not idea and not media:
        return {"error": "Write an idea or choose an image/video.", "status": 400}

    if tool_key == "remove-background" and not _rembg_bin():
        return {
            "error": (
                "Background removal is not configured on this server. Install rembg next to "
                "backend.py (see README) or set VIRALIO_REMBG_BIN."
            ),
            "status": 501,
        }

    cost = _credit_cost(tool_key, mode)
    if tool_key == "all-in-one":
        return _generate_all_in_one(payload, sid, cost, media, idea)
    if tool_key == "remove-background":
        return _generate_remove_background(payload, sid, cost, media, idea)
    if tool_key == "subtitles":
        return _generate_subtitles(payload, sid, media, idea)

    with STATE_LOCK:
        user = _load_user(sid)
        if cost > user["credits"]:
            return {
                "error": "Not enough guest credits.",
                "status": 402,
                "credits": user["credits"],
                "creditsLeft": user["credits"],
            }
        user["credits"] -= cost
        user["sid"] = sid
        _save_user(user)

    job_id = "job-" + str(int(time.time() * 1000)) + "-" + secrets.token_hex(4)
    tmp = TMP_DIR / job_id
    tmp.mkdir(parents=True, exist_ok=True)
    output_path: Path | None = None
    try:
        input_path: Path | None = None
        input_is_video = False
        if media:
            data, mime = media
            input_path = tmp / ("input" + _extension(mime))
            input_path.write_bytes(data)
            input_is_video = mime.startswith("video/")

        fmt = payload.get("format") or ("9:16 vertical" if mode == "video" else "9:16 vertical")
        quality = payload.get("quality") or "High"
        duration = _duration_from(payload.get("length"), 5)

        # If no usable media was supplied, or the tool is text-to-image, create a base image.
        generated_base = False
        if input_path is None or (tool_key == "image" and not input_is_video):
            if not idea:
                raise RuntimeError("An idea is required for text generation.")
            width, height = _image_dimensions(fmt, quality)
            image_bytes, image_mime = _pollinations_image(idea, width, height)
            base_path = tmp / ("base" + _extension(image_mime))
            base_path.write_bytes(image_bytes)
            input_path = base_path
            input_is_video = False
            if tool_key == "image":
                output_path = tmp / "output.jpg"
                shutil.copyfile(base_path, output_path)
                generated_base = True

        if input_path is None:
            raise RuntimeError("No input media was available.")

        video_engine = None
        video_fallback = None
        video_note = None
        if not generated_base:
            if input_is_video and tool_key in {"upscale-4k", "short-clip", "clips-long", "clip-from-image"}:
                width, height = _video_dimensions(fmt)
                output_path = tmp / "output.mp4"
                if tool_key == "upscale-4k":
                    _upscale_video(input_path, output_path)
                else:
                    _trim_video(input_path, output_path, width, height, duration)
            elif input_path is not None and not input_is_video and tool_key == "upscale-4k":
                width, height = _ffprobe_size(input_path)
                if width is None or height is None:
                    width, height = 1024, 1024
                output_path = tmp / "output.jpg"
                _upscale_image(input_path, output_path)
            elif input_path is not None and not input_is_video and tool_key in {"clip-from-image", "short-clip", "clips-long"}:
                width, height = _video_dimensions(fmt)
                output_path = tmp / "output.mp4"
                engine, fb, note = media_ai.generate_ai_video(
                    prompt=idea or "cinematic motion",
                    image_path=str(input_path),
                    output_path=str(output_path),
                    duration=duration,
                    fmt=fmt,
                    job_id=job_id,
                    fal_fn=None,
                )
                video_engine, video_fallback, video_note = engine, fb, note
            elif tool_key == "image" and input_is_video:
                raise RuntimeError("Use a video tool for a video input.")
            else:
                # Video from a generated image when no media was supplied (text-only short-clip/video).
                width, height = _video_dimensions(fmt)
                output_path = tmp / "output.mp4"
                engine, fb, note = media_ai.generate_ai_video(
                    prompt=idea or "cinematic motion",
                    image_path=str(input_path) if input_path and not input_is_video else None,
                    output_path=str(output_path),
                    duration=duration,
                    fmt=fmt,
                    job_id=job_id,
                    fal_fn=None,
                )
                video_engine, video_fallback, video_note = engine, fb, note

        final_path = GENERATED_DIR / (job_id + output_path.suffix)
        shutil.copyfile(output_path, final_path)
        output_path = final_path
        mime = "video/mp4" if output_path.suffix == ".mp4" else "image/jpeg"
        width_out, height_out = _ffprobe_size(output_path)
        actual_duration = _ffprobe_duration(output_path) if output_path.suffix == ".mp4" else None
        fmt_l = fmt.lower()
        label = "9:16" if ("9:16" in fmt_l or "vertical" in fmt_l) else ("1:1" if ("1:1" in fmt_l or "square" in fmt_l) else "16:9")
        if output_path.suffix == ".mp4":
            detail = (
                f"Video · {width_out}x{height_out} · upscaled"
                if tool_key == "upscale-4k"
                else f"Video · {label} · {actual_duration or duration}s"
            )
        else:
            detail = f"Image · {width_out or '—'}x{height_out or '—'} · {quality}"
        job = {
            "id": job_id,
            "title": idea[:80] or ("Clip from uploaded file" if input_is_video else "Generare"),
            "kind": "Video" if output_path.suffix == ".mp4" else "Image",
            "detail": detail,
            "credits": f"{cost} credit" + ("s" if cost != 1 else ""),
            "creditsUsed": cost,
            "mode": mode,
            "status": "completed",
            "file": "/files/" + output_path.name,
            "fileName": output_path.name,
            "mime": mime,
            "size": output_path.stat().st_size,
            "width": width_out,
            "height": height_out,
            "duration": actual_duration if output_path.suffix == ".mp4" else None,
            "tool": tool_key,
            "model": model or None,
            "style": style or None,
            "videoEngine": video_engine,
            "fallback": video_fallback,
            "note": video_note,
            "created": now_iso(),
            "demo": False,
        }
        with STATE_LOCK:
            user = _load_user(sid)
            user["jobs"] = ([job] + user["jobs"])[:200]
            user["sid"] = sid
            _save_user(user)
        return job
    except Exception as exc:  # noqa: BLE001 - return a real error to the client
        with STATE_LOCK:
            user = _load_user(sid)
            user["credits"] += cost
            user["sid"] = sid
            _save_user(user)
        shutil.rmtree(tmp, ignore_errors=True)
        return {"error": f"Generation failed: {exc}", "status": 502}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _pollinations_image_to_file(idea: str, width: int, height: int, output_path: Path) -> None:
    data, mime = _pollinations_image(idea, width, height)
    output_path.write_bytes(data)


def _cookie_sid(handler: BaseHTTPRequestHandler) -> tuple[str, bool]:
    cookie = SimpleCookie()
    raw = handler.headers.get("Cookie")
    if raw:
        try:
            cookie.load(raw)
        except Exception:
            pass
    if SID_COOKIE in cookie:
        value = cookie[SID_COOKIE].value
        if SID_RE.fullmatch(value):
            return value, False
    sid = secrets.token_hex(16)
    return sid, True


def _is_https(handler: "Handler") -> bool:
    proto = (handler.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip().lower()
    return proto == "https"


def _secure_cookie(handler: "Handler") -> str:
    return "; Secure" if _is_https(handler) else ""


RATE_LIMITS = {
    "/api/signup": (10, 600),
    "/api/login": (20, 600),
    "/api/forgot-password": (10, 600),
    "/api/resend-verification": (5, 600),
    "/api/generate": (60, 600),
    "/api/checkout/session": (10, 600),
}
RATE_EVENTS: dict[str, list[float]] = {}
RATE_LOCK = threading.Lock()


def _rate_ok(key: str, limit: int, window: int) -> bool:
    now = time.time()
    with RATE_LOCK:
        events = RATE_EVENTS.setdefault(key, [])
        events[:] = [stamp for stamp in events if now - stamp < window]
        if len(events) >= limit:
            return False
        events.append(now)
        return True


class Handler(BaseHTTPRequestHandler):
    server_version = "ViralioBackend/2.0"

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip().lower()
        if proto == "https":
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")

    def _cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self._cors_headers()
        if getattr(self, "new_sid", False):
            self.send_header(
                "Set-Cookie",
                f"{SID_COOKIE}={self.sid}; Path=/; Max-Age=31536000; SameSite=Lax" + _secure_cookie(self),
            )
        for header in getattr(self, "extra_headers", []):
            self.send_header(*header)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_html(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self._cors_headers()
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_file(self, path: Path) -> None:
        try:
            body = path.read_bytes()
        except OSError:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        content_type = CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self._cors_headers()
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _ensure_sid(self) -> str:
        if getattr(self, "sid", None):
            return self.sid
        account = _session_account(_cookie_value(self, SESSION_COOKIE))
        if account:
            # A signed-in account owns its own credit and history file; the
            # older guest cookie must not draw credits from it.
            self.sid = _account_sid(account["id"])
            self.new_sid = False
            return self.sid
        sid, new = _cookie_sid(self)
        self.sid = sid
        self.new_sid = new
        return self.sid

    def do_OPTIONS(self) -> None:
        origin = self.headers.get("Origin")
        if origin not in ALLOWED_ORIGINS:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path.startswith("/api/"):
            ip = self.client_address[0] if self.client_address else "unknown"
            if not _rate_ok("get:all:" + ip, 240, 60):
                self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"error": "rate_limited", "message": "Too many requests. Wait a moment and try again."},
                )
                return
            self._ensure_sid()
            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "service": "viralio-backend",
                        "demo": False,
                        "time": now_iso(),
                        "chat": "pollinations",
                        "image": "pollinations",
                        "video": "ffmpeg-kenburns",
                        "background": "rembg" if _rembg_bin() else "unavailable",
                        "subtitles": "auto-vlm-and-cv",
                        "ai_video": "fal" if _fal_key() else ("hf-ltx" if True else "local-fallback"),
                        "vlm": "nvidia-nemotron" if media_ai._read_vault_secret("NVIDIA_NGC_API_KEY") else "unavailable",
                        "email": "sendgrid" if _sendgrid_key() else "not-configured",
                    },
                )
            elif path == "/api/tools":
                tools = [dict(tool) for tool in TOOLS]
                if not _rembg_bin():
                    for item in tools:
                        if item.get("key") == "remove-background":
                            item["implemented"] = False
                            item["reason"] = (
                                "Install rembg next to backend.py (see README) to enable "
                                "local U2-Net background removal."
                            )
                if _fal_key():
                    for item in tools:
                        if item.get("key") == "all-in-one":
                            item["features"] = [
                                "Image generation",
                                "5-15 second video (fal when funded, local otherwise)",
                                "3840 long edge upscale",
                            ]
                            item["reason"] = (
                                "Image generation, fal.ai Kling when funded, "
                                "then a 4K upscale; falls back to local motion."
                            )
                self._send_json(HTTPStatus.OK, {"demo": False, "tools": tools})
            elif path == "/api/history":
                user = _load_user(self.sid)
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "demo": False,
                        "credits": user["credits"],
                        "history": list(reversed(user["jobs"])),
                    },
                )
            elif path == "/api/balance":
                user = _load_user(self.sid)
                self._send_json(HTTPStatus.OK, {"demo": False, "credits": user["credits"]})
            elif path == "/api/me":
                account = _session_account(_cookie_value(self, SESSION_COOKIE))
                if account:
                    user = _account_user(account["id"])
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "demo": False,
                            "logged_in": True,
                            "email": account.get("email"),
                            "verified": _account_is_verified(account),
                            "credits": user["credits"],
                            "history": list(reversed(user["jobs"])),
                        },
                    )
                else:
                    user = _load_user(self.sid)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "demo": False,
                            "logged_in": False,
                            "email": None,
                            "credits": user["credits"],
                            "history": list(reversed(user["jobs"])),
                        },
                    )
            elif path.startswith("/api/verify/"):
                _handle_verify(self, path[len("/api/verify/") :])
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return

        if path.startswith("/files/"):
            name = path[len("/files/") :]
            if not SAFE_NAME_RE.fullmatch(name):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            self._send_file(GENERATED_DIR / name)
            return

        file_name = STATIC_FILES.get(path)
        if file_name:
            self._send_file(BASE_DIR / file_name)
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path.startswith("/api/"):
            ip = self.client_address[0] if self.client_address else "unknown"
            if not _rate_ok("post:all:" + ip, 240, 60):
                self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"error": "rate_limited", "message": "Too many requests. Wait a moment and try again."},
                )
                return
            limit = RATE_LIMITS.get(path)
            if limit and not _rate_ok("post:" + path + ":" + ip, limit[0], limit[1]):
                self._send_json(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    {"error": "rate_limited", "message": "Too many requests. Wait a moment and try again."},
                )
                return
        self._ensure_sid()
        payload = self._read_json()
        if path == "/api/generate":
            if not payload:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
                return
            result = _generate(payload, self.sid)
            status = result.get("status") if isinstance(result.get("status"), int) else 200
            body = {key: value for key, value in result.items() if key != "status" or not isinstance(value, int)}
            self._send_json(status, body)
            return
        if path == "/api/prompt-from-photo":
            image_value = payload.get("image") if isinstance(payload, dict) else None
            media = _parse_media(image_value)
            if not media or not media[1].startswith("image/"):
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "invalid_image", "message": "Provide a data:image/... image."})
                return
            tmp = TMP_DIR / ("prompt-" + secrets.token_hex(8))
            tmp.mkdir(parents=True, exist_ok=True)
            try:
                image_path = tmp / ("input" + _extension(media[1]))
                image_path.write_bytes(media[0])
                prompt, engine = media_ai.prompt_from_photo(image_path)
            except PermissionError as exc:
                self._send_json(HTTPStatus.NOT_IMPLEMENTED, {"ok": False, "error": "vlm_unavailable", "message": str(exc)})
                return
            except Exception as exc:  # noqa: BLE001
                self._send_json(HTTPStatus.BAD_GATEWAY, {"ok": False, "error": "prompt_failed", "message": str(exc)})
                return
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            self._send_json(HTTPStatus.OK, {"ok": True, "prompt": prompt, "engine": engine})
            return
        if path == "/api/chat":
            message = str(payload.get("message") or "").strip() if isinstance(payload, dict) else ""
            if not message:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "message is required"})
                return
            history = payload.get("history") if isinstance(payload, dict) else None
            try:
                reply, provider = media_ai.chat_reply(message, history=history if isinstance(history, list) else None)
            except Exception as exc:  # noqa: BLE001
                self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"reply": reply, "demo": False, "provider": provider})
            return
        if path == "/api/signup":
            _handle_signup(self, payload)
            return
        if path == "/api/login":
            _handle_login(self, payload)
            return
        if path == "/api/logout":
            _handle_logout(self)
            return
        if path == "/api/account/transfer":
            _handle_transfer(self, payload)
            return
        if path == "/api/resend-verification":
            _handle_resend_verification(self, payload)
            return
        if path == "/api/forgot-password":
            _handle_forgot_password(self, payload)
            return
        if path == "/api/reset-password":
            _handle_reset_password(self, payload)
            return
        if path == "/api/checkout/session":
            # Adapter seam: no provider is configured in this build, so the
            # server refuses to create any session. Never place a secret key
            # here; a real implementation would hold provider credentials
            # server-side and return a short-lived session id instead.
            plan = str(payload.get("plan") or "")[:64] if isinstance(payload, dict) else ""
            self._send_json(
                HTTPStatus.NOT_IMPLEMENTED,
                {
                    "error": "checkout_not_configured",
                    "configured": False,
                    "provider": None,
                    "plan": plan or None,
                    "message": "Niciun provider de checkout nu este configurat în această versiune. Nu s-a creat nicio plată și nu s-au colectat date de card.",
                },
            )
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def log_message(self, fmt: str, *args: object) -> None:
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)


def main() -> None:
    _ensure_dirs()
    port = int(os.environ.get("PORT", "8002"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("Viralio real backend on http://0.0.0.0:%d" % port, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()