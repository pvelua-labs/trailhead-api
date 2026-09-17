# trailhead-api

*Is this trail worth walking today?*

The API half of **Trailhead**: it owns the trail catalogue, the condition rules, storage,
the HTTP surface and the web UI. The other half, `trailhead-worker`, polls a weather
provider and reports observations; it never decides what a condition means.

Ground truth for both services lives in ENGRAM, not in this repository — *Trailhead v2 —
Brief*, *— API Contract* and *— Working Agreement*. As of 2026-09-17 the contract is
article `0c82ea2c`. Where code and contract disagree, the contract wins.

## What it serves

Base path `/api/v1`. All bodies JSON, all timestamps ISO-8601 UTC with a `Z` suffix.

| endpoint | what it does |
|---|---|
| `GET /` | the web UI: one page, the trail list with its current condition, one status filter |
| `GET /api/v1/trails` | the catalogue with each trail's current condition; `?status=` filters |
| `GET /api/v1/trails/{id}` | one trail |
| `POST /api/v1/trails` | create a trail — all six fields required, client-supplied id |
| `POST /api/v1/trails/{id}/observations` | the worker reports one weather reading; the API derives the condition synchronously |
| `POST /api/v1/trails/{id}/forecast` | the worker reports a multi-day forecast, replaced whole |
| `GET /api/v1/trails/{id}/forecast` | the per-day forecast with a status derived for each day |
| `GET /health` | own liveness only |

Two rules worth knowing before reading the code, because both look like bugs and are not:

- **A condition derives from the newest `observed_at` held for a trail**, not from whatever
  arrived last. An older reading is stored and derives nothing, answering `201` with the
  condition already standing. A `201` means *stored*, never *this is now the condition*.
- **`unknown` is not an error.** It is the absence of any derivation, synthesised at read
  time, and every freshly created trail is `unknown` until the worker reaches it.

A forecast never touches a trail's current condition, and the forecast surface carries no
`stale`: a forecast row has two independent ages — when it was retrieved, and how far ahead
the day is — and one boolean cannot carry both.

## Running it

```sh
uv sync
uv run uvicorn trailhead_api.main:app --reload        # http://127.0.0.1:8000
uv run pytest                                          # 215 tests
```

The database is SQLite, `./trailhead.db` by default; override with
`TRAILHEAD_DATABASE_URL`. Use a throwaway file for anything experimental.

## Deliberate limitations

These are recorded decisions, not oversights:

- **No authentication**, so the write surface is open to anyone who can reach the service.
  Acceptable only because Trailhead runs on DEV; it must be closed before any deployment.
- **No trail deletion or editing**, and no creation form in the UI — creating is done with
  `curl`.
- **No deployment story.** Running it is a human decision, taken per run.

## Status

Phases 1 and 2 are complete: trail creation, bounded observation timestamps, the settled
derivation rule, a multi-day forecast, and the UI. Both services have been run against each
other end to end, most recently on 2026-09-17, producing a `muddy` condition and a 14-day
forecast from live weather.
