import Foundation

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

struct Service {
    private static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.timeoutIntervalForRequest = 10
        config.timeoutIntervalForResource = 15
        return URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
    }()

    static func base(_ value: String) throws -> URL {
        guard value.count <= 2048, !value.contains("\\"), !value.contains(where: { $0.isWhitespace }),
              var parts = URLComponents(string: value), let host = parts.host?.lowercased(), !host.isEmpty,
              parts.user == nil, parts.password == nil, parts.query == nil, parts.fragment == nil,
              (1...65535).contains(parts.port ?? 1) else { throw FeedError.address }
        let scheme = parts.scheme?.lowercased()
        var ipv4 = in_addr()
        let loopback = ["localhost", "[::1]", "::1"].contains(host) ||
            (inet_pton(AF_INET, host, &ipv4) == 1 && ipv4.s_addr.bigEndian >> 24 == 127)
        guard scheme == "https" || (scheme == "http" && loopback) else { throw FeedError.address }
        parts.scheme = scheme
        parts.host = host
        if parts.port == (scheme == "https" ? 443 : 80) { parts.port = nil }
        while parts.percentEncodedPath.hasSuffix("/") { parts.percentEncodedPath.removeLast() }
        guard let url = parts.url else { throw FeedError.address }
        return url
    }

    let url: URL

    init(_ address: String) throws { url = try Service.base(address) }

    struct Code: Decodable {
        let userCode: String
        let verificationUri: String
        fileprivate let deviceCode: String
        fileprivate let interval: Int
        fileprivate let expiresIn: Int
        fileprivate var received = Date()
        fileprivate var issuer: URL?
        enum CodingKeys: String, CodingKey { case userCode, verificationUri, deviceCode, interval, expiresIn }
    }

    struct Grant: Decodable {
        let token: String
        let ownerId: String
        let deviceId: String
    }

    private func request(_ route: String, method: String = "GET", payload: [String: String]? = nil,
                         token: String? = nil, etag: String? = nil, limit: Int = 16384) async throws
        -> (HTTPURLResponse, Data) {
        var request = URLRequest(url: url.appendingPathComponent(route))
        request.httpMethod = method
        if let payload {
            request.httpBody = try JSONEncoder().encode(payload)
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if let token {
            guard !token.isEmpty, token.utf8.count <= 4096,
                  token.utf8.allSatisfy({ (33...126).contains($0) }) else { throw FeedError.credentials }
            request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        }
        request.setValue(etag, forHTTPHeaderField: "If-None-Match")
        let (bytes, response) = try await Self.session.bytes(for: request)
        guard let http = response as? HTTPURLResponse else { throw FeedError.unavailable }
        guard http.statusCode == 200 else {
            bytes.task.cancel()
            return (http, Data())
        }
        guard http.expectedContentLength <= limit else { bytes.task.cancel(); throw FeedError.invalid }
        var body = Data()
        for try await byte in bytes {
            guard body.count < limit else { bytes.task.cancel(); throw FeedError.invalid }
            body.append(byte)
        }
        return (http, body)
    }

    func begin() async throws -> Code {
        let (http, data) = try await request("v1/device/code", method: "POST",
            payload: ["name": "The Progress Bar · macOS", "role": "reader"])
        guard http.statusCode == 200 else { throw FeedError.unavailable }
        var code = try JSONDecoder().decode(Code.self, from: data)
        let verification = try Service.base(code.verificationUri)
        try check(verification.scheme == url.scheme && verification.host == url.host && verification.port == url.port)
        try check((1...60).contains(code.interval) && (1...3600).contains(code.expiresIn) &&
                  (1...64).contains(code.userCode.count) && (1...1024).contains(code.deviceCode.count))
        code.issuer = url
        return code
    }

    func wait(_ code: Code) async throws -> Grant {
        try check(code.issuer == url)
        while Date().timeIntervalSince(code.received) + Double(code.interval) < Double(code.expiresIn) {
            try await Task.sleep(for: .seconds(code.interval))
            let (http, data) = try await request("v1/device/token", method: "POST",
                                                payload: ["deviceCode": code.deviceCode])
            if http.statusCode == 202 { continue }
            guard http.statusCode == 200 else { throw FeedError.expired }
            let grant = try JSONDecoder().decode(Grant.self, from: data)
            try check((1...128).contains(grant.ownerId.count) && (1...128).contains(grant.deviceId.count) &&
                      (1...4096).contains(grant.token.utf8.count) && grant.token.utf8.allSatisfy { (33...126).contains($0) })
            return grant
        }
        throw FeedError.expired
    }

    func revoke(_ token: String) async -> Bool {
        guard let (http, _) = try? await request("v1/device", method: "DELETE", token: token) else { return false }
        return [204, 401, 403].contains(http.statusCode)
    }

    func read(source: Source, token: String, previous: Snapshot?) async throws -> Snapshot {
        let (http, data) = try await request("v1/snapshot", token: token, etag: previous?.etag,
                                             limit: 32 * 1024 * 1024)
        switch http.statusCode {
        case 401, 403: throw FeedError.denied
        case 304:
            guard let previous, previous.etag != nil else { throw FeedError.invalid }
            return previous
        case 200: break
        default: throw FeedError.unavailable
        }
        let now = Date().timeIntervalSince1970
        let date = DateFormatter()
        date.locale = Locale(identifier: "en_US_POSIX")
        date.timeZone = TimeZone(secondsFromGMT: 0)
        date.dateFormat = "EEE, dd MMM yyyy HH:mm:ss zzz"
        let serverTime = http.value(forHTTPHeaderField: "Date").flatMap(date.date(from:))?.timeIntervalSince1970
        var snapshot = try Snapshot.parse(data, source: source, now: now, offset: (serverTime ?? now) - now)
        snapshot.etag = http.value(forHTTPHeaderField: "ETag")
        return snapshot
    }
}
