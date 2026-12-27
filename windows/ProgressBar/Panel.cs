using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using ProgressBar.Core;
using static ProgressBar.Desktop.Views;

namespace ProgressBar.Desktop;

internal sealed partial class DesktopHost
{
    readonly Dictionary<string, Action<Card>> rows = [];
    string? layout;
    TextBlock? detailTime;
    private ScrollViewer? scroll;
    Action? refreshConnections;
    CancellationTokenSource? pairingStop;

    void Navigate(Page page)
    {
        if (current == Page.Pair && page != current) pairingStop?.Cancel();
        current = page;
        scroll = null;
        layout = null;
        refreshConnections = null;
        UpdatePage();
    }

    void UpdatePage()
    {
        switch (current)
        {
            case Page.Tasks: TasksPage(); break;
            case Page.Detail: DetailsPage(); break;
            case Page.Settings: if (layout == null) OptionsPage(); break;
            case Page.Sources:
                if (refreshConnections == null) SourcesPage(); else refreshConnections();
                break;
            case Page.Pair: if (layout == null) PairPage(); break;
        }
    }

    void SetPage(FrameworkElement header, FrameworkElement body, FrameworkElement footer)
    {
        double top = scroll?.VerticalOffset ?? 0;
        var scroller = scroll = Scroll(body);
        var frame = Frame(Stack(0, Pad(header, 12, 9), Divider()), scroller, Footer(footer));
        panelRoot.Children.Clear();
        panelRoot.Children.Add(frame);
        if (panel.Visible) PositionPanel();
        if (top > 0) scroller.Loaded += (_, _) => scroller.ChangeView(null, top, null, true);
    }

    Grid Header(string title, Page back = Page.Tasks) => Row(1, 7,
        Tool("Назад", "\uE72B", () => Navigate(back)), Text(title, 17, true),
        Tool("Скрыть панель", "\uE711", HidePanel));

    void ShowDetails(Card task)
    {
        detail = task.Key;
        if (!panel.Visible) ShowPanel(Page.Detail); else Navigate(Page.Detail);
    }

    Button PinButton(Card card)
    {
        bool pinned = card.Key == selection.PinnedKey;
        return Tool(pinned ? "Открепить задачу" : "Закрепить задачу", pinned ? "\uE77A" : "\uE718",
            () => TogglePin(card), pinned);
    }

    FrameworkElement TaskRow(Card card)
    {
        var title = Text(card.Title, 14, true);
        var reading = Text("", 14, true);
        reading.MaxWidth = 100;
        var meter = Meter(card);
        var time = Text("", 12, false, Dim);
        time.MaxWidth = 136;
        var source = Text("", 12, false, Dim);
        var icon = Icon(Mark(card), 18, Ink(card));
        var contents = Stack(6, Row(0, 8, title, reading), meter, Row(0, 8, source, time));
        var main = ActionButton(card.Title, Row(1, 12, icon, contents), () => ShowDetails(card));
        main.Padding = new Thickness(card.ParentKey == null ? 10 : 30, 10, 8, 10);
        var entry = Row(0, 1, main, PinButton(card));
        if (card.Finished)
        {
            entry.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var close = Tool("Убрать результат", "\uE711", () => Dismiss(card));
            Grid.SetColumn(close, 2);
            entry.Children.Add(close);
        }
        rows[card.Key] = c =>
        {
            title.Text = c.Title;
            icon.Glyph = Mark(c);
            icon.Foreground = Ink(c);
            time.Foreground = StatusInk(c);
            reading.Text = c.Primary;
            source.Text = Origin(c);
            time.Text = Summary(c);
            ToolTipService.SetToolTip(main, c.Title + "\n" + Origin(c));
            SetMeter(meter, c);
        };
        rows[card.Key](card);
        return entry;
    }

    void TasksPage()
    {
        int count = board.Tasks.Count(t => !t.Finished);
        int problems = board.Sources.Count(c => !c.Available && c.Message != "Ожидание файла");
        string stamp = string.Join('|', board.Tasks.Select(t => $"{t.Key}:{t.Finished}:{t.ParentKey}"))
            + $"#{selection.PinnedKey}#{widget.Visible}#{problems}#{warning}#{configRevision}";
        if (layout == stamp)
        {
            foreach (var task in board.Tasks) rows[task.Key](task);
            return;
        }
        layout = stamp;
        rows.Clear();
        var header = Row(0, 3,
            Pad(Text(count > 0 ? $"В работе · {count}" : "The Progress Bar", 18, true), 7, 0),
            Tool("Фильтр источников", "\uE71C", () => Navigate(Page.Sources),
                settings.Sources.Any(s => s.Enabled && !s.Included)),
            Tool("Настройки", "\uE713", () => Navigate(Page.Settings)),
            Tool("Скрыть панель", "\uE711", HidePanel));
        var list = Stack(3);
        list.Margin = new Thickness(8, 5, 8, 5);
        if (warning.Length > 0)
            list.Children.Add(Pad(Text(warning, 13, false, Dim, true), 10, 5));
        if (problems > 0)
            list.Children.Add(LabelButton($"Нет связи с источниками: {problems}", "\uE7BA", () => Navigate(Page.Sources)));
        foreach (bool done in new[] { false, true })
        {
            var group = board.Tasks.Where(t => t.Finished == done).ToList();
            if (group.Count == 0) continue;
            if (done) list.Children.Add(Pad(Text("Недавно завершены", 13, true, Dim), 10, 7));
            foreach (var card in group) list.Children.Add(TaskRow(card));
        }
        if (board.Tasks.Count == 0)
        {
            bool any = settings.Sources.Any(s => s.Enabled && s.Included);
            list.Children.Add(Empty(any ? "Ожидание задач" : "Нет выбранных источников", any
                ? "Новые задачи агентов появятся здесь. Можно подключить ещё один компьютер или открыть файл прогресса."
                : "Отметьте источники, которые хотите видеть в списке."));
            var add = LabelButton("Настроить источники", "\uE8B7", () => Navigate(Page.Sources), false);
            add.HorizontalAlignment = HorizontalAlignment.Center;
            list.Children.Add(add);
        }
        var footer = Row(0, 5,
            LabelButton(widget.Visible ? "Скрыть виджет" : "Показать виджет", "\uE8A7", () => SetWidget(!widget.Visible)),
            LabelButton("Источники", "\uE968", () => Navigate(Page.Sources)));
        SetPage(header, list, footer);
    }

    void DetailsPage()
    {
        var card = board.Tasks.FirstOrDefault(c => c.Key == detail);
        if (card == null) { Navigate(Page.Tasks); return; }
        var children = board.Tasks.Where(t => t.ParentKey == card.Key).ToList();
        string stamp = $"{card.Key}:{card.Revision}:{card.Primary}:{card.Context}:{card.Secondary}:{card.Status}:" +
            $"{card.Offline}:{card.Fraction}:{card.Note}:{card.Title}:{selection.PinnedKey}:{widget.Visible}:" +
            $"{card.Step}:{card.ShowSteps}:{card.Accent}:{card.Icon}:{Origin(card)}:{card.Caption}:" + string.Join('|', card.Steps) +
            string.Join(',', card.Series) + string.Join('|', card.Metrics) + string.Join(',', children.Select(t => t.Key + t.Finished));
        if (layout == stamp)
        {
            detailTime!.Text = Summary(card);
            foreach (var c in children) rows[c.Key](c);
            return;
        }
        layout = stamp;
        rows.Clear();
        detailTime = Text(Summary(card), 13, false, StatusInk(card));
        var heading = Stack(3, Text(card.Title, 15, true, wrap:true), Text(Origin(card), 12, false, Dim));
        var body = Stack(10, Row(1, 10, Icon(Mark(card), 20, Ink(card)), heading, PinButton(card)),
            Row(0, 10, Text(card.Primary, 32, true), detailTime));
        body.Margin = new Thickness(19, 16, 19, 18);
        if (card.Caption.Length > 0) body.Children.Add(Text(card.Caption, 13, false, Dim, true));
        body.Children.Add(Graph(card));
        body.Children.Add(Meter(card));
        if (card.Fraction != null && card.Primary != card.Percent) body.Children.Add(Text(card.Percent, 13, true));
        if (card.Context.Length > 0 || card.Secondary.Length > 0)
        {
            var secondary = Text(card.Secondary, 13, true, wrap:true);
            secondary.MaxWidth = 160;
            body.Children.Add(Row(0, 10, Text(card.Context, 13, false, Dim, true), secondary));
        }
        foreach (var note in new[] { card.Note }.Concat(card.Metrics)
                     .Where(s => s.Length > 0 && s != card.Context && s != card.Secondary).Distinct())
            body.Children.Add(Text(note, 13, wrap:true));
        for (int i = 0; i < card.Steps.Count; i++)
        {
            bool done = i + 1 < card.Step || card.Status == "complete";
            bool now = !done && i + 1 == card.Step;
            body.Children.Add(Row(1, 10, Icon(done ? "\uE73E" : now ? "\uE76C" : "\uEA3A", 12, now ? Accent : Dim),
                Text(card.Steps[i], 13, now, wrap:true)));
        }
        foreach (var c in children) body.Children.Add(TaskRow(c));
        var action = LabelButton("Показать в виджете", "\uE8A7", () =>
        {
            selection.Select(card.Key);
            Reconcile(false);
            SetWidget(true);
            HidePanel();
        }, false);
        SetPage(Header("Подробности"), body, card.Finished
            ? Row(0, 6, action, Tool("Убрать результат", "\uE711", () => Dismiss(card)))
            : action);
    }

    static Grid Option(string title, string hint, bool enabled, Action<bool> update)
    {
        var toggle = new ToggleSwitch { IsOn = enabled, OnContent = "", OffContent = "", MinWidth = 0 };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(toggle, title);
        toggle.Toggled += (_, _) => update(toggle.IsOn);
        return Row(0, 14, Stack(3, Text(title, 14, true), Text(hint, 12, false, Dim, true)), toggle);
    }

    void OptionsPage()
    {
        layout = "settings";
        var options = Stack(15,
            Option("Автопоказ виджета", "Показывать на время работы и скрывать через 5 секунд после завершения.",
                settings.Automatic, value =>
                {
                    settings.Automatic = value;
                    busy = false;
                    hideAfter = null;
                    if (value) widget.Hide();
                    else settings.ShowWidget = widget.Visible;
                    Persist();
                    Reconcile(true);
                }),
            Divider(), Option("Поверх других окон", "Держать виджет на виду при переключении приложений.",
                settings.OnTop, value => { settings.OnTop = value; widget.OnTop = value; Persist(); }),
            LabelButton("Источники и фильтры", "\uE968", () => Navigate(Page.Sources), false),
            Text("Завершённые задачи остаются в списке 15 минут. Скрытие виджета не останавливает задачи.", 12, false, Dim, true));
        SetPage(Header("Настройки"), Pad(options, 20, 16),
            LabelButton("Выйти из приложения", "\uE7E8", Quit));
    }
}
