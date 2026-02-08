# main.py
from __future__ import annotations

import asyncio
import os
import requests
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from dotenv import load_dotenv

import discord
from discord.ext import commands

from access_db import (
    init_db,
    create_claim_code,
    exchange_claim_code,
    resolve_discord_user_id_from_token,
)

load_dotenv()

DISCORD_BOT_TOKEN = os.environ["DISCORD_BOT_TOKEN"]
GUILD_ID = int(os.environ["GUILD_ID"])
PREMIUM_ROLE_ID = int(os.environ["PREMIUM_ROLE_ID"])
CLAIM_TTL_SECONDS = int(os.getenv("CLAIM_TTL_SECONDS", "600"))

# -------------------------
# FastAPI
# -------------------------
app = FastAPI()

def _bearer_token(req: Request) -> str:
    auth = req.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return ""
    return auth.removeprefix("Bearer ").strip()

def _discord_member_roles(discord_user_id: int) -> list[int]:
    """
    Uses Discord REST API to fetch guild member roles (no gateway intent needed).
    """
    url = f"https://discord.com/api/v10/guilds/{GUILD_ID}/members/{discord_user_id}"
    r = requests.get(url, headers={"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}, timeout=10)

    if r.status_code == 404:
        # user not in server
        return []
    if r.status_code == 401 or r.status_code == 403:
        raise RuntimeError("discord_auth_failed")
    r.raise_for_status()
    data = r.json()
    return [int(x) for x in data.get("roles", [])]

@app.post("/claimcode")
async def claim(payload: dict):
    code = (payload.get("claim_code") or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="missing_claim_code")

    res = await exchange_claim_code(code)
    if not res.ok or not res.token:
        raise HTTPException(status_code=400, detail=res.reason)

    return {"auth_token": res.token}

@app.get("/verify")
async def verify(req: Request):
    token = _bearer_token(req)
    if not token:
        raise HTTPException(status_code=401, detail="missing_token")

    discord_user_id = await resolve_discord_user_id_from_token(token)
    if not discord_user_id:
        raise HTTPException(status_code=401, detail="invalid_token")

    try:
        roles = await asyncio.to_thread(_discord_member_roles, discord_user_id)
    except RuntimeError:
        return JSONResponse({"allowed": False, "reason": "discord_auth_failed"}, status_code=503)
    except requests.RequestException:
        return JSONResponse({"allowed": False, "reason": "discord_auth_failed"}, status_code=503)

    allowed = PREMIUM_ROLE_ID in roles
    return {"allowed": allowed, "reason": "" if allowed else "premium_required", "next_check_seconds": 3600}

# -------------------------
# Discord Bot (Claim command)
# -------------------------
intents = discord.Intents.default()
# For !claimcode we only need message content (because it's a prefix command)
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)

@bot.event
async def on_ready():
    print(f"[BOT] Logged in as {bot.user} (guild={GUILD_ID}, premium_role={PREMIUM_ROLE_ID})")

@bot.command(name="claimcode")
@commands.guild_only()
async def claim_cmd(ctx: commands.Context):
    """
    Only Premium members can use !claimcode.
    Sends a single-use claim code via DM.
    """
    # ensure command used in the correct server
    if ctx.guild is None or ctx.guild.id != GUILD_ID:
        await ctx.reply("This command can only be used in the official FinChart server.")
        return

    member = ctx.author
    if not isinstance(member, discord.Member):
        await ctx.reply("Could not read your server roles. Try again.")
        return

    # check premium role
    has_premium = any(role.id == PREMIUM_ROLE_ID for role in member.roles)
    if not has_premium:
        await ctx.reply("❌ You need an active Premium subscription to generate a claim code.")
        return

    # create code
    code = await create_claim_code(member.id, ttl_seconds=CLAIM_TTL_SECONDS)

    # send DM
    try:
        await member.send(
            f"✅ Your FinChart Pro claim code:\n\n`{code}`\n\n"
            f"⏳ Expires in {CLAIM_TTL_SECONDS // 60} minutes.\n"
            f"Use it once inside the FinChart Pro app to activate access."
        )
        await ctx.reply("✅ Check your DMs — I sent you a claim code.")
    except discord.Forbidden:
        await ctx.reply("❌ I can't DM you. Please enable DMs from this server and try again.")

# -------------------------
# Run both: API + Bot
# -------------------------
async def run_api():
    import uvicorn
    config = uvicorn.Config(app, host="0.0.0.0", port=8000, log_level="info")
    server = uvicorn.Server(config)
    await server.serve()

async def main():
    await init_db()
    # run api + bot concurrently
    await asyncio.gather(
        run_api(),
        bot.start(DISCORD_BOT_TOKEN),
    )

if __name__ == "__main__":
    asyncio.run(main())
