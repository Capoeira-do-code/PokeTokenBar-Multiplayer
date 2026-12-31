import SwiftUI
import PokeTokenBarKit

/// The preview belongs to the controller. Reopening Devices always takes the
/// user back to their pending decision even if the popover was dismissed.
@MainActor
struct SyncSettingsView: View {
    @Environment(CompanionStore.self) private var companion
    @Environment(MultiplayerStore.self) private var multiplayer
    @Environment(MacSyncController.self) private var sync
    @Environment(MacTradeController.self) private var trade
    @Environment(PopoverNavigation.self) private var nav

    @State private var trainerName = ""
    @State private var peerNames: [UUID: String] = [:]
    @State private var confirmation: SyncPreview?
    @State private var revoking: UUID?
    @State private var editError: String?
    private var l: L { companion.l }
    private var busy: Bool { sync.isActive || trade.isActive }

    var body: some View {
        @Bindable var sync = sync
        VStack(alignment: .leading, spacing: 12) {
            if let error = editError ?? sync.errorMessage ?? multiplayer.errorMessage {
                Label(error, systemImage: "exclamationmark.triangle.fill")
                    .font(.callout).foregroundStyle(.red).textSelection(.enabled)
            }
            if sync.committed {
                Label(l.session("Changes saved on this device", "Cambios guardados en este dispositivo"),
                      systemImage: "checkmark.icloud.fill").foregroundStyle(.green)
            }
            if sync.isActive, let preview = sync.preview, !sync.committed {
                review(preview)
            } else if trade.isActive {
                Label(l.sessionBusy, systemImage: "lock")
            } else if !sync.committed || !sync.isActive {
                SessionControls(kind: .sync, active: sync.isActive, invite: sync.inviteCode,
                                hostLAN: sync.hostLAN, hostInternet: sync.hostInternet,
                                join: sync.join, cancel: sync.cancel)
                if !sync.isActive {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(l.session("Both devices need the same save. Use a LAN code for the first pairing.",
                                       "Usa la misma partida en ambos equipos. Vincúlalos primero con un código LAN."))
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        Button(l.transferSectionTitle) { nav.openSettings(.saves) }
                            .buttonStyle(.link)
                    }.font(.caption).padding(.horizontal, 4)
                }
            }
            InsetSection(title: l.session("Paired devices", "Dispositivos vinculados"), symbol: "laptopcomputer.and.iphone") {
                let others = multiplayer.deviceRecords.filter { $0.deviceID != multiplayer.identity.deviceID }
                if others.isEmpty {
                    Label(l.session("No other devices yet.", "Ningún dispositivo vinculado"), systemImage: "display.2")
                        .font(.callout).foregroundStyle(.secondary)
                        .padding(.horizontal, 12).padding(.vertical, 9)
                    InsetDivider()
                }
                ForEach(others, id: \.deviceID) { device in
                    deviceRow(device).disabled(busy)
                        .padding(.horizontal, 12).padding(.vertical, 8)
                    InsetDivider()
                }
                SettingsToggle(title: l.session("Auto-sync on LAN", "Sincronización automática en LAN"),
                               isOn: $sync.autoLocalSync)
            }
            Text(l.session("Only trusted devices can sync automatically. Conflicts require review.",
                           "Solo se automatiza entre equipos de confianza. Si hay conflictos, tendrás que revisarlos."))
                .font(.caption).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 4)
            InsetSection(title: l.session("Trainer", "Entrenador")) {
                identity.padding(.horizontal, 12).padding(.vertical, 9)
            }
        }
        .onAppear { trainerName = multiplayer.displayName }
        .onChange(of: sync.preview) { confirmation = nil }
        .onChange(of: sync.isActive) { confirmation = nil }
    }

    private func review(_ preview: SyncPreview) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Label(l.session("Review changes", "Revisar cambios"), systemImage: "list.bullet.clipboard")
                .font(.headline)
            Text(sync.peerName).font(.callout).foregroundStyle(.secondary)
            Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 5) {
                GridRow {
                    Text(l.session("Events in / out", "Eventos recibidos / enviados"))
                    Text("\(preview.incomingEventCount) / \(preview.outgoingEventCount)")
                }
                GridRow {
                    Text(l.session("Progress / recovery XP", "Progreso / XP recuperada"))
                    Text("\(TokenFormatter.compact(preview.progressionGained)) / \(TokenFormatter.compact(preview.recoveryXP))")
                }
                GridRow {
                    Text("Pokémon")
                    Text("+\(preview.pokemonGained) / −\(preview.pokemonRemoved)")
                }
                GridRow {
                    Text(l.trade)
                    Text("+\(preview.tradesGained)")
                }
                GridRow {
                    Text(l.gameBalance)
                    Text(TokenFormatter.grouped(preview.currencyDelta))
                }
            }.font(.callout.monospacedDigit())
            ForEach(Array(preview.notes.enumerated()), id: \.offset) { _, note in
                Text(note.message).font(.caption).foregroundStyle(.secondary)
            }
            if sync.awaitingApproval {
                if confirmation == preview {
                    Text(l.session("Both saves changed. Approve to keep the combined save, or cancel to keep each device unchanged.",
                                   "Ambas partidas han cambiado. Confirma para conservar la partida combinada o cancela para dejar cada dispositivo como está."))
                        .font(.callout).foregroundStyle(.orange)
                }
                HStack {
                    Button(l.cancel, action: sync.cancel)
                    Spacer(minLength: 3)
                    Button(confirmation == preview ? l.session("Keep combined save", "Conservar partida combinada")
                           : l.session("Approve", "Aprobar")) {
                        if !preview.isTrivial && confirmation != preview { confirmation = preview }
                        else { sync.approve() }
                    }.buttonStyle(.borderedProminent)
                }.controlSize(.small)
            } else if sync.selfApproved {
                Label(sync.peerApproved ? l.session("Saving…", "Guardando…")
                      : l.session("Approve on the other device", "Aprueba en el otro dispositivo"), systemImage: "hourglass")
                if !sync.peerApproved { Button(l.cancel, action: sync.cancel) }
            }
        }
    }

    private var identity: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                TextField(l.session("Trainer name", "Nombre"), text: $trainerName)
                    .textFieldStyle(.roundedBorder)
                    .accessibilityLabel(l.session("Trainer name", "Nombre de entrenador"))
                    .onSubmit(saveTrainerName)
                Button(l.session("Save", "Guardar"), action: saveTrainerName)
                    .disabled(!canSaveTrainerName)
            }
            DisclosureGroup(l.session("Trainer & profile IDs", "ID del entrenador y de la partida")) {
                idRow(l.session("Trainer", "Entrenador"), multiplayer.identity.trainerID)
                idRow(l.session("Profile", "Partida"), multiplayer.identity.profileID)
            }.font(.callout)
        }
    }

    private var canSaveTrainerName: Bool {
        !busy && trainerName != multiplayer.displayName
            && !trainerName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func saveTrainerName() {
        guard canSaveTrainerName else { return }
        perform {
            try multiplayer.renameThisDevice(trainerName)
            trainerName = multiplayer.displayName
        }
    }

    private func idRow(_ title: String, _ id: UUID) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(title)
                Spacer()
                CopyButton(value: id.uuidString).controlSize(.small)
            }
            Text(id.uuidString).font(.caption.monospaced()).textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func deviceRow(_ device: PortableDeviceRecord) -> some View {
        let id = device.deviceID
        let reachable = sync.reachableTrustedPeers.contains { $0.deviceID == id }
        let name = Binding(get: { peerNames[id] ?? device.displayName }, set: { peerNames[id] = $0 })
        return VStack(alignment: .leading, spacing: 7) {
            HStack {
                Circle().fill(reachable && !device.revoked ? Color.green : .secondary).frame(width: 7, height: 7)
                Text(device.displayName).lineLimit(1).fontWeight(.medium)
                Spacer()
                Text(device.revoked ? l.session("Revoked", "Revocado")
                     : reachable ? l.session("Available", "Disponible")
                     : device.trustedLocal ? l.session("Paired", "Vinculado") : l.session("Known", "Conocido"))
                    .font(.caption).foregroundStyle(.secondary)
            }
            if !device.revoked {
                if revoking == id {
                    HStack {
                        Spacer(minLength: 0)
                        Button(l.cancel) { revoking = nil }
                        Button(l.session("Confirm revoke", "Confirmar revocación"), role: .destructive) {
                            perform { try multiplayer.revoke(id) }
                            revoking = nil
                        }
                    }
                } else {
                    HStack {
                        Button(l.session("Sync", "Sincronizar")) { sync.syncTrusted(deviceID: id) }
                            .disabled(!reachable || !device.trustedLocal)
                        Spacer()
                        Button(l.session("Revoke", "Revocar")) { revoking = id }
                    }
                }
                HStack {
                    TextField(l.session("Nickname", "Alias"), text: name).textFieldStyle(.roundedBorder)
                        .accessibilityLabel(l.session("Nickname for \(device.displayName)", "Alias de \(device.displayName)"))
                        .onSubmit { renamePeer(id, name: name.wrappedValue, original: device.displayName) }
                    Button(l.session("Rename", "Renombrar")) {
                        renamePeer(id, name: name.wrappedValue, original: device.displayName)
                    }.disabled(name.wrappedValue == device.displayName)
                }
            }
        }.controlSize(.small)
    }

    private func renamePeer(_ id: UUID, name: String, original: String) {
        guard !busy, name != original else { return }
        perform {
            try multiplayer.renamePeer(id, to: name)
            peerNames[id] = nil
        }
    }

    private func perform(_ action: () throws -> Void) {
        do { try action(); editError = nil }
        catch { editError = error.localizedDescription }
    }
}
