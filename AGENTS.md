# The Progress Bar

The gallery is a standalone local prototype. Preserve its separate OS previews. Make presentation changes inside the relevant widget or system surface.

## Reporting work

When asked to report progress in this project, use `python3 progress.py ID` from the project root (or `py -3 progress.py ID` on Windows). Choose a stable short ID per independent job, and pass `--title` on its first update. Use the same ID for subsequent measurements. Write updates at meaningful milestones. Never pass private input, tokens, file contents, or raw logs as labels.

Choose what matters to the user at this stage. Set the headline with `--main`, the chart or stage list with `--visual`, and the measured fraction with `--current` and `--total` or `--percent`. Choose a preset or compose a widget directly. For example, a file check can show an error count and a separate rate chart.

```bash
python3 progress.py scan --title "Check files" --current 32 --total 100 --main errors --visual rate --secondary "{rate} files/s" --context "Checked {current} of {total}" --icon index --accent mint --set errors=1 rate=12
python3 progress.py scan --current 45 --set rate=15
```

- Send only changed fields. A label-only metric stays unknown until measured. Keep the same metric key when changing labels. Use `--json @path.json` for saved configurations. CLI flags override individual fields in `view`. Use `--time auto|eta|elapsed|none` for the clock. See README.md for available fields.
- For a script, use `from progress import report` and `report("scan", current=45, metrics={"rate": 15})`. For a pipe, send one JSON update per line to `python3 progress.py scan --stream`.
- Use one shared local file. The default is `.progress.json` in the working directory. Set an absolute `PROGRESS_FILE` or `--file PATH` across directories. For background monitoring, run a separate producer and use `--stale-after SECONDS`. See `watch_ssh.py` for an example. End of input or a disconnected monitor does not mean the underlying job finished.

Presets provide defaults. Override any field when useful, for example `--preset loss --main loss --visual validation --set loss=0.204 validation=0.251`. Switching presets resets prior view overrides but keeps measurements, history and timing. Repeating the same preset keeps overrides. Older `--display` commands still work. Use only one selector per update.

- Transfer or processing rate → `--preset speed --current 8.2 --total 12 --unit GB --value 42 --metric-unit MB/s`
- Training → `--preset loss --current 9 --total 20 --unit epochs --set loss=0.204`
- Sequential work → `--preset steps --steps Analyze Build Test --step 2`
- Unbounded search → `--preset count --current 12842 --unit "files found"`
- Any measured series → `--preset metric --label "Throughput" --value 37 --metric-unit fps`
- A measured fraction → `--preset progress --percent 68`. Omit the percentage and use `--note` for indeterminate work.

All values above are examples. Report only observed measurements. Add `--eta SECONDS` only when estimated, and `--clear-eta` when the estimate is no longer valid. To change the kind of work for one ID, include `--replace` with the new display and measurements. Add `--parent ID` for a child or `--focus` to suggest the highlighted process. The user's pin takes precedence. Finish with `--status complete` or report `--status failed --note "…"`. See README.md for the JSON interface and supported states.

## Regression checks

Run `npm test` from the root to check publication, rendering and browser interactions. See README.md for one-time test setup. `npm run test:core` runs the Python and JavaScript checks without Chromium. The gallery itself stays standalone.

## Local design references

The mobile and WinUI skills are design references. This prototype stays in HTML. Treat their snippets as examples. Keep private details out of remote documentation queries, and never persist passwords in Android saved UI state. Check local skill integrity with `python3 -m unittest discover -s tests` after changing version pins.
