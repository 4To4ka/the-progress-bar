using Microsoft.UI.Composition.SystemBackdrops;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Graphics.Imaging;
using Windows.Storage.Streams;
using System.Runtime.InteropServices.WindowsRuntime;

namespace ProgressBar.Desktop;

// Run with a separate instance and a fixture. No user settings, accounts or real tasks are read.
internal sealed partial class DesktopHost
{
    async void SmokeTest()
    {
        timer.Stop();
        try
        {
            for (int attempt = 0; attempt < 8; attempt++)
            {
                snapshot = await monitor.RefreshAsync(activeSources, stop.Token);
                if (snapshot.Tasks.Count >= 2) break;
                await Task.Delay(150);
            }
            Reconcile(false);
            if (board.Tasks.Count < 2)
                throw new InvalidDataException("Pass --file with a multi-task fixture.");
            ShowPanel(Page.Tasks);
            await Capture(panelRoot, "tasks");
            ShowWidget();
            await Capture(widgetRoot, "widget");
            CheckSurface(panel);
            CheckSurface(widget);
            TogglePin(board.Tasks[0]);
            ShowDetails(board.Tasks[0]);
            await Capture(panelRoot, "detail");
            Cycle(1);
            if (board.FeaturedKey != board.Tasks[1].Key) throw new InvalidOperationException("Cycle failed");
            Navigate(Page.Sources);
            await Capture(panelRoot, "sources");
            Navigate(Page.Pair);
            await Capture(panelRoot, "pair");
            Navigate(Page.Settings);
            await Capture(panelRoot, "settings");
            await CheckThemeChange();
            SetWidget(false);
            settings.Automatic = true;
            Reconcile(true);
            if (!widget.Visible) throw new InvalidOperationException("Automatic appearance failed");
            SetWidget(false);
            Reconcile(true);
            if (widget.Visible) throw new InvalidOperationException("Manual suppression failed");
            File.WriteAllText("smoke-result.txt", "OK");
        }
        catch (Exception ex)
        {
            Environment.ExitCode = 1;
            File.WriteAllText("smoke-result.txt", ex.ToString());
        }
        finally { Quit(); }
    }

    static void CheckSurface(Surface surface)
    {
        var window = surface.Window.AppWindow;
        if (window.Size.Width != window.ClientSize.Width || window.Size.Height != window.ClientSize.Height)
            throw new InvalidOperationException("Unexpected non-client frame around progress window.");
        bool acrylic = DesktopAcrylicController.IsSupported() &&
            !Environment.GetCommandLineArgs().Contains("--test-solid");
        if (acrylic != (surface.Window.SystemBackdrop is ProgressBackdrop))
            throw new InvalidOperationException("Unexpected backdrop.");
    }

    async Task CheckThemeChange()
    {
        if (accessibility.HighContrast) return;
        var before = ((SolidColorBrush)widgetRoot.Background).Color;
        var theme = widgetRoot.ActualTheme == ElementTheme.Dark ? ElementTheme.Light : ElementTheme.Dark;
        var pinned = selection.PinnedKey;
        panelRoot.RequestedTheme = widgetRoot.RequestedTheme = theme;
        await Task.Delay(200);
        if (widgetRoot.ActualTheme != theme || panelRoot.ActualTheme != theme ||
            ((SolidColorBrush)widgetRoot.Background).Color == before ||
            ((SolidColorBrush)panelRoot.Background).Color == before || pinned != selection.PinnedKey)
            throw new InvalidOperationException("Changing theme did not update both surfaces and preserve selection.");
        // Exercise the contrast palette without changing the user's Windows settings.
        Views.ApplyTheme(theme, highContrast: true);
        var background = ((SolidColorBrush)widgetRoot.Background).Color;
        if (background.A != 255 || background == ((SolidColorBrush)Views.Accent).Color)
            throw new InvalidOperationException("High contrast needs an opaque, distinct background.");
        Views.ApplyTheme(theme, highContrast: false);
        panelRoot.RequestedTheme = widgetRoot.RequestedTheme = ElementTheme.Default;
    }

    static async Task Capture(UIElement element, string name)
    {
        await Task.Delay(350);
        var bitmap = new RenderTargetBitmap();
        await bitmap.RenderAsync(element);
        var pixels = await bitmap.GetPixelsAsync();
        using var buffer = new InMemoryRandomAccessStream();
        var encoder = await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId, buffer);
        encoder.SetPixelData(BitmapPixelFormat.Bgra8, BitmapAlphaMode.Premultiplied,
            (uint)bitmap.PixelWidth, (uint)bitmap.PixelHeight, 96, 96, pixels.ToArray());
        await encoder.FlushAsync();
        buffer.Seek(0);
        using var output = new FileStream(name + ".png", FileMode.CreateNew);
        await buffer.AsStreamForRead().CopyToAsync(output);
    }
}
