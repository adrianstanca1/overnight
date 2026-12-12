"""SQLite persistence for the Viralio backend.

Storage layout
--------------
The database lives at ``data/app.db`` (override with ``VIRALIO_DB``).  Every
thread gets its own SQLite connection, WAL journaling is enabled, and
``foreign_keys`` is turned on for every connection.  Writes use ``BEGIN
IMMEDIATE`` so credit balances and ledger rows cannot be interleaved.

The six tables are exactly::

    accounts(id, email UNIQUE, salt, pw_hash, display_name, verified,
             created_at, password_reset_at)
    sessions(token PK, email, account_id, expires_at)
    tokens(token_hash PK, kind, email, expires_at)
    users(sid PK, credits, updated_at)
    jobs(id PK, sid, data_json, created_at)
    credit_ledger(id AUTOINCREMENT, sid, delta, reason, job_id,
                  balance_after, created_at)

Legacy JSON import
------------------
On first start (or when the marker is missing/stale) :func:`migrate_json`
imports ``accounts.json``, ``sessions.json``, ``tokens.json`` and every
``data/users/*.json`` file into SQLite.  The import is idempotent: rows are
inserted with ``INSERT OR IGNORE`` keyed by their natural key, so re-running
it never duplicates rows and never overwrites newer database rows.  The JSON
files are never modified or deleted.  Markers are written only after the
database transaction commits, and a crash before the commit simply leaves
the markers absent so the next start retries safely.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DB_PATH = Path(
    os.environ.get("VIRALIO_DB", str(Path(__file__).resolve().parent / "data" / "app.db"))
)
STARTING_CREDITS = 26
SCHEMA_VERSION = 1

_LOCAL = threading.local()
_MIGRATION_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    salt TEXT NOT NULL,
    pw_hash TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    password_reset_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    account_id TEXT NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    email TEXT NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    sid TEXT PRIMARY KEY,
    credits INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    sid TEXT NOT NULL,
    data_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS credit_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sid TEXT NOT NULL,
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    job_id TEXT,
    balance_after INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_sid ON jobs(sid);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at);
CREATE INDEX IF NOT EXISTS idx_ledger_sid ON credit_ledger(sid);
CREATE INDEX IF NOT EXISTS idx_sessions_account ON sessions(account_id);
CREATE INDEX IF NOT EXISTS idx_tokens_email ON tokens(email);
"""


# ---------------------------------------------------------------------------
# Connections
# ---------------------------------------------------------------------------


def _connect() -> sqlite3.Connection:
    """Return this thread's long-lived SQLite connection."""
    conn = getattr(_LOCAL, "conn", None)
    if conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(DB_PATH),
            timeout=30,
            isolation_level=None,  # explicit transactions below
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        _LOCAL.conn = conn
    return conn


def init_db() -> None:
    """Create the schema and indexes if they do not exist yet."""
    with _MIGRATION_LOCK:
        conn = _connect()
        conn.executescript(SCHEMA)


@contextmanager
def _transaction() -> Iterator[sqlite3.Connection]:
    """Exclusive write transaction for the current thread."""
    conn = _connect()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _row_to_account(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "email": row["email"],
        "salt": row["salt"],
        "pw_hash": row["pw_hash"],
        "display_name": row["display_name"] or "",
        "verified": bool(row["verified"]),
        "created_at": row["created_at"],
        # Backwards-compatible alias for the old JSON shape.
        "created": row["created_at"],
        "password_reset_at": row["password_reset_at"],
    }


def _account_row(conn: sqlite3.Connection, account_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, email, salt, pw_hash, display_name, verified, created_at, "
        "password_reset_at FROM accounts WHERE id=?",
        (account_id,),
    ).fetchone()


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


def load_accounts() -> dict[str, dict]:
    """All accounts keyed by lowercase email (legacy helper shape)."""
    conn = _connect()
    rows = conn.execute(
        "SELECT id, email, salt, pw_hash, display_name, verified, created_at, "
        "password_reset_at FROM accounts ORDER BY created_at, id"
    ).fetchall()
    return {row["email"]: _row_to_account(row) for row in rows}


def save_accounts(accounts: dict[str, dict]) -> None:
    """Upsert accounts keyed by email.

    This is intentionally additive: rows absent from ``accounts`` are left
    alone, so a stale in-memory snapshot can never delete database accounts.
    """
    with _transaction() as conn:
        for email, account in accounts.items():
            if not isinstance(account, dict):
                continue
            email = str(email).strip().lower()
            if not email:
                continue
            created_at = account.get("created_at") or account.get("created") or _now()
            conn.execute(
                "INSERT INTO accounts "
                "(id, email, salt, pw_hash, display_name, verified, created_at, password_reset_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(email) DO UPDATE SET "
                "salt=excluded.salt, pw_hash=excluded.pw_hash, "
                "display_name=excluded.display_name, verified=excluded.verified, "
                "created_at=excluded.created_at, password_reset_at=excluded.password_reset_at",
                (
                    account.get("id") or secrets.token_hex(8),
                    email,
                    account.get("salt", ""),
                    account.get("pw_hash", ""),
                    account.get("display_name", "") or "",
                    1 if account.get("verified") else 0,
                    created_at,
                    account.get("password_reset_at"),
                ),
            )


def create_account(
    email: str,
    salt: str,
    pw_hash: str,
    display_name: str = "",
    verified: bool = False,
) -> dict | None:
    """Insert an account. Returns the row, or None if the email exists."""
    email = str(email).strip().lower()
    with _transaction() as conn:
        existing = conn.execute("SELECT id FROM accounts WHERE email=?", (email,)).fetchone()
        if existing is not None:
            return None
        account_id = secrets.token_hex(8)
        conn.execute(
            "INSERT INTO accounts "
            "(id, email, salt, pw_hash, display_name, verified, created_at, password_reset_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (
                account_id,
                email,
                salt,
                pw_hash,
                display_name or "",
                1 if verified else 0,
                _now(),
            ),
        )
        row = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
    return _row_to_account(row) if row is not None else None


def get_account_by_email(email: str) -> dict | None:
    conn = _connect()
    row = conn.execute(
        "SELECT id, email, salt, pw_hash, display_name, verified, created_at, "
        "password_reset_at FROM accounts WHERE email=?",
        (str(email).strip().lower(),),
    ).fetchone()
    return _row_to_account(row) if row is not None else None


def get_account_by_id(account_id: str) -> dict | None:
    conn = _connect()
    row = _account_row(conn, account_id)
    return _row_to_account(row) if row is not None else None


def set_account_verified(email: str) -> bool:
    with _transaction() as conn:
        cur = conn.execute("UPDATE accounts SET verified=1 WHERE email=?", (str(email).strip().lower(),))
        return cur.rowcount > 0


def set_display_name(email: str, display_name: str) -> bool:
    with _transaction() as conn:
        cur = conn.execute(
            "UPDATE accounts SET display_name=? WHERE email=?",
            (str(display_name)[:60], str(email).strip().lower()),
        )
        return cur.rowcount > 0


def update_password(email: str, salt: str, pw_hash: str, reset_at: str) -> bool:
    with _transaction() as conn:
        cur = conn.execute(
            "UPDATE accounts SET salt=?, pw_hash=?, password_reset_at=? WHERE email=?",
            (salt, pw_hash, reset_at, str(email).strip().lower()),
        )
        return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------


def create_session(token: str, email: str, account_id: str, ttl_seconds: int) -> None:
    with _transaction() as conn:
        conn.execute(
            "INSERT INTO sessions (token, email, account_id, expires_at) VALUES (?, ?, ?, ?)",
            (token, email, account_id, time.time() + float(ttl_seconds)),
        )


def get_session_account(token: str | None) -> dict | None:
    """Return the account for a live session token, else None."""
    if not token:
        return None
    conn = _connect()
    row = conn.execute(
        "SELECT email, account_id, expires_at FROM sessions WHERE token=?",
        (token,),
    ).fetchone()
    if row is None or float(row["expires_at"]) < time.time():
        return None
    return get_account_by_id(row["account_id"])


def delete_session(token: str) -> bool:
    with _transaction() as conn:
        cur = conn.execute("DELETE FROM sessions WHERE token=?", (token,))
        return cur.rowcount > 0


def delete_sessions_for_account(account_id: str, keep_token: str | None = None) -> int:
    with _transaction() as conn:
        if keep_token:
            cur = conn.execute(
                "DELETE FROM sessions WHERE account_id=? AND token<>?",
                (account_id, keep_token),
            )
        else:
            cur = conn.execute("DELETE FROM sessions WHERE account_id=?", (account_id,))
        return cur.rowcount


def load_sessions() -> dict[str, dict]:
    """Live sessions in the legacy token -> record shape."""
    conn = _connect()
    rows = conn.execute(
        "SELECT token, email, account_id, expires_at FROM sessions WHERE expires_at >= ?",
        (time.time(),),
    ).fetchall()
    return {
        row["token"]: {
            "email": row["email"],
            "account_id": row["account_id"],
            "expiresAt": float(row["expires_at"]),
        }
        for row in rows
    }


def save_sessions(sessions: dict[str, dict]) -> None:
    """Upsert sessions; never deletes rows (additive by design)."""
    with _transaction() as conn:
        for token, record in sessions.items():
            if not isinstance(record, dict):
                continue
            expires_at = float(record.get("expiresAt", record.get("expires_at", 0)))
            conn.execute(
                "INSERT INTO sessions (token, email, account_id, expires_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(token) DO UPDATE SET "
                "email=excluded.email, account_id=excluded.account_id, expires_at=excluded.expires_at",
                (
                    token,
                    record.get("email", ""),
                    record.get("account_id", ""),
                    expires_at,
                ),
            )


# ---------------------------------------------------------------------------
# Tokens (email verification / password reset)
# ---------------------------------------------------------------------------


def create_token(kind: str, email: str, ttl: int) -> str:
    """Create a single-use token and return the raw token (stored hashed)."""
    token = secrets.token_urlsafe(32)
    with _transaction() as conn:
        conn.execute(
            "INSERT INTO tokens (token_hash, kind, email, expires_at) VALUES (?, ?, ?, ?)",
            ( _token_hash(token), kind, email, time.time() + float(ttl)),
        )
    return token


def consume_token(token: str, kind: str) -> str | None:
    """Validate and atomically consume a token; returns its email or None."""
    if not token or len(token) > 200:
        return None
    digest = _token_hash(token)
    with _transaction() as conn:
        row = conn.execute(
            "SELECT kind, email FROM tokens WHERE token_hash=? AND expires_at > ?",
            (digest, time.time()),
        ).fetchone()
        if row is None or row["kind"] != kind:
            return None
        conn.execute("DELETE FROM tokens WHERE token_hash=?", (digest,))
        return row["email"]


# ---------------------------------------------------------------------------
# Users, jobs and credits
# ---------------------------------------------------------------------------


def load_user(sid: str, starting_credits: int = STARTING_CREDITS) -> dict:
    """Return ``{"sid", "credits", "jobs", "updated_at"}`` for a sid.

    A missing user row is created with ``starting_credits`` (matching the old
    lazy JSON behaviour).  Jobs are returned newest-first, capped at 200.
    """
    conn = _connect()
    row = conn.execute("SELECT credits, updated_at FROM users WHERE sid=?", (sid,)).fetchone()
    if row is None:
        with _transaction() as tx:
            tx.execute(
                "INSERT INTO users (sid, credits, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(sid) DO NOTHING",
                (sid, int(starting_credits), _now()),
            )
            row = tx.execute("SELECT credits, updated_at FROM users WHERE sid=?", (sid,)).fetchone()
    credits = int(row["credits"])
    job_rows = conn.execute(
        "SELECT data_json FROM jobs WHERE sid=? ORDER BY created_at DESC, rowid DESC LIMIT 200",
        (sid,),
    ).fetchall()
    jobs: list[dict] = []
    for job_row in job_rows:
        try:
            job = json.loads(job_row["data_json"])
        except (ValueError, TypeError):
            continue
        if isinstance(job, dict):
            jobs.append(job)
    return {
        "sid": sid,
        "credits": credits,
        "jobs": jobs,
        "updated_at": row["updated_at"],
    }


def save_user(user: dict) -> None:
    """Persist a user's credits and job list (used by signup/transfer callers)."""
    sid = user.get("sid")
    if not sid:
        raise ValueError("missing sid")
    credits = int(user.get("credits", 0))
    jobs = user.get("jobs") if isinstance(user.get("jobs"), list) else []
    with _transaction() as conn:
        conn.execute(
            "INSERT INTO users (sid, credits, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(sid) DO UPDATE SET credits=excluded.credits, updated_at=excluded.updated_at",
            (sid, credits, _now()),
        )
        conn.execute("DELETE FROM jobs WHERE sid=?", (sid,))
        for job in jobs[:200]:
            if not isinstance(job, dict) or not job.get("id"):
                continue
            conn.execute(
                "INSERT OR REPLACE INTO jobs (id, sid, data_json, created_at) VALUES (?, ?, ?, ?)",
                (
                    str(job["id"]),
                    sid,
                    json.dumps(job, ensure_ascii=False),
                    job.get("created") or _now(),
                ),
            )


def add_job(sid: str, job: dict) -> None:
    """Append a job without touching the credit balance (ledger owns credits)."""
    if not isinstance(job, dict) or not job.get("id"):
        raise ValueError("job needs an id")
    with _transaction() as conn:
        conn.execute(
            "INSERT INTO jobs (id, sid, data_json, created_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(id) DO NOTHING",
            (str(job["id"]), sid, json.dumps(job, ensure_ascii=False), job.get("created") or _now()),
        )
        conn.execute("UPDATE users SET updated_at=? WHERE sid=?", (_now(), sid))


def adjust_credits(
    sid: str,
    delta: int,
    reason: str,
    job_id: str | None = None,
) -> int | None:
    """Apply a credit delta and append a ledger row atomically.

    Returns the new balance, or None when a charge would make it negative.
    A missing user is created with the starting balance (legacy behaviour).
    """
    delta = int(delta)
    with _transaction() as conn:
        row = conn.execute("SELECT credits FROM users WHERE sid=?", (sid,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO users (sid, credits, updated_at) VALUES (?, ?, ?)",
                (sid, STARTING_CREDITS, _now()),
            )
            current = STARTING_CREDITS
        else:
            current = int(row["credits"])
        new_balance = current + delta
        if new_balance < 0:
            return None
        conn.execute(
            "UPDATE users SET credits=?, updated_at=? WHERE sid=?",
            (new_balance, _now(), sid),
        )
        conn.execute(
            "INSERT INTO credit_ledger "
            "(sid, delta, reason, job_id, balance_after, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sid, delta, reason, job_id, new_balance, _now()),
        )
        return new_balance


def ledger_for_sid(sid: str, limit: int = 50) -> list[dict]:
    conn = _connect()
    rows = conn.execute(
        "SELECT id, sid, delta, reason, job_id, balance_after, created_at "
        "FROM credit_ledger WHERE sid=? ORDER BY id DESC LIMIT ?",
        (sid, int(limit)),
    ).fetchall()
    return [dict(row) for row in rows]


def record_ledger(
    sid: str,
    delta: int,
    reason: str,
    job_id: str | None = None,
    balance_after: int | None = None,
) -> None:
    """Append a ledger row directly (for grants/baselines set via save_user).

    ``balance_after`` defaults to the user's current stored balance.
    """
    with _transaction() as conn:
        if balance_after is None:
            row = conn.execute("SELECT credits FROM users WHERE sid=?", (sid,)).fetchone()
            balance_after = int(row["credits"]) if row is not None else int(delta)
        conn.execute(
            "INSERT INTO credit_ledger "
            "(sid, delta, reason, job_id, balance_after, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sid, int(delta), reason, job_id, int(balance_after), _now()),
        )


def delete_user(sid: str) -> int:
    """Delete a user's jobs and credits row (ledger history is retained)."""
    with _transaction() as conn:
        conn.execute("DELETE FROM jobs WHERE sid=?", (sid,))
        cur = conn.execute("DELETE FROM users WHERE sid=?", (sid,))
        return cur.rowcount


def transfer_guest_to_account(account_sid: str, guest_sid: str) -> dict:
    """Move a guest's credits and jobs into an account, atomically.

    Returns the new account balance and how much moved.  The guest row is
    removed only after its credits/jobs have been copied.
    """
    if account_sid == guest_sid:
        user = load_user(account_sid)
        return {
            "credits": user["credits"],
            "moved_credits": 0,
            "moved_jobs": 0,
        }

    with _transaction() as conn:
        account_row = conn.execute("SELECT credits FROM users WHERE sid=?", (account_sid,)).fetchone()
        if account_row is None:
            conn.execute(
                "INSERT INTO users (sid, credits, updated_at) VALUES (?, ?, ?)",
                (account_sid, STARTING_CREDITS, _now()),
            )
            account_credits = STARTING_CREDITS
        else:
            account_credits = int(account_row["credits"])

        guest_row = conn.execute("SELECT credits FROM users WHERE sid=?", (guest_sid,)).fetchone()
        if guest_row is None:
            return {
                "credits": account_credits,
                "moved_credits": 0,
                "moved_jobs": 0,
            }
        guest_credits = int(guest_row["credits"])

        existing_job_ids = {
            row["id"]
            for row in conn.execute("SELECT id FROM jobs WHERE sid=?", (account_sid,)).fetchall()
        }
        moved_jobs = 0
        guest_jobs = conn.execute(
            "SELECT id, data_json, created_at FROM jobs WHERE sid=? ORDER BY created_at ASC, rowid ASC",
            (guest_sid,),
        ).fetchall()
        for job in guest_jobs:
            if job["id"] in existing_job_ids:
                continue
            conn.execute(
                "INSERT INTO jobs (id, sid, data_json, created_at) VALUES (?, ?, ?, ?)",
                (job["id"], account_sid, job["data_json"], job["created_at"]),
            )
            existing_job_ids.add(job["id"])
            moved_jobs += 1

        new_balance = account_credits + guest_credits
        conn.execute(
            "UPDATE users SET credits=?, updated_at=? WHERE sid=?",
            (new_balance, _now(), account_sid),
        )
        if guest_credits:
            conn.execute(
                "INSERT INTO credit_ledger "
                "(sid, delta, reason, job_id, balance_after, created_at) "
                "VALUES (?, ?, 'transfer_in', NULL, ?, ?)",
                (account_sid, guest_credits, new_balance, _now()),
            )

        conn.execute("DELETE FROM jobs WHERE sid=?", (guest_sid,))
        conn.execute("DELETE FROM users WHERE sid=?", (guest_sid,))

    return {
        "credits": new_balance,
        "moved_credits": guest_credits,
        "moved_jobs": moved_jobs,
    }


# ---------------------------------------------------------------------------
# One-time JSON migration
# ---------------------------------------------------------------------------


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None


def _source_hashes(data_dir: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for name in ("accounts.json", "sessions.json", "tokens.json"):
        path = data_dir / name
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""
    users_dir = data_dir / "users"
    digest = hashlib.sha256()
    if users_dir.exists():
        for path in sorted(users_dir.glob("*.json")):
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
    hashes["users"] = digest.hexdigest()
    return hashes


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _markers_current(marker: Path, hashes: dict[str, str]) -> bool:
    if not marker.exists() or not DB_PATH.exists():
        return False
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if data.get("version") != SCHEMA_VERSION:
        return False
    return data.get("sources") == hashes


def migrate_json(app_dir: Path | str) -> bool:
    """Import the legacy JSON files once.

    Returns True when this call migrated/wrote markers, False when a current
    marker showed the database was already in sync.  Safe to call on every
    start: repeated runs use INSERT OR IGNORE and never duplicate rows.
    """
    data_dir = Path(app_dir) / "data"
    marker = data_dir / ".migrated"
    init_db()

    with _MIGRATION_LOCK:
        hashes = _source_hashes(data_dir)
        if _markers_current(marker, hashes):
            return False

        accounts_raw = _read_json(data_dir / "accounts.json")
        sessions_raw = _read_json(data_dir / "sessions.json")
        tokens_raw = _read_json(data_dir / "tokens.json")
        if accounts_raw is None:
            accounts_raw = {}
        if sessions_raw is None:
            sessions_raw = {}
        if tokens_raw is None:
            tokens_raw = {}
        if not isinstance(accounts_raw, dict):
            raise ValueError("data/accounts.json must contain a JSON object")
        if not isinstance(sessions_raw, dict):
            raise ValueError("data/sessions.json must contain a JSON object")
        if not isinstance(tokens_raw, dict):
            raise ValueError("data/tokens.json must contain a JSON object")

        counts = {"accounts": 0, "sessions": 0, "tokens": 0, "users": 0, "jobs": 0, "ledger": 0}
        with _transaction() as conn:
            now = _now()

            for email, account in accounts_raw.items():
                if not isinstance(account, dict):
                    continue
                email = str(email).strip().lower()
                if not email:
                    continue
                conn.execute(
                    "INSERT OR IGNORE INTO accounts "
                    "(id, email, salt, pw_hash, display_name, verified, created_at, password_reset_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        account.get("id") or secrets.token_hex(8),
                        email,
                        account.get("salt", ""),
                        account.get("pw_hash", ""),
                        account.get("display_name", "") or "",
                        1 if account.get("verified") else 0,
                        account.get("created_at") or account.get("created") or now,
                        account.get("password_reset_at"),
                    ),
                )
                counts["accounts"] += 1

            for token, record in sessions_raw.items():
                if not isinstance(record, dict):
                    continue
                conn.execute(
                    "INSERT OR IGNORE INTO sessions (token, email, account_id, expires_at) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        token,
                        record.get("email", ""),
                        record.get("account_id", ""),
                        float(record.get("expiresAt", record.get("expires_at", 0))),
                    ),
                )
                counts["sessions"] += 1

            for token_key, record in tokens_raw.items():
                if not isinstance(record, dict):
                    continue
                # tokens.json is normally keyed by sha256(token); accept a raw
                # token key too so an older dump cannot silently break login.
                token_hash = token_key if len(token_key) == 64 else _token_hash(token_key)
                conn.execute(
                    "INSERT OR IGNORE INTO tokens (token_hash, kind, email, expires_at) "
                    "VALUES (?, ?, ?, ?)",
                    (
                        token_hash,
                        record.get("kind", ""),
                        record.get("email", ""),
                        float(record.get("expiresAt", record.get("expires_at", 0))),
                    ),
                )
                counts["tokens"] += 1

            users_dir = data_dir / "users"
            if users_dir.exists():
                for user_path in sorted(users_dir.glob("*.json")):
                    try:
                        user = json.loads(user_path.read_text(encoding="utf-8-sig"))
                    except (OSError, ValueError):
                        continue
                    if not isinstance(user, dict):
                        continue
                    sid = str(user.get("sid") or user_path.stem)
                    credits = int(user.get("credits", 0) or 0)
                    inserted = conn.execute(
                        "INSERT INTO users (sid, credits, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT(sid) DO NOTHING",
                        (sid, credits, now),
                    ).rowcount
                    counts["users"] += 1
                    # Only a fresh insert gets a baseline ledger row; re-runs
                    # see rowcount 0 and skip, keeping migration idempotent.
                    if inserted and credits:
                        conn.execute(
                            "INSERT INTO credit_ledger "
                            "(sid, delta, reason, job_id, balance_after, created_at) "
                            "VALUES (?, ?, 'migration', NULL, ?, ?)",
                            (sid, credits, credits, now),
                        )
                        counts["ledger"] = counts.get("ledger", 0) + 1
                    jobs = user.get("jobs") if isinstance(user.get("jobs"), list) else []
                    for job in jobs[:200]:
                        if not isinstance(job, dict) or not job.get("id"):
                            continue
                        conn.execute(
                            "INSERT OR IGNORE INTO jobs (id, sid, data_json, created_at) "
                            "VALUES (?, ?, ?, ?)",
                            (
                                str(job["id"]),
                                sid,
                                json.dumps(job, ensure_ascii=False),
                                job.get("created") or now,
                            ),
                        )
                        counts["jobs"] += 1

            # Report true post-migration totals, not just inserted rows.
            counts["accounts"] = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
            counts["sessions"] = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            counts["tokens"] = conn.execute("SELECT COUNT(*) FROM tokens").fetchone()[0]
            counts["users"] = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            counts["jobs"] = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            counts["ledger"] = conn.execute("SELECT COUNT(*) FROM credit_ledger").fetchone()[0]

        # Markers are written only after the database commit.  They are
        # additive files; the JSON sources are never touched.
        summary = {
            "version": SCHEMA_VERSION,
            "migrated_at": now,
            "database": str(DB_PATH),
            "sources": hashes,
            "counts": counts,
        }
        _write_json_atomic(marker, summary)
        for name, key in (
            ("accounts", "accounts"),
            ("sessions", "sessions"),
            ("tokens", "tokens"),
            ("users", "users"),
        ):
            _write_json_atomic(
                data_dir / f".migrated.{name}",
                {"version": SCHEMA_VERSION, "count": counts[key], "migrated_at": now},
            )
        return True


# Create the schema as soon as the module is imported so every entry point
# (server, scripts, tests) has a valid database.
init_db()