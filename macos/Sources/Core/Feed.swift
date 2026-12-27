import Foundation

struct Feed {
    enum State: Equatable {
        case connecting, waiting, live, offline, invalid, denied, locked, paused

        var message: String {
            switch self {
            case .connecting: "Подключение…"
            case .waiting: "Ожидание файла"
            case .live: "Подключено"
            case .offline: "Нет связи"
            case .invalid: "Некорректные данные"
            case .denied: "Доступ отозван"
            case .locked: "Нет доступа к ключу"
            case .paused: "На паузе"
            }
        }
        var failed: Bool { [.offline, .invalid, .denied, .locked].contains(self) }
    }
    var snapshot: Snapshot?
    var state: State = .connecting

    func cards(now: Double) -> [Card] {
        snapshot?.readings.compactMap { $0.at(now, offline: state != .live) } ?? []
    }

    // One asynchronous poll per source. A transport failure preserves the previous
    // snapshot. An authorization failure must also discard its ETag and readings.
    func refreshed(_ source: Source, token: String? = nil, now: Double = Date().timeIntervalSince1970) async -> Feed {
        do {
            let next: Snapshot
            switch source.kind {
            case .local, .json:
                if !FileManager.default.fileExists(atPath: source.location) {
                    return Feed(snapshot: snapshot, state: snapshot == nil ? .waiting : .offline)
                }
                if source.kind == .local {
                    next = try Database.read(source, now: now, previous: snapshot)
                } else {
                    let file = try FileHandle(forReadingFrom: URL(fileURLWithPath: source.location))
                    defer { try? file.close() }
                    let data = try file.read(upToCount: 512 * 1024 + 1) ?? Data()
                    try check(data.count <= 512 * 1024)
                    if let snapshot, snapshot.fileData == data {
                        return Feed(snapshot: snapshot, state: .live)
                    }
                    var decoded = try Snapshot.parse(data, source: source, now: now)
                    decoded.fileData = data
                    next = decoded
                }
            case .server:
                guard let token else { return Feed(state: .locked) }
                next = try await Service(source.location).read(source: source, token: token, previous: snapshot)
            }
            return Feed(snapshot: next, state: .live)
        } catch FeedError.denied {
            return Feed(state: .denied)
        } catch FeedError.invalid {
            return Feed(snapshot: snapshot, state: .invalid)
        } catch let error as CocoaError where error.code == .propertyListReadCorrupt {
            return Feed(snapshot: snapshot, state: .invalid)
        } catch {
            return Feed(snapshot: snapshot, state: .offline)
        }
    }
}
