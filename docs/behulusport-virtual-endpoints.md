# behulusport.com ("B Bet"): virtual games endpoint map

Discovered on 2026-12-25. Method: I read the site's own JavaScript and watched the network traffic of a logged-out visitor. Later the same day, with you signed in to your own account in the browser pane, I loaded every in-house game's read endpoints (GET only) and checked the fields against the live responses. I also launched every provider game once to see [where it opens](#where-each-game-opens). I placed no bets.

Machine-readable version: [`endpoints/behulusport.json`](../endpoints/behulusport.json), with every provider game's address in [`endpoints/provider-launches.json`](../endpoints/provider-launches.json). Complete saved responses, with balance and personal fields removed: [`samples/`](../samples/README.md).

Source versions read: `index.html` (Last-Modified 2026-12-24), `football-v2.js?v=bb1_bs4_bt3`, `fv2-pro.js?v=s524`, `s522-fk.js?v=1`, `new-keno.js?v=s231`, `keno1.html?v=s463`, `/tg/bingo` (s552 to s930), `2j-lobby.js?v=s262_bt3`. The site renames these files often. When something breaks, check the `?v=` tags first.

## Basics

| | |
|---|---|
| App | Telegram mini-app served at `https://behulusport.com/tg/`. The root URL serves the same page. |
| API root | `https://behulusport.com/tg/api/` (JSON, nginx) |
| Player session | **Required for every in-house game read.** Without one you get `401 {"error":"unauthorized"}`. |
| In Telegram | `initData` = `Telegram.WebApp.initData`. It goes in `?initData=` on GETs and in a `"initData"` field of POST JSON bodies. |
| In a browser | `POST /tg/api/web-login {initData:"", phone, password}` sets a session cookie. Later calls send `initData=` empty and the cookie carries the session. Sign-up is `POST /tg/api/web-signup`. Verified: once signed in, every game call returns 200 with `initData` empty. |
| Your account | `GET /tg/api/auth/status` → `{masked_phone, verified}`. Every game `state` also returns your own `balance` and `bonus_balance`. |
| Stakes | 10 to 5,000 ETB on every in-house game (`min_stake`, `max_stake`) |
| Times | Keno histories use ISO UTC (`closed_at`, `drawn_at`). Bingo uses epoch milliseconds (`now`, `reg_end`). The UI shows East Africa Time (UTC+3). |
| Money | ETB |

**Shared-round games** (fast keno, keno, quick keno, Head or Tail, aviator, bingo) have rounds that every player sees. **Instant games** (spin, dice, slots, roulette, poker) are separate RNG results for each player, so they have no shared rounds to read.

## In-house games (player session required)

All POST bodies are JSON and include `initData`.

### Fast Keno: lobby "Fast Keno" (`openFastKeno()`, `s522-fk.js`)
80 numbers, 20 balls drawn per round, 1 to 10 spots. **A new round about every 76 s** (measured over 19 rounds). Top payout 3,000× (10 of 10). The UI polls `/state` every 1.5 s.

| Method | Path | Notes |
|---|---|---|
| GET | `/tg/api/fast-keno/state?initData=` | `round{round_id,status:"betting"/"resolved",seconds_left,drawn[20],all_bets_count,my_bets}`, `paytable{spots:{hits:multiplier}}`, `hot_cold{hot[8],cold[8]}`, `freq_all{1..80}`, `pool_size`, `min_stake`, `max_stake`, `min_spots`, `max_spots`, `balance`, `bonus_balance` |
| GET | `/tg/api/fast-keno/history?initData=` | the 20 latest rounds: `history[]{round_id,drawn[20],closed_at}` |
| GET | `/tg/api/fast-keno/my-results?initData=` | the player's own tickets |
| GET | `/tg/api/fast-keno/recent-bets?initData=` | recent tickets (`items[]`, has `mine` flag) |
| GET | `/tg/api/fast-keno/round-bets?initData=` | live bet list for the current round (masked players) |
| POST | `/tg/api/fast-keno/bet` | `{initData, spots:[..], stake}` |

### Keno: lobby "Keno" (iframe `/tg/static/keno1.html#initData=…`, API `new-keno`)
Also used by the built-in `#page-new-keno` (`new-keno.js`). **A new round about every 109 s.** Top payout 10,000×. Side-bet odds come from the server's `side_mult`: `heads`, `tails`, `evens` and `odd` all pay 1.7× right now. (The ×2 and ×4 values in `new-keno.js` are only client defaults.) Multi-draw uses `repeatCount`. The iframe polls `/state` every 1 s.

A round goes `betting` → `drawing` → `resolved`, and the numbers and side result stay readable for about 35 s. Side bets follow the majority of the 20 numbers: more even than odd wins `evens`, more odd wins `odd`, more from 1 to 40 wins `heads`, more from 41 to 80 wins `tails`. A 10–10 split wins neither side of that pair. I checked this against two live rounds (6569 and 6574).

| Method | Path | Notes |
|---|---|---|
| GET | `/tg/api/new-keno/state?initData=` | `round{round_id,status:"betting"/"drawing"/"resolved",seconds_left,drawn[20],side_result[],my_bets}`, `paytable`, `side_mult`, `hot_cold`, `freq_all`, `pool_size`, `min/max_stake`, `min/max_spots`, `balance` |
| GET | `/tg/api/new-keno/history?initData=` | the 20 latest rounds: `history[]{round_id,drawn[20],drawn_at}` |
| GET | `/tg/api/new-keno/tickets?initData=` | `tickets[]{round_id,spots,sides,hits,stake,payout,result}` |
| POST | `/tg/api/new-keno/bet` | `{initData, spots, sides, stake, repeatCount}` |

### Quick Keno: lobby "Quick Keno" (`showPage('keno')`, original keno in `index.html`)
**A new round every 60 s.** Same paytable as Fast Keno. The UI polls `/state` every 1.5 s.

| Method | Path | Notes |
|---|---|---|
| GET | `/tg/api/keno/state?initData=` | `round{round_id,status:"betting"/…,seconds_left,all_bets_count,my_bets}`, `paytable`, `hot_cold`, `pool_size`, `min/max_stake`, `min/max_spots`, `balance`, `bonus_balance` |
| GET | `/tg/api/keno/history?initData=` | the 20 latest rounds: `history[]{round_id,drawn[20],closed_at}` |
| GET | `/tg/api/keno/my-results?initData=` | `results[]`, `total_tickets` |
| POST | `/tg/api/keno/bet` | `{initData, spots, stake}` |

### Head or Tail: lobby "Head or Tail" (`#page-game-play`)
Six coins per round, and you call HEAD or TAIL on any of them. Odds depend on how many coins you call: 1 → 1.9×, 2 → 3.7×, 3 → 7.5×, 4 → 15×, 5 → 30×, 6 → 60×. **A new round about every 95 s**: 60 s of `betting`, about 3 s `closed`, then about 32 s `resolved`. The site has no history call for this game, so a round you miss is gone. The UI polls every 1.5 s.

| Method | Path | Notes |
|---|---|---|
| GET | `/tg/api/state?initData=` | `round{round_id,status:"betting"/"closed"/"resolved",seconds_left,coins[]}` (`coins` fills with 6 × "HEAD"/"TAIL" once the round is resolved), `odds`, `recent_bets`, `balance`, `bonus_balance` |
| POST | `/tg/api/bet` | `{initData, picks:{coin:"HEAD"/"TAIL"}, stake}` → `potential_win`, `odds`, `round`, `balance` |

### Aviator: in-house crash game
**A new round usually every 11 to 22 s**: 5 to 6 s of `betting`, then `flying`, then about 4 s `crashed`. High multipliers take longer: a 252× round lasted 38 s. The UI polls `/state` every 250 ms and also listens on the push socket (see below). When the 2J provider is switched on for a player, "Aviator" opens **2J's Aviator** instead of this one (`2j-lobby.js`).

| Method | Path | Notes |
|---|---|---|
| GET | `/tg/api/aviator/state?initData=` | `round{round_id,status:"betting"/"flying"/"crashed",seconds_left,live_bets[],total_bets,my_bets{1,2}}`, `history` (last 10 crash multipliers, **oldest first**, without round numbers: while round M is betting or flying, the last entry is round M−1), `balance`, `bonus_balance` |
| POST | `/tg/api/aviator/bet` | `{initData, stake, bet_slot, auto_cashout}` |
| POST | `/tg/api/aviator/cashout` | `{initData, bet_slot}` → `multiplier`, `payout` |

### Instant games (one RNG result per request, nothing shared)

| Game | Read (GET, poll) and its live config | Action (POST) | Result fields |
|---|---|---|---|
| Spin (wheel) | `/tg/api/spin/state` (5 s): `segments[8]{multiplier,weight}`. Weights out of 1,000: 0×→490, 1.2×→240, 1.5×→140, 2×→70, 3×→35, 5×→18, 10×→5, 25×→2, which works out to a 93.3% return. | `/tg/api/spin/play {initData, stake}` | `segment_index`, `multiplier`, `payout` |
| Dice | `/tg/api/dice/state` (5 s): `min_target` 2, `max_target` 98 | `/tg/api/dice/roll {initData, stake, target, direction}` | `roll`, `won`, `multiplier`, `payout` |
| Slots | `/tg/api/slot/state` (5 s): `payouts{any_pair 0.2, three_of_a_kind{7️⃣ 100, BAR 25, ⭐ 8, 🔔 3, 🍉 1.5, 🍋 0.9, 🍒 0.6}}`, `recent_spins` | `/tg/api/slot/spin {initData, stake}` | `reels`, `outcome`, `payout` |
| Roulette (European) | `/tg/api/roulette/state`: `payouts` (straight 36, split 18, street 12, corner and first_four 9, six_line 6, dozen and column 3, even-money bets 2), `wheel_order[37]`, `recent_numbers`, `hot`, `cold`, `colors_last_200`, `dozens_last_200` | `/tg/api/roulette/spin {initData, bets}` | `winning_number`, `total_payout` |
| Poker (Jacks or Better) | `/tg/api/poker/state` (8 s): `paytable` (royal flush 250, straight flush 50, four of a kind 25, full house 9, flush 6, straight 4, three of a kind 3, two pair 2, jacks or better 1), `current_hand`, `stake` | `/tg/api/poker/deal {initData, stake}`, then `/tg/api/poker/draw {initData, hold}` | `hand`, `category`, `payout` |

## Bingo: "1020 Bingo" (`/tg/bingo`) and "Quick Bingo" (`/tg/static/s552/quick.html?room=quick`)

**These endpoints are public. No session needed:**

| Method | Path | Returns |
|---|---|---|
| GET | `/tg/api/bg/on` | `{on, quick}`: whether each bingo is open |
| GET | `/tg/api/bg/lobby` | `now`, `jackpot{amount,calls,on}`, `rooms[]{id:"main"/"quick", name, status:"reg"/…, players, cards, prize, stake, reg_end, next_at, k, pattern, bonus, demo}` |
| GET | `/tg/api/bg/config` | room rules: `call_seconds` 4, `reg_seconds` 60, `claim_mode`, `claim_seconds`, `pattern` "3lines", `prize_mode` "percent", `prize_pct` 80, `pool` 100, `min_cards`/`max_cards`, `stake` 10 |
| GET | `/tg/api/bg/card?n=1..pool` | `{n, grid:[5×5]}`. Card numbers are fixed, so you can cache them. |
| GET | `/tg/api/bg/winners`, `/tg/api/bg/leaders` | `rows[]` (both were empty when checked) |

**These need a session.** GETs append `?initData=`. POSTs send JSON with `initData`.

| Method | Path | Notes |
|---|---|---|
| GET | `/tg/api/bg/state?room=main\|quick` | `game{id,code,no,k,status:"reg"/…,called[],taken[],cards_sold,players,prize,pool,reg_end,start_at,ended_at,winners[],claimed[],…}`, `room{…}`, `stats{hot,cold,jackpot,jp_calls,online}`, `me`, `now`, `chat`. Quick room: a number called every 3 s, auto claim (8 s). Main room: every 4 s, manual claim (16 s). |
| GET | `/tg/api/bg/history`, `/tg/api/bg/spin`, `/tg/api/bg/vip` | player history, bonus wheel, VIP status |
| POST | `/tg/api/bg/buy` | `{room, cards:[n…]}` |
| POST | `/tg/api/bg/claim` | `{room, card?}` |
| POST | `/tg/api/bg/chat`, `/tg/api/bg/spin`, `/tg/api/bg/vip`, `/tg/api/bg/otp` | chat, bonus spin, VIP claim, phone OTP |

The old bingo endpoints are still in `index.html`, but the s552 notes say "the old bingo is gone": `GET /tg/api/bingo/rooms`, `GET /tg/api/bingo/state?tier=`, `POST /tg/api/bingo/join {tier}`.

## Third-party providers (2J's game list and every launch need a session)

These lists only say which games exist. Rounds and results happen inside the provider's iframe, not on behulusport's API.

| Provider | List (GET) | Count | Launch (session) |
|---|---|---|---|
| InOut Games | `/tg/api/inout/games?initData=` → `[{title, gameMode, category, rtp, multiplayer, iconsUrls.url, description}]` | 90 (70 instant, 13 slots, 5 crash, 1 roulette) | `/tg/api/inout/launch?initData=&gameMode=` → `{url}` |
| Mancala Gaming | `/tg/api/mancala/games?initData=&limit=200` → `{items[], totalCount}` | 117 | `/tg/api/mancala/launch?initData=&gameId=` → `{url}` |
| Live Vegas (live casino) | `/tg/api/livevegas/games?initData=` → `{status, games[]{game_id, game_name, icon_url, rtp, state, betLimits[]}}` (~950 KB) | 53 | `/tg/api/livevegas/launch?initData=&gameId=` → `{url}` |
| 2J | `/tg/api/2j/games?initData=` → `{env, items[]{id, name, type, img, img_34, img_named}}`. **Needs a session** (401 when logged out). | 154 (88 slots, 26 multiplayer, 19 crypto/crash, 19 table, 2 fish) | `/tg/api/2j/launch?framed=1&gameId=&back=&initData=` → `{url}` |

Image helpers: `/tg/api/icon-cache?url=` and `/tg/api/thumb?u=&s=`.

### Where each game opens

I called launch once for each of the 414 games, signed in and without betting. Every call returned an address, and the balance was the same after each one. 411 addresses belong to a game; three Live Vegas VIP rooms (`vip:3`, `vip:5`, `vip:12`) returned an "occupied" page instead. I opened four of the games fully, one per provider. Every game's address is in [`endpoints/provider-launches.json`](../endpoints/provider-launches.json).

| Provider | Opens at | What picks the game | Server behind it, from the one game I opened fully |
|---|---|---|---|
| InOut Games | mostly an address per game, `https://<game>.golden-eggs.games/`; six games use `api.` or `games.golden-eggs.games` | `gameMode` | `api.golden-eggs.games` (Chicken Road Vegas) |
| Mancala Gaming | `https://cloudflarepage.gbfa.xyz/` for all 117, which forwards to the game's own host | `sessionId` | `engine-gateway-develop.api.perfecttlos.com/mono-game/74001/` (Coin Craze Jackpot) |
| Live Vegas | `roulette.`, `blackjack.`, `blackjackvirt.`, `vipgamesvirt.` and `holdemtexas.livevegas.live` | `tableId` | the table's own server, named in `socketUrl` (22 servers for 50 tables); video from `api.stream360.cloud` (Speed BlackJack C) |
| 2J | `https://game.wlfun777.link/`; Aviator, Javlin Jeet, Turbo Cash and Lucky Jet under `/web-games/<name>/` | `launch` | `lb.localus111.link/game_op/v2/` (Fortune Rabbit) |

Each launch address carries a session token, and some carry a player ID. Treat them like a password: I saved only their names, never their values. The Mancala and 2J hosts look like rotating domains, so expect them to change.

## Push socket: `wss://behulusport.com/tg/ws`

- Opens **without a session**.
- The frontend handles only one message type, `aviator_round`: `{type, round_id, status:"betting"|"flying"|"crashed", current_multiplier (while flying), crash_point (once crashed)}`.
- In 15 s I saw one message: `{"type":"aviator_round","round_id":1999,"status":"crashed","crash_point":24.74}`.
- The UI uses the socket only to start the plane animation sooner. Everything else comes from polling `/tg/api/aviator/state`.

## Other brands on the same code

`s497-app.js` maps these hostnames to "company skins" of the same platform (`bot.yegna.bet` is named `playengine`): `bot.yegna.bet` (Yegna Bet), `tezer.bet`, `gofer.bet`, `fanosbet.bet`, `leobets.bet`, `fifagames-et.com`, and `hot.`, `bole.`, `lion.` and `win.fifagames-et.com`. They probably serve the same `/tg/api/*` routes. I did not check them.

## Left alone on purpose

Placing bets and every other POST, wallet, deposit and withdraw, `/panel/` (staff login), and the account endpoints. The providers' game programs are not copied here: they are the providers' own software.
