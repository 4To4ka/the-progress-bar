# Custom widgets

Use this guide when the user has asked to see a job's progress. Run the examples from the installed skill folder. Substitute the job's actual measurements.

## Choose the headline, chart and progress bar

Put the user's most important reading in the headline. Choose a trend that helps explain how the job is going. The bar independently tracks `current / total` or a measured `percent`. Leave it indeterminate when the total is unknown.

For a file check, show the error count, chart throughput and fill the bar by files checked. Send the settings once, then update only changed measurements on the same ID.

```sh
python3 scripts/track.py scan-7 --title "Check files" --current 32 --total 100 \
  --main errors --visual rate --secondary "{rate} files/s" \
  --context "Checked {current} of {total}" --icon index --accent mint \
  --set errors=1 rate=12
python3 scripts/track.py scan-7 --current 45 --set rate=15
```

The second update keeps the error count at 1, draws the line from 12 to 15 files/s and moves the bar to 45%. A chart needs at least two samples.

## Override a preset

The `loss`, `speed` and `metric` presets show the measured percentage as the headline when available and the metric otherwise. The first two use their matching metric keys. The third uses the first named metric. Each accepts `--value` as a fallback. Specify the actual speed unit if it differs from MB/s.

For training, start with the epoch percentage and loss curve. Once validation data arrives, show training loss in the headline and chart validation loss.

```sh
python3 scripts/track.py train-7 --title "Training" --preset loss \
  --current 9 --total 20 --unit epochs --set loss=0.204
python3 scripts/track.py train-7 --main loss --visual validation \
  --secondary "Validation {validation}" --set loss=0.192 validation=0.237
python3 scripts/track.py train-7 --current 10 --set loss=0.188 validation=0.231
```

Switching presets clears prior view overrides and keeps measurements, history and timing. Repeating the same preset keeps overrides. Use `--replace` only when starting a new phase that needs fresh measurements.

## View fields

Each CLI flag maps to a field of the same name inside `view` in JSON and Python.

| Flag | What to supply |
| --- | --- |
| `--main` | A metric key, `value`, `percent`, `current`, `stage` or `auto` |
| `--visual` | A metric key, `value`, `steps`, `none` or `auto` |
| `--secondary` | A short reading beside the headline, such as `"{rate} files/s"` |
| `--context` | A caption such as `"Checked {current} of {total}"` |
| `--time` | `auto`, `elapsed`, `eta` or `none` |
| `--icon` | `download`, `train`, `build`, `agent`, `index`, `active`, `unit`, `camera`, `clock`, `list` or `check` |
| `--accent` | `blue`, `violet`, `orange`, `mint` or `gray` |

Keep each text template within 160 characters. Use named metrics or `{title}`, `{note}`, `{current}`, `{total}`, `{unit}`, `{percent}`, `{stage}`, `{step}`, `{steps}` and `{value}`. Include units and percent signs in the text. Calculate derived values before sending them.

## Reuse a configuration

Save settings without run-specific readings outside the tracked project. This example declares both metrics before any samples arrive. Each shows a dash until measured.

```json
{
  "metrics": {
    "errors": {"label": "Errors"},
    "rate": {"label": "Throughput", "unit": "files/s", "precision": 1}
  },
  "view": {
    "main": "errors",
    "visual": "rate",
    "secondary": "{rate} files/s",
    "context": "Checked {current} of {total}"
  }
}
```

Load the file with `--json @path.json`. CLI flags override individual JSON fields, and explicit `view` fields override preset defaults. Keep metric keys stable. Changing a metric's unit clears its earlier samples.

In [Python](../SKILL.md#python-tool-without-a-shell), pass `preset`, `metrics` and `view` as keyword arguments to `report`. Use `metricUnit` and `staleAfter` for `--metric-unit` and `--stale-after`. In [direct snapshots](../SKILL.md#direct-snapshots), put the same fields inside the task and send the full snapshot each time.
