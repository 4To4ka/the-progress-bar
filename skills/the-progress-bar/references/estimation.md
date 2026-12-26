# Estimating progress and time

Use only after the user explicitly asks to see a job's progress. Run commands from the skill folder. Replace the sample values with observations from the job.

## What can you verify?

Use job counters, a fixed input list, or confirmed results. Count completed items once, even after retries. A queue that grows during discovery cannot supply a fixed total.

| Evidence | Display | What remains uncertain |
| --- | --- | --- |
| 30 of 100 tests finished | 30% of tests, with failures as a separate metric | Slow tests may dominate the remaining time |
| 2 of 8 GB transferred at a measured 42 MB/s | 25% of bytes plus a speed chart | Verification and unpacking may follow |
| 3 of 20 epochs finished, loss 0.204 | Epoch fraction plus the loss curve | Loss is independent of completion |
| Dependency resolution with no counters | Activity note and elapsed time | Work remaining and finish time |

Avoid a second full scan just to count inputs. When the total becomes known, switch to a measured fraction on the same ID.

## Unknown total — filesystem search

Show files **examined** as the headline. Matches are a result count and may stop increasing while the search continues. If only matches are observable, label them `matches` and leave coverage unknown.

Check for an existing inventory with the same roots, filters, and exclusions. If the last scan covered about 32,000 files, then 12,842 examined suggests roughly 40% coverage. Keep the approximation marker beside the number, in the user's language.

```sh
python3 scripts/track.py search-7 --title "File search" --preset count --current 12842 --unit "files scanned" --note "Est. ~40% by last scan"
python3 scripts/track.py search-7 --current 16030 --note "Est. ~50% by last scan"
```

On a first scan, use the search plan if available. If 3 of 8 similarly sized top-level folders are finished, show “Est. ~40% by folder coverage”. If the folders vary widely in size, say “3 of 8 folders done”. If new folders keep appearing, stick to the count and current activity.

When the scope changes, overwrite the note. Omitting it leaves the old estimate visible.

```sh
python3 scripts/track.py search-7 --current 17200 --note "Scanning additional folders" --clear-eta
```

## No useful count — estimate from milestones

Use `steps` for uneven work. Estimate each stage's effort from previous runs or the scope of comparable work. Divide the weight of **finished** stages by the total weight. Round coarsely, explain the basis, and revise when the plan changes.

Suppose previous builds spent 1 minute preparing, 7 compiling, and 2 testing. When tests begin, the completed stages account for about 8 of 10 typical minutes. Show an estimated 80% of work covered. Omit ETA if this run's tests are unpredictable.

```sh
python3 scripts/track.py build-8 --title "Build" --preset steps --steps Prepare Compile Test --step 3 --note "Est. ~80% by prior timings" --main stage --secondary "{note}" --time elapsed
```

Without credible weights, show an observable milestone such as “Parser built, integration tests running”. Never assume equal stage costs. Replace any estimate note when reporting the final result.

## Elapsed clock and remaining time

The reporter records `startedAt` on first publication. A watched browser file and the live terminal advance the elapsed clock while running. If tracking starts late, that clock measures time since tracking began. For direct JSON, use a stable `startedAt` and refresh `updatedAt` in Unix seconds. An explicit `elapsed` is a fixed reading.

The default `view.time` is `auto`. It shows ETA when supplied and elapsed time otherwise. Use `elapsed` to keep the clock visible, `eta` to show only a forecast, or `none` to hide timing.

Prefer the job's own reliable ETA. Otherwise use comparable observations from the same phase. Check that the total is stable and recent rates are similar.

- Rate = change in completed units / seconds between samples. A gain of 60 files in 15 seconds is 4 files/s.
- Seconds left = remaining units / rate. At 160 of 400, the remaining 240 files take roughly 60 seconds. Convert units before dividing, especially GB and MB/s.

```sh
python3 scripts/track.py batch-7 --title "Convert" --preset speed --current 160 --total 400 --unit files --value 4 --metric-unit files/s --eta 60
```

Viewers count down locally from the last estimate. In direct JSON, set `etaSetAt` to the Unix time in seconds when you set `eta`. Keep that timestamp unchanged across unrelated updates. Without it, `eta` is a static reading. An imported snapshot cannot receive the actual result until refreshed.

For an existing producer that already measures throughput, this [Python example](../SKILL.md#python-tool-without-a-shell) calculates ETA in the producer at a milestone. Omit the rate to withdraw the forecast. Never create an agent polling loop for it.

```python
def publish_batch(done, total, rate=None):
    timing = {"clear_eta": True}
    if rate is not None and rate > 0 and done < total:
        timing = {"eta": max(1, round((total - done) / rate))}
    return report("convert-7", title="Convert", preset="progress",
                  current=done, total=total, unit="files", status="running", **timing)
```

## Updating an estimate

For a job already running under a known PID, attach once. The ID can refer to an existing tracker. Substitute the verified PID for this example.

```sh
python3 scripts/track.py build-9 --title "Build" --eta 120 --watch-pid 12345
```

If the estimate expires, waiting requires no action. When asked for a revision, use evidence already available or a single fresh observation. To set a new estimate of 45 seconds **from now**, send the following from a separate tool call. Never repeat `--run` or `--watch-pid` to update an estimate.

```sh
python3 scripts/track.py build-9 --eta 45
```

If no reliable revision is available, say so. To return to elapsed time, use `--clear-eta`, pass `clear_eta=True` in Python, or omit both `eta` and `etaSetAt` from a full snapshot. Preserve the measured fraction.

If the user stops tracking, detach with `python3 scripts/track.py build-9 --status stale --note "Tracking stopped"`. The wrapper still waits for its child and returns its exit code without publishing further changes. Do not terminate the job to stop the tracker.

## Phase changes and completion

The viewer can infer completion at `current == total` or `percent == 100` when status is omitted. If more work remains, explicitly keep `status` at `running`. Switch to the actual next phase with `--replace` to drop the previous fraction, forecast, and notes while preserving the original start time.

```sh
python3 scripts/track.py batch-7 --replace --preset progress --status running --note "Verifying output"
python3 scripts/track.py batch-7 --status complete --note "Output verified"
```

Send the last update only after verifying success. If a check fails, use `--status failed` with a brief reason. An estimate reaching its limit never proves completion.
