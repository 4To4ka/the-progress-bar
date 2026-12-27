using Microsoft.UI.Composition;
using Microsoft.UI.Composition.SystemBackdrops;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.Win32;
using System.Runtime.InteropServices;
using Windows.Graphics;
using Windows.UI.ViewManagement;

namespace ProgressBar.Desktop;

// One notification icon on the panel's HWND, also when the panel is hidden.
internal sealed class TrayIcon : IDisposable
{
    const uint Callback = 0x8001;
    const uint Select = 0x400, KeySelect = 0x401, ContextMenu = 0x7b;
    const uint SettingsChanged = 0x001A, SystemColorsChanged = 0x0015, DisplayChanged = 0x007E,
        DpiChanged = 0x02E0, ThemeChanged = 0x031A;
    readonly uint taskbarCreated = RegisterWindowMessage("TaskbarCreated");
    readonly SubclassProc callback;
    readonly Action toggle;
    readonly Action updateTheme;
    readonly DispatcherQueue queue = DispatcherQueue.GetForCurrentThread();
    int iconSize;
    bool blackIcon;
    bool refreshQueued;
    NotifyData data;
    bool installed;
    bool modern;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct NotifyData
    {
        public int Size;
        public nint Window;
        public uint Id, Flags, Message;
        public nint Icon;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string Tip;
        public uint State, StateMask;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string Info;
        public uint Version;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string Title;
        public uint InfoFlags;
        public Guid Guid;
        public nint BalloonIcon;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct Identifier
    {
        public int Size;
        public nint Window;
        public uint Id;
        public Guid Guid;
    }

    internal TrayIcon(Window window, Action toggle, Action updateTheme)
    {
        this.toggle = toggle;
        this.updateTheme = updateTheme;
        callback = Handle;
        data = new NotifyData
        {
            Size = Marshal.SizeOf<NotifyData>(),
            Window = WinRT.Interop.WindowNative.GetWindowHandle(window),
            Id = 1, Message = Callback, Flags = 1 | 2 | 4 | 0x80,
            Tip = "The Progress Bar",
            Info = "", Title = ""
        };
        LoadTrayIcon();
        if (data.Icon == 0 || !SetWindowSubclass(data.Window, callback, 1, 0))
        {
            if (data.Icon != 0) DestroyIcon(data.Icon);
            throw new InvalidOperationException("Не удалось создать значок в трее.");
        }
        Add();
    }

    static bool UseBlackIcon()
    {
        // Windows allows separate colours for apps and for the taskbar.
        var foreground = new UISettings().GetColorValue(UIColorType.Foreground);
        bool darkText = 299 * foreground.R + 587 * foreground.G + 114 * foreground.B < 128000;
        if (new AccessibilitySettings().HighContrast) return darkText;
        try
        {
            const string key = @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize";
            if (Registry.GetValue(key, "SystemUsesLightTheme", null) is int light) return light != 0;
        }
        catch (UnauthorizedAccessException) { }
        catch (IOException) { }
        return darkText;
    }

    bool LoadTrayIcon()
    {
        uint dpi = GetDpiForWindow(FindWindow("Shell_TrayWnd", null));
        if (dpi == 0) dpi = GetDpiForWindow(data.Window);
        int size = GetSystemMetricsForDpi(49, dpi); // SM_CXSMICON
        bool black = UseBlackIcon();
        if (data.Icon != 0 && size == iconSize && black == blackIcon) return false;
        string file = Path.Combine(AppContext.BaseDirectory, black ? "TrayBlack.ico" : "TrayWhite.ico");
        nint icon = LoadImage(0, file, 1, size, size, 0x10); // IMAGE_ICON, LR_LOADFROMFILE
        if (icon == 0) return false;
        if (data.Icon != 0) DestroyIcon(data.Icon);
        data.Icon = icon;
        iconSize = size;
        blackIcon = black;
        return true;
    }

    void RefreshIcon()
    {
        refreshQueued = false;
        if (data.Icon == 0) return;
        updateTheme();
        bool changed = LoadTrayIcon();
        if (!installed) Add();
        else if (changed) installed = Shell_NotifyIcon(1, ref data);
    }

    void Add()
    {
        installed = Shell_NotifyIcon(0, ref data);
        data.Version = 4;
        modern = installed && Shell_NotifyIcon(4, ref data);
    }

    public void Update(string tip)
    {
        if (!installed) { Add(); return; }
        if (tip == data.Tip) return;
        data.Tip = tip.Length <= 126 ? tip : tip[..125] + "…";
        installed = Shell_NotifyIcon(1, ref data);
    }

    public PointInt32 Anchor()
    {
        var id = new Identifier { Size = Marshal.SizeOf<Identifier>(), Window = data.Window, Id = data.Id };
        if (Shell_NotifyIconGetRect(ref id, out var r) == 0)
            return new((r.Left + r.Right) / 2, (r.Top + r.Bottom) / 2);
        GetCursorPos(out var cursor);
        return cursor;
    }

    nint Handle(nint hwnd, uint message, nuint wParam, nint lParam, nuint id, nuint reference)
    {
        // Re-read the shell theme and DPI after Windows handles the notification.
        if (message == taskbarCreated) installed = false;
        if (!refreshQueued && (message == taskbarCreated ||
            message is SettingsChanged or SystemColorsChanged or DisplayChanged or DpiChanged or ThemeChanged))
            refreshQueued = queue.TryEnqueue(RefreshIcon);
        if (message == Callback)
        {
            uint action = (uint)(lParam & 0xFFFF);
            if (modern ? action is Select or KeySelect or ContextMenu : action is 0x202 or 0x205)
                toggle();
            return 0;
        }
        return DefSubclassProc(hwnd, message, wParam, lParam);
    }

    public void Dispose()
    {
        Shell_NotifyIcon(2, ref data);
        RemoveWindowSubclass(data.Window, callback, 1);
        DestroyIcon(data.Icon);
        data.Icon = 0;
    }

    struct Rect { public int Left, Top, Right, Bottom; }
    delegate nint SubclassProc(nint hwnd, uint msg, nuint wParam, nint lParam, nuint id, nuint reference);
    [DllImport("comctl32")] static extern bool SetWindowSubclass(nint hwnd, SubclassProc proc, nuint id, nuint reference);
    [DllImport("comctl32")] static extern bool RemoveWindowSubclass(nint hwnd, SubclassProc proc, nuint id);
    [DllImport("comctl32")] static extern nint DefSubclassProc(nint hwnd, uint msg, nuint wParam, nint lParam);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern uint RegisterWindowMessage(string name);
    [DllImport("user32")] static extern bool DestroyIcon(nint icon);
    [DllImport("user32")] static extern bool GetCursorPos(out PointInt32 point);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern nint LoadImage(nint instance, string file, uint type, int width, int height, uint flags);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern nint FindWindow(string className, string? windowName);
    [DllImport("user32")] static extern uint GetDpiForWindow(nint hwnd);
    [DllImport("user32")] static extern int GetSystemMetricsForDpi(int index, uint dpi);
    [DllImport("shell32", CharSet = CharSet.Unicode)] static extern bool Shell_NotifyIcon(uint op, ref NotifyData data);
    [DllImport("shell32")] static extern int Shell_NotifyIconGetRect(ref Identifier id, out Rect rect);
}

// The widget opens without activation and the pairing panel can stay visible
// while the browser is active. Keep only the material active, never steal focus.
internal sealed partial class ProgressBackdrop : SystemBackdrop
{
    readonly SystemBackdropConfiguration config = new() { IsInputActive = true };
    DesktopAcrylicController? controller;

    protected override void OnTargetConnected(ICompositionSupportsSystemBackdrop target, XamlRoot root)
    {
        base.OnTargetConnected(target, root);
        SyncTheme(target, root);
        controller = new DesktopAcrylicController();
        controller.SetSystemBackdropConfiguration(config);
        if (!controller.AddSystemBackdropTarget(target) && root.Content is Grid grid)
            grid.Background = Views.BrushFor("SurfaceBrush");
    }

    protected override void OnDefaultSystemBackdropConfigurationChanged(
        ICompositionSupportsSystemBackdrop target, XamlRoot root)
    {
        base.OnDefaultSystemBackdropConfigurationChanged(target, root);
        SyncTheme(target, root);
    }

    void SyncTheme(ICompositionSupportsSystemBackdrop target, XamlRoot root)
    {
        var defaults = GetDefaultSystemBackdropConfiguration(target, root);
        config.Theme = defaults.Theme;
        config.IsHighContrast = defaults.IsHighContrast;
        config.HighContrastBackgroundColor = defaults.HighContrastBackgroundColor;
    }

    protected override void OnTargetDisconnected(ICompositionSupportsSystemBackdrop target)
    {
        controller?.Dispose();
        controller = null;
        base.OnTargetDisconnected(target);
    }
}

internal sealed class Surface
{
    internal readonly Window Window = new() { Title = "The Progress Bar" };
    private AppWindow App => Window.AppWindow;
    private readonly OverlappedPresenter presenter;
    private readonly nint hwnd;
    private double Scale => Math.Max(1, GetDpiForWindow(hwnd) / 96.0);
    public bool Visible => App.IsVisible;
    public bool OnTop { set => presenter.IsAlwaysOnTop = value; }
    public PointInt32 Position => App.Position;

    internal Surface(Grid root, bool isWidget, bool solid)
    {
        hwnd = WinRT.Interop.WindowNative.GetWindowHandle(Window);
        // The tool-window preset leaves a dialog frame outside the XAML tree.
        // A popup presenter gives DWM the full client area, including the corners.
        presenter = OverlappedPresenter.CreateForContextMenu();
        presenter.IsResizable = false;
        presenter.IsMinimizable = false;
        presenter.IsMaximizable = false;
        presenter.SetBorderAndTitleBar(false, false);
        App.SetPresenter(presenter);
        App.IsShownInSwitchers = false;
        presenter.IsAlwaysOnTop = !isWidget;
        if (OperatingSystem.IsWindowsVersionAtLeast(10, 0, 22000))
        {
            int rounded = 2, noBorder = -2; // DWMWCP_ROUND, DWMWA_COLOR_NONE
            DwmSetWindowAttribute(hwnd, 33, ref rounded, sizeof(int));
            DwmSetWindowAttribute(hwnd, 34, ref noBorder, sizeof(int));
        }
        bool acrylic = !solid && DesktopAcrylicController.IsSupported();
        root.Background = Views.BrushFor(acrylic ? "AcrylicTintBrush" : "SurfaceBrush");
        Window.Content = root;
        if (acrylic) Window.SystemBackdrop = new ProgressBackdrop();
    }

    public void Place(int width, int height, PointInt32? position, bool panel)
    {
        var area = position.HasValue
            ? DisplayArea.GetFromPoint(position.Value, DisplayAreaFallback.Nearest)
            : DisplayArea.Primary;
        var work = area.WorkArea;
        int gap = (int)(12 * Scale);
        int w = Math.Min((int)Math.Round(width * Scale), work.Width - gap * 2);
        int h = Math.Min((int)Math.Round(height * Scale), work.Height - gap * 2);
        int x = position?.X ?? work.X + work.Width - w - gap;
        int y = position?.Y ?? work.Y + work.Height - h - gap;
        if (panel)
        {
            x -= w / 2;
            y = y < work.Y + work.Height / 2 ? work.Y + gap : work.Y + work.Height - h - gap;
        }
        x = Math.Clamp(x, work.X + gap, work.X + work.Width - w - gap);
        y = Math.Clamp(y, work.Y + gap, work.Y + work.Height - h - gap);
        var bounds = new RectInt32(x, y, w, h);
        if (App.Size.Width != w || App.Size.Height != h || App.Position.X != x || App.Position.Y != y)
            App.MoveAndResize(bounds);
    }

    public void Show(bool focus)
    {
        App.Show(focus);
        if (focus) { Window.Activate(); SetForegroundWindow(hwnd); }
    }

    public void Hide() => App.Hide();
    public void StartDrag()
    {
        ReleaseCapture();
        SendMessage(hwnd, 0x0112, 0xF012, 0); // SC_MOVE | HTCAPTION
    }
    [DllImport("user32")] static extern uint GetDpiForWindow(nint hwnd);
    [DllImport("user32")] static extern bool SetForegroundWindow(nint hwnd);
    [DllImport("user32")] static extern bool ReleaseCapture();
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern nint SendMessage(nint hwnd, uint msg, nuint wParam, nint lParam);
    [DllImport("dwmapi")] static extern int DwmSetWindowAttribute(nint hwnd, int attribute, ref int value, int size);
}
