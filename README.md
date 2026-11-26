# Retro Room

A collaborative retrospective for small teams. Python 3.9+ and SQLite; no installation or build step.

```sh
cd ~/Priv/retro-board
python3 server.py
```

Open http://127.0.0.1:8846. Create a retro, then use **Invite team** for the room URL and join code. Use a private window to try it with a second identity on your Mac. The host and participant identities are stored in each browser; use the same browser profile and origin when returning, and don't clear its site data if you need to keep facilitator access.

- Drag a ticket above or below another ticket in the same or a different column. On touch screens or with a keyboard, use **Move** and choose a column and position. Participants can move their own tickets; facilitators can move any revealed ticket. Votes and actions stay with the ticket.
- The facilitator can rename a column with its pencil button, or use **Add column** to add one (up to nine total).
- **Write:** teammates see their own tickets plus per-column totals until the facilitator opens voting. Optionally post without a display name. Anonymous notes aren't designed for confidential submissions: participants could infer authors from timing or context.
- **Vote:** five dots per participant, at most one per ticket. Toggle to take a dot back. Other participants' votes are not shown before discussion.
- **Discuss:** columns start ranked by votes; you can then rearrange tickets for discussion. The facilitator can assign tickets as actions, mark them done and download a Markdown recap. The timer is shared and advisory; phases are changed by the facilitator.

## Use with other devices

To opt in on a **trusted local network**, stop the loopback process or choose another port, then run `python3 server.py --host 0.0.0.0`. Create/open the retro using your Mac's LAN address (`ipconfig getifaddr en0`) instead of `127.0.0.1`, so the copied link works on other devices. Network or firewall settings may block incoming connections. Do not forward the port to the internet: rooms use invite-code access and browser identities, not verified accounts. For remote use, put it behind a private authenticated HTTPS service first. Anyone with the room link/code and network access can join.

## Data and tests

- `data/retro.sqlite3` stores rooms, notes, votes and actions across restarts. Back it up when the server is stopped. Use `--db PATH` for a separate instance and `--port PORT` to change the port.
- `python3 server.py --dry-run` checks assets without binding; `curl http://127.0.0.1:8846/health` checks the live listener. Use `--verbose` for request logs.
- `python3 -m unittest -v` runs the HTTP integration tests against a throwaway SQLite store.

## Deploy on Vercel

Use the Flask framework preset and connect a dedicated hosted PostgreSQL database via `DATABASE_URL` (or `POSTGRES_URL`) in the server-side environment. Vercel never uses the local SQLite file. The app creates the `rooms` table on first connection; use a database that is reserved for this app. `GET /health` verifies that the hosted database is reachable.

Run `vercel --prod` from the project root once the database is connected. For a PostgreSQL integration test, install `requirements.txt` and set `RETRO_TEST_DATABASE_URL` to a disposable test database before running `python -m unittest -v test_hosted`.
