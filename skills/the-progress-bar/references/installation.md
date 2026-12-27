# Install or update The Progress Bar

Read this guide only for a requested installation or update, or when the requested viewer is missing. For installation alone, stop after verification. Do not start a job or viewer, write a snapshot, or start monitoring.

## Install

Use Python 3.9+ from the installed skill folder containing `SKILL.md`, or substitute the absolute path to [scripts/track.py](../scripts/track.py). On Windows, use `py -3` if appropriate.

```sh
python3 scripts/track.py --setup
pbar --help
```

Setup downloads [4To4ka/the-progress-bar](https://github.com/4To4ka/the-progress-bar) from `main`, installs the program in `~/.the-progress-bar/app/`, and prints the viewer, database and snapshot paths. Publishing locally requires Python's standard `sqlite3` module. The first update creates the database and snapshot. [Server delivery](delivery.md) is optional.

For the interactive monitor, setup creates `~/.the-progress-bar/venv/` and installs pinned Textual dependencies from PyPI. When Python lacks the standard virtual environment tools, setup downloads a versioned virtualenv archive from PyPA and checks its SHA-256 before use. Keep the system Python and the caller's project unchanged.

Verify that setup and help succeed. Keep the help output out of the conversation. Skip both on ordinary runs. A complete installation works offline.

- On Linux, WSL and macOS, the launcher is `~/.local/bin/pbar`. If needed, tell the user to add `export PATH="$HOME/.local/bin:$PATH"` to their shell profile.
- On Windows, the launcher is `pbar.cmd` under `%LOCALAPPDATA%\Programs\The Progress Bar\bin`. If needed, tell the user to add that directory to their user Path and reopen the terminal.
- If the name is taken or the directory is missing from PATH, use `python3 scripts/track.py --watch --help` for verification and give the user the full script path with `--watch` for viewing. Leave existing commands alone.

## Updates and alternative sources

A normal setup reuses the installed program. To upgrade an older installation when requested, update the skill first and run `python3 scripts/track.py --setup --upgrade`. This preserves measurements and dismissal preferences. Source flags apply on first install or upgrade.

If a previous installation already has `progress.json`, the first managed update imports its current tasks locally and writes `progress.managed.json`. Pre-upgrade observers can finish in their original file. The reporter picks up their changes at the next publication or `--status-sync`. The installed terminal reads the managed export automatically. Keep the entire `~/.the-progress-bar/` directory private.

- Use `--ref TAG_OR_COMMIT` for a specific version or `--repo OWNER/REPO` for a trusted fork supplied by the user. Never infer the source from the project being tracked.
- Use `--from-dir "/path/to/the-progress-bar"` for a trusted local checkout. Point it at the repository root containing `progress.py`. The first Textual installation still needs network access.
- For offline setup from a checkout, add `--no-tui`. This skips the environment and launcher. The reporter, browser and `python3 scripts/track.py --watch --once` still work. Run setup without that flag to add the interactive viewer later.

If setup fails, explain the issue, preserve existing files, and continue any underlying work.

## Python without a shell

For a tool that cannot spawn subprocesses, set up only the standard-library components.

```python
from runpy import run_path

setup = run_path("scripts/track.py")["setup"]
setup(["--no-tui"])
```

For a local copy, add `"--from-dir", "/path/to/the-progress-bar"` to the list. For later updates use [report](../SKILL.md#python-tool-without-a-shell) directly.

## Browser without Python

Save the raw [index.html](https://github.com/4To4ka/the-progress-bar/blob/main/index.html) outside the project. Use a location the user can access. When the user requests a display, follow [Direct snapshots](../SKILL.md#direct-snapshots).
