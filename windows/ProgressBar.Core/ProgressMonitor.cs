using System.Text.Json;

namespace ProgressBar.Core;

/// <summary>One read-only contract for a single source or the combined view.</summary>
public interface IProgressFeed : IDisposable
{
    Task<Board> RefreshAsync(IEnumerable<ProgressSource> sources, CancellationToken cancellationToken = default);
}

/// <summary>Poll on a UI timer. Each source owns one request and its last valid readings.</summary>
public sealed class ProgressMonitor : IProgressFeed
{
    private readonly Dictionary<string, Slot> slots = [];
    private readonly HttpClient http;
    private readonly TimeProvider clock;
    private readonly SemaphoreSlim refresh = new(1, 1);
    private readonly CancellationTokenSource lifetime = new();
    private double Now => clock.GetUtcNow().ToUnixTimeMilliseconds() / 1000.0;

    public ProgressMonitor(HttpMessageHandler? handler = null, TimeProvider? timeProvider = null)
    {
        clock = timeProvider ?? TimeProvider.System;
        http = ServiceUrl.Client(handler);
    }

    private sealed class Slot(ProgressSource source, ISourceReader reader, CancellationToken lifetime)
    {
        public readonly ProgressSource Source = source;
        public readonly ISourceReader Reader = reader;
        public readonly CancellationTokenSource Stop = CancellationTokenSource.CreateLinkedTokenSource(lifetime);
        public Task<Update>? Pending;
        public Snapshot? Last;
        public string? Error = "Подключение…";

        public void Commit()
        {
            if (Pending is not { IsCompletedSuccessfully: true }) return;
            var update = Pending.Result;
            Last = update.Snapshot;
            Error = update.Error;
            Pending = null;
        }
    }

    public async Task<Board> RefreshAsync(IEnumerable<ProgressSource> sources, CancellationToken cancellationToken = default)
    {
        var active = sources.ToDictionary(s => s.Id);
        await refresh.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            lifetime.Token.ThrowIfCancellationRequested();
            foreach (var (id, slot) in slots.ToArray())
            {
                if (active.GetValueOrDefault(id) == slot.Source) continue;
                slot.Stop.Cancel();
                slot.Stop.Dispose();
                slots.Remove(id);
            }
            foreach (var (id, source) in active)
            {
                if (!slots.TryGetValue(id, out var slot))
                    slots[id] = slot = new Slot(source, CreateReader(source), lifetime.Token);
                slot.Commit();
                var previous = slot.Last;
                var token = slot.Stop.Token;
                slot.Pending ??= Task.Run(() => PollAsync(slot, previous, token));
            }

            var pending = Task.WhenAll(slots.Values.Select(s => s.Pending!));
            try { await pending.WaitAsync(TimeSpan.FromMilliseconds(125), cancellationToken).ConfigureAwait(false); }
            catch (TimeoutException) { /* Busy sources publish on the next tick. */ }
            cancellationToken.ThrowIfCancellationRequested();
            var now = Now;
            var tasks = new List<Card>();
            var connections = new List<Connection>();
            foreach (var source in active.Values)
            {
                var slot = slots[source.Id];
                slot.Commit();
                var before = tasks.Count;
                if (slot.Last != null)
                    foreach (var reading in slot.Last.Readings)
                        if (reading.At(now, slot.Error != null) is Card card) tasks.Add(card);
                connections.Add(new Connection(source.Id, source.Name, slot.Error == null,
                    slot.Error ?? "Подключено", tasks.Count - before));
            }
            return Board.Merge(tasks, connections);
        }
        finally { refresh.Release(); }
    }

    private ISourceReader CreateReader(ProgressSource source) => source.Kind switch
    {
        SourceKind.Server => new ServerReader(http, source),
        SourceKind.Local => new DatabaseReader(source),
        SourceKind.Json => new JsonReader(source),
        _ => throw new ArgumentOutOfRangeException(nameof(source))
    };

    private async Task<Update> PollAsync(Slot slot, Snapshot? previous, CancellationToken ct)
    {
        try
        {
            return await slot.Reader.ReadAsync(previous, Now, ct).ConfigureAwait(false);
        }
        catch (Exception ex) when (ex is HttpRequestException or OperationCanceledException or IOException or
                                   UnauthorizedAccessException or DllNotFoundException or EntryPointNotFoundException)
        {
            var message = slot.Source.Kind == SourceKind.Server ? "Сервер недоступен" : "Не удалось прочитать файл";
            return new Update(previous, message);
        }
        catch (Exception ex) when (ex is InvalidDataException or FormatException or InvalidOperationException
                                   or ArgumentException or JsonException or OverflowException)
        {
            return new Update(previous, "Некорректные данные");
        }
    }

    public void Dispose()
    {
        lifetime.Cancel();
        http.Dispose();
    }
}
