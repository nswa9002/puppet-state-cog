"""Discord-free logic: login-change detection, report lines, junk/gift decisions."""
from __future__ import annotations

RARITIES = ["common", "uncommon", "rare", "ultra-rare", "epic", "legendary"]
JUNK_VALUE = {"common": 0.01, "uncommon": 0.05, "rare": 0.10,
              "ultra-rare": 0.20, "epic": 0.50, "legendary": 1.00}

DEFAULT_JDJ = {
    "gift_over": 1.00,            # value strictly over this -> gift to main
    "legendary_always_gift": True,
    # junk when MV <= threshold AND (no bid or bid <= bid threshold)
    "junk_mv": {"common": 0.05, "uncommon": 0.10, "rare": 0.20,
                "ultra-rare": 0.40, "epic": 1.00, "legendary": 0.0},
    "junk_bid": {"common": 0.05, "uncommon": 0.10, "rare": 0.20,
                 "ultra-rare": 0.40, "epic": 1.00, "legendary": 0.0},
    "whitelist": [],              # "cardid" or "cardid:season"
    "max_per_run": 0,             # 0 = unlimited
}


def canon(name: str) -> str:
    return name.strip().lower().replace(" ", "_")


def login_changed(previous, current) -> bool:
    """True if current last-login is newer than stored. First sight = baseline, not a change."""
    if current is None:
        return False
    if previous is None:
        return False
    return int(current) > int(previous)


def decide(card: dict, cfg: dict) -> str:
    """Return 'gift' | 'junk' | 'skip' for one card.

    card: {cardid, season, rarity, mv (float|None), bid (float|None)}
    Rules (mirroring the farm-sheet rules):
      - whitelisted -> skip
      - legendary -> gift (if enabled)
      - value = max(MV, bid); value > gift_over -> gift (gift beats junk)
      - bid present and MV present and bid < MV -> never junk-value it away: skip
        (it may sell later; JDJ here only junks/gifts)
      - MV and bid both at/under per-rarity junk thresholds -> junk
      - otherwise skip
    """
    cfg = {**DEFAULT_JDJ, **(cfg or {})}
    rarity = (card.get("rarity") or "common").lower()
    wl = set(cfg.get("whitelist") or [])
    if str(card.get("cardid")) in wl or f"{card.get('cardid')}:{card.get('season')}" in wl:
        return "skip"
    mv, bid = card.get("mv"), card.get("bid")
    value = max([v for v in (mv, bid) if v is not None], default=None)
    if rarity == "legendary" and cfg.get("legendary_always_gift", True):
        return "gift"
    if value is not None and value > float(cfg.get("gift_over", 1.00)):
        return "gift"
    if mv is not None and bid is not None and bid < mv:
        return "skip"
    mv_cap = float((cfg.get("junk_mv") or {}).get(rarity, 0.0))
    bid_cap = float((cfg.get("junk_bid") or {}).get(rarity, 0.0))
    if mv is not None and mv > mv_cap:
        return "skip"
    if bid is not None and bid > bid_cap:
        return "skip"
    if mv is None and bid is None:
        return "skip"  # unknown value: never junk blind
    return "junk"


def junk_value(cards: list[dict]) -> float:
    """Gold Retriever-style junk value: sum of per-rarity junk values."""
    return round(sum(JUNK_VALUE.get((c.get("rarity") or "common").lower(), 0.01)
                     for c in cards), 2)


def report_line(state: dict) -> str:
    """One puppet's daily-report line."""
    bank = state.get("bank")
    cards = state.get("num_cards")
    cap = state.get("capacity")
    packs = state.get("packs")
    issues = state.get("issues")
    parts = []
    parts.append(f"Bank **{bank:.2f}**" if isinstance(bank, (int, float)) else "Bank ?")
    for label, key in (("Deck value", "deck_value"), ("Junk value", "junk_value")):
        v = state.get(key)
        if isinstance(v, (int, float)):
            parts.append(f"{label} **{v:.2f}**")
    if cards is not None and cap:
        parts.append(f"Cards **{cards}/{cap}** ({cards * 100 // cap}%)")
    elif cards is not None:
        parts.append(f"Cards **{cards}** (capacity n/a via API)")
    if packs is not None:
        parts.append(f"Packs **{packs}**")
    if issues is not None:
        parts.append(f"Issues **{issues}**")
    return " · ".join(parts)


def is_dm(channel_type: str) -> bool:
    return channel_type in ("private", "dm")
