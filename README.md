# mr-virtual-B

The virtual games on behulusport.com ("B Bet"): a map of their endpoints, and a recorder that saves every new round to Postgres.

- [`docs/behulusport-virtual-endpoints.md`](docs/behulusport-virtual-endpoints.md): every endpoint, explained
- [`endpoints/behulusport.json`](endpoints/behulusport.json): the same map for programs to read
- [`endpoints/provider-launches.json`](endpoints/provider-launches.json): where each of the 414 InOut, Mancala, Live Vegas and 2J games opens
- [`samples/`](samples/README.md): complete saved answers
- `recorder/`: the recorder

## What it records

| Game | Saved for each round | New round about every | Needs your login |
|---|---|---|---|
| Fast Keno | 20 numbers | 76 s | yes |
| Keno | 20 numbers and the side-bet result | 109 s | yes |
| Quick Keno | 20 numbers | 60 s | yes |
| Head or Tail | six coins | 95 s | yes |
| Aviator | crash point | 11 to 22 s, longer when it flies high | no |

Spin, Dice, Slots, Roulette and Poker give each player a separate result, so they have no shared rounds to record. Bingo is not recorded yet.

The recorder only reads. The one thing it sends is your login; it never places a bet.

## Set it up

Tested with Python 3.14 and Postgres 18 on Windows.

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```

Create a database (it asks for your Postgres password):

```powershell
& "C:\Program Files\PostgreSQL\18\bin\createdb.exe" -U postgres mrvirtual
```

Then make your settings file and fill in `DATABASE_URL`, `BEHULU_PHONE` and `BEHULU_PASSWORD`:

```powershell
Copy-Item .env.example .env
```

`.env` stays on your computer: git ignores it. Real environment variables win over `.env`, so check that `DATABASE_URL` is not already set to another database. The recorder prints the server and database it writes to when it starts.

## Run it

Read every game once, which also saves the last 20 keno rounds and the last 10 Aviator rounds:

```powershell
.venv\Scripts\python -m recorder --once
```

Record until you press Ctrl+C:

```powershell
.venv\Scripts\python -m recorder
```

See what is saved, and how many rounds are missing in between:

```powershell
.venv\Scripts\python -m recorder --stats
```

Without a login it still records Aviator. Useful options: `--games keno,aviator`, `--for 3600` (stop after an hour), `--jsonl data` (also write one text file per day).

## Start it with Windows

Once `.env` works, switch it on. It first reads every game once to check the database and your login, and switches on only if that works:

```powershell
powershell -ExecutionPolicy Bypass -File .\startup.ps1
```

After that it runs in the background, with no window, whenever you are signed in to Windows. If it stops, Windows starts it again within 5 minutes. Its log is `logs\recorder.log`. If the site refuses your password, it tries only once, so your account doesn't get locked; fix `.env` and run the script again.

```powershell
powershell -ExecutionPolicy Bypass -File .\startup.ps1 -Status
```

```powershell
powershell -ExecutionPolicy Bypass -File .\startup.ps1 -Remove
```

## What ends up in Postgres

One table, `virtual_rounds`, with one row per site, game and round number. The recorder creates it on first use.

| Column | Holds |
|---|---|
| `site`, `game`, `round_id` | the key; `game` is `fast_keno`, `keno`, `quick_keno`, `head_tail` or `aviator` |
| `result` | JSON: `drawn`, `side_result`, `coins` and `heads`, or `crash_point` |
| `closed_at` | the site's own time for the round (keno games only) |
| `source`, `recorded_at` | where the round was read, and when it was saved |

```sql
SELECT round_id, (result->>'crash_point')::numeric AS crash
FROM virtual_rounds WHERE game = 'aviator' ORDER BY round_id DESC LIMIT 20;
```

For Keno, `side_result_from` is `server` when the site reported the side result, and `derived` when the recorder worked it out from the numbers because it only saw the round in the history.

## Gaps

After a stop, the recorder can only catch up as far as the site's history goes: about 20 minutes for Quick Keno, 25 for Fast Keno, 36 for Keno and 2 to 4 for Aviator (with a login). Head or Tail has no history, so its rounds are lost while the recorder is off.

## Tests

The database tests need a Postgres on this computer. They work in a schema of their own and drop it at the end.

```powershell
$env:TEST_DATABASE_URL = "postgresql://user:password@localhost:5432/postgres"; .venv\Scripts\python -m unittest
```
