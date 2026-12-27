import Foundation

enum FeedError: Error { case invalid, unavailable, denied, address, expired, credentials }

func check(_ valid: Bool) throws {
    guard valid else { throw FeedError.invalid }
}

typealias Fields = [String: Any]

func numeric(_ value: Any) throws -> NSNumber {
    guard let n = value as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
          abs(n.doubleValue) <= 1e15 else { throw FeedError.invalid }
    return n
}

extension Dictionary where Key == String, Value == Any {
    func text(_ key: String, _ limit: Int, default fallback: String = "") throws -> String {
        guard let raw = self[key] else { return fallback }
        guard let value = raw as? String, value.unicodeScalars.count <= limit,
              !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { throw FeedError.invalid }
        return value
    }

    func object(_ key: String) throws -> Fields {
        guard let raw = self[key] else { return [:] }
        guard let result = raw as? Fields else { throw FeedError.invalid }
        return result
    }

    func number(_ key: String, signed: Bool = false) throws -> Double? {
        guard let raw = self[key] else { return nil }
        let n = try numeric(raw).doubleValue
        try check(signed || n >= 0)
        return n
    }

    func integer(_ key: String, in range: ClosedRange<Int>) throws -> Int? {
        guard let n = try number(key) else { return nil }
        guard let value = Int(exactly: n), range.contains(value) else { throw FeedError.invalid }
        return value
    }

    func history(limit: Int) throws -> [Double] {
        guard let raw = self["history"] else { return [] }
        guard let items = raw as? [Any], items.count <= limit else { throw FeedError.invalid }
        return try items.map { try numeric($0).doubleValue }
    }
}

struct Snapshot {
    let readings: [Reading]
    var etag: String?
    var fileData: Data?
    var databaseRows: [Data]?

    init(readings: [Reading], file: Bool) throws {
        let ids = Set(readings.map { $0.card.id })
        try check(ids.count == readings.count)
        let roots = Set(readings.filter { $0.card.parent == nil }.map { $0.card.id })
        for item in readings {
            if let parent = item.card.parent {
                try check(roots.contains(parent) || (!file && !ids.contains(parent)))
            }
        }
        self.readings = readings
    }

    static func parse(_ data: Data, source: Source, now: Double, offset: Double = 0) throws -> Snapshot {
        let file = source.kind == .json
        let content = data.starts(with: [0xef, 0xbb, 0xbf]) ? Data(data.dropFirst(3)) : data
        guard content.count <= (file ? 512 * 1024 : 32 * 1024 * 1024),
              let root = try JSONSerialization.jsonObject(with: content) as? Fields,
              try root.integer("version", in: 1...1) == 1,
              let tasks = root["tasks"] as? [Fields], tasks.count <= (file ? 100 : 2048)
        else { throw FeedError.invalid }
        let featured = try root.text("featured", 48)
        let ordered = tasks.contains { ($0["metrics"] as? Fields)?.count ?? 0 > 1 }
            ? try Database.metricOrder(content, envelope: true) : [:]
        let readings = try tasks.enumerated().map { index, task in
            try Reading(task, source: source, now: now, offset: offset,
                        featured: featured, metricOrder: ordered[index])
        }
        if file && !featured.isEmpty { try check(readings.contains { $0.card.focused }) }
        return try Snapshot(readings: readings, file: file)
    }
}

extension Reading {
    init(_ task: Fields, source: Source, now: Double, offset: Double = 0,
         featured: String = "", metricOrder: [String]? = nil) throws {
        let file = source.kind == .json
        let id = try task.text("id", 48)
        try check(id.wholeMatch(of: #/[a-zA-Z0-9_-]{1,48}/#) != nil)
        let scope: RunKey.Scope
        let revision: Int64
        let run: String
        var focused = id == featured
        if file {
            scope = .file(source.id)
            run = id
            revision = 0
        } else {
            run = try task.text("runId", 64)
            let device = try task.text("deviceId", 128)
            let owner = source.kind == .server ? source.ownerID ?? "" : try task.text("ownerId", 128)
            let url = source.kind == .server ? source.location : try task.text("serverUrl", 2048)
            try check(!run.isEmpty && !device.isEmpty)
            if !owner.isEmpty && !url.isEmpty {
                scope = .writer(server: try Service.base(url).absoluteString, owner: owner, device: device)
            } else {
                try check(source.kind == .local)
                scope = .local(source: source.id, device: device)
            }
            guard let n = task["revision"] as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
                  let value = Int64(n.stringValue), value > 0 else { throw FeedError.invalid }
            revision = value
            if let flag = task["focused"] {
                guard let b = flag as? NSNumber, CFGetTypeID(b) == CFBooleanGetTypeID() else { throw FeedError.invalid }
                focused = b.boolValue
            }
        }
        let parent = try task.text(file ? "parent" : "parentRunId", file ? 48 : 64)
        let title = try task.text("title", 120)
        try check(!title.isEmpty && parent != run)
        let current = try task.number("current")
        let total = try task.number("total")
        if let total { try check(total > 0 && (current ?? .infinity) <= total) }
        let percent = try task.number("percent")
        try check((percent ?? 0) <= 100)
        let part = percent.map { $0 / 100 } ?? total.map { (current ?? 0) / $0 }
        let state = try task.text("status", 16, default: part == 1 ? "complete" : "running")
        guard let status = Status(rawValue: state) else { throw FeedError.invalid }
        let fraction = status == .complete ? 1 : part
        let started = try task.number("startedAt")
        let updated = try task.number("updatedAt")
        let finish = try task.number("finishedAt")
        let stale = try task.number("staleAfter")
        try check((stale ?? 1) > 0)
        self.offset = offset
        let received = now + offset
        staleAt = status == .running ? stale.map { (updated ?? received) + $0 } : nil
        expiresAt = status.finished ? min(received, finish ?? updated ?? received) + 900 : nil
        elapsed = try task.number("elapsed")
        eta = try task.number("eta")
        etaSetAt = try task.number("etaSetAt")
        let display = try Presentation(task, metricOrder: metricOrder, fraction: fraction, done: status == .complete)
        card = Card(id: RunKey(scope: scope, run: run),
                    parent: parent.isEmpty ? nil : RunKey(scope: scope, run: parent),
                    title: title, shortTitle: try task.text("shortTitle", 32, default: title),
                    device: file ? source.name : try task.text("deviceName", 128, default: source.name),
                    source: source, sourceIDs: [source.id], revision: revision, focused: focused,
                    started: started, updated: updated, status: status, fraction: fraction, display: display)
    }
}
