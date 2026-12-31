import Foundation
import PokeTokenBarKit

enum TransportChecks {
    static func run(_ check: Check) async throws {
        check.section("transport — LAN TCP and Quick Tunnel HTTP bridge")

        check.equal("LAN profile fingerprint matches Python",
                    PTBLocalDiscovery.profileFingerprint(UUID(
                        uuidString: "aaaaaaaa-0000-4000-8000-000000000001")!),
                    "8f8e71bb82ed2160")

        let listener = try PTBTCPListener()
        let port = try await listener.start()
        async let accepted = listener.accept()
        let client = try await PTBTCPConnection.connect(host: "127.0.0.1", port: port)
        let server = try await accepted
        try await client.send(Data("lan-client".utf8))
        check.equal("LAN client → host", try await server.receive(), Data("lan-client".utf8))
        try await server.send(Data("lan-host".utf8))
        check.equal("LAN host → client", try await client.receive(), Data("lan-host".utf8))
        client.close(); server.close(); listener.close()

        let httpHost = try PTBHTTPDuplexHost()
        let httpPort = try await httpHost.start()
        let publicURL = URL(string: "http://127.0.0.1:\(httpPort)")!
        let httpClient = try PTBHTTPDuplexClient(endpoint: httpHost.endpoint(publicURL: publicURL))
        try await httpClient.send(Data("http-client".utf8))
        check.equal("HTTP client → host", try await httpHost.connection.receive(),
                    Data("http-client".utf8))
        try await httpHost.connection.send(Data("http-host".utf8))
        check.equal("Readiness check leaves queued frames intact",
                    try await httpHost.readyEndpoint(publicURL: publicURL), httpClient.endpoint)
        check.equal("HTTP host → client", try await httpClient.receive(),
                    Data("http-host".utf8))
        httpClient.close(); httpHost.close()

        check.throwsError("remote endpoint cannot target an arbitrary intranet host") {
            _ = try PTBHTTPDuplexClient(endpoint: URL(
                string: "http://192.168.1.2/ptb-v1/abcdefghijklmnopqrstuvwxyz")!)
        }

        let managed = PTBCloudflaredManager.managedAsset
        check.expect("managed cloudflared uses a pinned SHA-256",
                     managed.sha256.count == 64 && managed.sha256.allSatisfy {
                         $0.isHexDigit
                     })
        check.equal("managed cloudflared download is the pinned official release",
                    managed.url.host, "github.com")
        check.expect("managed cloudflared lives in app-private Application Support",
                     PTBCloudflaredManager.managedExecutableURL.path.contains(
                        "/PokeTokenBar/bin/cloudflared-"))

        let temporary = FileManager.default.temporaryDirectory
            .appendingPathComponent("ptb-cloudflared-check-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: temporary, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: temporary) }
        let fake = temporary.appendingPathComponent("cloudflared")
        try Data("""
        #!/bin/sh
        if [ "$1" = "--version" ]; then
          echo "cloudflared version test"
          exit 0
        fi
        if [ "$3" = "http://127.0.0.1:0" ]; then
          echo "HTTP status: 429 Too Many Requests" >&2
          exit 1
        fi
        echo "Contacting https://api.trycloudflare.com/tunnel"
        echo "https://kit-check.trycloudflare.com"
        exec /bin/sleep 30
        """.utf8).write(to: fake, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: 0o755],
                                              ofItemAtPath: fake.path)
        let manager = PTBCloudflaredManager(executableOverride: fake)
        let tunnel = try await manager.start(localPort: httpPort, timeout: 3)
        check.equal("cloudflared URL is parsed from changing log layout", tunnel.host,
                    "kit-check.trycloudflare.com")
        check.expect("cloudflared child is owned while the tunnel is active", manager.isRunning)
        manager.stop()
        check.expect("cloudflared child is terminated on stop", !manager.isRunning)
        var throttled = false
        do {
            _ = try await manager.start(localPort: 0, timeout: 3)
        } catch PTBCloudflaredManager.ManagerError.rateLimited {
            throttled = true
        }
        check.expect("Cloudflare rate limit stops startup without publishing a code",
                     throttled && !manager.isRunning)
    }
}
