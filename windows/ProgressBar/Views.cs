using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Shapes;
using ProgressBar.Core;
using Windows.Foundation;
using Bar = Microsoft.UI.Xaml.Controls.ProgressBar;

namespace ProgressBar.Desktop;

internal static class Views
{
    // Both windows follow the same theme. C#-assigned brushes don't have XAML's
    // ThemeResource binding. Update them in place to keep focus and form input.
    static readonly Dictionary<string, SolidColorBrush> palette = new();

    internal static void ApplyTheme(ElementTheme theme, bool highContrast)
    {
        string key = highContrast ? "HighContrast" : theme == ElementTheme.Dark ? "Dark" : "Light";
        var resources = (ResourceDictionary)Application.Current.Resources.ThemeDictionaries[key];
        foreach (var item in resources)
        {
            if (item.Key is not string name || item.Value is not SolidColorBrush brush) continue;
            if (palette.TryGetValue(name, out var current)) current.Color = brush.Color;
            else palette[name] = new SolidColorBrush(brush.Color);
        }
    }

    internal static Brush BrushFor(string key) => palette[key];
    internal static Brush Accent => BrushFor("ProgressInk");
    internal static Brush Dim => BrushFor("MutedInk");
    internal static Brush Outline => BrushFor("DividerBrush");

    internal static Brush Ink(Card c) => c.Offline ? Dim :
        c.Status == "failed" ? BrushFor("ErrorInk") : Accent;

    internal static Brush StatusInk(Card c) =>
        !c.Offline && c.Status == "failed" ? Ink(c) : Dim;

    internal static string Mark(Card c) => c.Status switch
    {
        "failed" => "\uEA39", "complete" => "\uE73E", "paused" => "\uE769",
        "waiting" or "stale" => "\uE823", _ => c.Icon switch
        {
            "download" => "\uE896", "build" => "\uE90F", "train" => "\uE9D2",
            "agent" => "\uE99A", "index" => "\uE721", "unit" => "\uE9D5",
            "camera" => "\uE722", "list" => "\uE8FD", "clock" => "\uE823",
            "check" => "\uE73E", _ => "\uE9D9"
        }
    };

    internal static FontIcon Icon(string glyph, double size = 16, Brush? ink = null)
    {
        var i = new FontIcon { Glyph = glyph, FontSize = size, VerticalAlignment = VerticalAlignment.Center };
        if (ink != null) i.Foreground = ink;
        return i;
    }

    internal static TextBlock Text(string text, double size = 14, bool strong = false, Brush? ink = null,
        bool wrap = false)
    {
        var label = new TextBlock
        {
            Text = text, FontSize = size, FontWeight = strong ? FontWeights.SemiBold : FontWeights.Normal,
            TextWrapping = wrap ? TextWrapping.Wrap : TextWrapping.NoWrap,
            TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center
        };
        if (ink != null) label.Foreground = ink;
        return label;
    }

    internal static StackPanel Stack(double gap, params UIElement[] children)
    {
        var panel = new StackPanel { Spacing = gap };
        foreach (var child in children) panel.Children.Add(child);
        return panel;
    }

    internal static Grid Row(int stretch, double gap, params FrameworkElement[] children)
    {
        var panel = new Grid { ColumnSpacing = gap };
        for (int i = 0; i < children.Length; i++)
        {
            panel.ColumnDefinitions.Add(new ColumnDefinition
                { Width = i == stretch ? new GridLength(1, GridUnitType.Star) : GridLength.Auto });
            Grid.SetColumn(children[i], i);
            panel.Children.Add(children[i]);
        }
        return panel;
    }

    internal static Border Pad(UIElement child, double horizontal = 16, double vertical = 10) =>
        new() { Padding = new Thickness(horizontal, vertical, horizontal, vertical), Child = child };

    internal static Button ActionButton(string name, object content, Action click, bool plain = true)
    {
        var b = new Button
        {
            Content = content, MinWidth = 0, MinHeight = 32, CornerRadius = new CornerRadius(5),
            HorizontalAlignment = HorizontalAlignment.Stretch, VerticalAlignment = VerticalAlignment.Center,
            HorizontalContentAlignment = HorizontalAlignment.Stretch, Padding = new Thickness(8, 5, 8, 5)
        };
        if (plain)
        {
            b.Style = (Style)Application.Current.Resources["SubtleButtonStyle"];
        }
        AutomationProperties.SetName(b, name);
        b.Click += (_, _) => click();
        return b;
    }

    internal static Button Tool(string name, string glyph, Action click, bool highlight = false)
    {
        var button = ActionButton(name, Icon(glyph, 15, highlight ? Accent : null), click);
        button.Width = 32;
        button.Height = 32;
        button.HorizontalContentAlignment = HorizontalAlignment.Center;
        ToolTipService.SetToolTip(button, name);
        return button;
    }

    internal static Button LabelButton(string title, string glyph, Action click, bool plain = true)
        => ActionButton(title, Row(1, 10, Icon(glyph, 15), Text(title, 13)), click, plain);

    internal static Border Divider() => new() { Height = 1, Background = Outline };

    internal static Border Footer(FrameworkElement content, int horizontal = 12, int vertical = 9)
    {
        var footer = Pad(content, horizontal, vertical);
        footer.Background = BrushFor("FooterBrush");
        footer.BorderBrush = Outline;
        footer.BorderThickness = new Thickness(0, 1, 0, 0);
        return footer;
    }

    internal static Grid Frame(FrameworkElement header, FrameworkElement body, FrameworkElement footer)
    {
        var grid = new Grid();
        foreach (var height in new[] { GridLength.Auto, new GridLength(1, GridUnitType.Star), GridLength.Auto })
            grid.RowDefinitions.Add(new RowDefinition { Height = height });
        Grid.SetRow(body, 1);
        Grid.SetRow(footer, 2);
        grid.Children.Add(header);
        grid.Children.Add(body);
        grid.Children.Add(footer);
        return grid;
    }

    internal static ScrollViewer Scroll(UIElement content) => new()
    {
        Content = content, HorizontalScrollMode = ScrollMode.Disabled,
        VerticalScrollBarVisibility = ScrollBarVisibility.Auto, HorizontalContentAlignment = HorizontalAlignment.Stretch
    };

    internal static Bar Meter(Card c)
    {
        var bar = new Bar { Minimum = 0, Maximum = 1, Height = 4,
            CornerRadius = new CornerRadius(2), Background = BrushFor("TrackBrush") };
        SetMeter(bar, c);
        return bar;
    }

    internal static void SetMeter(Bar bar, Card c)
    {
        bar.Foreground = Ink(c);
        bar.IsIndeterminate = c.Fraction == null && c.Status == "running" && !c.Offline;
        bar.Value = c.Fraction ?? 0;
        AutomationProperties.SetName(bar, c.Title + " · " + c.State);
    }

    internal static FrameworkElement Graph(Card c)
    {
        if (c.ShowSteps && c.Steps.Count > 0)
        {
            var steps = new Grid { ColumnSpacing = 4, Height = 8, Margin = new Thickness(0, 5, 0, 4) };
            for (int i = 0; i < c.Steps.Count; i++)
            {
                steps.ColumnDefinitions.Add(new ColumnDefinition());
                var step = new Border
                {
                    CornerRadius = new CornerRadius(2), Background = i < c.Step ? Ink(c) : Outline,
                    Opacity = i == c.Step - 1 ? .65 : 1
                };
                Grid.SetColumn(step, i);
                ToolTipService.SetToolTip(step, c.Steps[i]);
                steps.Children.Add(step);
            }
            return steps;
        }
        var chart = new Canvas { Height = 56, Margin = new Thickness(1, 3, 2, 6) };
        if (c.Series.Count < 2) { chart.Visibility = Visibility.Collapsed; return chart; }
        AutomationProperties.SetName(chart, $"График. Значений: {c.Series.Count}");
        chart.SizeChanged += (_, e) =>
        {
            var (w, h) = (e.NewSize.Width, e.NewSize.Height);
            if (w < 1) return;
            chart.Children.Clear();
            for (int i = 0; i <= 10; i++)
                chart.Children.Add(new Line { X1 = i*w/10, X2 = i*w/10, Y2 = h, Stroke = Outline, StrokeThickness = .75 });
            for (int i = 0; i <= 4; i++)
                chart.Children.Add(new Line { Y1 = i*h/4, Y2 = i*h/4, X2 = w, Stroke = Outline, StrokeThickness = .75 });
            var points = new PointCollection();
            var min = c.Series.Min();
            var span = c.Series.Max() - min;
            // Samples span the history plot. Only the meter represents completion.
            for (int j = 0; j < c.Series.Count; j++)
            {
                double x = j * w / (c.Series.Count - 1);
                double y = span <= 0 ? h / 2 : h - 5 - (h - 10) * (c.Series[j] - min) / span;
                points.Add(new Point(x, y));
            }
            chart.Children.Add(new Polyline { Points = points, Stroke = Ink(c), StrokeThickness = 2,
                StrokeLineJoin = PenLineJoin.Round });
            var dot = new Ellipse { Width = 7, Height = 7, Fill = Ink(c) };
            Canvas.SetLeft(dot, points[^1].X - 3.5);
            Canvas.SetTop(dot, points[^1].Y - 3.5);
            chart.Children.Add(dot);
        };
        return chart;
    }

    internal static string Origin(Card c) => string.Join(" · ",
        new[] { c.Device, c.Source }.Where(s => !string.IsNullOrWhiteSpace(s)).Distinct());

    internal static string Summary(Card c) => c.Offline ? "Нет связи" :
        c.Status != "running" ? c.State : c.Time.Length > 0 ? c.Time : c.State;

    internal static StackPanel Empty(string title, string message)
    {
        var box = Stack(7, Icon("\uE9D9", 30, Accent), Text(title, 16, true), Text(message, 13, false, Dim, true));
        box.Margin = new Thickness(24, 28, 24, 24);
        foreach (var child in box.Children.OfType<TextBlock>()) child.TextAlignment = TextAlignment.Center;
        return box;
    }
}
