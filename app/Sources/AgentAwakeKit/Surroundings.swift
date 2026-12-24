import AppKit
import CoreGraphics
import IOKit
import IOKit.ps
import Network

/// What the app asks macOS about the user and the Mac.
@MainActor
enum Surroundings {
    /// Seconds since the last key press, click or mouse move. Needs no permission: it tells when, not what.
    static var idleTime: TimeInterval {
        CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
    }

    /// Percent, and whether the Mac runs on it. Nil without a battery.
    static var battery: (percent: Int, inUse: Bool)? {
        guard let info = IOPSCopyPowerSourcesInfo()?.takeRetainedValue(),
            let list = IOPSCopyPowerSourcesList(info)?.takeRetainedValue() as? [CFTypeRef]
        else { return nil }
        for source in list {
            guard let about = IOPSGetPowerSourceDescription(info, source)?.takeUnretainedValue() as? [String: Any],
                about[kIOPSTypeKey] as? String == kIOPSInternalBatteryType, let now = about[kIOPSCurrentCapacityKey] as? Int,
                let full = about[kIOPSMaxCapacityKey] as? Int, full > 0
            else { continue }
            return (now * 100 / full, about[kIOPSPowerSourceStateKey] as? String == kIOPSBatteryPowerValue)
        }
        return nil
    }

    /// How things were when the user left.
    @MainActor
    struct Moment {
        private let battery = Surroundings.battery
        private let clock = ContinuousClock.now, awake = SuspendingClock.now

        /// The one clock goes on while the Mac sleeps, the other does not.
        var sleptSince: Int {
            let slept = clock.duration(to: .now) - awake.duration(to: .now)
            return max(0, Int(slept.components.seconds))
        }

        var batteryUsed: Int? {
            guard let battery, let now = Surroundings.battery, now.inUse else { return nil }
            return max(0, battery.percent - now.percent)
        }
    }

    /// The app whose window a process belongs to: the nearest one above it with a place in the Dock.
    static func app(of process: Int) -> NSRunningApplication? {
        var pid = pid_t(process)
        for _ in 0..<20 where pid > 1 {
            if let app = NSRunningApplication(processIdentifier: pid), app.activationPolicy == .regular { return app }
            var info = proc_bsdinfo()
            let size = Int32(MemoryLayout<proc_bsdinfo>.size)
            // Not PROC_PIDTBSDINFO of a process of another user, such as `login` in Terminal: the short one is allowed.
            if proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, size) == size {
                pid = pid_t(info.pbi_ppid)
            } else {
                var short = proc_bsdshortinfo()
                let size = Int32(MemoryLayout<proc_bsdshortinfo>.size)
                guard proc_pidinfo(pid, PROC_PIDT_SHORTBSDINFO, 0, &short, size) == size else { return nil }
                pid = pid_t(short.pbsi_ppid)
            }
        }
        return nil
    }
}

/// Calls back when the lid is closed, with whether the Mac will go to sleep for it.
@MainActor
final class LidWatch {
    private var port: IONotificationPortRef?
    private var notification: io_object_t = 0
    private var closed = false
    private let whenClosed: (Bool) -> Void

    init?(_ whenClosed: @escaping (Bool) -> Void) {
        self.whenClosed = whenClosed
        let root = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("IOPMrootDomain"))
        guard root != 0, let port = IONotificationPortCreate(kIOMainPortDefault) else { return nil }
        defer { IOObjectRelease(root) }
        self.port = port
        IONotificationPortSetDispatchQueue(port, .main)
        let me = Unmanaged.passUnretained(self).toOpaque()  // lives as long as the app
        IOServiceAddInterestNotification(
            port, root, kIOGeneralInterest,
            { me, _, message, argument in
                guard message == LidWatch.lidChanged, let me else { return }
                let bits = Int(bitPattern: argument)
                MainActor.assumeIsolated { Unmanaged<LidWatch>.fromOpaque(me).takeUnretainedValue().changed(bits) }
            }, me, &notification)
    }

    /// kIOPMMessageClamshellStateChange, a macro Swift cannot read: iokit_family_msg(sub_iokit_powermanagement, 0x100).
    private static let lidChanged: UInt32 = 0xE003_4100

    /// Bit 0: the lid is closed. Bit 1: closing it puts the Mac to sleep.
    private func changed(_ bits: Int) {
        let now = bits & 1 != 0
        defer { closed = now }
        if now && !closed { whenClosed(bits & 2 != 0) }
    }
}

/// Whether the services of the working agents can be reached.
@MainActor
final class Connection {
    /// Any answer will do, so nothing is sent but the request itself: no account, no cookies.
    private static let services = [
        "claude": URL(string: "https://api.anthropic.com/")!, "codex": URL(string: "https://chatgpt.com/")!,
        "gemini": URL(string: "https://generativelanguage.googleapis.com/")!,
    ]
    private static let every: TimeInterval = 60
    private static let again: TimeInterval = 20  // after a failure

    private let monitor = NWPathMonitor()
    private var hasNetwork = true
    private var failing = Failing()
    private var asked: [String: Date] = [:]
    private var last = Date()
    private let session: URLSession = {
        let settings = URLSessionConfiguration.ephemeral
        settings.timeoutIntervalForRequest = 10
        settings.httpShouldSetCookies = false
        settings.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration: settings)
    }()

    init() {
        monitor.pathUpdateHandler = { [weak self] path in
            MainActor.assumeIsolated { self?.hasNetwork = path.status == .satisfied }
        }
        monitor.start(queue: .main)
    }

    /// Without `asking` only a missing network counts, which macOS tells without any request.
    func offline(_ agents: Set<String>, asking: Bool, now: Date) -> Set<String> {
        if abs(now.timeIntervalSince(last)) > 30 { failing.forget() }  // the Mac slept
        last = now
        failing.keep(agents)
        for agent in agents {
            if !hasNetwork {
                failing.note(agent, answered: false, now: now)
            } else if asking, let service = Self.services[agent] {
                ask(agent, service, now)
            } else {
                failing.note(agent, answered: true, now: now)
            }
        }
        return failing.offline(now: now)
    }

    private func ask(_ agent: String, _ service: URL, _ now: Date) {
        let pause = failing.isFailing(agent) ? Self.again : Self.every
        if let before = asked[agent], abs(now.timeIntervalSince(before)) < pause { return }
        asked[agent] = now
        var request = URLRequest(url: service)
        request.httpMethod = "HEAD"
        Task {
            let answer = try? await session.data(for: request)
            let ended = Date()
            guard ended.timeIntervalSince(now) < 30 else { return }  // the Mac slept meanwhile: says nothing
            failing.note(agent, answered: answer != nil, now: ended)
        }
    }
}

/// The user's own shortcuts from the Shortcuts app.
enum Automations {
    private static let program = URL(fileURLWithPath: "/usr/bin/shortcuts")

    static func names() -> [String] {
        let process = Process(), output = Pipe()
        (process.executableURL, process.arguments) = (program, ["list"])
        (process.standardOutput, process.standardError) = (output, FileHandle.nullDevice)
        guard (try? process.run()) != nil else { return [] }
        let text = String(decoding: (try? output.fileHandleForReading.readToEnd()) ?? Data(), as: UTF8.self)
        process.waitUntilExit()
        return text.split(separator: "\n").map(String.init).sorted()
    }

    static func run(_ name: String) {
        let process = Process()
        (process.executableURL, process.arguments) = (program, ["run", name])
        (process.standardOutput, process.standardError) = (FileHandle.nullDevice, FileHandle.nullDevice)
        process.standardInput = FileHandle.nullDevice
        try? process.run()
    }
}
