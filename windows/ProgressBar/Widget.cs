using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Documents;
using ProgressBar.Core;
using Windows.Graphics;
using Windows.System;
using static ProgressBar.Desktop.Views;

namespace ProgressBar.Desktop;

internal sealed partial class DesktopHost
{
    string? widgetStamp;
    TextBlock? clock;
    int widgetHeight;

    void Cycle(int offset)
    {
        if (board.Tasks.Count == 0) return;
        int index = board.Tasks.ToList().FindIndex(c => c.Key == board.FeaturedKey);
        selection.Select(board.Tasks[(index + offset + board.Tasks.Count) % board.Tasks.Count].Key);
        Reconcile(false);
    }

    FrameworkElement Grip()
    {
        var handle = new Border
        {
            Height = 18, IsTapEnabled = false, IsTabStop = true,
            Background = new Microsoft.UI.Xaml.Media.SolidColorBrush(Microsoft.UI.Colors.Transparent),
            Child = new Border
            {
                Background = Dim, Opacity = .45, CornerRadius = new CornerRadius(2), Width = 36, Height = 3,
                HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center
            }
        };
        AutomationProperties.SetName(handle, "Переместить виджет мышью или стрелками");
        handle.PointerPressed += (_, e) =>
        {
            if (!e.GetCurrentPoint(handle).Properties.IsLeftButtonPressed) return;
            e.Handled = true;
            widget.StartDrag();
        };
        handle.KeyDown += (_, e) =>
        {
            var p = widget.Position;
            switch (e.Key)
            {
                case VirtualKey.Left: p.X -= 10; break;
                case VirtualKey.Right: p.X += 10; break;
                case VirtualKey.Up: p.Y -= 10; break;
                case VirtualKey.Down: p.Y += 10; break;
                default: return;
            }
            e.Handled = true;
            widget.Place(356, widgetHeight, p, false);
        };
        return handle;
    }

    void UpdateWidget(bool opening = false)
    {
        var card = board.Tasks.FirstOrDefault(c => c.Key == board.FeaturedKey);
        string stamp = card == null ? "empty" :
            $"{card.Key}:{card.Title}:{card.Status}:{card.Primary}:{card.Secondary}:{card.Context}:{card.Caption}:" +
            $"{card.Step}:{card.Offline}:{card.Fraction}:{card.Overdue}:{Origin(card)}:{selection.PinnedKey}:" +
            $"{card.ShowSteps}:{card.Icon}:{card.Accent}:" + string.Join('|', card.Steps) +
            string.Join(',', card.Series) + "/" + string.Join('|', board.Tasks.Select(t => t.Key));
        if (!opening && stamp == widgetStamp)
        {
            if (clock != null && card != null) clock.Text = Summary(card);
            return;
        }

        widgetStamp = stamp;
        widgetRoot.Children.Clear();
        var close = Tool("Скрыть виджет", "\uE711", () => SetWidget(false));
        var grip = Grip();
        var body = Stack(0, grip);
        if (card == null)
        {
            clock = null;
            body.Children.Add(Pad(Row(1, 10, Icon("\uE9D9", 18, Accent), Text("The Progress Bar", 14, true), close), 16, 0));
            body.Children.Add(Pad(Text("Ожидание задач", 19, true), 16, 8));
            body.Children.Add(Footer(LabelButton("Открыть список", "\uE8FD", () => ShowPanel(Page.Tasks)), 10, 5));
        }
        else
        {
            var name = ActionButton(card.Title, Text(card.Title, 14, true), () => ShowDetails(card));
            ToolTipService.SetToolTip(name, card.Title);
            body.Children.Add(Pad(Row(1, 2, Icon(Mark(card), 18, Ink(card)), name, PinButton(card), close), 16, 0));
            clock = Text(Summary(card), 12, false, StatusInk(card));
            clock.MaxWidth = 133;
            var primary = Text(card.Primary, card.Primary.Length > 10 ? 22 : card.Primary.Length > 6 ? 28 : 40, true);
            if (card.Primary == card.Percent && card.Primary.EndsWith('%'))
            {
                primary.Text = "";
                primary.Inlines.Add(new Run { Text = card.Primary[..^1] });
                primary.Inlines.Add(new Run { Text = "%", FontSize = primary.FontSize * .78 });
            }
            var heading = Row(0, 4, primary, clock);
            heading.MinHeight = 50;
            var content = Stack(6, heading);
            if (card.Caption.Length > 0) content.Children.Add(Text(card.Caption, 12, false, Dim));
            content.Children.Add(Graph(card));
            content.Children.Add(Meter(card));
            var secondary = Text(card.Secondary, 12, true);
            secondary.MaxWidth = 155;
            var context = Text(card.Context.Length > 0 ? card.Context : Origin(card), 12, false, Dim);
            content.Children.Add(Row(0, 5, context, secondary));
            var details = ActionButton("Открыть подробности", content, () => ShowDetails(card));
            details.Padding = new Thickness(18, 0, 18, 12);
            body.Children.Add(details);
            var source = Text(Origin(card), 12, false, Dim);
            if (board.Tasks.Count > 1)
            {
                int i = board.Tasks.ToList().FindIndex(c => c.Key == card.Key);
                source.Text = $"{i + 1} из {board.Tasks.Count}   ·   {source.Text}";
            }
            var open = ActionButton("Выбрать задачу", Row(1, 9, Icon("\uE8FD", 13), source), () => ShowPanel(Page.Tasks));
            ToolTipService.SetToolTip(open, Origin(card));
            var controls = new List<FrameworkElement> { open };
            if (card.Finished) controls.Add(Tool("Убрать результат", "\uE74D", () => Dismiss(card)));
            if (board.Tasks.Count > 1)
            {
                controls.Add(Tool("Предыдущая задача", "\uE76B", () => Cycle(-1)));
                controls.Add(Tool("Следующая задача", "\uE76C", () => Cycle(1)));
            }
            body.Children.Add(Footer(Row(0, 2, controls.ToArray()), 10, 5));
        }

        widgetRoot.Children.Add(Scroll(body));
        body.Measure(new Windows.Foundation.Size(356, double.PositiveInfinity));
        widgetHeight = (int)Math.Ceiling(body.DesiredSize.Height);
        PointInt32? position = widget.Visible ? widget.Position :
            settings.X.HasValue && settings.Y.HasValue ? new PointInt32(settings.X.Value, settings.Y.Value) : null;
        widget.Place(356, widgetHeight, position, false);
    }
}
