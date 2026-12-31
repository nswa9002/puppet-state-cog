import asyncio
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

# --- cog import smoke test with stubbed Red ---
def install_red_stubs():
    redbot = types.ModuleType("redbot")
    core = types.ModuleType("redbot.core")
    commands_mod = types.ModuleType("redbot.core.commands")
    checks_mod = types.ModuleType("redbot.core.checks")

    def _decorator(*dargs, **dkwargs):
        if len(dargs) == 1 and callable(dargs[0]) and not dkwargs:
            return dargs[0]
        return lambda fn: fn

    class FakeGroup:
        def __init__(self, fn=None, **k):
            self.fn = fn
        def command(self, *a, **k):
            return _decorator(*a, **k)
        def group(self, *a, **k):
            return lambda fn: FakeGroup(fn)

    def group_decorator(*dargs, **dkwargs):
        if len(dargs) == 1 and callable(dargs[0]) and not dkwargs:
            return FakeGroup(dargs[0])
        return lambda fn: FakeGroup(fn)

    class _Value:
        def __init__(self, v=None):
            self.v = v
        async def __call__(self):
            return self.v
        async def set(self, v):
            self.v = v

    class FakeConfig:
        def __init__(self):
            self._vals = {}
        @classmethod
        def get_conf(cls, *a, **k):
            return cls()
        def register_global(self, **k):
            self._vals = {key: _Value(v) for key, v in k.items()}
        def __getattr__(self, name):
            return self._vals[name]

    commands_mod.Cog = object
    commands_mod.group = group_decorator
    commands_mod.command = _decorator
    checks_mod.is_owner = lambda: _decorator()
    core.commands, core.Config, core.checks = commands_mod, FakeConfig, checks_mod
    redbot.core = core
    sys.modules.update({"redbot": redbot, "redbot.core": core,
                        "redbot.core.commands": commands_mod,
                        "redbot.core.checks": checks_mod})

install_red_stubs()

from puppetstate.logic import (DEFAULT_JDJ, decide, is_dm, junk_value,
                               login_changed, report_line)
from puppetstate.nsapi import (parse_card_market, parse_cards_info,
                               parse_command_result, parse_deck,
                               parse_issue_count, parse_lastlogin, parse_packs)

# --- login detection ---
assert login_changed(100, 200) is True
assert login_changed(200, 200) is False
assert login_changed(None, 200) is False  # first sight = baseline
assert login_changed(100, None) is False

# --- parsers (mock API XML) ---
assert parse_lastlogin("<NATION><LASTLOGIN>1735689600</LASTLOGIN></NATION>") == 1735689600
info = parse_cards_info("<CARDS><INFO><BANK>163.00</BANK><NUM_CARDS>340</NUM_CARDS>"
                        "<DECK_VALUE>512.34</DECK_VALUE></INFO></CARDS>")
assert info == {"bank": 163.0, "num_cards": 340, "deck_value": 512.34, "capacity": None}
assert junk_value([{"rarity": "common"}, {"rarity": "rare"},
                   {"rarity": "legendary"}, {"rarity": "epic"}]) == 1.61
assert parse_packs("<NATION><PACKS><PACK/><PACK/></PACKS></NATION>") == 2
assert parse_issue_count("<NATION><ISSUES><ISSUE/><ISSUE/><ISSUE/></ISSUES></NATION>") == 3
deck = parse_deck("<CARDS><DECK><CARD><CARDID>123</CARDID><SEASON>4</SEASON>"
                  "<RARITY>rare</RARITY></CARD></DECK></CARDS>")
assert deck[0]["cardid"] == 123 and deck[0]["rarity"] == "rare"
mkt = parse_card_market("<CARD><INFO><MARKET_VALUE>0.50</MARKET_VALUE><RARITY>epic</RARITY></INFO>"
                        "<MARKETS><BIDS><BID><PRICE>0.30</PRICE></BID>"
                        "<BID><PRICE>0.45</PRICE></BID></BIDS></MARKETS></CARD>")
assert mkt == {"mv": 0.5, "bid": 0.45, "rarity": "epic"}
assert parse_command_result("<NATION><SUCCESS>tok123</SUCCESS></NATION>") == (True, "tok123")
assert parse_command_result("<NATION><ERROR>Bad password</ERROR></NATION>")[0] is False

# --- report build ---
line = report_line({"bank": 163.0, "deck_value": 512.34, "junk_value": 21.50,
                    "num_cards": 340, "capacity": 500, "packs": 2, "issues": 3})
assert "163.00" in line and "Deck value **512.34**" in line
assert "Junk value **21.50**" in line and "340/500" in line and "Packs **2**" in line
assert "capacity n/a" in report_line({"bank": 1.0, "num_cards": 10, "capacity": None})

# --- junk/gift decisions ---
def card(rarity="common", mv=None, bid=None, cardid=1, season=4):
    return {"cardid": cardid, "season": season, "rarity": rarity, "mv": mv, "bid": bid}

assert decide(card("legendary", mv=0.05), DEFAULT_JDJ) == "gift"
assert decide(card("common", mv=1.50), DEFAULT_JDJ) == "gift"       # over 1
assert decide(card("common", mv=1.00, bid=1.00), DEFAULT_JDJ) == "skip"  # not over; above junk caps
assert decide(card("common", mv=0.03, bid=0.03), DEFAULT_JDJ) == "junk"
assert decide(card("common", mv=0.03, bid=None), DEFAULT_JDJ) == "junk"
assert decide(card("rare", mv=0.50, bid=0.30), DEFAULT_JDJ) == "skip"  # bid < MV
assert decide(card("epic", mv=0.90, bid=0.95), DEFAULT_JDJ) == "junk"  # under epic caps, bid>=MV
assert decide(card("common", mv=None, bid=None), DEFAULT_JDJ) == "skip"  # never junk blind
cfg = {**DEFAULT_JDJ, "whitelist": ["1:4"]}
assert decide(card("common", mv=0.01), cfg) == "skip"

# --- password DM-only guard ---
assert is_dm("private") and not is_dm("text")

from puppetstate.puppetstate import PuppetState, ReportView  # noqa: E402

cog = PuppetState(bot=MagicMock())
view = ReportView(cog)
assert view.children[0].custom_id == "puppetstate:jdj"
embed = cog.build_report(
    [{"nation": "puppet_one", "bank": 10.0, "num_cards": 5, "capacity": None,
      "packs": 1, "issues": 2}], total=3, errors=[])
assert "1 of 3" in embed.description

# scan with mock API: only changed puppet reported, baseline stored
class FakeApi:
    main_nation = "main_nation"
    async def lastlogin(self, nation):
        return {"puppet_one": 200, "puppet_two": 100}[nation]
    async def card_state(self, nation, password):
        return {"bank": 5.0, "num_cards": 10, "capacity": None, "packs": 1, "issues": 1}

async def _scan_test():
    cog.api = FakeApi()
    await cog.config.puppets.set(["puppet_one", "puppet_two"])
    await cog.config.last_login.set({"puppet_one": 100, "puppet_two": 100})
    changed, errors = await cog.scan()
    assert [c["nation"] for c in changed] == ["puppet_one"] and not errors
    assert (await cog.config.last_login())["puppet_one"] == 200

asyncio.run(_scan_test())

# --- API-only guarantee: the only NationStates URL in the package is api.cgi ---
import re
pkg = Path(__file__).parent.parent / "puppetstate"
urls = []
for f in pkg.glob("*.py"):
    urls += re.findall(r"https?://[^\s\"')]+", f.read_text())
ns_urls = [u for u in urls if "nationstates" in u]
assert set(ns_urls) == {"https://www.nationstates.net/cgi-bin/api.cgi"}, ns_urls

print("all tests passed")
