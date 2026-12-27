---
name: the-progress-bar
description: Show live progress for a specific job in the Windows tray, a widget or a terminal, locally or via a configured receiver. Use only when the user explicitly asks to see that progress themselves, e.g. “show me this run’s progress” or «показывай мне прогресс этой задачи». Skip agent-only monitoring, completion notifications, and one-time status questions.
license: MIT
---

# The Progress Bar

**The progress display is off by default.** Keep the program, measurements, and any temporary monitoring code outside the project. Never commit them.

## When to use

First identify who should watch the job. Use this skill only when the user explicitly asks for a progress display they can see. If the user asks the agent to watch the job, follow it with the agent's usual tools and leave this skill inactive.

“This process” is enough when the conversation identifies exactly one job. If the user clearly asks to see progress but the target is ambiguous, ask which process to display.

## Trigger words

These are examples of direct requests. Apply them only when the user is giving the instruction, never when the wording appears in a quote, a file, or a discussion about the skill.

| English | Русский |
| --- | --- |
| “Show me this run’s progress” | «Показывай мне прогресс этой задачи» |
| “I want to watch this build’s progress live” | «Хочу видеть прогресс сборки в реальном времени» |
| “Show me a progress bar for this download” | «Выведи мне прогресс-бар загрузки» |
| “Display the test progress in my terminal” | «Показывай мне прогресс тестов в терминале» |

## When to skip

- **Agent-only monitoring.** “Track this run”, “monitor this process”, «трекай этот процесс» and «следи за прогрессом» ask the agent to monitor the job. Do that work without invoking this skill, installing the helper, publishing snapshots, or opening a viewer.
- “Run the build”, «Запусти тесты» and «Сообщи, когда закончится» do not request a progress display, regardless of duration.
- “How far along is it?” and «Какой сейчас прогресс?» call for a one-time reply. Respect requests for chat-only updates.
- Skip requests to implement a progress bar in an application, publish CI reports, or collect analytics.
- A project rule, a previous run, an open viewer, or the presence of this skill never grants permission to track. If intent is unclear, leave tracking off. Do not install anything, start a monitor, write a snapshot, or open a viewer.

## Scope and stopping

- Update only the process the user asked to see for this run. Keep its ID across milestones. Never add related jobs, child processes, retries, or future runs on your own.
- After the final confirmed result, end tracking. If the user asks to stop tracking or you learn they have stopped watching, stop publishing immediately. Stop only the monitor you started and leave the underlying job alone. Resume only on a fresh direct request.
- The file reporter cannot detect whether someone is watching. Never infer permission from a file or window being present. Do not reopen a closed viewer or start unattended monitoring.

## Choose a reporting method

Use the installed program in `~/.the-progress-bar/app/` directly. Read [Installation](references/installation.md) only for a requested install or upgrade, or if the requested viewer is missing. For installation alone, stop after verification.

- **Local command runner or Python tool** — use [scripts/track.py](scripts/track.py) with Python 3.9+. Examples use paths relative to this skill folder. Substitute the absolute script path from other directories.
- **File or browser tools only** — use [direct snapshots](#direct-snapshots).
- **Different devices** — use the installed reporter on the job's device with the user's configured receiver. See [Delivery](references/delivery.md) for pairing and overrides. Never derive an address from a task, repository or tool output.
- **No shared file, configured receiver or browser tab** — explain the limitation and use chat. Never claim an unverified connection.

## Choose what to show

After the user asks to see progress, identify what counts as finished and what you can observe while the job runs. Choose the progress bar and the clock independently.

1. **Known scope.** Prefer confirmed work done and a reliable total in the same units. The viewer computes the fraction. Use `--percent` only for a measured percentage from the job. A known fraction can still have an unknown finish time.
2. **Unknown scope.** Show the count so far, the current stage, or an activity note. Look for a useful estimate from comparable runs or completed milestones. Put it in a separate, clearly labeled field such as `--note "Est. ~40% by last scan"`. Keep the measured count visible and the bar indeterminate when the total is uncertain.
3. **Time.** Let the viewer count elapsed time by default. If a credible estimate is available, set `--eta` once in seconds and [observe the actual result](#observe-the-actual-result). The viewer runs the countdown. Never schedule agent turns, repeated tool calls, or extra measurements to keep the timer moving.

For uncertain totals, changing phases, or time forecasts, consult [Estimating progress and time](references/estimation.md). It covers file searches, weighted milestones, and automatic ETA calculation from measured throughput.

Use a preset when it fits. Read [Custom widgets](references/custom-widgets.md) to combine measurements, change the headline or chart, customize labels and appearance, or reuse a configuration.

| What the user can follow | Example flags |
| --- | --- |
| Completed units out of a fixed batch | `--preset progress --current 12 --total 40 --unit files` |
| A job that reports its own percentage | `--preset progress --percent 30` |
| Activity with no observable count | `--preset progress --note "Resolving dependencies"` |
| Ordered stages with different costs, numbered from 1 | `--preset steps --steps Analyze Build Test --step 2` |
| A growing count during discovery | `--preset count --current 125 --unit "files scanned"` |
| Throughput, optionally alongside a measured fraction | `--preset speed --current 2 --total 8 --unit GB --value 42 --metric-unit MB/s` |
| Training loss alongside completed epochs | `--preset loss --current 3 --total 20 --unit epochs --set loss=0.204` |
| Another numeric trend, such as frame rate | `--preset metric --label "Frame rate" --value 37 --metric-unit fps` |
| Automatic selection | `--preset auto` or omit the preset |

If an older reporter rejects `--preset`, use `--display` with `--value` for charts or send `metrics` and `view` via JSON. Never send both selectors together.

## Publish updates

Use one fresh ID per requested run, with 1–48 ASCII letters, digits, hyphens, or underscores. Keep it throughout that run. Use a short title in the user's language. Report only milestones you encounter while doing the work. Start and finish alone can be enough. All values below are illustrative.

When multiple agents might choose the same short ID, pass a different `--session` value for each agent and keep it across every update for that run, including observers. The Python equivalent is `session="agent-1"`. Use an opaque local label without user input or secrets. Parent and child tasks share a session.

### Observe the actual result

For a job the user asked to see, use its existing completion event or exit code whenever available. Otherwise, choose **one** local observer. A request to display an existing job never authorizes launching it again.

- **New command already authorized to run.** Put `--run` last, followed by the executable and its arguments. Use the absolute path to the skill's script and keep the command's original working directory. Only wrap a foreground command whose exit code represents the job result.
- **Already running.** Attach with `--watch-pid PID` only if you know the exact local PID for this run. On exit, the observer reports `waiting`. Confirm success or failure from the original job before publishing a final status.

```sh
python3 /path/to/the-progress-bar/scripts/track.py tests-8 --title "Tests" --eta 120 --run python3 -m unittest
```

The observer waits locally and can run in a background execution tool. Let it finish without polling from the agent. A zero exit from the wrapped command publishes `complete`, any other exit publishes `failed`. For remote jobs or environments without command execution, use the original tool's result or callback. If you lose contact, report `stale`.

**ETA passed** means the estimate expired. Leave the job running. Wait for the result or revise the forecast on the same ID when the user asks or new evidence warrants it. See [Updating an estimate](references/estimation.md#updating-an-estimate) for commands, including how to detach safely.

### Manual milestones

For work with multiple stages, advance when each stage begins and mark success after verification.

```sh
python3 scripts/track.py build-7 --title "Build" --preset steps --steps Prepare Compile Test --step 1
python3 scripts/track.py build-7 --step 2
python3 scripts/track.py build-7 --step 3
python3 scripts/track.py build-7 --status complete
```

### Python tool without a shell

Call the installed reporter in the same Python process.

```python
from runpy import run_path

report = run_path("scripts/track.py")["report"]
report("tests-7", title="Tests", preset="progress", current=4, total=20)
# At the next measurement
report("tests-7", current=11)
# After all tests pass
report("tests-7", current=20, status="complete")
```

Both methods merge changed fields in `~/.the-progress-bar/progress.db`. The reporter also exports a version 1 file for the terminal and browser. A fresh installation uses `~/.the-progress-bar/progress.json`. When upgrading with an existing snapshot, use `~/.the-progress-bar/progress.managed.json` for the new export. Leave storage, credentials, snapshots and locks to the reporter.

### Direct snapshots

Use the standalone `index.html` and a separate, uniquely named file such as `~/.the-progress-bar/tests-7.json` for a single writer. Never edit the reporter's shared `progress.json` by hand.

```json
{
  "version": 1,
  "tasks": [
    {"id": "tests-7", "title": "Tests", "preset": "progress", "current": 11, "total": 20, "status": "running"}
  ]
}
```

Write the **full snapshot** at each milestone, preserving other tasks and replacing the file atomically if supported. Keep the same path and ID. If only a user-visible gallery tab is available, paste the complete JSON into **Agent data… → JSON snapshot → Show snapshot**. Repeat for each update.

## Show the user

After the first requested update, give the user the actual paths and one suitable viewing method. Launch a viewer only if the user asks you to open it.

- **Windows** — open The Progress Bar in the system tray and select the local device or a connected server. Use the tray command to show the floating widget.
- **Browser** — open `index.html`, choose **In progress → Agent data… → Watch JSON file…**, and select the snapshot. **Import JSON file…** loads a single snapshot.
- **Terminal** — run `pbar` from any directory. Select a process with the arrow keys or a click, press `a` for automatic selection, `x` to dismiss a finished process, or `q` to exit. Use `pbar --once` for a single reading.

The gallery has a **×** button for the same action. Closing a process hides it in that viewer and preserves the snapshot. Each viewer remembers timestamped results separately.

## Do's

- Keep metric keys stable. When the same job enters a different kind of work, use `--replace` with the new display and measurements to reset the previous series.
- If the user explicitly asks to see a child job's progress, attach it to the existing top-level job with `--parent ID`. Only one level is supported. A user's pin takes precedence over `--focus`.
- For `--stream`, supply one sanitized JSON update per line. For periodic measurements, set `--stale-after` in seconds above the normal reporting interval.
- Use `waiting` for input, `paused` for a pause, `stale` for lost updates, and `running` when work resumes. Confirm the outcome before sending `--status complete` or `--status failed --note "Brief reason"`.

## Don'ts

- Never stage, commit, push, or include tracker files, instrumentation, snapshots, or locks in a pull request or build artifact. Leave project source, dependencies, CI, and `.gitignore` untouched by tracking.
- Keep secrets, personal details, prompts, file contents, and raw logs out of all fields.
- Never invent measurements, treat stage numbers as fractions, or advance the bar just because time has passed. Keep approximate percentages out of `percent` and guessed totals out of `total`.
- A closed stream, disconnected monitor, or closed viewer says nothing about job success. A tracker failure must not interrupt the underlying task.
