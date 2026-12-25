# Saved answers

Complete answers from behulusport.com, saved on 2026-12-25. Times inside the files are UTC.

- **`public/`**: byte for byte as the server sent them. These need no login.
- **`session/`**: loaded with a signed-in player session. Before saving, I removed the player's own fields: `balance`, `bonus_balance`, `my_bets`, `me`, `masked_phone` and `game.my`. The rest is complete and only re-indented.

| File | Endpoint | Holds |
|---|---|---|
| `public/inout-games.json` | `/tg/api/inout/games` | 90 InOut games |
| `public/mancala-games.json` | `/tg/api/mancala/games?limit=200` | 117 Mancala games |
| `public/livevegas-games.json` | `/tg/api/livevegas/games` | 53 Live Vegas games |
| `public/bg-config.json`, `bg-lobby.json`, `bg-on.json` | `/tg/api/bg/config`, `lobby`, `on` | Bingo rooms and settings |
| `public/bg-card-1.json` | `/tg/api/bg/card?n=1` | Bingo card number 1 |
| `public/limits.json` | `/tg/api/limits` | Deposit and withdrawal limits |
| `public/ws-aviator_round.observed.json` | `wss://behulusport.com/tg/ws` | One Aviator crash message |
| `session/fast-keno-state.json`, `fast-keno-history.json` | `/tg/api/fast-keno/state`, `history` | Fast Keno, last 20 rounds |
| `session/new-keno-state.json`, `new-keno-history.json` | `/tg/api/new-keno/state`, `history` | Keno, last 20 rounds |
| `session/keno-state.json`, `keno-history.json` | `/tg/api/keno/state`, `history` | Quick Keno, last 20 rounds |
| `session/head-tail-state.json` | `/tg/api/state` | Head or Tail, a finished round |
| `session/aviator-state.json` | `/tg/api/aviator/state` | Aviator, last 10 crashes (oldest first) |
| `session/spin-state.json`, `dice-state.json`, `slot-state.json`, `roulette-state.json`, `poker-state.json` | `/tg/api/<game>/state` | Instant game settings and payouts |
| `session/bg-state-main.json`, `bg-state-quick.json` | `/tg/api/bg/state?room=main`, `quick` | Both bingo rooms |
| `session/2j-games.json` | `/tg/api/2j/games` | 154 2J games |

The recorder's tests read the `session/` files.
