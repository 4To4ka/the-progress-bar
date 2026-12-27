using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using ProgressBar.Core;
using Windows.Storage.Pickers;
using Windows.System;
using static ProgressBar.Desktop.Views;

namespace ProgressBar.Desktop;

internal sealed partial class DesktopHost
{
    void SourcesPage()
    {
        var list = Stack(12, Text("Выберите источники для показа. Пауза остановит получение данных.",
            13, false, Dim, true));
        var lines = new List<Action>();
        foreach (var source in settings.Sources)
        {
            var name = new CheckBox
            {
                Content = Text(source.Name, 14, true), IsChecked = source.Included, IsEnabled = source.Enabled,
                HorizontalAlignment = HorizontalAlignment.Stretch, MinWidth = 0, MinHeight = 32
            };
            name.Click += (_, _) =>
            {
                source.Included = name.IsChecked == true;
                Persist();
                Reconcile(false);
            };
            var toggle = Tool(source.Enabled ? "Отключить" : "Подключить",
                source.Enabled ? "\uE769" : "\uE768", () =>
                {
                    source.Enabled = !source.Enabled;
                    if (source.Enabled) source.Included = true;
                    Reconnect();
                    Navigate(Page.Sources);
                });
            var box = Row(0, 3, name, toggle);
            if (source.Kind != SourceKind.Local)
            {
                var del = Tool("Удалить подключение", "\uE74D", () => ConfirmRemove(source));
                box.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                Grid.SetColumn(del, 2);
                box.Children.Add(del);
            }
            var status = Text("", 12, false, Dim);
            status.Margin = new Thickness(32, 0, 0, 0);
            if (lines.Count > 0) list.Children.Add(Divider());
            var connection = Stack(2, box, status);
            ToolTipService.SetToolTip(connection, source.Location);
            list.Children.Add(connection);
            lines.Add(() =>
            {
                var c = snapshot.Sources.FirstOrDefault(x => x.Id == source.Id);
                status.Text = !source.Enabled ? "Отключено" :
                    c == null ? "Ожидание подключения" : $"{c.Message}  ·  Задач: {c.Count}";
            });
        }
        if (warning.Length > 0) list.Children.Add(Text(warning, 13, false, Dim, true));
        refreshConnections = () => lines.ForEach(update => update());
        refreshConnections();
        SetPage(Header("Источники"), Pad(list, 18, 12), Row(0, 8,
            LabelButton("Подключить сервер", "\uE710", () => Navigate(Page.Pair), false),
            LabelButton("Файл JSON", "\uE8E5", ChooseFile, false)));
    }

    async void ConfirmRemove(SourceSettings source)
    {
        if (choosing) return;
        var dialog = new ContentDialog
        {
            XamlRoot = panelRoot.XamlRoot, Title = "Удалить подключение?",
            Content = Text(source.Name + "\nЗадачи останутся на устройстве отправителя.", 14, wrap:true),
            PrimaryButtonText = "Удалить", CloseButtonText = "Отмена", DefaultButton = ContentDialogButton.Close
        };
        choosing = true;
        try
        {
            if (await dialog.ShowAsync() != ContentDialogResult.Primary || exiting) return;
            settings.Sources.Remove(source);
            Reconnect();
            Navigate(Page.Sources);
            if (source.Kind == SourceKind.Server)
            {
                using var pairing = new DevicePairing(source.Location);
                if (!await pairing.RevokeAsync(source.Connect().Token!, stop.Token) && !exiting)
                {
                    warning = "Подключение удалено с ПК. Отзовите доступ в разделе устройств на сервере.";
                    Navigate(Page.Sources);
                }
            }
        }
        catch (Exception) when (!exiting)
        {
            warning = "Проверьте отзыв доступа в разделе устройств на сервере.";
            Navigate(Page.Sources);
        }
        catch (OperationCanceledException) { }
        finally { choosing = false; }
    }

    void AddFile(string path)
    {
        path = Path.GetFullPath(path);
        var existing = settings.Sources.FirstOrDefault(s => s.Kind == SourceKind.Json &&
            string.Equals(s.Location, path, StringComparison.OrdinalIgnoreCase));
        if (existing != null) existing.Enabled = existing.Included = true;
        else settings.Sources.Add(new SourceSettings { Kind = SourceKind.Json,
            Location = path, Name = Path.GetFileName(path) });
    }

    async void ChooseFile()
    {
        if (choosing) return;
        choosing = true;
        try
        {
            var picker = new FileOpenPicker();
            WinRT.Interop.InitializeWithWindow.Initialize(picker,
                WinRT.Interop.WindowNative.GetWindowHandle(panel.Window));
            picker.FileTypeFilter.Add(".json");
            var file = await picker.PickSingleFileAsync();
            if (exiting || file == null) return;
            AddFile(file.Path);
            Reconnect();
            Navigate(Page.Sources);
        }
        catch (Exception) when (!exiting)
        {
            warning = "Не удалось открыть выбранный файл.";
            Navigate(Page.Sources);
        }
        finally { choosing = false; }
    }

    void PairPage()
    {
        layout = "pair";
        pairingStop?.Cancel();
        var cts = pairingStop = new CancellationTokenSource();
        var title = new TextBox { Header = "Название источника", PlaceholderText = "Домашний сервер", MaxLength = 48 };
        var address = new TextBox { Header = "Адрес сервера или облака", PlaceholderText = "https://progress.example.org",
            MaxLength = 1024 };
        var help = Text("Войдите на сервер в браузере и подтвердите код этого компьютера. Приложение запросит только чтение.", 13, false, Dim, true);
        var code = Text("", 26, true, Accent);
        code.IsTextSelectionEnabled = true;
        var form = Stack(15, title, address, help, code);
        // Reserve room for the pairing code so its arrival doesn't move the form.
        code.MinHeight = 36;
        var action = ActionButton("Получить код", "Получить код", () => { }, false);
        action.HorizontalContentAlignment = HorizontalAlignment.Center;
        Uri? verification = null;
        action.Click += async (_, _) =>
        {
            var url = address.Text.Trim().TrimEnd('/');
            try
            {
                if (verification != null)
                {
                    await Launcher.LaunchUriAsync(verification);
                    return;
                }
                if (title.Text.Trim().Length == 0) { help.Text = "Укажите название источника."; return; }
                using var client = new DevicePairing(url);
                action.IsEnabled = title.IsEnabled = address.IsEnabled = false;
                help.Text = "Получение кода…";
                var challenge = await client.BeginAsync(Environment.MachineName, cts.Token);
                if (cts.IsCancellationRequested) return;
                code.Text = challenge.UserCode;
                verification = challenge.VerificationUri;
                help.Text = "Подтвердите код в браузере. Ожидание разрешения…";
                action.Content = "Открыть страницу подтверждения";
                action.IsEnabled = true;
                await Launcher.LaunchUriAsync(verification);
                var result = await client.WaitAsync(challenge, cts.Token);
                if (cts.IsCancellationRequested) return;
                var source = new SourceSettings { Name = title.Text.Trim(), Location = url, Kind = SourceKind.Server };
                source.Authorize(result);
                settings.Sources.Add(source);
                Reconnect();
                Navigate(Page.Sources);
                if (panel.Visible) panel.Show(true);
            }
            catch (Exception e)
            {
                if (cts.IsCancellationRequested) return;
                help.Text = e is InvalidOperationException ? e.Message : "Не удалось подключить сервер. Проверьте адрес.";
                verification = null;
                code.Text = "";
                action.Content = "Повторить";
                action.IsEnabled = title.IsEnabled = address.IsEnabled = true;
            }
        };
        SetPage(Header("Добавить сервер", Page.Sources), Pad(form, 19, 13), action);
    }
}
