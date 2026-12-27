namespace ProgressBar.Core;

public enum SourceKind { Local, Json, Server }

public sealed record ProgressSource(string Id, string Name, SourceKind Kind, string Location,
    string? Token = null, string? OwnerId = null)
{
    public static string DefaultDatabase => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".the-progress-bar", "progress.db");

    // Keep the bearer credential out of diagnostics and UI data binding.
    public override string ToString() => Name;
}

public sealed record Connection(string Id, string Name, bool Available, string Message, int Count);

public sealed record Card
{
    public required string Key { get; init; }
    public string? ParentKey { get; init; }
    public required string Title { get; init; }
    public required string ShortTitle { get; init; }
    public required string SourceId { get; init; }
    public required string Source { get; init; }
    public required string Device { get; init; }
    public IReadOnlyList<string> SourceIds { get; init; } = [];
    public long Revision { get; init; }
    public bool Offline { get; init; }
    public bool Finished => Status is "complete" or "failed";
    public required string Status { get; init; }
    public required string State { get; init; }
    public required string Icon { get; init; }
    public required string Accent { get; init; }
    public required string Primary { get; init; }
    public string Caption { get; init; } = "";
    public string Secondary { get; init; } = "";
    public string Context { get; init; } = "";
    public string Note { get; init; } = "";
    public string Time { get; init; } = "";
    public bool Overdue { get; init; }
    public double? Fraction { get; init; }
    public string Percent { get; init; } = "";
    public IReadOnlyList<double> Series { get; init; } = [];
    public IReadOnlyList<string> Metrics { get; init; } = [];
    public IReadOnlyList<string> Steps { get; init; } = [];
    public int Step { get; init; }
    public bool ShowSteps { get; init; }
    public string Visual { get; init; } = "none";
    internal bool Focused { get; init; }
    internal double UpdatedAt { get; init; }
    internal double StartedAt { get; init; }
}

public sealed record Board(IReadOnlyList<Card> Tasks, IReadOnlyList<Connection> Sources, string? FeaturedKey)
{
    // Keep each source's reading to allow filtering *before* selecting the newest copy.
    internal IReadOnlyList<Card>? Copies { get; init; }

    public Board Filter(IEnumerable<string> sourceIds)
    {
        var enabled = sourceIds.ToHashSet(StringComparer.Ordinal);
        return Merge((Copies ?? Tasks).Where(c => enabled.Contains(c.SourceId)).ToArray(), Sources);
    }

    internal static Board Merge(IReadOnlyList<Card> copies, IReadOnlyList<Connection> sources)
    {
        var unique = copies.GroupBy(c => c.Key).Select(group =>
        {
            var latest = group.OrderByDescending(c => c.Revision).ThenBy(c => c.Offline).First();
            return latest with { SourceIds = group.Select(c => c.SourceId).ToArray() };
        }).ToArray();
        var featured = unique.OrderBy(c => c.Finished).ThenBy(c => c.Offline)
            .ThenByDescending(c => c.Focused).ThenByDescending(c => c.Finished ? c.UpdatedAt : c.StartedAt).FirstOrDefault();
        return new Board(InDisplayOrder(unique), sources, featured?.Key) { Copies = copies };
    }

    internal static IReadOnlyList<Card> InDisplayOrder(IEnumerable<Card> cards)
    {
        // A heartbeat or new sample must not move the row under the pointer.
        var ordered = cards.OrderBy(c => c.Finished).ThenByDescending(c => c.Finished ? c.UpdatedAt : c.StartedAt).ToArray();
        var keys = ordered.Select(c => c.Key).ToHashSet();
        // A live child survives dismissal or expiry of its parent.
        var groups = ordered.ToLookup(c => c.ParentKey != null && keys.Contains(c.ParentKey) ? c.ParentKey : null);
        var result = new List<Card>(ordered.Length);
        foreach (var root in groups[null])
        {
            result.Add(root.ParentKey == null ? root : root with { ParentKey = null });
            result.AddRange(groups[root.Key]);
        }
        return result;
    }
}

/// <summary>Session-only user choices. Never mutates the publisher or server snapshot.</summary>
public sealed class TaskSelection
{
    private readonly Dictionary<string, (string Status, long Revision, double Timestamp)> dismissed = [];
    public string? PinnedKey { get; private set; }

    public void Select(string? key) => PinnedKey = key;

    public void Dismiss(Card card)
    {
        if (!card.Finished) return;
        if (card.Key == PinnedKey) PinnedKey = null;
        if (dismissed.Count >= 500) dismissed.Remove(dismissed.Keys.First());
        dismissed[card.Key] = ResultKey(card);
    }

    private static (string, long, double) ResultKey(Card c) =>
        (c.Status, c.Revision, c.Revision == 0 ? c.UpdatedAt : 0);

    public Board Apply(Board board)
    {
        var visible = Board.InDisplayOrder(board.Tasks.Where(c =>
            !dismissed.TryGetValue(c.Key, out var result) || result != ResultKey(c)));
        // Temporary filtering does not unpin the user's choice.
        var featured = visible.FirstOrDefault(c => c.Key == PinnedKey)
            ?? visible.FirstOrDefault(c => c.Key == board.FeaturedKey)
            ?? visible.FirstOrDefault(c => !c.Finished)
            ?? visible.FirstOrDefault();
        return new Board(visible, board.Sources, featured?.Key);
    }
}
