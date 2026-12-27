import Foundation
import SQLite3

enum Database {
    private static func query(_ path: String, _ sql: String, json: Data? = nil,
                              row: (OpaquePointer) throws -> Void) throws {
        var handle: OpaquePointer?
        let flags = json == nil ? SQLITE_OPEN_READONLY : SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE
        let status = sqlite3_open_v2(path, &handle, flags, nil)
        defer { sqlite3_close(handle) }
        guard status == SQLITE_OK else { throw FeedError.unavailable }
        sqlite3_busy_timeout(handle, 250)
        var stmt: OpaquePointer?
        guard sqlite3_prepare_v2(handle, sql, -1, &stmt, nil) == SQLITE_OK, let stmt else {
            throw FeedError.invalid
        }
        defer { sqlite3_finalize(stmt) }
        if let json {
            let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)
            let code = json.withUnsafeBytes {
                sqlite3_bind_text(stmt, 1, $0.baseAddress?.assumingMemoryBound(to: CChar.self),
                                  Int32($0.count), transient)
            }
            try check(code == SQLITE_OK)
        }
        while true {
            try Task.checkCancellation()
            switch sqlite3_step(stmt) {
            case SQLITE_ROW: try row(stmt)
            case SQLITE_DONE: return
            default: throw FeedError.unavailable
            }
        }
    }

    static func read(_ source: Source, now: Double, previous: Snapshot?) throws -> Snapshot {
        var rows = [Data]()
        try query(source.location, "SELECT task_json FROM progress_feed") { stmt in
            let count = Int(sqlite3_column_bytes(stmt, 0))
            guard (1...524288).contains(count), let text = sqlite3_column_text(stmt, 0) else {
                throw FeedError.invalid
            }
            rows.append(Data(bytes: text, count: count))
        }
        // Release the database statement before resolving labels and charts.
        if let previous, previous.databaseRows == rows { return previous }
        let readings = try rows.map { data in
            try Task.checkCancellation()
            guard let task = try JSONSerialization.jsonObject(with: data) as? Fields else { throw FeedError.invalid }
            let multiple = ((task["metrics"] as? Fields)?.count ?? 0) > 1
            let order = multiple ? try metricOrder(data, envelope: false)[0] : nil
            return try Reading(task, source: source, now: now, metricOrder: order)
        }
        var snapshot = try Snapshot(readings: readings, file: false)
        snapshot.databaseRows = rows
        return snapshot
    }

    // Foundation dictionaries lose wire order. json_each enumerates the original members,
    // so "first metric" matches the publisher even for hand-written JSON and escaped keys.
    static func metricOrder(_ data: Data, envelope: Bool) throws -> [Int: [String]] {
        let sql = envelope
            ? "SELECT t.key, m.key FROM json_each(?, '$.tasks') t, json_each(t.value, '$.metrics') m ORDER BY t.key, m.id"
            : "SELECT 0, key FROM json_each(?, '$.metrics') ORDER BY id"
        var result = [Int: [String]]()
        try query(":memory:", sql, json: data) { stmt in
            guard let key = sqlite3_column_text(stmt, 1) else { throw FeedError.invalid }
            result[Int(sqlite3_column_int(stmt, 0)), default: []].append(String(cString: key))
        }
        return result
    }
}
