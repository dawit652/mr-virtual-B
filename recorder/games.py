"""Turn behulusport.com API answers into Round records. Pure functions, so they are easy to test."""
from __future__ import annotations

from dataclasses import dataclass

# Recorder name -> what the site's lobby calls it, and where the rounds come from.
GAMES = {
    "fast_keno": "Fast Keno: /tg/api/fast-keno/history",
    "keno": "Keno: /tg/api/new-keno/state + /history",
    "quick_keno": "Quick Keno: /tg/api/keno/history",
    "head_tail": "Head or Tail: /tg/api/state",
    "aviator": "Aviator: wss://.../tg/ws (+ /tg/api/aviator/state)",
}


@dataclass
class Round:
    game: str                     # a key of GAMES
    round_id: int
    result: dict                  # drawn numbers, coins or crash point
    closed_at: str | None = None  # the site's own time for the round (ISO UTC), when it gives one
    source: str = ""              # history | state | ws | state-history


def _is_draw(drawn) -> bool:
    return (isinstance(drawn, list) and len(drawn) == 20
            and all(isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 80 for n in drawn))


def keno_sides(drawn: list[int]) -> list[str]:
    """Keno side-bet winners worked out from the numbers. evens / odd: more even / odd numbers.
    heads / tails: more numbers in 1-40 / 41-80. A 10-10 split wins neither side of that pair.
    Matches the site's side_result on the rounds checked (6569: tails; 6574: evens, heads)."""
    even = sum(1 for n in drawn if n % 2 == 0)
    low = sum(1 for n in drawn if n <= 40)
    sides = []
    if even != 10:
        sides.append("evens" if even > 10 else "odd")
    if low != 10:
        sides.append("heads" if low > 10 else "tails")
    return sides


def keno_history(game: str, data: dict, time_key: str) -> list[Round]:
    """Rounds from a keno /history answer (the 20 latest rounds, newest first)."""
    rounds = []
    for item in (data or {}).get("history") or []:
        rid, drawn = item.get("round_id"), item.get("drawn")
        if not (isinstance(rid, int) and _is_draw(drawn)):
            continue
        result: dict = {"drawn": drawn}
        if game == "keno":  # history has no side result: work it out, and say so
            result["side_result"] = keno_sides(drawn)
            result["side_result_from"] = "derived"
        rounds.append(Round(game, rid, result, item.get(time_key), "history"))
    return rounds


def keno_state(data: dict) -> Round | None:
    """Keno (/new-keno/state) once the draw is out (status drawing or resolved), with the site's side result."""
    rnd = (data or {}).get("round") or {}
    drawn, sides = rnd.get("drawn"), rnd.get("side_result")
    if rnd.get("status") not in ("drawing", "resolved") or not isinstance(rnd.get("round_id"), int):
        return None
    if not _is_draw(drawn):
        return None
    if isinstance(sides, list):
        result = {"drawn": drawn, "side_result": sides, "side_result_from": "server"}
    else:  # the site left it out: never record a guess as the site's own word
        result = {"drawn": drawn, "side_result": keno_sides(drawn), "side_result_from": "derived"}
    return Round("keno", rnd["round_id"], result, None, "state")


def head_tail_state(data: dict) -> Round | None:
    """Head or Tail (/state) once resolved: six coins, each HEAD or TAIL."""
    rnd = (data or {}).get("round") or {}
    coins = rnd.get("coins") or []
    if rnd.get("status") != "resolved" or not isinstance(rnd.get("round_id"), int):
        return None
    if len(coins) != 6 or any(c not in ("HEAD", "TAIL") for c in coins):
        return None
    return Round("head_tail", rnd["round_id"], {"coins": list(coins), "heads": coins.count("HEAD")}, None, "state")


def aviator_ws(message: dict) -> Round | None:
    """An aviator_round message from the push socket, once the plane has crashed."""
    if not isinstance(message, dict) or message.get("type") != "aviator_round" or message.get("status") != "crashed":
        return None
    rid, crash = message.get("round_id"), message.get("crash_point")
    if isinstance(rid, int) and isinstance(crash, (int, float)) and not isinstance(crash, bool):
        return Round("aviator", rid, {"crash_point": float(crash)}, None, "ws")
    return None


def aviator_state_history(data: dict) -> list[Round]:
    """Crash points from /aviator/state. Its history is the last 10 crashes, OLDEST first. While the current
    round is betting or flying, the last entry is the round before it. Skipped while the status is crashed,
    to stay clear of the moment the list updates."""
    rnd = (data or {}).get("round") or {}
    rid = rnd.get("round_id")
    if not isinstance(rid, int) or rnd.get("status") not in ("betting", "flying"):
        return []
    rounds = []
    for back, crash in enumerate(reversed((data or {}).get("history") or [])):
        if isinstance(crash, (int, float)) and not isinstance(crash, bool) and rid - 1 - back > 0:
            rounds.append(Round("aviator", rid - 1 - back, {"crash_point": float(crash)}, None, "state-history"))
    return rounds


def merge_result(old: dict, new: dict) -> tuple[dict, list[str]]:
    """Combine a stored result with a fresh reading of the same round. Missing details are filled in; the
    site's own side result replaces a derived one. Any other difference keeps the stored value and is reported."""
    merged, notes = dict(old), []
    server_side = new.get("side_result_from") == "server" and old.get("side_result_from") != "server"
    for key, value in new.items():
        if value is None:
            continue
        if merged.get(key) is None:
            merged[key] = value
        elif merged[key] != value:
            if server_side and key in ("side_result", "side_result_from"):
                if key == "side_result":
                    notes.append(f"derived side result {merged[key]} differs from the site's {value}")
                merged[key] = value
            else:
                notes.append(f"{key}: kept {merged[key]!r}, the new reading said {value!r}")
    return merged, notes


def describe(rnd: Round) -> str:
    """One readable line for the log."""
    r = rnd.result
    if rnd.game in ("fast_keno", "quick_keno", "keno"):
        text = "drawn " + " ".join(str(n) for n in sorted(r["drawn"]))
        if rnd.game == "keno":
            text += "  sides " + (",".join(r.get("side_result") or []) or "none")
    elif rnd.game == "head_tail":
        text = "".join(c[0] for c in r["coins"]) + f"  ({r['heads']} heads)"
    elif rnd.game == "aviator":
        text = f"crashed at {r['crash_point']:.2f}x"
    else:
        text = str(r)
    return f"{rnd.game:<10} #{rnd.round_id:<7} {text}"
