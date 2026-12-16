# MessageTrace

MessageTrace is a local A/B chat demo built with FastAPI, WebSockets, and SQLite. It records message IDs and delivery events, acknowledges messages at the receiving client, queues offline deliveries, retries timed out sends, and diagnoses simulated connection, timeout, and overload faults.

## Start on Windows

Open PowerShell in `C:\Users\User\projects\messagetrace` and run:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
py -m uvicorn messagetrace.team1_transport.app:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/>. The page provides independent A and B WebSocket clients, chat panes, ACK and delivery status, a persisted event timeline, fault controls, and diagnostics. Connect both roles before chatting; a message sent while its recipient is disconnected remains queued and is replayed with the same Message ID after that role reconnects.

For two separate browser windows, use the same page in each window and connect A in one and B in the other. The server permits one active connection per role; a newer connection replaces the older one.

## Run all tests

In a second PowerShell window, activate the same environment and run:

```powershell
cd C:\Users\User\projects\messagetrace
.venv\Scripts\Activate.ps1
py -m pytest -q
```

The four member suites are separate: `tests/test_team1_transport.py`, `tests/test_team2_store.py`, `tests/test_team3_diagnostics.py`, and `tests/test_team4_frontend.py`. Tests use temporary SQLite databases. `MESSAGETRACE_DB` selects the runtime database path; `MESSAGETRACE_ACK_TIMEOUT` sets the ACK deadline in seconds (default 8), and `MESSAGETRACE_MAX_ATTEMPTS` sets the send limit (default 5).

## HTTP and WebSocket interface

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Service and connected-role status |
| `POST` | `/api/messages` | Create and route `{ "sender":"A", "recipient":"B", "body":"hello" }` |
| `GET` | `/api/messages/{message_id}` | Read message plus its event history |
| `POST` | `/api/messages/{message_id}/ack` | Validate an ACK from `{ "recipient":"B" }` |
| `POST` | `/api/messages/{message_id}/retry` | Retry an unacknowledged message |
| `POST` / `DELETE` | `/api/faults` and `/api/faults/{fault_id}` | Inject or clear a simulated fault |
| `GET` | `/api/diagnostics?message_id=...&target=...` | Re-evaluate R01–R03 and return linked evidence and advice |
| `GET` | `/api/events?limit=100&message_id=...` | Query the persistent event journal (limit 1–500) |
| WebSocket | `/ws/A` or `/ws/B` | Chat as a validated role; receiver sends `{ "type":"ack", "message_id":"..." }` |

Fault parameters are optional. Timeout accepts `delay_seconds` from 0 through 3600. Overload accepts `load` and `threshold` from 0 through 1 and requires `load > threshold`. The three diagnostic rules map to connection interruption (R01), missing ACK or timeout (R02), and resource overload (R03). Recommendations are returned as a reviewable table; the system does not automatically alter real equipment.

## Code line accounting

The group share below is calculated from each member's implementation files plus that member's dedicated test suite. A counted line is a nonblank physical source line; blank lines, README and package setup files are excluded. The shared `tests/conftest.py` is counted under member 2 because it creates and resets the temporary SQLite store used by all suites. API routes are assigned to their owner module: message persistence, ACK/retry and event-query routes to member 2; fault and diagnosis routes to member 3.

Recompute after changes with PowerShell from the repository root:

```powershell
py -c "from pathlib import Path; groups={'Member 1':['messagetrace/team1_transport/app.py','tests/test_team1_transport.py'],'Member 2':['messagetrace/team2_store/store.py','messagetrace/team2_store/routes.py','tests/test_team2_store.py','tests/conftest.py'],'Member 3':['messagetrace/team3_diagnostics/diagnostics.py','messagetrace/team3_diagnostics/routes.py','tests/test_team3_diagnostics.py'],'Member 4':['messagetrace/team4_frontend/index.html','tests/test_team4_frontend.py']}; counts={name:sum(sum(bool(line.strip()) for line in Path(path).read_text(encoding='utf-8').splitlines()) for path in paths) for name,paths in groups.items()}; total=sum(counts.values()); print('Total:',total); [print(f'{name}: {count} ({count/total:.1%})') for name,count in counts.items()]"
```
