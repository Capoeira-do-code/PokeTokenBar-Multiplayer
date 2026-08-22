import Foundation
import Darwin

/// Cross-platform trusted-device discovery record. The multicast payload is
/// deliberately only discovery: authorization is still the signed identity
/// challenge performed by `SyncDriver`.
public struct PTBDiscoveredPeer: Sendable, Equatable {
    public var deviceID: UUID
    public var displayName: String
    public var platform: PortablePlatform
    public var host: String
    public var port: UInt16
    public var profileFingerprint: String
    public var sessionID: UUID
    public var hostPublicKey: Data
    public var sessionNonce: Data
    public var lastSeen: Date
}

public final class PTBLocalDiscovery: @unchecked Sendable {
    public static let multicastAddress = "224.0.0.251"
    public static let multicastPort: UInt16 = 5353
    private static let prefix = Data("PTBDISC1".utf8)

    private let deviceID: UUID
    private let displayName: () -> String
    private let platform: PortablePlatform
    private let fingerprint: String
    private let lock = NSLock()
    private let queue = DispatchQueue(label: "poketokenbar.local-discovery",
                                      qos: .utility, attributes: .concurrent)
    private var socketFD: Int32 = -1
    private var stopped = true
    private var endpoint: (port: UInt16, sessionID: UUID, publicKey: Data, nonce: Data)
    private var peers: [UUID: PTBDiscoveredPeer] = [:]

    public static func profileFingerprint(_ profileID: UUID) -> String {
        String(StableHash.taggedHex(
            "ptb.profile-fingerprint.v1",
            .object(["profileId": .string(profileID.ptbString)])).prefix(16))
    }

    public init(deviceID: UUID, displayName: @escaping () -> String,
                platform: PortablePlatform, profileID: UUID, port: UInt16,
                sessionID: UUID, hostPublicKey: Data, sessionNonce: Data) {
        self.deviceID = deviceID
        self.displayName = displayName
        self.platform = platform
        fingerprint = Self.profileFingerprint(profileID)
        endpoint = (port, sessionID, hostPublicKey, sessionNonce)
    }

    @discardableResult
    public func start() -> Bool {
        lock.lock()
        if !stopped { lock.unlock(); return true }
        let fd = Darwin.socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard fd >= 0 else { lock.unlock(); return false }
        var yes: Int32 = 1
        _ = setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout.size(ofValue: yes)))
        _ = setsockopt(fd, SOL_SOCKET, SO_REUSEPORT, &yes, socklen_t(MemoryLayout.size(ofValue: yes)))
        var address = sockaddr_in()
        address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = Self.multicastPort.bigEndian
        address.sin_addr = in_addr(s_addr: INADDR_ANY)
        let bound = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bound == 0 else { Darwin.close(fd); lock.unlock(); return false }
        var membership = ip_mreq(
            imr_multiaddr: in_addr(s_addr: inet_addr(Self.multicastAddress)),
            imr_interface: in_addr(s_addr: INADDR_ANY))
        guard setsockopt(fd, IPPROTO_IP, IP_ADD_MEMBERSHIP, &membership,
                         socklen_t(MemoryLayout<ip_mreq>.size)) == 0 else {
            Darwin.close(fd); lock.unlock(); return false
        }
        var timeout = timeval(tv_sec: 1, tv_usec: 0)
        _ = setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout,
                       socklen_t(MemoryLayout<timeval>.size))
        socketFD = fd
        stopped = false
        lock.unlock()
        queue.async { [weak self] in self?.receiveLoop() }
        queue.async { [weak self] in self?.announceLoop() }
        return true
    }

    public func stop() {
        lock.lock()
        stopped = true
        let fd = socketFD
        socketFD = -1
        lock.unlock()
        if fd >= 0 { Darwin.close(fd) }
    }

    public func update(port: UInt16, sessionID: UUID,
                       hostPublicKey: Data, sessionNonce: Data) {
        lock.lock()
        endpoint = (port, sessionID, hostPublicKey, sessionNonce)
        lock.unlock()
    }

    public func visible(trustedDeviceIDs: Set<UUID>) -> [PTBDiscoveredPeer] {
        lock.lock()
        let cutoff = Date().addingTimeInterval(-90)
        peers = peers.filter { $0.value.lastSeen >= cutoff }
        let result = peers.values.filter { trustedDeviceIDs.contains($0.deviceID) }
            .sorted { $0.displayName.localizedCaseInsensitiveCompare($1.displayName) == .orderedAscending }
        lock.unlock()
        return result
    }

    private func payload() -> Data {
        lock.lock(); let endpoint = endpoint; lock.unlock()
        let root = CanonicalValue.object([
            "deviceId": .string(deviceID.ptbString),
            "displayName": .string(displayName()),
            "platform": .string(platform.rawValue),
            "port": .int(Int(endpoint.port)),
            "fingerprint": .string(fingerprint),
            "service": .string("_poketokenbar._tcp"),
            "sessionId": .string(endpoint.sessionID.ptbString),
            "hostPublicKeyHex": .string(endpoint.publicKey.ptbHex),
            "sessionNonceHex": .string(endpoint.nonce.ptbHex),
        ])
        return Self.prefix + CanonicalJSON.encode(root)
    }

    private func announceLoop() {
        while true {
            lock.lock(); let fd = socketFD; let done = stopped; lock.unlock()
            if done || fd < 0 { return }
            var address = sockaddr_in()
            address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
            address.sin_family = sa_family_t(AF_INET)
            address.sin_port = Self.multicastPort.bigEndian
            address.sin_addr = in_addr(s_addr: inet_addr(Self.multicastAddress))
            let data = payload()
            data.withUnsafeBytes { bytes in
                withUnsafePointer(to: &address) {
                    $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                        _ = sendto(fd, bytes.baseAddress, data.count, 0, $0,
                                   socklen_t(MemoryLayout<sockaddr_in>.size))
                    }
                }
            }
            for _ in 0..<100 {
                lock.lock(); let done = stopped; lock.unlock()
                if done { return }
                Thread.sleep(forTimeInterval: 0.1)
            }
        }
    }

    private func receiveLoop() {
        var bytes = [UInt8](repeating: 0, count: 4096)
        while true {
            lock.lock(); let fd = socketFD; let done = stopped; lock.unlock()
            if done || fd < 0 { return }
            var source = sockaddr_in()
            var length = socklen_t(MemoryLayout<sockaddr_in>.size)
            let count = withUnsafeMutablePointer(to: &source) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                    recvfrom(fd, &bytes, bytes.count, 0, $0, &length)
                }
            }
            guard count > Self.prefix.count else { continue }
            let packet = Data(bytes.prefix(Int(count)))
            guard packet.starts(with: Self.prefix),
                  let root = try? CanonicalJSON.parse(packet.dropFirst(Self.prefix.count)),
                  root.str("fingerprint") == fingerprint,
                  let peerID = root.uuidOrNil("deviceId"), peerID != deviceID,
                  let sessionID = root.uuidOrNil("sessionId"),
                  let publicKey = Data(ptbHex: root.str("hostPublicKeyHex")),
                  let nonce = Data(ptbHex: root.str("sessionNonceHex")),
                  publicKey.count == PTBCrypto.keyBytes, nonce.count == PTBCrypto.keyBytes,
                  let peerPlatform = PortablePlatform(rawValue: root.str("platform")),
                  (1...65_535).contains(root.int("port")) else { continue }
            var hostBuffer = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
            var sourceAddress = source.sin_addr
            guard inet_ntop(AF_INET, &sourceAddress, &hostBuffer,
                            socklen_t(hostBuffer.count)) != nil else { continue }
            let peer = PTBDiscoveredPeer(
                deviceID: peerID, displayName: root.str("displayName"),
                platform: peerPlatform,
                host: String(decoding: hostBuffer.prefix { $0 != 0 }
                    .map { UInt8(bitPattern: $0) }, as: UTF8.self),
                port: UInt16(root.int("port")), profileFingerprint: fingerprint,
                sessionID: sessionID, hostPublicKey: publicKey,
                sessionNonce: nonce, lastSeen: Date())
            lock.lock(); peers[peerID] = peer; lock.unlock()
        }
    }
}
