"""PuppetState — daily puppet login/card report + JunkDaJunk button for Red.

All interaction from Discord. Passwords via DM only, owner-only commands.
NationStates API only (never HTML), descriptive User-Agent, spaced requests.
"""
from __future__ import annotations

import asyncio
import datetime
import logging

import discord
from redbot.core import Config, checks, commands

from .logic import DEFAULT_JDJ, canon, decide, is_dm, login_changed, report_line
from .nsapi import NSApi

log = logging.getLogger("red.puppetstate")


class ConfirmView(discord.ui.View):
    def __init__(self, cog, puppets):
        super().__init__(timeout=120)
        self.cog, self.puppets = cog, puppets

    @discord.ui.button(label="Confirm JunkDaJunk", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.cog.bot.is_owner(interaction.user):
            return await interaction.response.send_message("Owner only.", ephemeral=True)
        await interaction.response.edit_message(content="Running JunkDaJunk…", view=None)
        await self.cog.run_jdj(interaction.message, self.puppets)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Cancelled.", view=None)


class ReportView(discord.ui.View):
    """Persistent view attached to every daily report."""
    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Run JunkDaJunk", style=discord.ButtonStyle.primary,
                       custom_id="puppetstate:jdj")
    async def jdj(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.cog.bot.is_owner(interaction.user):
            return await interaction.response.send_message("Owner only.", ephemeral=True)
        puppets = await self.cog.config.last_report_puppets() or await self.cog.config.puppets()
        await interaction.response.send_message(
            f"Run JunkDaJunk on {len(puppets)} puppet(s) with configured rules?",
            view=ConfirmView(self.cog, puppets), ephemeral=True)


class PuppetState(commands.Cog):
    """Daily NationStates puppet state report + JunkDaJunk."""

    def __init__(self, bot):
        self.bot = bot
        self.config = Config.get_conf(self, identifier=0x50555054, force_registration=True)
        self.config.register_global(
            puppets=[], passwords={}, shared_password=None, main_nation=None,
            report_channel_id=None, scan_time="09:00", silent_no_change=True,
            last_login={}, last_scan_date=None, last_report_puppets=[],
            jdj=DEFAULT_JDJ,
        )
        self.api = NSApi()
        self._task = None
        self._jdj_running = False

    async def cog_load(self):
        self.bot.add_view(ReportView(self))
        self._task = asyncio.create_task(self._daily_loop())

    def cog_unload(self):
        if self._task:
            self._task.cancel()
        asyncio.create_task(self.api.close())

    # ---------- helpers ----------
    async def _password_for(self, nation: str):
        passwords = await self.config.passwords()
        return passwords.get(canon(nation)) or await self.config.shared_password()

    async def _api(self) -> NSApi:
        self.api.main_nation = await self.config.main_nation() or "unknown"
        return self.api

    async def scan(self) -> tuple[list[dict], list[str]]:
        """Return (changed states, errors). Updates stored last-login."""
        api = await self._api()
        puppets = await self.config.puppets()
        stored = dict(await self.config.last_login())
        changed, errors = [], []
        for nation in puppets:
            try:
                current = await api.lastlogin(nation)
            except Exception as e:  # noqa: BLE001 - report, don't crash scan
                errors.append(f"{nation}: {e}")
                continue
            if login_changed(stored.get(canon(nation)), current):
                try:
                    state = await api.card_state(nation, await self._password_for(nation))
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{nation}: {e}")
                    state = {}
                changed.append({"nation": nation, **state})
            if current is not None:
                stored[canon(nation)] = current
        await self.config.last_login.set(stored)
        return changed, errors

    def build_report(self, changed: list[dict], total: int, errors: list[str]) -> discord.Embed:
        embed = discord.Embed(
            title="Puppet state — daily report",
            description=f"{len(changed)} of {total} puppet(s) logged in since last scan.",
            color=discord.Color.gold(),
            timestamp=datetime.datetime.now(datetime.timezone.utc))
        for state in changed[:25]:
            embed.add_field(name=state["nation"], value=report_line(state), inline=False)
        if len(changed) > 25:
            embed.add_field(name="…", value=f"and {len(changed) - 25} more", inline=False)
        if errors:
            embed.add_field(name="Errors", value="\n".join(errors[:10])[:1000], inline=False)
        return embed

    async def run_scan_and_report(self, force: bool = False) -> str:
        channel_id = await self.config.report_channel_id()
        if not channel_id:
            return "No report channel set. Use `puppets channel #channel`."
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            return "Report channel not found (bot may lack access)."
        changed, errors = await self.scan()
        total = len(await self.config.puppets())
        await self.config.last_report_puppets.set([c["nation"] for c in changed])
        if not changed and await self.config.silent_no_change() and not force:
            return "No new logins; silent (no report sent)."
        await channel.send(embed=self.build_report(changed, total, errors),
                           view=ReportView(self))
        return f"Report sent: {len(changed)} changed puppet(s)."

    async def _daily_loop(self):
        await self.bot.wait_until_ready()
        while True:
            try:
                now = datetime.datetime.now()
                scan_time = await self.config.scan_time() or "09:00"
                hh, mm = (int(x) for x in scan_time.split(":"))
                today = now.date().isoformat()
                if (now.hour, now.minute) >= (hh, mm) and \
                        await self.config.last_scan_date() != today:
                    await self.config.last_scan_date.set(today)
                    await self.run_scan_and_report()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("daily scan failed")
            await asyncio.sleep(60)

    # ---------- JunkDaJunk ----------
    async def run_jdj(self, message, puppets: list[str]):
        if self._jdj_running:
            return await message.edit(content="JunkDaJunk already running.")
        self._jdj_running = True
        api = await self._api()
        cfg = await self.config.jdj()
        main = await self.config.main_nation()
        totals = {"junked": 0, "gifted": 0, "skipped": 0, "errors": 0}
        market_cache: dict = {}
        try:
            for i, nation in enumerate(puppets, 1):
                password = await self._password_for(nation)
                if not password:
                    totals["errors"] += 1
                    continue
                try:
                    cards = await api.deck(nation)
                except Exception:  # noqa: BLE001
                    totals["errors"] += 1
                    continue
                for card in cards:
                    if cfg.get("max_per_run") and \
                            totals["junked"] + totals["gifted"] >= cfg["max_per_run"]:
                        break
                    if card["mv"] is None and card["bid"] is None:
                        key = (card["cardid"], card["season"])
                        if key not in market_cache:
                            try:
                                market_cache[key] = await api.card_market(*key)
                            except Exception:  # noqa: BLE001
                                market_cache[key] = {"mv": None, "bid": None}
                        card.update(market_cache[key])
                    action = decide(card, cfg)
                    if action == "skip":
                        totals["skipped"] += 1
                        continue
                    if action == "gift" and (not main or canon(nation) == canon(main)):
                        totals["skipped"] += 1
                        continue
                    ok, _msg = await api.card_command(
                        "giftcard" if action == "gift" else "junkcard",
                        nation, password, card["cardid"], card["season"],
                        to=canon(main) if action == "gift" else None)
                    totals["gifted" if action == "gift" else "junked"] += 1 if ok else 0
                    totals["errors"] += 0 if ok else 1
                await message.edit(content=(
                    f"JunkDaJunk {i}/{len(puppets)} puppets… "
                    f"junked {totals['junked']}, gifted {totals['gifted']}, "
                    f"skipped {totals['skipped']}, errors {totals['errors']}"))
            await message.edit(content=(
                f"JunkDaJunk done. Junked **{totals['junked']}**, "
                f"gifted **{totals['gifted']}** to {main}, "
                f"skipped {totals['skipped']}, errors {totals['errors']}."))
        finally:
            self._jdj_running = False

    # ---------- commands (owner only) ----------
    @commands.group(name="puppets", invoke_without_command=True)
    @checks.is_owner()
    async def puppets(self, ctx):
        await ctx.send_help()

    @puppets.command(name="add")
    @checks.is_owner()
    async def puppets_add(self, ctx, *nations: str):
        """Add puppets (space separated; underscores for spaces in names)."""
        current = await self.config.puppets()
        added = [n for n in nations if canon(n) not in {canon(c) for c in current}]
        await self.config.puppets.set(current + added)
        await ctx.send(f"Added {len(added)}; {len(current) + len(added)} puppets total.")

    @puppets.command(name="remove")
    @checks.is_owner()
    async def puppets_remove(self, ctx, *nations: str):
        drop = {canon(n) for n in nations}
        current = [p for p in await self.config.puppets() if canon(p) not in drop]
        await self.config.puppets.set(current)
        await ctx.send(f"{len(current)} puppets remain.")

    @puppets.command(name="list")
    @checks.is_owner()
    async def puppets_list(self, ctx):
        puppets = await self.config.puppets()
        await ctx.send("\n".join(puppets)[:1900] or "No puppets configured.")

    @puppets.command(name="password")
    @checks.is_owner()
    async def puppets_password(self, ctx, password: str, nation: str = None):
        """Set shared password, or per-nation override. DM ONLY."""
        if not is_dm(str(ctx.channel.type)):
            return await ctx.send(
                "⚠️ Passwords by DM only — that message is visible here; "
                "delete it and DM me instead. Nothing was saved.")
        if nation:
            passwords = dict(await self.config.passwords())
            passwords[canon(nation)] = password
            await self.config.passwords.set(passwords)
            await ctx.send(f"Password saved for {nation}.")
        else:
            await self.config.shared_password.set(password)
            await ctx.send("Shared password saved.")

    @puppets.command(name="main")
    @checks.is_owner()
    async def puppets_main(self, ctx, nation: str):
        """Set main nation (gift target + User-Agent identity)."""
        await self.config.main_nation.set(nation)
        await ctx.send(f"Main nation set to {nation}.")

    @puppets.command(name="channel")
    @checks.is_owner()
    async def puppets_channel(self, ctx, channel: discord.TextChannel):
        await self.config.report_channel_id.set(channel.id)
        await ctx.send(f"Daily report channel set to {channel.mention}.")

    @puppets.command(name="time")
    @checks.is_owner()
    async def puppets_time(self, ctx, hhmm: str):
        """Daily scan time HH:MM (server local time)."""
        try:
            hh, mm = (int(x) for x in hhmm.split(":"))
            assert 0 <= hh < 24 and 0 <= mm < 60
        except (ValueError, AssertionError):
            return await ctx.send("Use HH:MM, e.g. 09:00.")
        await self.config.scan_time.set(f"{hh:02d}:{mm:02d}")
        await ctx.send(f"Daily scan at {hh:02d}:{mm:02d} server time.")

    @puppets.command(name="silent")
    @checks.is_owner()
    async def puppets_silent(self, ctx, on_off: bool):
        """Silent when no new logins (true/false)."""
        await self.config.silent_no_change.set(on_off)
        await ctx.send(f"Silent on no change: {on_off}.")

    @puppets.command(name="scan")
    @checks.is_owner()
    async def puppets_scan(self, ctx):
        """Run the scan now and post the report."""
        await ctx.send(await self.run_scan_and_report(force=True))

    @puppets.command(name="status")
    @checks.is_owner()
    async def puppets_status(self, ctx):
        puppets = await self.config.puppets()
        await ctx.send(
            f"Puppets: {len(puppets)} · Main: {await self.config.main_nation()} · "
            f"Channel: {await self.config.report_channel_id()} · "
            f"Scan: {await self.config.scan_time()} · "
            f"Shared password: {'set' if await self.config.shared_password() else 'not set'} · "
            f"Overrides: {len(await self.config.passwords())}")

    @puppets.command(name="jdj")
    @checks.is_owner()
    async def puppets_jdj(self, ctx, setting: str = None, value: str = None):
        """View/set JunkDaJunk rules: gift_over, legendary (true/false), max_per_run,
        junk_mv_<rarity>, junk_bid_<rarity>, whitelist_add <cardid[:season]>."""
        cfg = dict(await self.config.jdj())
        if setting is None:
            return await ctx.send(f"```{cfg}```"[:1900])
        if setting == "gift_over":
            cfg["gift_over"] = float(value)
        elif setting == "legendary":
            cfg["legendary_always_gift"] = value.lower() in ("true", "yes", "on", "1")
        elif setting == "max_per_run":
            cfg["max_per_run"] = int(value)
        elif setting.startswith(("junk_mv_", "junk_bid_")):
            kind = "junk_mv" if setting.startswith("junk_mv_") else "junk_bid"
            rarity = setting[len(kind) + 1:]
            cfg[kind] = {**cfg.get(kind, {}), rarity: float(value)}
        elif setting == "whitelist_add":
            cfg["whitelist"] = sorted(set(cfg.get("whitelist", [])) | {value})
        else:
            return await ctx.send("Unknown setting. See command help.")
        await self.config.jdj.set(cfg)
        await ctx.send(f"JDJ {setting} = {value}")
