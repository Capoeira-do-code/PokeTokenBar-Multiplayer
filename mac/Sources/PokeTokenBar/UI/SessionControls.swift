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

@MainActor
struct CopyButton: View {
    @Environment(CompanionStore.self) private var companion
    let value: String
    var title: String? = nil
    @State private var copied = false

    var body: some View {
        let l = companion.l
        Button {
            NSPasteboard.general.clearContents()
            copied = NSPasteboard.general.setString(value, forType: .string)
        } label: {
            Label(copied ? l.session("Copied", "Copiado") : (title ?? l.session("Copy", "Copiar")),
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
@MainActor
struct InsetSection<Content: View>: View {
    @Environment(\.colorScheme) private var scheme
    let title: String?
    var symbol: String? = nil
    @ViewBuilder let content: () -> Content

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 10, style: .continuous)
        VStack(alignment: .leading, spacing: 6) {
            if let title {
                HStack(spacing: 6) {
                    if let symbol {
                        Image(systemName: symbol).foregroundStyle(Color.accentColor)
                            .accessibilityHidden(true)
                    }
                    Text(title)
                }
                    .font(.callout.weight(.semibold))
                    .padding(.horizontal, 4)
                    .accessibilityAddTraits(.isHeader)
            }
            VStack(alignment: .leading, spacing: 0) { content() }
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(scheme == .dark ? Color.primary.opacity(0.055) : Color(nsColor: .controlBackgroundColor),
                            in: shape)
                .overlay(shape
                    .strokeBorder(Color(nsColor: .separatorColor).opacity(0.75), lineWidth: 0.5)
                    .allowsHitTesting(false))
        }
    }
}

@MainActor
struct InsetDivider: View {
    var body: some View { Divider().padding(.horizontal, 12) }
}

/// Keep the switch on the trailing edge even when a label wraps.
@MainActor
struct SettingsToggle: View {
    let title: String
    var hint: String? = nil
    @Binding var isOn: Bool

    var body: some View {
        Toggle(isOn: $isOn) {
            VStack(alignment: .leading, spacing: 3) {
                Text(title)
                if let hint {
                    Text(hint).font(.caption).foregroundStyle(.secondary)
                }
            }
            .font(.body)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .toggleStyle(.switch).controlSize(.small)
        .padding(.horizontal, 12).padding(.vertical, 8)
        .frame(minHeight: 36)
    }
}

/// The controller owns published codes. Joining and hosting share validation
/// with device sync, but only the host needs to choose a network for a trade.
@MainActor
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
    @State private var internet = true
    @State private var input = ""
    @State private var problem: String?
    @State private var joining = false
    @State private var shared = false
    @FocusState private var codeFocused: Bool

    private var l: L { companion.l }
    private var compact: Bool { kind == .sync }
    private var code: String { input.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        Group {
            if active {
                waiting
            } else if compact {
                InsetSection(title: l.session("Sync your save", "Sincronizar partida")) {
                    hostOptions
                    InsetDivider()
                    joinOptions
                }
            } else {
                VStack(alignment: .leading, spacing: 16) {
                    joinTrade
                    Label(l.session("You’ll both see each other’s collections, items and balances. Nothing changes until you both confirm.",
                                    "Ambos veréis las colecciones, los objetos y los saldos. El intercambio solo se realiza si los dos confirmáis."),
                          systemImage: "lock")
                        .font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .onChange(of: active) { _, isActive in
            if !isActive {
                joining = false
                shared = false
            }
        }
    }

    private var joinTrade: some View {
        VStack(alignment: .leading, spacing: 16) {
            TradeHeading(symbol: "arrow.left.arrow.right", title: l.session("Trade by code", "Intercambio por código"),
                         detail: l.session("You only need one code. One person creates it and the other pastes it.",
                                           "Solo necesitáis un código. Uno lo crea y el otro lo pega."))
            InsetSection(title: nil) {
                joinOptions
                InsetDivider()
                VStack(alignment: .leading, spacing: 8) {
                    HStack(alignment: .center, spacing: 10) {
                        Text(l.session("No code yet?", "¿No tienes código?")).font(.headline)
                        Spacer(minLength: 0)
                        Picker(l.session("Connection", "Conexión"), selection: $internet) {
                            Label("Internet", systemImage: "globe").tag(true)
                            Label(l.session("Local only", "Solo red local"), systemImage: "wifi").tag(false)
                        }
                        .labelsHidden().pickerStyle(.menu).fixedSize()
                        Button(l.session("Generate code", "Generar código")) {
                            codeFocused = false
                            problem = nil
                            input = ""
                            if internet { hostInternet() } else { hostLAN() }
                        }
                        .buttonStyle(.borderedProminent)
                    }
                    Text(internet
                         ? l.session("Works across networks. The app installs cloudflared if needed.",
                                     "Funciona entre redes distintas. La app instala cloudflared si hace falta.")
                         : l.session("Only works on the same local network. Send the code privately.",
                                     "Solo funciona si compartís red wifi o router. Envía el código en privado."))
                        .font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(16)
            }
        }
    }

    private var hostOptions: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(l.session("Create session", "Crear sesión"))
                Spacer(minLength: 4)
                Button(action: hostLAN) { Label("LAN", systemImage: "wifi") }
                    .accessibilityLabel(l.session("Create LAN session", "Crear sesión en LAN"))
                Button(action: hostInternet) { Label("Internet", systemImage: "globe") }
                    .accessibilityLabel(l.session("Create Internet session", "Crear sesión por Internet"))
            }
            Text(l.session("Choose LAN on the same network. Hosting online installs cloudflared if needed.",
                           "Elige LAN si compartís red. Por Internet se instalará cloudflared si hace falta."))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 12).padding(.vertical, 9)
        .controlSize(.small)
    }

    private var joinOptions: some View {
        VStack(alignment: .leading, spacing: compact ? 6 : 9) {
            if compact {
                Text(l.session("Join with a code", "Unirse con código"))
            } else {
                Text(l.session("I have a code", "Tengo un código")).font(.headline)
            }
            HStack(spacing: 7) {
                TextField(compact ? "\(kind.prefix)-…" : l.session("Paste the full PTB1-… code", "Pega aquí el código completo PTB1-…"),
                          text: $input)
                    .font(.system(.body, design: .monospaced))
                    .textFieldStyle(.roundedBorder)
                    .frame(minWidth: 0, maxWidth: .infinity)
                    .focused($codeFocused)
                    .accessibilityLabel(l.session("Invitation code", "Código de invitación"))
                    .onSubmit { if !code.isEmpty { connect() } }
                    .onChange(of: input) { problem = nil }
                Button(l.session("Paste", "Pegar")) {
                    codeFocused = true
                    guard let text = NSPasteboard.general.string(forType: .string),
                          !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                        problem = l.session("No code on the clipboard.", "No hay ningún código en el portapapeles.")
                        return
                    }
                    problem = nil
                    input = text.trimmingCharacters(in: .whitespacesAndNewlines)
                }
                Button(compact ? l.session("Connect", "Conectar") : l.session("Join", "Unirme"), action: connect)
                    .buttonStyle(.borderedProminent).disabled(code.isEmpty)
            }
            if let problem {
                Text(problem).font(.caption).foregroundStyle(.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(.horizontal, compact ? 12 : 16).padding(.vertical, compact ? 10 : 16)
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
            problem = compact
                ? l.session("This action requires a \(kind.prefix) code.", "Aquí necesitas un código \(kind.prefix).")
                : l.session("That code is for device sync. Ask for a PTB1 trade code.",
                            "Ese código es de sincronización. Pide un código de intercambio PTB1.")
        } catch SessionInput.Problem.differentProfile {
            problem = l.session("Different saves. Transfer the same save to both devices in Settings → Saves first.",
                                "Son partidas distintas. Usa Ajustes → Partidas para transferir la misma partida a ambos dispositivos.")
        } catch {
            problem = l.session("Check that you pasted the full \(kind.prefix) code.",
                                "Comprueba que has pegado el código \(kind.prefix) completo.")
        }
        if problem != nil { codeFocused = true }
    }

    @ViewBuilder private var waiting: some View {
        if !joining, !invite.isEmpty, let payload = try? InviteCode.decode(invite) {
            if kind == .trade {
                SharedTradeCode(code: invite, expiry: payload.expiresAt, cancel: cancel)
                    .onAppear { shared = true }
            } else {
                syncCode(expiry: payload.expiresAt)
            }
        } else if !compact && !joining && !shared {
            VStack(alignment: .leading, spacing: 20) {
                TradeHeading(symbol: internet ? "globe" : "wifi",
                             title: l.session("Generating code…", "Generando código…"),
                             detail: internet
                             ? l.session("We’re checking the connection before you share it. The first time may take a little longer.",
                                         "Estamos comprobando la conexión antes de que compartas el código. La primera vez puede tardar un poco más.")
                             : l.session("Preparing your local connection.", "Preparando la conexión local."))
                ProgressView().progressViewStyle(.linear)
                HStack {
                    Spacer()
                    Button(l.cancel, action: cancel)
                }
            }
        } else {
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text(l.session("Connecting…", "Conectando…"))
                Spacer()
                Button(l.cancel, action: cancel)
            }
        }
    }

    @ViewBuilder private func syncCode(expiry: Date) -> some View {
        InsetSection(title: l.session("One-time code", "Código de un solo uso")) {
            VStack(alignment: .leading, spacing: 8) {
                Text(invite).font(.system(.caption, design: .monospaced)).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                HStack {
                    Button(l.cancel, action: cancel)
                    Spacer(minLength: 0)
                    Text(l.session("Expires in", "Caduca en")) + Text(" ") + Text(expiry, style: .timer)
                    CopyButton(value: invite).buttonStyle(.borderedProminent)
                }.font(.callout.monospacedDigit())
            }
            .padding(12)
            .controlSize(.small)
        }
        Text(l.session("Share privately. Keep this session open while the other person connects.",
                       "Compártelo en privado. Mantén la sesión abierta hasta que se conecte la otra persona."))
            .font(.callout).foregroundStyle(.secondary)
    }
}
