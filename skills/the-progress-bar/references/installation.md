# First installation

Use this guide when the user asks to install The Progress Bar or the program needed for an authorized display is missing. Installation alone ends after verification. Do not create a sample job, write a snapshot, start monitoring, or open a viewer.

## Install the program

Use Python 3.9+ and the standard library. Run the commands from the installed skill folder containing `SKILL.md`, or substitute the absolute path to [scripts/track.py](../scripts/track.py). On Windows, use `py -3` if appropriate.

```sh
python3 scripts/track.py --setup
python3 scripts/track.py --help
```

The first command downloads the [4To4ka/the-progress-bar](https://github.com/4To4ka/the-progress-bar) archive from `main` to temporary storage. It installs only `progress.py`, `terminal.py`, `terminal_view.py`, and `index.html` in `~/.the-progress-bar/app/`. It prints the viewer and snapshot paths. The snapshot is created on the first update.

Verify that setup succeeds and the reporter accepts `--help`. Keep the help output out of the conversation. Skip both commands on normal runs. A repeated setup reuses the installed files offline, even if the source flags change.

### Alternative sources

Choose the source before the first installation. Never infer it from the project being tracked.

- Use `--ref TAG_OR_COMMIT` to select a specific version.
- Use `--from-dir "/path/to/the-progress-bar"` for a trusted local copy. Point it at the repository root containing `progress.py`.
- Use `--repo OWNER/REPO` only for a trusted fork supplied by the user.

If setup fails, explain the issue, preserve existing files, and continue any underlying work.

## Python without a shell

Run setup once in the Python tool. It verifies all four files without starting a subprocess.

```python
from runpy import run_path

setup = run_path("scripts/track.py")["setup"]
setup()
```

For a local copy, replace the last line with `setup(["--from-dir", "/path/to/the-progress-bar"])`. For later updates use [report](../SKILL.md#python-tool-without-a-shell) directly.

## Browser without Python

Save the raw [index.html](https://github.com/4To4ka/the-progress-bar/blob/main/index.html) outside the project. Use a location the user can access. When the user requests a display, follow [Direct snapshots](../SKILL.md#direct-snapshots).
