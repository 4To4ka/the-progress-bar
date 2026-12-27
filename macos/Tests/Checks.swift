import Foundation

private func expect(_ ok: Bool, _ label: String) {
    if !ok { FileHandle.standardError.write(Data("Failed: \(label)\n".utf8)); exit(1) }
}

@main
struct Checks {
    static func main() async throws {
        if CommandLine.arguments.dropFirst().first == "--http" {
            try await http(url: CommandLine.arguments[2])
            return
        }
        if CommandLine.arguments.dropFirst().first == "--integration" {
            try await integration(url: CommandLine.arguments[2], path: CommandLine.arguments[3])
            return
        }
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: directory) }
        let file = directory.appendingPathComponent("измерения.json")
        let source = Source.file(file)
        var feed = await Feed().refreshed(source)
        expect(feed.state == .waiting && !FileManager.default.fileExists(atPath: file.path), "wait without writing")
        func write(_ value: String) throws { try Data(value.utf8).write(to: file, options: .atomic) }
        try write("""
        {"version":1,"featured":"a","tasks":[
          {"id":"a","title":"A","current":1,"total":3,"eta":3,"etaSetAt":1000,"staleAfter":5,"updatedAt":1000},
          {"id":"b","title":"B","steps":["Build","Test"],"step":2,"status":"paused"}]}
        """)
        feed = await feed.refreshed(source, now: 1000)
        let items = feed.cards(now: 1000)
        expect(items.count == 2 && items[0].display.percent == "33%" && items[1].fraction == nil, "independent measures")
        var selection = Selection()
        selection.pinned = items[1].id
        expect(Board(copies: items, selection: selection).featured?.title == "B", "pin wins")
        let otherFile = await Feed().refreshed(.file(file), now: 1000)
        expect(Board(copies: items + otherFile.cards(now: 1000)).tasks.count == 4, "separate file scope")
        try write("{")
        feed = await feed.refreshed(source, now: 1003)
        expect(feed.cards(now: 1003).first?.overdue == true && feed.state.failed, "invalid file preserves ETA")
        try write(#"{"version":1,"tasks":[{"id":"a","title":"child","parent":"missing"}]}"#)
        feed = await feed.refreshed(source, now: 1005)
        expect(feed.cards(now: 1005).first?.status == .stale && feed.cards(now: 1005).first?.offline == true, "stale offline")
        try write("""
        {"version":1,"tasks":[{"id":"p","title":"P","status":"complete","updatedAt":1004},
          {"id":"c","title":"C","parent":"p","status":"running","percent":100}]}
        """)
        feed = await feed.refreshed(source, now: 1005)
        let board = Board(copies: feed.cards(now: 1005))
        expect(board.tasks.count == 2 && board.tasks[0].status == .complete && !board.tasks[1].status.finished, "tree and explicit status")
        selection.dismiss(board.tasks[0])
        let dismissed = Board(copies: board.tasks, selection: selection)
        expect(dismissed.tasks.count == 1 && dismissed.tasks[0].parent == nil, "child survives dismissal")
        expect(feed.cards(now: 1904).count == 1, "15 minute expiry")
        try write(#"{"version":1,"tasks":[]}"#)
        feed = await feed.refreshed(source)
        expect(feed.state == .live && feed.cards(now: 1905).isEmpty, "empty replaces old data")

        for url in ["http://example.org", "https://user:pass@example.org", "file:///test", "http://127.0.0.1.evil.org"] {
            expect((try? Service.base(url)) == nil, "reject untrusted URL")
        }
        let remote = Source(id: "a", name: "Server", kind: .server, location: "https://example.org", ownerID: "alice")
        var bob = remote
        bob.ownerID = "bob"
        let raw = Data(#"{"version":1,"tasks":[{"id":"a","title":"A","deviceId":"dev","runId":"r","revision":2,"updatedAt":100,"staleAfter":10}]}"#.utf8)
        let aliceTask = try Snapshot.parse(raw, source: remote, now: 1000, offset: -900).readings[0]
        let bobTask = try Snapshot.parse(raw, source: bob, now: 1000).readings[0]
        expect(aliceTask.at(1000, offline: false)?.status == .running && aliceTask.at(1010, offline: false)?.status == .stale, "clock offset")
        expect(aliceTask.card.id != bobTask.card.id, "account isolation")

        var valid = 0, invalid = 0
        while let line = readLine() {
            let item = try JSONSerialization.jsonObject(with: Data(line.utf8)) as! Fields
            let data = Data((item["snapshot"] as! String).utf8)
            let result = try? Snapshot.parse(data, source: source, now: 1000).readings.first?.card
            guard let expected = item["expected"] as? Fields else {
                expect(result == nil, "reject invalid preset \(invalid)")
                invalid += 1
                continue
            }
            guard let card = result else { fatalError("Missing card for preset \(valid)") }
            let display = card.display
            for (key, actual) in ["headline": card.primary, "secondary": display.secondary, "context": display.context,
                                 "visual": display.visual, "icon": display.icon, "accent": display.accent] {
                let wanted = (expected[key] as! String).replacingOccurrences(of: "Running", with: "В работе")
                    .replacingOccurrences(of: "Stage ", with: "Этап ").replacingOccurrences(of: " of ", with: " из ")
                expect(wanted == actual, "preset \(valid) \(key) expected '\(wanted)' got '\(actual)'")
            }
            valid += 1
        }
        expect(valid > 0 && invalid > 0, "fixtures")
        print("Passed: \(valid) presets, \(invalid) invalid inputs, file recovery, timers, selection, identities, URLs.")
    }

    static func http(url: String) async throws {
        let source = Source(id: "example", name: "Remote", kind: .server, location: url, ownerID: "test")
        var remote = Feed()
        let states: [Feed.State] = [.live, .live, .offline, .live, .denied]
        for state in states {
            remote = await remote.refreshed(source, token: "sample")
            expect(remote.state == state, "HTTP status handling")
            let item = remote.cards(now: Date().timeIntervalSince1970).first
            if state == .denied { expect(remote.snapshot == nil, "403 clears cache") }
            else { expect(item?.primary == "61%" && item?.offline == (state == .offline), "preserve while offline") }
        }
        do {
            _ = try await Service(url).begin()
            expect(false, "foreign activation URL accepted")
        } catch FeedError.invalid {}
        do {
            _ = try await Service(url + "/redirect").begin()
            expect(false, "redirect accepted")
        } catch FeedError.unavailable {}
        print("Passed: authenticated snapshot, ETag, outage, recovery, 403, pairing origin and redirect policy.")
    }

    static func integration(url: String, path: String) async throws {
        func send(_ line: String) { FileHandle.standardOutput.write(Data((line + "\n").utf8)) }
        func next() { send("next"); expect(readLine() == "ready", "driver") }
        let service = try Service(url)
        let code = try await service.begin()
        send(code.userCode)
        let grant = try await service.wait(code)
        let local = Source(id: "pc", name: "PC", kind: .local, location: path)
        let server = Source(id: "api", name: "API", kind: .server, location: url, ownerID: grant.ownerId)
        var db = Feed(), api = Feed()
        func refresh() async -> Board {
            db = await db.refreshed(local)
            api = await api.refreshed(server, token: grant.token)
            expect(db.state == .live && api.state == .live, "sources \(db.state) \(api.state)")
            let now = Date().timeIntervalSince1970
            return Board(copies: db.cards(now: now) + api.cards(now: now))
        }
        func laptop(_ items: [Card]) -> Card? { items.first { $0.device == "Laptop" } }
        let initial = await refresh()
        expect(initial.tasks.count == 2 && laptop(initial.tasks)?.sourceIDs.count == 2, "two writers and one merged copy")
        expect(laptop(initial.tasks)?.primary == "40%", "start")
        let previousTag = api.snapshot?.etag
        _ = await refresh()
        expect(previousTag != nil && previousTag == api.snapshot?.etag, "ETag reused")
        next()
        let changed = await refresh()
        expect(laptop(changed.tasks)?.primary == "70%" && laptop(api.cards(now: Date().timeIntervalSince1970))?.primary == "40%", "newest revision wins")
        next()
        let done = await refresh()
        expect(laptop(done.tasks)?.status == .complete && laptop(api.cards(now: Date().timeIntervalSince1970))?.status == .complete, "completion")
        next()
        let expired = await refresh()
        expect(expired.tasks.count == 1 && expired.tasks.first?.primary == "15%", "expiry leaves other writer")
        expect(await service.revoke(grant.token), "revoke")
        api = await api.refreshed(server, token: grant.token)
        expect(api.state == .denied && api.snapshot == nil, "revocation removes cached data")
        send("ok")
    }
}
