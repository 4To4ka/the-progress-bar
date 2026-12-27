using System.Security.Cryptography;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using ProgressBar.Core;
using Windows.Graphics;
using Windows.UI.ViewManagement;
using VirtualKey = Windows.System.VirtualKey;
using static ProgressBar.Desktop.Views;

namespace ProgressBar.Desktop;

internal sealed partial class DesktopHost
{
    readonly IProgressFeed monitor = new ProgressMonitor();
    readonly TaskSelection selection = new();
    readonly Settings settings;
    readonly Surface panel;
    readonly Surface widget;
    readonly Grid panelRoot = new(), widgetRoot = new();
    readonly AccessibilitySettings accessibility = new();
    readonly DispatcherQueue queue = DispatcherQueue.GetForCurrentThread();
    readonly DispatcherQueueTimer timer;
    readonly RegisteredWaitHandle signalWait;
    readonly TrayIcon tray;
    readonly bool testing;
    readonly CancellationTokenSource stop = new();
    List<ProgressSource> activeSources = [];
    Board snapshot = new([], [], null), board = new([], [], null);
    string warning = "";
    bool refreshing, exiting, choosing;
    int configRevision;
    long lastDismiss;
    bool busy;
    long? hideAfter;
    string? detail;
    enum Page { Tasks, Detail, Sources, Settings, Pair }
    Page current;

    public DesktopHost(EventWaitHandle signal, string[] args)
    {
        testing = args.Contains("--smoke-test");
        settings = testing ? new Settings { Sources = [] } : Settings.Load(out warning);
        int file = Array.IndexOf(args, "--file");
        if (file >= 0 && file + 1 < args.Length)
        {
            try { AddFile(args[file + 1]); }
            catch (Exception ex) when (ex is IOException or ArgumentException or NotSupportedException)
            {
                warning = "Проверьте путь к файлу прогресса.";
            }
        }
        bool solid = testing && args.Contains("--test-solid");
        ApplyTheme(Application.Current.RequestedTheme == ApplicationTheme.Dark
            ? ElementTheme.Dark : ElementTheme.Light, accessibility.HighContrast);
        panel = new Surface(panelRoot, isWidget: false, solid);
        widget = new Surface(widgetRoot, isWidget: true, solid);
        panelRoot.ActualThemeChanged += UpdateTheme;
        widgetRoot.ActualThemeChanged += UpdateTheme;
        widget.OnTop = settings.OnTop;
        panel.Window.AppWindow.Closing += (_, e) => { if (!exiting) { e.Cancel = true; HidePanel(); } };
        widget.Window.AppWindow.Closing += (_, e) => { if (!exiting) { e.Cancel = true; SetWidget(false); } };
        panel.Window.Activated += (_, e) =>
        {
            if (e.WindowActivationState == WindowActivationState.Deactivated && !choosing &&
                current != Page.Pair && !testing && !exiting) HidePanel();
        };
        panelRoot.KeyDown += (_, e) =>
        {
            if (e.Key != VirtualKey.Escape) return;
            if (current == Page.Tasks) HidePanel(); else Navigate(Page.Tasks);
            e.Handled = true;
        };
        widgetRoot.KeyDown += (_, e) =>
        {
            if (e.Key == VirtualKey.Escape) { SetWidget(false); e.Handled = true; }
        };
        tray = new TrayIcon(panel.Window, () => queue.TryEnqueue(TogglePanel),
            () => ApplyTheme(panelRoot.ActualTheme, accessibility.HighContrast));
        signalWait = ThreadPool.RegisterWaitForSingleObject(signal, (_, _) =>
            queue.TryEnqueue(() => ShowPanel(Page.Tasks)), null, Timeout.Infinite, false);
        ConfigureSources();
        timer = queue.CreateTimer();
        timer.Interval = TimeSpan.FromSeconds(1);
        timer.Tick += (_, _) => Refresh();
        timer.Start();
        if (testing) SmokeTest();
        else
        {
            Refresh();
            ShowPanel(Page.Tasks);
            if (!settings.Automatic && settings.ShowWidget) ShowWidget();
        }
    }

    void ConfigureSources()
    {
        configRevision++;
        activeSources = [];
        foreach (var source in settings.Sources.Where(s => s.Enabled))
        {
            try { activeSources.Add(source.Connect()); }
            catch (Exception ex) when (ex is CryptographicException or FormatException)
            {
                warning = "Подключите источник заново: " + source.Name;
            }
        }
    }

    void UpdateTheme(FrameworkElement root, object args) =>
        ApplyTheme(root.ActualTheme, accessibility.HighContrast);

    void Persist()
    {
        if (testing) return;
        try { settings.Save(); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            warning = "Не удалось записать настройки. Изменения действуют до выхода.";
        }
    }

    void Reconnect()
    {
        ConfigureSources();
        Persist();
        Reconcile(false);
        Refresh();
    }

    async void Refresh()
    {
        if (refreshing || exiting) return;
        refreshing = true;
        int version = configRevision;
        try
        {
            var next = await monitor.RefreshAsync(activeSources, stop.Token);
            if (exiting || version != configRevision) return;
            snapshot = next;
            Reconcile(true);
            if (widget.Visible && (settings.X != widget.Position.X || settings.Y != widget.Position.Y))
            {
                (settings.X, settings.Y) = (widget.Position.X, widget.Position.Y);
                Persist();
            }
        }
        catch (OperationCanceledException) when (exiting) { }
        finally { refreshing = false; }
    }

    void Reconcile(bool fromFeed)
    {
        var ids = settings.Sources.Where(s => s.Enabled && s.Included).Select(s => s.Id);
        board = selection.Apply(snapshot.Filter(ids));
        var active = board.Tasks.Count(t => !t.Finished);
        tray.Update(active > 0 ? $"The Progress Bar · В работе: {active}" : "The Progress Bar");
        if (fromFeed && settings.Automatic)
        {
            if (!busy && active > 0)
            {
                busy = true;
                hideAfter = null;
                ShowWidget();
            }
            else if (busy && active == 0)
            {
                busy = false;
                hideAfter = Environment.TickCount64 + 5000;
            }
            if (hideAfter.HasValue && Environment.TickCount64 >= hideAfter)
            {
                widget.Hide();
                hideAfter = null;
            }
        }
        if (panel.Visible) UpdatePage();
        if (widget.Visible) UpdateWidget();
    }

    void TogglePanel()
    {
        if (exiting) return;
        if (panel.Visible) HidePanel();
        else if (Environment.TickCount64 - lastDismiss > 200) ShowPanel(Page.Tasks);
    }

    void ShowPanel(Page page)
    {
        if (exiting) return;
        Navigate(page);
        PositionPanel();
        panel.Show(true);
        PositionPanel();
    }

    void PositionPanel()
    {
        const int width = 400;
        var frame = panelRoot.Children[0];
        frame.Measure(new Windows.Foundation.Size(width, double.PositiveInfinity));
        int height = Math.Clamp((int)Math.Ceiling(frame.DesiredSize.Height), 248, 530);
        panel.Place(width, height, tray.Anchor(), true);
    }

    void HidePanel()
    {
        if (!panel.Visible) return;
        lastDismiss = Environment.TickCount64;
        pairingStop?.Cancel();
        panel.Hide();
    }

    void ShowWidget()
    {
        UpdateWidget(true);
        widget.Show(false);
        widget.Place(356, widgetHeight, widget.Position, false);
    }

    void SetWidget(bool visible)
    {
        hideAfter = null;
        if (visible) ShowWidget(); else widget.Hide();
        settings.ShowWidget = visible;
        Persist();
        if (panel.Visible && current == Page.Tasks) Navigate(Page.Tasks);
    }

    void TogglePin(Card card)
    {
        selection.Select(selection.PinnedKey == card.Key ? null : card.Key);
        Reconcile(false);
    }

    void Dismiss(Card card)
    {
        var latest = board.Tasks.FirstOrDefault(c => c.Key == card.Key);
        if (latest != null) selection.Dismiss(latest);
        Reconcile(false);
    }

    void Quit()
    {
        if (exiting) return;
        exiting = true;
        timer.Stop();
        signalWait.Unregister(null);
        pairingStop?.Cancel();
        stop.Cancel();
        tray.Dispose();
        monitor.Dispose();
        widget.Window.Close();
        panel.Window.Close();
        Application.Current.Exit();
    }
}
