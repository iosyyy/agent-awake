import Foundation

/// Asks GitHub for the number of the newest version. Installing it is up to the user: an app without an
/// Apple signature should not replace itself.
public enum Updates {
    public enum Answer: Equatable, Sendable {
        case newest(String)
        case nonePublished
        case noAnswer
    }

    public static let page = URL(string: "https://github.com/iosyyy/agent-awake/releases/latest")!
    private static let address = URL(string: "https://api.github.com/repos/iosyyy/agent-awake/releases/latest")!

    public static func ask() async -> Answer {
        let settings = URLSessionConfiguration.ephemeral  // no cookies, nothing kept
        settings.timeoutIntervalForRequest = 15
        settings.httpAdditionalHeaders = ["User-Agent": "agent-awake", "Accept": "application/vnd.github+json"]
        guard let (data, response) = try? await URLSession(configuration: settings).data(from: address) else {
            return .noAnswer
        }
        return read(data, status: (response as? HTTPURLResponse)?.statusCode ?? 0)
    }

    static func read(_ data: Data, status: Int) -> Answer {
        struct Release: Decodable { var tag_name: String }
        if status == 404 { return .nonePublished }
        guard status == 200, let release = try? JSONDecoder().decode(Release.self, from: data) else { return .noAnswer }
        let version = release.tag_name.hasPrefix("v") ? String(release.tag_name.dropFirst()) : release.tag_name
        return numbers(version) == nil ? .noAnswer : .newest(version)
    }

    /// Is `version` newer than `current`? Anything that is not numbers with dots is not.
    public static func isNewer(_ version: String?, than current: String) -> Bool {
        guard let new = version.flatMap(numbers), let old = numbers(current) else { return false }
        for i in 0..<max(new.count, old.count) {
            let (a, b) = (i < new.count ? new[i] : 0, i < old.count ? old[i] : 0)
            if a != b { return a > b }
        }
        return false
    }

    private static func numbers(_ version: String) -> [Int]? {
        let parts = version.split(separator: ".", omittingEmptySubsequences: false).map { Int($0) }
        return parts.contains(nil) || parts.count > 4 ? nil : parts.compactMap { $0 }
    }
}
