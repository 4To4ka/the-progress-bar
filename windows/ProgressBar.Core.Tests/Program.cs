using System.Net;
using System.Net.Http.Headers;
using System.Text.Json;
using System.Text.Json.Nodes;
using ProgressBar.Core;

if (args is ["--integration", var url, var path])
{
    await VerifyIntegration(url, path);
    return;
}

var temp = Directory.CreateTempSubdirectory("pbar-core-");
try
{
    var file = Path.Combine(temp.FullName, "данные.json");
    var source = new ProgressSource("file", "File", SourceKind.Json, file);
    var clock = new Clock(1000);
    using var monitor = new ProgressMonitor(timeProvider: clock);

    async Task<Board> Read(string json)
    {
        await File.WriteAllTextAsync(file, json);
        return await monitor.RefreshAsync([source]);
    }

    Assert(!(await monitor.RefreshAsync([source])).Sources.Single().Available, "wait for missing file");
    var presets = JsonNode.Parse(File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "presets.json")))!;
    string Snapshot(JsonNode? fields)
    {
        fields!["id"] = "run";
        fields["title"] = "Example";
        return "{\"version\":1,\"tasks\":[" + fields.ToJsonString() + "]}";
    }
    string Localized(string value) =>
        value.Replace("Stage 2 of 2", "Этап 2 из 2").Replace("Stage 1 of 2", "Этап 1 из 2").Replace("Running", "В работе");

    foreach (var item in presets["cases"]!.AsArray())
    {
        var board = await Read(Snapshot(item!["fields"]));
        Assert(board.Sources.Single().Available, "read preset");
        var task = board.Tasks.Single();
        foreach (var (key, actual) in new Dictionary<string, string>
        {
            ["headline"] = task.Primary, ["secondary"] = task.Secondary, ["context"] = task.Context,
            ["visual"] = task.Visual, ["icon"] = task.Icon, ["accent"] = task.Accent
        })
            Assert(Localized(item[key]!.GetValue<string>()) == actual, $"preset {key}: {actual}, expected {item[key]}");
    }
    foreach (var item in presets["invalid"]!.AsArray())
        Assert(!(await Read(Snapshot(item))).Sources.Single().Available, "reject malformed preset");

    var initial = await Read("""
        {"version":1,"featured":"a","tasks":[
          {"id":"a","title":"A","current":1,"total":3,"eta":3,"etaSetAt":1000,"staleAfter":5,"updatedAt":1000},
          {"id":"b","title":"B","steps":["Build","Test"],"step":2,"status":"paused"}]}
        """);
    var a = initial.Tasks.Single(c => c.Title == "A");
    var b = initial.Tasks.Single(c => c.Title == "B");
    Assert(a.Percent == "33%" && !a.Overdue && b.Fraction is null && b.ShowSteps && b.Step == 2, "independent measures");
    var selected = new TaskSelection();
    selected.Select(b.Key);
    Assert(selected.Apply(initial).FeaturedKey == b.Key, "manual selection");
    selected.Select(null);
    Assert(selected.Apply(initial).FeaturedKey == a.Key, "automatic selection");

    clock.Advance(3);
    var broken = await Read("{");
    Assert(broken.Tasks.First(t => t.Title == "A") is { Offline: true, Overdue: true, Status: "running" }, "retain last good");
    clock.Advance(2);
    var missing = await Read("""{"version":1,"tasks":[{"id":"a","title":"bad","parent":"orphan"}]}""");
    Assert(missing.Tasks.First(t => t.Title == "A") is { Offline: true, Overdue: false, Status: "stale" }, "expire during outage");

    var complete = await Read("""
        {"version":1,"tasks":[
            {"id":"p","title":"P","status":"complete","updatedAt":1004},
            {"id":"c","title":"C","parent":"p","status":"running","percent":100}]}
        """);
    var parent = complete.Tasks[0];
    Assert(complete.Tasks[1] is { Finished: false } && complete.Tasks[1].ParentKey == parent.Key, "100% running");
    selected.Select(parent.Key);
    selected.Dismiss(parent);
    Assert(selected.Apply(complete).Tasks.Single().ParentKey == null && selected.PinnedKey == null, "detach child");
    clock.Advance(899);
    Assert((await monitor.RefreshAsync([source])).Tasks.Single().ParentKey == null, "15 minute expiry");
    Assert((await Read("""{"version":1,"tasks":[]}""")).Tasks.Count == 0, "valid empty snapshot");

    await VerifyServices(file, clock);
    Console.WriteLine("Passed: shared presets, validation, timers, selection, expiry, source isolation, HTTP and pairing.");
}
finally { temp.Delete(true); }

static void Assert(bool valid, string test)
{
    if (!valid) throw new Exception($"Failed: {test}");
}

static async Task VerifyServices(string file, Clock clock)
{
    const string data = """
        {"version":1,"tasks":[{"id":"build","runId":"run","revision":2,
          "deviceId":"dev","deviceName":"PC","title":"Build","percent":60,"updatedAt":100,
          "staleAfter":10,"metrics":{"rate":{"history":[5,5],"precision":2}}}]}
        """;
    var source = new ProgressSource("s", "Work", SourceKind.Server, "https://work.example", "token", "owner");
    var count = 0;
    var checkTag = false;
    using var monitor = new ProgressMonitor(new Server((r, _) =>
    {
        Assert(r.RequestUri!.PathAndQuery == "/v1/snapshot" && r.Headers.Authorization?.Parameter == "token", "snapshot request");
        count++;
        if (count > 1) checkTag = r.Headers.IfNoneMatch.Single().Tag == "\"v1\"";
        var response = new HttpResponseMessage(count switch
        {
            1 => HttpStatusCode.OK, 2 => HttpStatusCode.NotModified, 3 => HttpStatusCode.ServiceUnavailable,
            _ => HttpStatusCode.Unauthorized
        }) { Content = new StringContent(data) };
        response.Headers.Date = DateTimeOffset.FromUnixTimeSeconds(100);
        response.Headers.ETag = new EntityTagHeaderValue("\"v1\"");
        return Task.FromResult(response);
    }), clock);
    var task = (await monitor.RefreshAsync([source])).Tasks.Single();
    Assert(task.Status == "running" && task.Series.SequenceEqual([5d,5d]) && task.Metrics.Single() == "rate 5.00", "server skew");
    clock.Advance(10);
    Assert((await monitor.RefreshAsync([source])).Tasks.Single().Status == "stale" && checkTag, "304 preserves timestamps");
    Assert((await monitor.RefreshAsync([source])).Tasks.Single().Offline, "temporary outage");
    Assert((await monitor.RefreshAsync([source])).Tasks.Count == 0, "revocation clears data");

    var json = new ProgressSource("file", "File", SourceKind.Json, file);
    using var combined = new ProgressMonitor(new Server(async (r, token) =>
    {
        if (r.RequestUri!.Host == "slow.example") await Task.Delay(TimeSpan.FromSeconds(5), token);
        return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(data) };
    }));
    var sources = new[]
    {
        source, source with { Id = "copy" }, source with { Id = "other", OwnerId = "other" },
        source with { Id = "slow", Location = "https://slow.example" }, json
    };
    var all = await combined.RefreshAsync(sources);
    Assert(all.Tasks.Count == 2 && all.Filter(["copy"]).Tasks.Count == 1, "dedup per owner and filter");
    await File.WriteAllTextAsync(file, """{"version":1,"tasks":[{"id":"build","title":"Build"}]}""");
    var updated = await combined.RefreshAsync(sources);
    Assert(updated.Tasks.Count == 3 && !updated.Sources.Single(s => s.Id == "slow").Available, "slow source independence");

    foreach (var bad in new[] { "http://example.org", "https://user:pass@example.org", "file:///C:/test" })
    {
        try { using var invalid = new DevicePairing(bad); throw new Exception("insecure URI accepted"); }
        catch (InvalidOperationException) { }
    }
    using var pairing = new DevicePairing(source.Location, new Server((r, _) =>
        Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent("""
        {"userCode":"ABCD","deviceCode":"secret","verificationUri":"https://other.example/activate","interval":3,"expiresIn":600}
        """) })));
    try { await pairing.BeginAsync("Reader"); throw new Exception("untrusted origin accepted"); }
    catch (InvalidOperationException) { }

    foreach (var status in new[] { HttpStatusCode.NoContent, HttpStatusCode.Unauthorized, HttpStatusCode.ServiceUnavailable })
    {
        using var session = new DevicePairing(source.Location, new Server((r, _) =>
        {
            Assert(r.Method == HttpMethod.Delete && r.RequestUri!.AbsolutePath == "/v1/device", "revoke route");
            Assert(r.Headers.Authorization?.Parameter == "reader", "revoke credential");
            return Task.FromResult(new HttpResponseMessage(status));
        }));
        Assert(await session.RevokeAsync("reader") == (status != HttpStatusCode.ServiceUnavailable), "revoke result");
    }
}

static async Task VerifyIntegration(string url, string database)
{
    using var pairing = new DevicePairing(url);
    var code = await pairing.BeginAsync("Windows");
    Console.WriteLine(code.UserCode);
    var token = await pairing.WaitAsync(code);
    using var reader = new ProgressMonitor();
    var local = new ProgressSource("pc", "PC", SourceKind.Local, database);
    var server = new ProgressSource("api", "API", SourceKind.Server, url, token.Token, token.OwnerId);
    async Task<Board> Get()
    {
        for (int i = 0; i < 15; i++)
        {
            var board = await reader.RefreshAsync([local, server]);
            if (board.Sources.All(s => s.Available)) return board;
            await Task.Delay(100);
        }
        throw new Exception("Source did not respond");
    }
    static void Next()
    {
        Console.WriteLine("next");
        if (Console.ReadLine() != "ready") throw new Exception("Test driver disconnected");
    }
    var initial = await Get();
    Card Laptop(Board board) => board.Tasks.Single(t => t.Device == "Laptop");
    Assert(initial.Tasks.Count == 2 && initial.Filter(["pc"]).Tasks.Count == 1, "same short ID on two devices");
    var run = Laptop(initial);
    Assert(run.SourceIds.Count == 2 && run.Percent == "40%" && run.Device == "Laptop", "actual SQLite and server");
    Next();
    var changed = await Get();
    Assert(Laptop(changed).Percent == "70%" && Laptop(changed.Filter(["api"])).Percent == "40%", "offline update");
    Next();
    var done = await Get();
    Assert(Laptop(done).Finished && Laptop(done.Filter(["api"])).Finished, "actual final sync");
    Next();
    Assert((await Get()).Tasks.Single() is { Device: "Desktop", Percent: "15%" }, "expiry keeps other device");
    Assert(await pairing.RevokeAsync(token.Token), "reader token revocation");
    var revoked = await reader.RefreshAsync([local, server]);
    Assert(!revoked.Sources.Single(s => s.Id == "api").Available && revoked.Tasks.Count == 0, "server denied revoked reader");
    Console.WriteLine("ok");
}

sealed class Clock(long seconds) : TimeProvider
{
    public override DateTimeOffset GetUtcNow() => DateTimeOffset.FromUnixTimeSeconds(seconds);
    public void Advance(long delta) => seconds += delta;
}

sealed class Server(Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> handler) : HttpMessageHandler
{
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct) => handler(request, ct);
}
