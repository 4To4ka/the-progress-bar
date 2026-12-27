using System.Net;
using System.Net.Http.Headers;
using System.Text.Json;
using static ProgressBar.Core.JsonFields;

namespace ProgressBar.Core;

internal interface ISourceReader
{
    Task<Update> ReadAsync(Snapshot? previous, double now, CancellationToken ct);
}

internal sealed record Update(Snapshot? Snapshot, string? Error = null);

internal sealed record Snapshot(List<Reading> Readings, EntityTagHeaderValue? ETag = null, byte[]? FileData = null)
{
    internal static List<Reading> Parse(byte[] data, ProgressSource source, double now, double offset)
    {
        var legacy = source.Kind == SourceKind.Json;
        var skip = data.AsSpan().StartsWith(System.Text.Encoding.UTF8.Preamble) ? 3 : 0;
        using var doc = JsonDocument.Parse(data.AsMemory(skip));
        var root = doc.RootElement;
        var tasks = root.Field("tasks");
        Check(root.Field("version").GetInt32() == 1 && tasks.GetArrayLength() <= (legacy ? 100 : 4096));
        var featured = root.Text("featured", 48);
        var readings = tasks.EnumerateArray().Select(task => new Reading(task, source, now, offset, featured)).ToList();
        if (legacy && featured != "") Check(readings.Any(r => r.Card.Focused));
        Validate(readings, legacy);
        return readings;
    }

    internal static void Validate(IEnumerable<Reading> readings, bool legacy)
    {
        var cards = readings.Select(r => r.Card).ToDictionary(c => c.Key);
        foreach (var row in cards.Values)
        {
            if (row.ParentKey == null) continue;
            // Legacy JSON requires a complete parent relationship. In a live
            // feed a child can outlive an already purged parent.
            if (cards.TryGetValue(row.ParentKey, out var parent)) Check(parent.ParentKey == null);
            else Check(!legacy);
        }
    }
}

internal sealed class DatabaseReader(ProgressSource source) : ISourceReader
{
    public Task<Update> ReadAsync(Snapshot? previous, double now, CancellationToken ct)
    {
        if (!File.Exists(source.Location))
            return Task.FromResult(new Update(previous, previous == null ? "Ожидание файла" : "Файл недоступен"));
        var readings = LocalDatabase.Read(source, now, ct);
        Snapshot.Validate(readings, false);
        return Task.FromResult(new Update(new Snapshot(readings)));
    }
}

internal sealed class JsonReader(ProgressSource source) : ISourceReader
{
    public async Task<Update> ReadAsync(Snapshot? previous, double now, CancellationToken ct)
    {
        if (!File.Exists(source.Location))
            return new Update(previous, previous == null ? "Ожидание файла" : "Файл недоступен");
        using var input = new FileStream(source.Location, FileMode.Open, FileAccess.Read,
            FileShare.ReadWrite | FileShare.Delete);
        Check(input.Length <= 512 * 1024);
        var data = new byte[(int)input.Length];
        await input.ReadExactlyAsync(data, ct).ConfigureAwait(false);
        Check(input.ReadByte() == -1);
        if (previous?.FileData is { } bytes && data.AsSpan().SequenceEqual(bytes)) return new Update(previous);
        var cards = Snapshot.Parse(data, source, now, 0);
        return new Update(new Snapshot(cards, FileData: data));
    }
}

internal sealed class ServerReader(HttpClient http, ProgressSource source) : ISourceReader
{
    public async Task<Update> ReadAsync(Snapshot? previous, double now, CancellationToken ct)
    {
        if (string.IsNullOrWhiteSpace(source.Token)) return new Update(null, "Требуется подключение");
        using var request = new HttpRequestMessage(HttpMethod.Get, new Uri(ServiceUrl.Base(source.Location), "v1/snapshot"));
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", source.Token);
        if (previous?.ETag is { } tag) request.Headers.IfNoneMatch.Add(tag);
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeout.CancelAfter(TimeSpan.FromSeconds(10));
        using var response = await http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, timeout.Token)
            .ConfigureAwait(false);
        if (response.StatusCode is HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden)
            return new Update(null, "Нет доступа. Подключите заново.");
        if (response.StatusCode == HttpStatusCode.NotModified && previous?.ETag != null)
            return new Update(previous);
        response.EnsureSuccessStatusCode();
        await response.Content.LoadIntoBufferAsync(32 * 1024 * 1024).WaitAsync(timeout.Token).ConfigureAwait(false);
        var data = await response.Content.ReadAsByteArrayAsync(timeout.Token).ConfigureAwait(false);
        var offset = response.Headers.Date?.ToUnixTimeSeconds() - now ?? 0;
        return new Update(new Snapshot(Snapshot.Parse(data, source, now, offset), response.Headers.ETag));
    }
}
