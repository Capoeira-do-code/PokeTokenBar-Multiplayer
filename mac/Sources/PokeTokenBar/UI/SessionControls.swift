import AppKit
import SwiftUI
import PokeTokenBarKit

extension L {
    // Multiplayer previously shipped only in English. Use that fallback for
    // sessions while respecting the app language, independent of OS locale.
    func session(_ english: String, _ spanish: String) -> String {
        lang == .es ? spanish : english
    }
}

enum SessionInput {
    static func tokens(_ text: String, available: Int) -> Int? {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard value.utf8.allSatisfy({ (48...57).contains($0) }),
              let amount = Int(value), amount <= available else { return nil }
        return amount
    }

    enum Problem: Error { case invalid, expired, wrongKind, differentProfile }

    static func validate(_ code: String, for kind: InviteCode.Kind, profileID: UUID,
                         now: Date = Date()) throws {
        guard code.utf8.count <= 1024, let invite = try? InviteCode.decode(code),
              invite.protocolVersion == InviteCode.protocolVersion else { throw Problem.invalid }
        guard invite.kind == kind else { throw Problem.wrongKind }
        guard !invite.isExpired(now: now) else { throw Problem.expired }
        if kind == .sync, invite.profileID != profileID { throw Problem.differentProfile }
    }
}

struct CopyButton: View {
    @Environment(CompanionStore.self) private var companion
    let value: String
    @State private var copied = false

    var body: some View {
        let l = companion.l
        Button {
            NSPasteboard.general.clearContents()
            copied = NSPasteboard.general.setString(value, forType: .string)
        } label: {
            Label(copied ? l.session("Copied", "Copiado") : l.session("Copy", "Copiar"),
                  systemImage: copied ? "checkmark" : "doc.on.doc")
        }
        .task(id: copied) {
            guard copied else { return }
            try? await Task.sleep(for: .seconds(2))
            if !Task.isCancelled { copied = false }
        }
        .onChange(of: value) { copied = false }
    }
}

/// Matches the inset groups used by Settings. Wrapping a Form in the
/// popover's own ScrollView would give the session two vertical scrollers.
struct InsetSection<Content: View>: View {
    let title: String
    @ViewBuilder let content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.callout.weight(.semibold))
                .padding(.leading, 4)
                .accessibilityAddTraits(.isHeader)
            VStack(alignment: .leading, spacing: 0) { content() }
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 9))
                .overlay(RoundedRectangle(cornerRadius: 9)
                    .strokeBorder(Color(nsColor: .separatorColor).opacity(0.6), lineWidth: 0.5)
                    .allowsHitTesting(false))
        }
    }
}

/// One setup flow for both types of invitation. The controller owns the
/// published code, so dismissing the popover cannot destroy a hosted sync.
struct SessionControls: View {
    @Environment(CompanionStore.self) private var companion
    @Environment(MultiplayerStore.self) private var store
    let kind: InviteCode.Kind
    let active: Bool
    let invite: String
    let hostLAN: () -> Void
    let hostInternet: () -> Void
    let join: (String) -> Void
    let cancel: () -> Void
    @State private var input = ""
    @State private var problem: String?
    @State private var joining = false

    private var l: L { companion.l }
    private var compact: Bool { kind == .sync }
    private var code: String { input.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        Group {
            if active {
                waiting
            } else {
                InsetSection(title: compact ? l.session("Sync your save", "Sincronizar partida")
                               : l.session("Connect with a trainer", "Conectar con otro entrenador")) {
                    hostOptions
                    Divider()
                    joinOptions
                }
            }
        }
        .onChange(of: active) { _, isActive in
            if !isActive { joining = false }
        }
    }

    private var hostOptions: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(l.session("Create a session", "Crear una sesión"))
                Spacer(minLength: 4)
                Button(action: hostLAN) { Label("LAN", systemImage: "wifi") }
                Button(action: hostInternet) { Label("Internet", systemImage: "globe") }
            }
            Text(l.session("Use LAN on the same network. Internet hosting installs cloudflared if needed.",
                           "Usa LAN en la misma red. Por Internet se instalará cloudflared si hace falta."))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 12).padding(.vertical, 9)
        .controlSize(compact ? .small : .regular)
    }

    private var joinOptions: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(l.session("Join with a code", "Unirse con código"))
            HStack(spacing: 7) {
                TextField("\(kind.prefix)-…", text: $input)
                    .font(.system(.body, design: .monospaced))
                    .textFieldStyle(.roundedBorder)
                    .accessibilityLabel(l.session("Invitation code", "Código de invitación"))
                    .onSubmit(connect)
                    .onChange(of: input) { problem = nil }
                Button(l.session("Paste", "Pegar")) {
                    input = NSPasteboard.general.string(forType: .string) ?? ""
                }
                Button(l.session("Connect", "Conectar"), action: connect)
                    .buttonStyle(.borderedProminent).disabled(code.isEmpty)
            }
            if let problem {
                Text(problem).font(.callout).foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .controlSize(compact ? .small : .regular)
    }

    private func connect() {
        do {
            try SessionInput.validate(code, for: kind, profileID: store.identity.profileID)
            joining = true
            join(code)
            input = ""
        } catch SessionInput.Problem.expired {
            problem = l.session("Code expired. Ask for a new one.", "El código ha caducado. Pide uno nuevo.")
        } catch SessionInput.Problem.wrongKind {
            problem = l.session("This action requires a \(kind.prefix) code.", "Aquí necesitas un código \(kind.prefix).")
        } catch SessionInput.Problem.differentProfile {
            problem = l.session("Different saves. Transfer the same save to both devices in Settings → Saves first.",
                                "Son partidas distintas. Usa Ajustes → Partidas para transferir la misma partida a ambos dispositivos.")
        } catch {
            problem = l.session("Check that you pasted the full code.", "Comprueba que has pegado el código completo.")
        }
    }

    @ViewBuilder private var waiting: some View {
        if !joining, !invite.isEmpty, let payload = try? InviteCode.decode(invite) {
            InsetSection(title: l.session("One-time code", "Código de un solo uso")) {
                VStack(alignment: .leading, spacing: 8) {
                    Text(invite).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack {
                        Button(l.cancel, action: cancel)
                        Spacer(minLength: 0)
                        Text(l.session("Expires in", "Caduca en")) + Text(" ") + Text(payload.expiresAt, style: .timer)
                        CopyButton(value: invite).buttonStyle(.borderedProminent)
                    }.font(.callout.monospacedDigit())
                }
                .padding(12)
                .controlSize(compact ? .small : .regular)
            }
            Text(l.session("Share privately. Keep this session open while the other person connects.",
                           "Compártelo en privado. Mantén la sesión abierta hasta que se conecte la otra persona."))
                .font(.callout).foregroundStyle(.secondary)
        } else {
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text(l.session("Connecting…", "Conectando…"))
                Spacer()
                Button(l.cancel, action: cancel)
            }
        }
    }
}
