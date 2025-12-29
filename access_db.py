# access_db.py
from __future__ import annotations

import aiosqlite
import secrets
import time
from dataclasses import dataclass
from typing import Optional

DB_PATH = "access.db"

def _now() -> int:
    return int(time.time())

def _random_code() -> str:
    # readable, short
    return "FCP-" + secrets.token_hex(3).upper()  # e.g. FCP-A1B2C3

def _random_token() -> str:
    return secrets.token_urlsafe(32)

async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
        CREATE TABLE IF NOT EXISTS claim_codes (
            code TEXT PRIMARY KEY,
            discord_user_id TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL,
            used INTEGER NOT NULL DEFAULT 0
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS auth_tokens (
            token TEXT PRIMARY KEY,
            discord_user_id TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )
        """)
        await db.commit()

async def create_claim_code(discord_user_id: int, ttl_seconds: int) -> str:
    code = _random_code()
    created_at = _now()
    expires_at = created_at + ttl_seconds

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO claim_codes (code, discord_user_id, created_at, expires_at, used) VALUES (?, ?, ?, ?, 0)",
            (code, str(discord_user_id), created_at, expires_at),
        )
        await db.commit()
    return code

@dataclass
class ClaimExchangeResult:
    ok: bool
    discord_user_id: Optional[int] = None
    token: Optional[str] = None
    reason: str = ""

async def exchange_claim_code(code: str) -> ClaimExchangeResult:
    code = code.strip().upper()
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT discord_user_id, expires_at, used FROM claim_codes WHERE code = ?",
            (code,),
        ) as cur:
            row = await cur.fetchone()

        if not row:
            return ClaimExchangeResult(ok=False, reason="invalid_code")

        discord_user_id_str, expires_at, used = row
        if used == 1:
            return ClaimExchangeResult(ok=False, reason="already_used")
        if _now() > int(expires_at):
            return ClaimExchangeResult(ok=False, reason="expired")

        # mark as used
        await db.execute("UPDATE claim_codes SET used = 1 WHERE code = ?", (code,))
        # create auth token
        token = _random_token()
        await db.execute(
            "INSERT INTO auth_tokens (token, discord_user_id, created_at) VALUES (?, ?, ?)",
            (token, discord_user_id_str, _now()),
        )
        await db.commit()

    return ClaimExchangeResult(ok=True, discord_user_id=int(discord_user_id_str), token=token)

async def resolve_discord_user_id_from_token(token: str) -> Optional[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT discord_user_id FROM auth_tokens WHERE token = ?",
            (token,),
        ) as cur:
            row = await cur.fetchone()
    if not row:
        return None
    return int(row[0])
