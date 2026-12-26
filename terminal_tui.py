"""Interactive Textual view. The reporter and plain snapshots never import this module."""
from time import monotonic, time

from rich.style import Style
from rich.text import Text
from textual.app import App
from textual.binding import Binding
from textual.color import Color
from textual.containers import Vertical
from textual.geometry import Size
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Footer, Static

from terminal_view import (FONT, bar, clip, context, digits, join, process_row,
                           stages, trace, width)


INK, SOFT, TRACK = "#edf4ff", "#a7b3cd", "#39445e"
ACCENTS = {
    "blue": ("#518aff", "#72deff"), "mint": ("#24c6a9", "#8fffc9"),
    "violet": ("#9976ff", "#e4b7ff"), "orange": ("#ff924d", "#ffda84"),
    "gray": ("#8998b8", "#d2deef"), "red": ("#fa577e", "#ffa69a"),
}


def gradient(line, accent, track=""):
    """Color the active cells of one bar or Braille plot."""
    first, last = map(Color.parse, ACCENTS[accent])
    value = Text(line, TRACK)
    start = len(line) - len(line.lstrip(track)) if track else 0
    end = len(line.rstrip(track)) if track else len(line)
    for i in range(start, end):
        if line[i] not in track:
            value.stylize(first.blend(last, (i - start) / max(1, end - start - 1)).hex, i, i + 1)
    return value


def split(left, right, size, left_style=INK, right_style=SOFT):
    right = clip(right, size // 2)
    left = clip(left, size - width(right) - bool(right))
    return Text.assemble((left, left_style), " " * (size - width(left) - width(right)), (right, right_style))


class Block(Static):
    """Fixed-height content. Clock changes should never trigger layout."""
    def show(self, text, height=1):
        self.display = bool(height)
        if height:
            self.styles.height = height
            if text != self.content:
                self.update(text, layout=False)


class History(Block):
    key = None

    def plot(self, task, size, height):
        self.display = bool(height)
        if not height:
            return
        key = (tuple(task.series), task.fraction, task.accent, size, height)
        if key != self.key:
            self.key = key
            chart = Text("\n").join(gradient(line, task.accent, " ·") for line in trace(task, size, height))
            self.show(chart, height)


class Headline(Block):
    def measure(self, task, size, large):
        accent = ACCENTS[task.accent][1]
        value = task.ordinal or task.primary
        if large and size >= 42 and value and all(c in FONT for c in value):
            lines = [digits(value, i) for i in range(3)]
            label = "  " + clip(task.caption, size) if task.caption else ""
            side = clip(task.secondary, size)
            room = size - width(lines[1]) - width(label) - width(side)
            if room >= 2:
                self.show(Text.assemble(lines[0] + "\n" + lines[1] + label + " " * room,
                                        (side, "bold " + accent), "\n" + lines[2]), 3)
                return
        self.show(split(join(task.primary, task.caption), task.secondary, size, "bold " + INK, accent))


class Meter(Block):
    key = None

    def draw(self, task, size, tick):
        key = bar(task, size, tick), task.accent
        if key != self.key:
            self.key = key
            self.show(gradient(*key, "░·"))


class ProcessList(ScrollView, can_focus=False):
    """Textual owns the viewport. Only visible rows need formatted bars."""
    selected = None
    tick = 0

    def __init__(self):
        super().__init__()
        self.tasks = []
        self.rows = []

    def sync(self, tasks, selected):
        # Clock seconds appear only in the detail view. A row changes on expiry.
        rows = [(t.id, t.parent, t.title, t.short_title, t.icon, t.status, t.overdue, t.primary,
                 t.secondary, t.caption, t.context, t.fraction, t.accent, t.id == selected) for t in tasks]
        self.tasks = tasks
        if len(rows) != len(self.rows):
            self.virtual_size = Size(1, len(rows))
            self.refresh()
        else:
            for i, row in enumerate(rows):
                if row != self.rows[i]:
                    self.refresh_line(i)
        if self.selected != selected or [r[0] for r in rows] != [r[0] for r in self.rows]:
            self.selected = selected
            self.call_after_refresh(self.reveal)
        self.rows = rows

    def on_resize(self):
        self.reveal()

    def reveal(self):
        top = self.scroll_offset.y
        index = next((i for i, t in enumerate(self.tasks) if t.id == self.selected), 0)
        if not top <= index < top + self.size.height:
            self.scroll_to(y=max(0, index - self.size.height // 2), animate=False)

    def animate_bars(self, tick):
        self.tick = tick
        top = self.scroll_offset.y
        for i in range(top, min(len(self.tasks), top + self.size.height)):
            task = self.tasks[i]
            if task.status == "running" and task.fraction is None:
                self.refresh_line(i)

    def render_line(self, y):
        index = self.scroll_offset.y + y
        size = self.scrollable_content_region.width
        if index >= len(self.tasks) or size <= 0:
            return Strip.blank(size, self.rich_style)
        task = self.tasks[index]
        selected = task.id == self.selected
        title, metric, meter, pct = process_row(task, size, selected, self.tick)
        accent = ACCENTS[task.accent][1]
        value = Text.assemble((title, "bold " + INK if selected else SOFT),
                              (metric, SOFT if task.status == "running" else accent),
                              gradient(meter, task.accent, "─·"), (pct, accent))
        if selected:
            value.stylize(accent, 0, 1)
            value.stylize(Style(bgcolor=Color.parse("#191f30").blend(Color.parse(accent), .13).hex))
        return Strip(value.render(self.app.console)).adjust_cell_length(size).apply_style(self.rich_style)

    def on_click(self, event):
        index = self.scroll_offset.y + event.y
        if 0 <= index < len(self.tasks):
            self.app.monitor.pinned = self.tasks[index].id
            self.app.sync()


class ProgressApp(App):
    TITLE = "The Progress Bar"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("up,k", "previous", "Previous", key_display="↑"),
        Binding("down,j", "next", "Next", key_display="↓"),
        Binding("a", "auto", "Auto"),
        Binding("x", "close", "Close"),
        Binding("q", "quit", "Quit"),
        Binding("ctrl+c", "quit", show=False, priority=True),
    ]
    CSS = """
    Screen { align: center middle; background: #0e111a; }
    #panel {
        background: #10141f; color: #edf4ff; width: 100%; max-width: 100;
        height: auto; max-height: 100%; overflow: hidden;
    }
    Block { height: 1; text-wrap: nowrap; overflow: hidden; }
    ProcessList {
        height: 1; background: #10141f; scrollbar-size: 1 1; overflow-x: hidden;
        scrollbar-color: #518aff; scrollbar-background: #191f30;
    }
    Footer { dock: none; background: #10141f; height: 1; }
    FooterKey { background: #10141f; margin-right: 1; }
    FooterKey .footer-key--key { color: #72deff; background: #191f30; }
    FooterKey .footer-key--description { color: #a7b3cd; background: #10141f; }
    """

    def __init__(self, monitor):
        super().__init__()
        self.monitor = monitor
        self.started = monotonic()
        self.tick = 0
        self.current = None
        self.controls = None

    def compose(self):
        with Vertical(id="panel"):
            yield Block(id="brand")
            yield Block(id="warning")
            yield Block(id="status")
            yield Headline()
            yield History()
            yield Block(id="steps")
            yield Meter()
            yield Block(id="context")
            yield Block(id="note")
            yield Block(id="count")
            yield ProcessList()
            yield Footer(show_command_palette=False)

    def on_mount(self):
        self.panel = self.query_one("#panel")
        self.brand = self.query_one("#brand")
        self.warning = self.query_one("#warning")
        self.status = self.query_one("#status")
        self.headline = self.query_one(Headline)
        self.history = self.query_one(History)
        self.steps = self.query_one("#steps")
        self.meter = self.query_one(Meter)
        self.details = self.query_one("#context")
        self.note = self.query_one("#note")
        self.count = self.query_one("#count")
        self.processes = self.query_one(ProcessList)
        self.footer = self.query_one(Footer)
        self.monitor.refresh(time(), 0)
        self.sync()
        self.set_interval(.5, self.poll_snapshot)
        self.set_interval(1 / 8, self.animate_progress)

    def on_resize(self, event):
        if hasattr(self, "panel") and event.size != self.size:
            # Textual updates App.size after dispatching the resize event.
            self.call_after_refresh(self.sync)

    def poll_snapshot(self):
        previous = self.current.time if self.current else None
        if self.monitor.refresh(time(), monotonic() - self.started):
            self.sync()
        elif self.current and self.details.display and previous != self.current.time:
            self.draw_clock()

    def draw_clock(self):
        task = self.current
        self.details.show(split(context(task), task.time, self.inner, SOFT, "#ffda84" if task.overdue else SOFT))

    def animate_progress(self):
        self.tick += 1
        if self.current and self.current.status == "running":
            self.draw_status()
            if self.current.fraction is None and self.meter.display:
                self.meter.draw(self.current, self.inner, self.tick)
        if self.processes.display:
            self.processes.animate_bars(self.tick)

    def draw_status(self):
        task = self.current
        symbol = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[self.tick % 10] if task.status == "running" else task.symbol
        state = symbol + " " + task.state
        title = task.title if width(task.title) + width(state) + 4 <= self.inner else task.short_title
        if self.size.height < 4:
            state = join(task.primary, task.caption) or state
        self.status.show(split(task.icon + "  " + title, state, self.inner,
                               "bold " + INK, ACCENTS[task.accent][1]))

    def sync(self):
        monitor = self.monitor
        tasks = monitor.tasks
        selected = monitor.selected
        self.current = task = next((t for t in tasks if t.id == selected), None)
        cols, rows = self.size
        pad = 2 if cols >= 44 else 0
        self.inner = size = max(1, min(cols, 100) - 2 * pad)
        self.panel.styles.padding = (0, pad)
        self.footer.display = rows >= 7
        self.footer.compact = cols < 55
        controls = (len(tasks) > 1, bool(task and task.closable), monitor.pinned is not None)
        if self.controls != controls:
            self.controls = controls
            self.refresh_bindings()

        mark = gradient("////", "blue").append("  ") if size >= 30 else Text()
        self.brand.show(mark + split("The Progress Bar" if size >= 36 else "Progress", monitor.source,
                                     size - len(mark), "bold " + INK, "#72deff"), int(rows >= 7))
        self.brand.styles.margin = (0, 0, int(rows >= 15), 0)
        warning = monitor.warning or monitor.preference_warning
        self.warning.show(Text(clip("! " + warning, size), "#ffda84"), int(bool(warning)))
        room = rows - int(self.footer.display) - int(self.brand.display) - int(rows >= 15) - int(bool(warning))
        if not task:
            for block in (self.headline, self.history, self.steps, self.meter, self.note, self.count, self.processes):
                block.display = False
            msg = "Waiting for new processes…" if monitor.snapshot["tasks"] else "Waiting for the first process…"
            self.status.show(Text(clip(msg, size), SOFT), int(not warning))
            self.details.show(Text(clip("Try pbar --demo", size), SOFT), int(not warning and room > 1))
            return

        self.draw_status()
        # Save at least two rows for navigation before expanding the chart.
        budget = room - (2 if len(tasks) > 1 and room >= 6 else 0)
        has_value = bool(task.primary or task.secondary)
        self.headline.display = has_value and rows >= 4 and budget >= 2
        if self.headline.display:
            self.headline.measure(task, size, budget >= 9 and not self.no_color)
        used = 1 + (int(self.headline.styles.height.value) if self.headline.display else 0)
        self.meter.display = budget > used
        if self.meter.display:
            self.meter.draw(task, size, self.tick)
            used += 1
        self.details.display = budget > used and bool(context(task) or task.time)
        if self.details.display:
            self.draw_clock()
            used += 1
        self.note.show(Text(clip(task.note, size), SOFT), int(budget > used and bool(task.note)))
        used += int(self.note.display)
        chart = min(3, max(0, budget - used)) if len(task.series) > 1 else 0
        self.history.plot(task, size, chart)
        self.steps.show(Text(stages(task, size), ACCENTS[task.accent][1]) if task.show_steps else "",
                        int(not chart and task.show_steps and budget > used))
        used += chart + int(self.steps.display)
        spare = room - used - (len(tasks) + 1 if len(tasks) > 1 else 0)
        gap = int(spare >= 1 and self.headline.display)
        self.headline.styles.margin = (gap, 0, int(spare >= 3), 0)
        self.count.styles.margin = (int(spare >= 2), 0, 0, 0)
        self.footer.styles.margin = (int(spare >= 4), 0, 0, 0)
        visible = min(len(tasks), room - used - 1) if len(tasks) > 1 else 0
        self.processes.display = self.count.display = visible > 0
        if visible > 0:
            position = tasks.index(task) + 1
            self.count.show(split("Processes", f"{position} / {len(tasks)}", size, SOFT))
            self.processes.styles.height = visible
            self.processes.sync(tasks, task.id)

    def check_action(self, action, parameters):
        if action in ("previous", "next"):
            return len(self.monitor.tasks) > 1
        if action == "auto":
            return self.monitor.pinned is not None
        if action == "close":
            return bool(self.current and self.current.closable)
        return True

    def action_previous(self):
        self.monitor.select(-1)
        self.sync()

    def action_next(self):
        self.monitor.select(1)
        self.sync()

    def action_auto(self):
        self.monitor.select(0)
        self.sync()

    def action_close(self):
        self.monitor.close_selected()
        self.sync()
