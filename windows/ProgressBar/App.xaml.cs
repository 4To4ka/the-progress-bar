using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;

namespace ProgressBar.Desktop;

public partial class App : Application
{
    private DesktopHost? host;
    private static App? app;
    private static EventWaitHandle? show;

    [STAThread]
    static void Main(string[] args)
    {
        WinRT.ComWrappersSupport.InitializeComWrappers();
        string instance = args.Contains("--smoke-test") ? ".Test" : "";
        using var mutex = new Mutex(true, @"Local\TheProgressBar.Desktop" + instance, out var first);
        using var signal = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\TheProgressBar.Show" + instance);
        if (!first) { signal.Set(); return; }
        show = signal;
        try
        {
            Start(_ =>
            {
                SynchronizationContext.SetSynchronizationContext(
                    new DispatcherQueueSynchronizationContext(DispatcherQueue.GetForCurrentThread()));
                app = new App();
            });
        }
        finally
        {
            mutex.ReleaseMutex();
        }
    }

    public App()
    {
        var args = Environment.GetCommandLineArgs();
        if (args.Contains("--smoke-test"))
        {
            if (args.Contains("--test-light")) RequestedTheme = ApplicationTheme.Light;
            if (args.Contains("--test-dark")) RequestedTheme = ApplicationTheme.Dark;
        }
        InitializeComponent();
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        var startup = Environment.GetCommandLineArgs();
        try { host = new DesktopHost(show!, startup); }
        catch (Exception error) when (startup.Contains("--smoke-test"))
        {
            Environment.ExitCode = 1;
            File.WriteAllText("smoke-result.txt", error.ToString());
            Exit();
        }
    }
}
