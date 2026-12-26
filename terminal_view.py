"""Turn a validated progress.py snapshot into a terminal frame."""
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
        updated = task.get("updatedAt", now if received is None else received)
        if self.status == "running" and "staleAfter" in task and now >= updated + task["staleAfter"]:
            self.status = "stale"
        done = self.status == "complete"
        self.fraction = 1 if done else fraction
        self.percent = ""
        if self.fraction is not None:
            pct = 100 if self.fraction == 1 else min(99, int(self.fraction * 100 + 1e-6))
            self.percent = f"{pct}%"
        self.state, self.symbol, state_color = STATUS[self.status]
        self.overdue = False
        self.time = self.clock(task, view.get("time"), now)
        self.steps = task.get("steps", [])
        self.step = len(self.steps) if done else task.get("step", 1)
        stage = self.steps[self.step - 1] if self.steps else ""
        position = f"Stage {self.step} of {len(self.steps)}" if stage else ""
        amount = join(number(current), "/ " + number(total) if total else "", unit) if current is not None else ""

        self.icon = ICONS[view["icon"]]
        self.accent = "orange" if self.overdue else state_color or view["accent"]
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


# Only the renderer emits control characters. Clip imported text in terminal
# cells so wide titles cannot push the status column onto the next line.
SGR = re.compile(r"\x1b\[[0-9;]*m")


def cells(c):
    if unicodedata.combining(c) or c in "\ufe0e\ufe0f":
        return 0
    return 2 if unicodedata.east_asian_width(c) in "WF" else 1


def width(text):
    return sum(map(cells, SGR.sub("", text)))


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


def rgb(hex_code):
    return tuple(bytes.fromhex(hex_code))


def mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def color(rgb, background=False):
    r, g, b = rgb
    return f"\033[{48 if background else 38};2;{r};{g};{b}m"


CANVAS, PANEL, INK, SOFT, TRACK = map(rgb, ("10141f", "191f30", "edf4ff", "a7b3cd", "39445e"))
ACCENTS = {
    name: (rgb(start), rgb(end)) for name, start, end in (
        ("blue", "518aff", "72deff"), ("mint", "24c6a9", "8fffc9"),
        ("violet", "9976ff", "e4b7ff"), ("orange", "ff924d", "ffda84"),
        ("gray", "8998b8", "d2deef"), ("red", "fa577e", "ffa69a"))
}
RESET = "\033[0m"


def ink(text, tint=INK, bold=False):
    return color(tint) + ("\033[1m" + text + "\033[22m" if bold else text)


def pair(left, right, size, left_color=INK, right_color=SOFT, bold=False):
    right = clip(right, size // 2)
    left = clip(left, size - (width(right) + 1 if right else 0))
    return ink(left, left_color, bold) + " " * (size - width(left) - width(right)) + ink(right, right_color)


def gradient(text, colors):
    return "".join(ink(c, mix(*colors, i / max(1, len(text) - 1))) for i, c in enumerate(text))


def bar(task, size, tick, thin=False):
    colors = ACCENTS[task.accent]
    track = "─" if thin else "░"
    if task.fraction is None:
        if task.status != "running" or tick is None:
            return ink("·" * size, TRACK)
        pulse = min(size, max(2, size // 7))
        phase = (tick / 12) % 2
        start = round((size - pulse) * (1 - abs(1 - phase)))
        return (ink(track * start, TRACK) + gradient("━" * pulse, colors)
                + ink(track * (size - pulse - start), TRACK))
    full, part = divmod(int(task.fraction * size * 8), 8)
    fill = ("━" if thin else "█") * full
    if part and not thin:
        fill += " ▏▎▍▌▋▊▉"[part]
    return gradient(fill, colors) + ink(track * (size - len(fill)), TRACK)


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
    colors = ACCENTS[task.accent]
    for i, row in enumerate(dots):
        line = []
        for x, mask in enumerate(row):
            if mask:
                line.append(ink(chr(0x2800 + mask), mix(*colors, x / max(1, end // 2))))
            elif x == end // 2 and i > prev // 4:
                line.append(ink("┊", colors[0]))
            else:
                line.append(ink("·" if x % 4 == 0 else " ", TRACK))
        yield "".join(line)


def focus(task, size, room, tick, mono):
    accent = ACCENTS[task.accent][1]
    symbol = task.symbol
    if tick is not None and task.status == "running":
        symbol = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[tick % 10]
    state = symbol + " " + task.state
    title = task.title if width(task.title) + width(state) + 4 <= size else task.short_title
    title = task.icon + "  " + title
    main = join(task.primary, task.caption)
    if room < 4:
        yield pair(task.short_title, main or task.percent or task.state, size, INK, accent, True)
        if room >= 2:
            yield pair(state, task.time if task.overdue else task.secondary, size, accent)
        if room >= 3:
            yield bar(task, size, tick)
        return
    yield pair(title, state, size, INK, accent, True)
    context = task.context
    if not main and not task.secondary:
        # A note may be the only information beyond the status in the title.
        if context:
            yield ink(clip(context, size), SOFT)
        yield bar(task, size, tick)
        if task.note or task.time:
            yield pair(task.note, task.time, size)
        return
    if task.percent and task.percent != task.primary:
        context = join(task.percent, "·" if context else "", context)
    extra = room - 4
    note = task.note if extra else ""
    extra -= bool(note)
    chart = len(task.series) > 1
    visual = (chart or task.show_steps) and extra > 0
    extra -= bool(visual)
    value = task.ordinal or task.primary
    large = (extra >= 3 and size >= 42 and not mono and tick is not None
             and value and all(c in FONT for c in value)
             and width(digits(value, 0)) + width(task.caption) + width(task.secondary) + 5 <= size)
    extra -= 2 if large else 0
    height = min(3, 1 + extra - int(large)) if visual and chart else 1
    extra -= height - 1
    if extra:
        yield ""
    if large:
        for y in range(3):
            left = digits(value, y)
            if y == 1 and task.caption:
                left += "  " + clip(task.caption, size)
            # Keep leading spaces in the pixel glyphs.
            right = clip(task.secondary, size - width(left) - 1) if y == 1 else ""
            yield ink(left) + " " * (size - width(left) - width(right)) + ink(right, accent, True)
    else:
        yield pair(main, task.secondary, size, INK, accent, True)
    if extra > 1 and (large or chart):
        yield ""
    if visual and chart:
        yield from trace(task, size, height)
    elif visual:
        stages = []
        for i, name in enumerate(task.steps, 1):
            done = i < task.step or task.status == "complete"
            active = not done and i == task.step
            marker = "✓ " if done else "◆ " if active else "○ "
            stages.append(ink(marker + clip(name, size), SOFT if i > task.step else accent, active))
        stages = ink(" ─ ", TRACK).join(stages)
        if width(stages) > size:
            current = f"{task.step}/{len(task.steps)}  " + task.steps[task.step - 1]
            stages = ink(clip(current, size), accent)
        yield stages
    yield bar(task, size, tick)
    yield pair(context, task.time, size, SOFT)
    if note:
        yield ink(clip(note, size), SOFT if task.status == "running" else accent)


def process_row(task, size, selected, tick):
    accent = ACCENTS[task.accent][1]
    marker = "❯ " if selected else "  "
    prefix = ("└ " if task.parent else "") + task.icon + " "
    status = task.time if task.overdue else task.state if task.status != "running" else ""
    value = join(task.primary, task.caption) or task.percent or task.state
    if size < 40:
        if status:
            value = status
        return pair(marker + prefix + task.short_title, value, size, INK, accent, selected)
    bar_size = min(22, size // 4)
    metric_size = min(24, size // 4) if size >= 60 else 0
    title_size = size - bar_size - metric_size - 10
    title = prefix + task.title
    if width(title) > title_size:
        title = prefix + task.short_title
    title = clip(title, title_size)
    line = ink(marker, accent) + ink(title, INK if selected else SOFT, selected)
    line += " " * (1 + title_size - width(title))
    if metric_size:
        metric = join(task.primary, task.caption) if task.primary != task.percent else task.secondary
        metric = clip(status or metric or task.context, metric_size - 2)
        line += ink(metric, accent if status else SOFT) + " " * (metric_size - width(metric))
    pct = task.percent or "—"
    if not metric_size and task.status != "running":
        pct = task.symbol + pct
    return line + bar(task, bar_size, tick, thin=True) + ink(pct.rjust(7), accent)


def render(tasks, selected, columns, rows, *, source, tick=None, mono=False, warning="", manual=False,
           closed=False):
    """Render a bounded frame. A missing tick requests a static, plain-text snapshot."""
    static = tick is None
    size = max(1, min(columns, 100))
    pad = 2 if size >= 44 else 0
    inner = size - pad * 2
    lines = []

    def add(text="", background=CANVAS):
        if static or mono:
            lines.append(" " * pad + SGR.sub("", text).rstrip() if text else "")
        else:
            text = " " * pad + text + " " * (size - pad - width(text))
            lines.append(color(background, True) + text + RESET)

    if rows >= 7 or not tasks:
        brand = "The Progress Bar" if size >= 40 else "Progress"
        mark = gradient("////", ACCENTS["blue"]) + "  " if size >= 30 else ""
        add(mark + pair(brand, source, inner - width(mark), INK, ACCENTS["blue"][1], True))
        if rows >= 15:
            add()
    if warning:
        add(ink(clip("! " + warning, inner), ACCENTS["orange"][1]))
    if not tasks:
        if not warning:
            if closed:
                add(ink(clip("Waiting for new processes…", inner), SOFT))
            else:
                add(ink(clip("Waiting for the first process…", inner), SOFT))
                add(ink(clip("Try python3 terminal.py --demo", inner)))
    else:
        index = next((i for i, task in enumerate(tasks) if task.id == selected), 0)
        footer = int(not static and rows >= 7)
        room = rows - len(lines) - footer
        reserve = min(len(tasks) + 1, max(0, room - 9)) if len(tasks) > 1 else 0
        for line in focus(tasks[index], inner, min(12, room - reserve), tick, mono):
            add(line)
        available = rows - len(lines) - footer
        if len(tasks) > 1 and available >= 2:
            if available > len(tasks) + 1:
                add()
                available -= 1
            count = available - 1
            start = max(0, min(index - count // 2, len(tasks) - count))
            add(pair("Processes", f"{index + 1} / {len(tasks)}", inner, SOFT))
            for task in tasks[start:start + count]:
                current = task is tasks[index]
                add(process_row(task, inner, current, tick),
                    mix(PANEL, ACCENTS[task.accent][0], .16) if current else CANVAS)
    if not static and len(lines) < rows:
        if len(lines) + 1 < rows:
            add()
        follow = "a Auto" if manual else "Auto"
        keys = "↑↓ Select    " + follow if len(tasks) > 1 else ""
        if tasks and tasks[index].closable:
            keys = keys + "    x Close" if keys and inner >= 39 else "x Close"
        add(pair(keys, "q Quit", inner, SOFT))
    return lines[:rows]
