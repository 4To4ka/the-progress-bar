"""Shared readings, chart geometry and dependency-free plain-text output."""
import math
import re
import unicodedata

from progress import resolve_view


STATUS = {
    "running": ("Running", "●", None),
    "complete": ("Completed", "✓", "mint"),
    "failed": ("Failed", "×", "red"),
    "waiting": ("Waiting for input", "?", "orange"),
    "paused": ("Paused", "Ⅱ", "orange"),
    "stale": ("No updates", "!", "gray"),
}
ICONS = dict(download="↓", train="◈", build="◇", agent="λ", index="≡", active="∿",
             unit="◫", camera="◉", clock="◷", list="≡", check="✓")


def number(n, precision=None):
    if n is None:
        return "—"
    if precision is not None:
        return f"{n:,.{precision}f}"
    return f"{n:,.6f}".rstrip("0").rstrip(".")


def duration(seconds):
    minutes, s = divmod(round(seconds), 60)
    if minutes >= 60:
        return f"{minutes // 60}h {minutes % 60:02}m"
    return f"{minutes}m {s:02}s" if minutes else f"{s}s"


def join(*words):
    return " ".join(w for w in words if w)


class Reading:
    """Keep the headline, chart and measured fraction independent, as in index.html."""

    def __init__(self, task, now, received=None):
        self.id = task["id"]
        self.title = task["title"]
        self.short_title = task.get("shortTitle", self.title)
        self.parent = task.get("parent")
        view, metrics, other = resolve_view(task)
        current, total = task.get("current"), task.get("total")
        unit = task.get("unit", "")
        fraction = current / total if total else None
        if "percent" in task:
            fraction = task["percent"] / 100
        self.status = task.get("status", "complete" if fraction == 1 else "running")
        self.closable = self.status in ("complete", "failed")
        self.timestamp = task.get("updatedAt", task.get("startedAt"))
        self._data = task
        self._mode = view.get("time")
        self._accent = view["accent"]
        self._expires = None
        if self.status == "running" and "staleAfter" in task:
            updated = task.get("updatedAt", now if received is None else received)
            self._expires = updated + task["staleAfter"]
        done = self.status == "complete"
        self.fraction = 1 if done else fraction
        self.percent = ""
        if self.fraction is not None:
            pct = 100 if self.fraction == 1 else min(99, int(self.fraction * 100 + 1e-6))
            self.percent = f"{pct}%"
        self.overdue = False
        self.advance(now)
        self.steps = task.get("steps", [])
        self.step = len(self.steps) if done else task.get("step", 1)
        stage = self.steps[self.step - 1] if self.steps else ""
        position = f"Stage {self.step} of {len(self.steps)}" if stage else ""
        amount = join(number(current), "/ " + number(total) if total else "", unit) if current is not None else ""

        self.icon = ICONS[view["icon"]]
        self.note = task.get("note", "")
        values = dict(title=self.title, note=self.note, stage=stage or "—", steps=str(len(self.steps)),
                      step=str(self.step) if stage else "—", unit=unit, value="—", current=number(current),
                      total=number(total), percent=self.percent[:-1] or "—")
        captions, readings = {}, {}
        for key, m in metrics.items():
            history = m.get("history", [])
            value = m.get("value", history[-1] if history else None)
            values[key] = number(value, m.get("precision"))
            name = m.get("label", key)
            captions[key] = join(name, m.get("unit"))
            readings[key] = join("" if m.get("compact") else name, values[key], m.get("unit"))

        def template(field, default):
            if field not in view:
                return default
            return re.sub(r"\{([^{}]*)\}", lambda m: values[m[1]], view[field])

        main, visual = view["main"], view["visual"]
        self.series = []
        self.show_steps = visual == "steps" and bool(stage)
        if visual in metrics:
            metric = metrics[visual]
            self.series = list(metric.get("history", []))
            if "value" in metric and self.series[-1:] != [metric["value"]]:
                self.series.append(metric["value"])
        self.primary = (self.percent or "—") if main == "percent" else values.get(main, "")
        self.caption = unit if main == "current" else captions.get(main, "")
        self.secondary = template("secondary", readings.get(other, ""))
        context = (main != "current" and amount) or (main != "stage" and stage) or self.note
        self.ordinal = ""
        if main == "step":
            self.primary = position
            self.ordinal = f"{self.step}/{len(self.steps)}"
            context = self.note or amount
        self.context = template("context", context)
        if self.note in (self.context, self.secondary):
            self.note = ""

    def advance(self, now):
        """Advance timers without re-resolving presets, metrics or charts."""
        before = self.status, self.overdue
        if self._expires is not None and now >= self._expires:
            self.status = "stale"
        self.state, self.symbol, color = STATUS[self.status]
        self.overdue = False
        self.time = self.clock(self._data, self._mode, now)
        self.accent = "orange" if self.overdue else color or self._accent
        return before != (self.status, self.overdue)

    def clock(self, task, mode, now):
        if mode == "none" or self.status not in ("running", "complete"):
            return ""
        if mode != "elapsed" and self.status == "running" and "eta" in task:
            remaining = task["eta"]
            if "etaSetAt" in task:
                remaining = math.ceil(task["etaSetAt"] + remaining - now)
                if remaining <= 0:
                    self.overdue = True
                    return "ETA passed"
            return "~" + duration(remaining) + " left"
        if mode == "eta":
            return ""
        elapsed = task.get("elapsed")
        if elapsed is None and "startedAt" in task:
            end = now if self.status == "running" else task.get("updatedAt", task["startedAt"])
            elapsed = max(0, end - task["startedAt"])
        if elapsed is None:
            return ""
        return "Done in " + duration(elapsed) if self.status == "complete" else duration(elapsed) + " elapsed"


def processes(snapshot, now, received=None):
    roots, children = [], {}
    for task in snapshot["tasks"]:
        item = Reading(task, now, received)
        if item.parent:
            children.setdefault(item.parent, []).append(item)
        else:
            roots.append(item)
    roots.sort(key=lambda t: t.status == "complete")
    return [t for root in roots for t in (root, *children.get(root.id, []))]


# Clip untrusted text in terminal cells before it reaches either renderer.
def cells(c):
    if unicodedata.combining(c) or c in "\ufe0e\ufe0f":
        return 0
    return 2 if unicodedata.east_asian_width(c) in "WF" else 1


def width(text):
    return sum(map(cells, text))


def clip(text, limit):
    text = "".join(c if c.isprintable() else " " for c in text).rstrip()
    if limit <= 0:
        return ""
    if width(text) <= limit:
        return text
    used = 0
    for i, c in enumerate(text):
        used += cells(c)
        if used >= limit:
            return text[:i] + "…"


def pair(left, right, size):
    right = clip(right, size // 2)
    left = clip(left, size - (width(right) + 1 if right else 0))
    return left + " " * (size - width(left) - width(right)) + right


def bar(task, size, tick=None, thin=False):
    track = "─" if thin else "░"
    if task.fraction is None:
        if task.status != "running" or tick is None:
            return "·" * size
        pulse = min(size, max(2, size // 7))
        phase = (tick / 12) % 2
        start = round((size - pulse) * (1 - abs(1 - phase)))
        return track * start + "━" * pulse + track * (size - pulse - start)
    full, part = divmod(int(task.fraction * size * 8), 8)
    fill = ("━" if thin else "█") * full
    if part and not thin:
        fill += " ▏▎▍▌▋▊▉"[part]
    return fill + track * (size - len(fill))


# Six scan lines per glyph, two per terminal row. Use normal text when a
# number would crowd out its unit, and always in static/log output.
FONT = {
    "0": (14, 17, 17, 17, 17, 14), "1": (4, 12, 4, 4, 4, 14),
    "2": (30, 1, 2, 12, 16, 31), "3": (30, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2), "5": (31, 16, 30, 1, 1, 30),
    "6": (14, 16, 30, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8),
    "8": (14, 17, 14, 17, 17, 14), "9": (14, 17, 17, 15, 1, 14),
    "%": (25, 26, 4, 4, 11, 19), "/": (1, 2, 4, 4, 8, 16), ".": (0, 0, 0, 0, 0, 1),
    ",": (0, 0, 0, 0, 1, 2), "-": (0, 0, 7, 0, 0, 0),
}


def digits(value, y):
    def glyph(char):
        top, bottom = FONT[char][2*y:2*y+2]
        columns = {".": 1, ",": 2, "-": 3}.get(char, 5)
        return "".join(" ▀▄█"[((top >> x) & 1) + 2 * ((bottom >> x) & 1)]
                       for x in reversed(range(columns)))
    return " ".join(map(glyph, value))


def trace(task, size, height):
    # Plot at 2 × 4 dots per cell. Align the last sample with the bar, even
    # when the measured series is independent of the progress fraction.
    points = task.series
    low, high = min(points), max(points)
    extent = 1 if task.fraction is None else task.fraction
    end = max(0, math.ceil(size * 2 * extent) - 1)
    dots = [[0] * size for _ in range(height)]
    masks = ((1, 2, 4, 64), (8, 16, 32, 128))
    prev = None
    for x in range(end + 1):
        pos = x / end * (len(points) - 1) if end else len(points) - 1
        index = int(pos)
        value = points[index] + (points[min(index + 1, len(points) - 1)] - points[index]) * (pos - index)
        level = (high - value) / (high - low) if high > low else .5
        y = round(level * (height * 4 - 2))
        if prev is None:
            prev = y
        for row in range(min(y, prev), max(y, prev) + 1):
            dots[row // 4][x // 2] |= masks[x % 2][row % 4]
        prev = y
    for i, row in enumerate(dots):
        yield "".join(chr(0x2800 + mask) if mask else
                      "┊" if x == end // 2 and i > prev // 4 else
                      "·" if x % 4 == 0 else " " for x, mask in enumerate(row))


def stages(task, size):
    items = []
    for i, name in enumerate(task.steps, 1):
        marker = "✓" if i < task.step or task.status == "complete" else "◆" if i == task.step else "○"
        items.append(marker + " " + clip(name, size))
    line = " ─ ".join(items)
    if width(line) > size:
        line = clip(f"{task.step}/{len(task.steps)}  " + task.steps[task.step - 1], size)
    return line


def context(task):
    if task.percent and task.percent != task.primary:
        return join(task.percent, "·" if task.context else "", task.context)
    return task.context


def process_row(task, size, selected, tick=None):
    """Return the title, metric, bar and percentage in aligned columns."""
    marker = "❯ " if selected else "  "
    prefix = ("└ " if task.parent else "") + task.icon + " "
    status = task.time if task.overdue else task.state if task.status != "running" else ""
    if size < 40:
        value = status or join(task.primary, task.caption) or task.percent or task.state
        return pair(marker + prefix + task.short_title, value, size), "", "", ""
    bar_size = min(22, size // 4)
    metric_size = min(24, size // 4) if size >= 60 else 0
    title_size = size - bar_size - metric_size - 10
    title = prefix + task.title
    if width(title) > title_size:
        title = prefix + task.short_title
    title = clip(title, title_size)
    title = marker + title + " " * (1 + title_size - width(title))
    metric = join(task.primary, task.caption) if task.primary != task.percent else task.secondary
    metric = clip(status or metric or task.context, metric_size - 2)
    metric += " " * (metric_size - width(metric))
    pct = task.percent or "—"
    if not metric_size and task.status != "running":
        pct = task.symbol + pct
    return title, metric, bar(task, bar_size, tick, thin=True), pct.rjust(7)


def render(tasks, selected, columns, rows, *, source, warning="", closed=False):
    """A plain snapshot for --once, pipes and dumb terminals."""
    size = max(1, min(columns, 100))
    lines = []
    if rows >= 7 or not tasks:
        lines.append(pair("The Progress Bar", source, size))
    if warning:
        lines.append(clip("! " + warning, size))
    if not tasks and not warning:
        lines.append(clip("Waiting for new processes…" if closed else "Waiting for the first process…", size))
    if tasks:
        task = next((t for t in tasks if t.id == selected), tasks[0])
        main = join(task.primary, task.caption)
        title = task.title if width(task.title) + width(task.state) + 6 <= size else task.short_title
        if rows - len(lines) < 4:
            lines.append(pair(title, main or task.state, size))
        else:
            lines.append(pair(task.icon + "  " + title, task.state, size))
            if main or task.secondary:
                lines.append(pair(main, task.secondary, size))
            if len(task.series) > 1:
                lines.extend(trace(task, size, 3))
            elif task.show_steps:
                lines.append(stages(task, size))
            lines.append(bar(task, size))
            lines.append(pair(context(task), task.time, size))
            if task.note:
                lines.append(clip(task.note, size))
        if len(tasks) > 1:
            lines.append(clip("Processes", size))
            lines.extend("".join(process_row(t, size, t is task)) for t in tasks)
    return [line.rstrip() for line in lines[:rows]]
