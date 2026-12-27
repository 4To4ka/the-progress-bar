using System.Text.Json;
using System.Text.RegularExpressions;
using static ProgressBar.Core.JsonFields;

namespace ProgressBar.Core;

// Timers are advanced locally, including during a network failure or HTTP 304.
internal sealed class Reading
{
    public const int RecentSeconds = 15 * 60;
    internal readonly Card Card;
    private readonly double? staleAt, startedAt, elapsed, eta, etaSetAt, expiresAt;
    private readonly string timeMode;
    private readonly double clockOffset;

    private static string StatusLabel(string status) => status switch
    {
        "running" => "В работе", "paused" => "Пауза", "waiting" => "Ожидание",
        "stale" => "Нет обновлений", "failed" => "Ошибка", "complete" => "Завершено",
        _ => throw new InvalidDataException()
    };

    private static string Duration(double value)
    {
        var s = (long)Math.Round(value);
        return s >= 3600 ? $"{s / 3600} ч {s / 60 % 60:00} мин" :
            s >= 60 ? $"{s / 60} мин {s % 60:00} с" : $"{s} с";
    }

    private static string Identity(ProgressSource source, JsonElement task)
    {
        // Local and remote copies only match for an explicitly linked writer on
        // the same origin and account. A foreign JSON file cannot claim one.
        if (source.Kind == SourceKind.Json) return $"json:{source.Id}:";
        var device = task.Text("deviceId", 128);
        Check(device.Length > 0 && !device.Contains(':'));
        var owner = source.Kind == SourceKind.Server ? source.OwnerId : task.Text("ownerId", 128);
        var url = source.Kind == SourceKind.Server ? source.Location : task.Text("serverUrl", 2048);
        if (string.IsNullOrEmpty(owner) || string.IsNullOrEmpty(url))
            return $"source:{source.Id}:{device}:";
        Check(!owner.Contains(':'));
        return $"writer:{ServiceUrl.Base(url).AbsoluteUri}:{owner}:{device}:";
    }

    public Reading(JsonElement task, ProgressSource source, double now, double offset, string? featured)
    {
        clockOffset = offset;
        var legacy = source.Kind == SourceKind.Json;
        var prefix = Identity(source, task);
        var id = task.Text("id", 48);
        Check(Regex.IsMatch(id, @"\A[A-Za-z0-9_-]{1,48}\z"));
        var run = legacy ? id : task.Text("runId", 64);
        var parent = task.Text(legacy ? "parent" : "parentRunId", 64);
        Check(run.Length > 0 && !run.Contains(':') && !parent.Contains(':') && parent != run);
        var revision = legacy ? 0 : task.Field("revision").GetInt64();
        Check(revision >= 0);
        var title = task.Text("title", 120);
        Check(title.Length > 0);
        var current = task.Number("current");
        var total = task.Number("total");
        var pct = task.Number("percent");
        Check((total == null || total > 0 && current <= total) && !(pct > 100));
        var fraction = pct / 100 ?? current / total;
        var status = task.Text("status", 16, fraction == 1 ? "complete" : "running");
        var stale = task.Number("staleAfter");
        var updated = task.Number("updatedAt");
        startedAt = task.Number("startedAt");
        elapsed = task.Number("elapsed");
        eta = task.Number("eta");
        etaSetAt = task.Number("etaSetAt");
        timeMode = task.Field("view").Text("time", 12, "auto");
        Check(timeMode is "auto" or "elapsed" or "eta" or "none");
        Check(stale == null || stale > 0);
        if (status == "running") staleAt = (updated ?? now + offset) + stale;
        var focused = legacy ? featured == id : task.Field("focused").ValueKind != JsonValueKind.Undefined &&
            task.Field("focused").GetBoolean();
        var card = new Card
        {
            Key = prefix + run, ParentKey = parent == "" ? null : prefix + parent,
            SourceId = source.Id, Source = source.Name, Device = legacy ? source.Name : task.Text("deviceName", 128, source.Name),
            Revision = revision, Focused = focused, UpdatedAt = updated ?? startedAt ?? 0,
            StartedAt = startedAt ?? 0,
            Status = status, State = StatusLabel(status), Fraction = status == "complete" ? 1 : fraction,
            Title = title, ShortTitle = task.Text("shortTitle", 32, title),
            Primary = "", Accent = "", Icon = ""
        };
        if (card.Finished)
            expiresAt = Math.Min(now + offset, task.Number("finishedAt") ?? updated ?? now + offset) + RecentSeconds;
        Card = Presentation.Resolve(card, task);
    }

    public Card? At(double now, bool offline)
    {
        now += clockOffset;
        if (now >= expiresAt) return null;
        var status = now >= staleAt ? "stale" : Card.Status;
        var time = "";
        var overdue = false;
        if (timeMode != "none" && status == "running" && timeMode != "elapsed" && eta.HasValue)
        {
            var remaining = etaSetAt.HasValue ? Math.Ceiling(etaSetAt.Value + eta.Value - now) : eta.Value;
            overdue = remaining <= 0 && etaSetAt.HasValue;
            time = overdue ? "Срок оценки истёк" : $"≈ {Duration(remaining)}";
        }
        else if (timeMode is not ("none" or "eta") && status is "running" or "complete")
        {
            var seconds = elapsed ?? ((status == "complete" ? Card.UpdatedAt : now) - startedAt);
            if (seconds.HasValue)
                time = (status == "complete" ? "За " : "Прошло ") + Duration(Math.Max(0, seconds.Value));
        }
        var accent = status switch
        {
            "stale" => "gray", "failed" => "red", "complete" => "mint",
            "waiting" or "paused" => "orange", _ => overdue ? "orange" : Card.Accent
        };
        var state = StatusLabel(status);
        return Card with
        {
            Offline = offline, Status = status, State = state, Time = time, Accent = accent, Overdue = overdue,
            Primary = Card.Primary == Card.State ? state : Card.Primary
        };
    }
}
