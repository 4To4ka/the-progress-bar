# Delivery to a configured receiver

The installed reporter works locally by default. Windows reads the local database without a network connection. Connecting a server to Windows only grants the viewer read access.

## Pair a publishing device

Use the server URL the user selected. Pair only when requested. Substitute the real HTTPS origin in the example below and let the user approve the one-time code in their browser. Never ask for a password or access token in chat.

```sh
python3 scripts/track.py --login work --url https://progress.example.org --device-name Laptop
```

Each profile holds one device registration for a particular server and owner. Its credential stays in the user directory alongside the database. On Windows the credential is protected by DPAPI. On Unix its file is readable only by the owner.

## Choose a destination

The first update picks one receiver for the entire run. An explicit `--receiver` wins, followed by the nearest configured project directory and then the device default. The project is resolved from the working directory. Persistent changes require the user's instruction.

```sh
python3 scripts/track.py --default work
python3 scripts/track.py --default local --project "/path/to/private/project"
python3 scripts/track.py build --session agent-1 --receiver work --title "Build" --percent 30
python3 scripts/track.py build --session agent-1 --percent 70
python3 scripts/track.py build --session agent-1 --status complete
```

Use `--receiver local` for a local-only run, or `--default local` for future runs on the device. Existing jobs keep their destination. Children inherit their parent's receiver. To start a separate job, use a fresh ID or session. The Python equivalents are `receiver="work"`, `session="agent-1"` and `background=False` for manual delivery.

## Check delivery

An update succeeds once the local transaction commits. The sender retries temporary outages independently. To queue a run for manual delivery, pass `--no-background` on every publication or set `PBAR_NO_BACKGROUND=1` for the publishing environment. A running sender can still deliver queued state.

```sh
python3 scripts/track.py --status-sync
python3 scripts/track.py --sync --wait 30
```

The first command reports the state of each registered writer. The second reconciles all registrations, with a retry budget of 30 seconds. Plain `--sync` attempts one pass. A nonzero exit means delivery could not be confirmed. Access revocation pauses the affected receiver. A new registration needs a different profile name and applies to new runs.

A snapshot includes current tasks and up to 15 minutes of finished or failed results. Reconnection sends the latest task state, including the short metric series. An empty snapshot clears expired jobs for that registration. Keep credentials, raw logs, command lines and private input out of all task fields.
