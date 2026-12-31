"""NationStates API client + XML parsers.

API ONLY: every NationStates request goes to
https://www.nationstates.net/cgi-bin/api.cgi — the HTML site is never hit.

Rate-respecting: sequential requests with spacing, one 429 retry honoring
Retry-After. Descriptive User-Agent identifying the tool and main nation.
"""
from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET

API = "https://www.nationstates.net/cgi-bin/api.cgi"


def _text(root, tag):
    el = root.find(f".//{tag}")
    return el.text.strip() if el is not None and el.text else None


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def parse_lastlogin(xml: str):
    return _int(_text(ET.fromstring(xml), "LASTLOGIN"))


def parse_cards_info(xml: str) -> dict:
    """INFO shard: BANK, NUM_CARDS, DECK_VALUE. Capacity not exposed by API."""
    root = ET.fromstring(xml)
    return {"bank": _float(_text(root, "BANK")),
            "num_cards": _int(_text(root, "NUM_CARDS")),
            "deck_value": _float(_text(root, "DECK_VALUE")),
            "capacity": _int(_text(root, "DECK_CAPACITY") or _text(root, "CAPACITY"))}


def parse_packs(xml: str):
    root = ET.fromstring(xml)
    n = _int(_text(root, "NUM_PACKS"))
    if n is not None:
        return n
    packs = root.findall(".//PACK")
    return len(packs) if packs else None


def parse_issue_count(xml: str):
    return len(ET.fromstring(xml).findall(".//ISSUE"))


def parse_deck(xml: str) -> list[dict]:
    cards = []
    for el in ET.fromstring(xml).findall(".//CARD"):
        def t(tag):
            child = el.find(tag)
            return child.text.strip() if child is not None and child.text else None
        cards.append({
            "cardid": _int(t("CARDID")), "season": _int(t("SEASON")),
            "rarity": (t("RARITY") or "common").lower(),
            "mv": _float(t("MARKET_VALUE")), "bid": _float(t("HIGHEST_BID")),
        })
    return [c for c in cards if c["cardid"] is not None]


def parse_card_market(xml: str) -> dict:
    root = ET.fromstring(xml)
    bids = [b for b in (_float(e.text) for e in root.findall(".//BID/PRICE")) if b is not None]
    return {"mv": _float(_text(root, "MARKET_VALUE")),
            "bid": max(bids) if bids else None,
            "rarity": (_text(root, "RARITY") or "common").lower()}


def parse_command_result(xml: str) -> tuple[bool, str]:
    root = ET.fromstring(xml)
    err = _text(root, "ERROR")
    if err:
        return False, err
    if root.find(".//SUCCESS") is not None:
        return True, _text(root, "SUCCESS") or ""
    return False, "unrecognized API response"


class NSApi:
    def __init__(self, main_nation: str = "", spacing: float = 0.7, session=None):
        self.main_nation = main_nation or "unknown"
        self.spacing = spacing
        self._session = session
        self._lock = asyncio.Lock()
        self._last = 0.0

    @property
    def user_agent(self) -> str:
        return f"PuppetState Red cog (JunkDaJunk-style) used by {self.main_nation}"

    async def _get_session(self):
        if self._session is None:
            import aiohttp
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self):
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def request(self, params: dict, password: str | None = None,
                      pin: str | None = None) -> tuple[int, str, dict]:
        """One API request. Returns (status, body, headers). Sequential + spaced."""
        async with self._lock:
            loop = asyncio.get_event_loop()
            wait = self.spacing - (loop.time() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            session = await self._get_session()
            headers = {"User-Agent": self.user_agent}
            if password:
                headers["X-Password"] = password
            if pin:
                headers["X-Pin"] = pin
            async with session.get(API, params=params, headers=headers) as resp:
                body = await resp.text()
                self._last = loop.time()
                if resp.status == 429:
                    retry = float(resp.headers.get("Retry-After", "5"))
                    await asyncio.sleep(min(retry, 60))
                    async with session.get(API, params=params, headers=headers) as r2:
                        body = await r2.text()
                        self._last = loop.time()
                        return r2.status, body, dict(r2.headers)
                return resp.status, body, dict(resp.headers)

    async def lastlogin(self, nation: str):
        _, body, _ = await self.request({"nation": nation, "q": "lastlogin"})
        return parse_lastlogin(body)

    async def card_state(self, nation: str, password: str | None) -> dict:
        """Bank/cards/deck+junk value/packs/issues, all via api.cgi.

        Gold Retriever-style: deck value from INFO DECK_VALUE, junk value
        summed from deck card rarities. Packs+issues are private shards.
        """
        from .logic import junk_value
        state = {}
        _, body, _ = await self.request({"nation": nation, "q": "cards+info"})
        state.update(parse_cards_info(body))
        _, body, _ = await self.request({"nation": nation, "q": "cards+deck"})
        state["junk_value"] = junk_value(parse_deck(body))
        if password:
            _, body, _ = await self.request(
                {"nation": nation, "q": "issues+packs"}, password=password)
            state["packs"] = parse_packs(body)
            state["issues"] = parse_issue_count(body)
        else:
            state["packs"] = state["issues"] = None
        return state

    async def deck(self, nation: str) -> list[dict]:
        _, body, _ = await self.request({"nation": nation, "q": "cards+deck"})
        return parse_deck(body)

    async def card_market(self, cardid: int, season: int) -> dict:
        _, body, _ = await self.request(
            {"q": "card+info+markets", "cardid": cardid, "season": season})
        return parse_card_market(body)

    async def card_command(self, command: str, nation: str, password: str,
                           cardid: int, season: int, to: str | None = None) -> tuple[bool, str]:
        """junkcard/giftcard prepare -> execute. Returns (ok, message)."""
        params = {"nation": nation, "c": command, "cardid": cardid,
                  "season": season, "mode": "prepare"}
        if to:
            params["to"] = to
        status, body, headers = await self.request(params, password=password)
        ok, msg = parse_command_result(body)
        if not ok:
            return False, f"prepare failed: {msg}"
        token = msg.strip()
        pin = headers.get("X-Pin") or headers.get("x-pin")
        params = {**params, "mode": "execute", "token": token}
        status, body, _ = await self.request(params, pin=pin, password=None if pin else password)
        ok, msg = parse_command_result(body)
        return ok, msg if ok else f"execute failed: {msg}"
