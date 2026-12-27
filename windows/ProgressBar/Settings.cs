using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using ProgressBar.Core;

namespace ProgressBar.Desktop;

internal sealed class SourceSettings
{
    public string Id { get; set; } = Guid.NewGuid().ToString("N");
    public string Name { get; set; } = "";
    public string Location { get; set; } = "";
    public SourceKind Kind { get; set; }
    public bool Enabled { get; set; } = true;
    public bool Included { get; set; } = true;
    public string? Owner { get; set; }
    public string? Credential { get; set; }

    // Bind the protected token to its origin, including the port and base path.
    private byte[] Entropy => Encoding.UTF8.GetBytes($"TheProgressBar\n{Location}\n{Owner}");

    public void Authorize(DeviceToken result)
    {
        Owner = result.OwnerId;
        Credential = Convert.ToBase64String(ProtectedData.Protect(Encoding.UTF8.GetBytes(result.Token),
            Entropy, DataProtectionScope.CurrentUser));
    }

    public ProgressSource Connect()
    {
        string? token = null;
        if (Kind == SourceKind.Server)
        {
            if (string.IsNullOrEmpty(Credential)) throw new CryptographicException();
            token = Encoding.UTF8.GetString(ProtectedData.Unprotect(Convert.FromBase64String(Credential),
                Entropy, DataProtectionScope.CurrentUser));
        }
        return new ProgressSource(Id, Name, Kind, Location, token, Owner);
    }
}

internal sealed class Settings
{
    public List<SourceSettings> Sources { get; set; } =
    [
        new() { Id = "local", Name = "Этот компьютер", Location = ProgressSource.DefaultDatabase }
    ];
    public bool Automatic { get; set; }
    public bool OnTop { get; set; } = true;
    public bool ShowWidget { get; set; }
    public int? X { get; set; }
    public int? Y { get; set; }

    static string FileName => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "The Progress Bar", "settings.json");

    public static Settings Load(out string warning)
    {
        warning = "";
        try
        {
            if (!File.Exists(FileName)) return new Settings();
            var value = JsonSerializer.Deserialize<Settings>(File.ReadAllText(FileName));
            if (value?.Sources is null || value.Sources.Any(s => s is null || string.IsNullOrWhiteSpace(s.Id)
                || string.IsNullOrWhiteSpace(s.Location) || string.IsNullOrWhiteSpace(s.Name) || !Enum.IsDefined(s.Kind))
                || value.Sources.Select(s => s.Id).Distinct().Count() != value.Sources.Count)
                throw new JsonException();
            return value;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException)
        {
            warning = "Не удалось открыть настройки. Используются параметры по умолчанию.";
            return new Settings();
        }
    }

    public void Save()
    {
        Directory.CreateDirectory(Path.GetDirectoryName(FileName)!);
        string temporary = FileName + ".tmp";
        File.WriteAllText(temporary, JsonSerializer.Serialize(this, new JsonSerializerOptions { WriteIndented = true }));
        File.Move(temporary, FileName, overwrite: true);
    }
}
