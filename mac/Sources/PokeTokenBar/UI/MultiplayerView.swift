import AppKit
import SwiftUI
import PokeTokenBarKit

/// Compact product UI for the shared trade and synchronization engines.
/// Transport, crypto and persistence remain outside the view; this screen only
/// reflects the observable controllers and asks them to perform user actions.
struct MultiplayerView: View {
    enum Section: String, CaseIterable { case trade = "Trade", sync = "Devices & Sync" }

    @Environment(CompanionStore.self) private var companion
    @Environment(MultiplayerStore.self) private var multiplayer
    @Environment(MacTradeController.self) private var trade
    @Environment(MacSyncController.self) private var sync
    let onClose: () -> Void

    @State private var section: Section = .trade
    @State private var tradeCode = ""
    @State private var syncCode = ""
    @State private var search = ""
    @State private var tokenText = "0"
    @State private var selectedPokemon: Set<UUID> = []
    @State private var owned: [TradePokemon] = []
    @State private var deviceName = ""
    @State private var peerNames: [UUID: String] = [:]

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            Picker("", selection: $section) {
                ForEach(Section.allCases, id: \.self) { Text($0.rawValue).tag($0) }
            }
            .pickerStyle(.segmented)
            .labelsHidden()
            .padding(.horizontal, 14)
            .padding(.vertical, 10)

            ScrollView {
                Group {
                    if section == .trade { tradeContent }
                    else { syncContent }
                }
                .padding(.horizontal, 14)
                .padding(.bottom, 14)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .frame(height: 500)
        .task {
            reloadOwned()
            deviceName = multiplayer.displayName
            peerNames = Dictionary(uniqueKeysWithValues:
                multiplayer.deviceRecords.map { ($0.deviceID, $0.displayName) })
        }
        .onChange(of: trade.committed) { _, committed in if committed { reloadOwned() } }
    }

    private var header: some View {
        HStack(spacing: 6) {
            Button(action: onClose) {
                Label("Back", systemImage: "chevron.backward")
            }
            .buttonStyle(.plain)
            .foregroundStyle(Color.accentColor)
            .keyboardShortcut(.cancelAction)
            Spacer()
            Text("Multiplayer").font(.headline)
            Spacer()
            Image(systemName: "arrow.left.arrow.right").opacity(0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }

    // MARK: Trade

    private var tradeContent: some View {
        VStack(alignment: .leading, spacing: 12) {
            statusCard(title: "Secure Pokémon trade", status: trade.status,
                       error: trade.errorMessage)

            HStack {
                Button("Start on LAN") { trade.hostLAN() }
                Button("Start on Internet") { trade.hostInternet() }
                Button("Cancel") { trade.cancel() }.disabled(trade.status == "Idle")
            }
            .controlSize(.small)

            joinRow(code: $tradeCode, placeholder: "PTB1-…") {
                trade.join(code: tradeCode)
            }

            if !trade.inviteCode.isEmpty {
                inviteCard(code: trade.inviteCode, label: "One-time trade code")
            }

            if !trade.peerName.isEmpty {
                Divider()
                Text("Connected to \(trade.peerName) · \(trade.peerPlatform)")
                    .font(.subheadline.weight(.semibold))
                collectionPicker
                offerEditor
                offerSummary
                tradeActions
            }

            if !multiplayer.tradeHistory.isEmpty {
                Divider()
                DisclosureGroup("Trade History (\(multiplayer.tradeHistory.count))") {
                    ForEach(multiplayer.tradeHistory.sorted(by: { $0.committedAtMs > $1.committedAtMs }),
                            id: \.tradeID) { record in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(record.remoteDisplayName.isEmpty ? "Trainer" : record.remoteDisplayName)
                                .font(.caption.weight(.semibold))
                            Text("Sent \(record.pokemonSent.count) Pokémon + \(TokenFormatter.compact(record.tokensSent)); received \(record.pokemonReceived.count) + \(TokenFormatter.compact(record.tokensReceived))")
                                .font(.caption2).foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 3)
                    }
                }
                .font(.caption)
            }

            Text("Tokens are PokeTokenBar game currency only—not Claude, Codex, OpenAI or Anthropic credits.")
                .font(.caption2).foregroundStyle(.secondary)
        }
    }

    private var filteredOwned: [TradePokemon] {
        let needle = search.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return owned.filter { pokemon in
            guard !needle.isEmpty else { return true }
            return pokemonName(pokemon).lowercased().contains(needle)
                || "#\(pokemon.currentSpeciesID)".contains(needle)
                || (pokemon.nature?.lowercased().contains(needle) ?? false)
                || pokemon.rarity.rawValue.lowercased().contains(needle)
        }
    }

    private var collectionPicker: some View {
        VStack(alignment: .leading, spacing: 6) {
            TextField("Search your collection", text: $search)
                .textFieldStyle(.roundedBorder)
            LazyVStack(spacing: 4) {
                ForEach(filteredOwned) { pokemon in
                    let chosen = selectedPokemon.contains(pokemon.id)
                    Button {
                        if chosen { selectedPokemon.remove(pokemon.id) }
                        else { selectedPokemon.insert(pokemon.id) }
                    } label: {
                        HStack(spacing: 8) {
                            SpriteView(speciesID: pokemon.currentSpeciesID, size: 36,
                                       shiny: pokemon.isShiny)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(pokemonName(pokemon) + (pokemon.isShiny ? " ✨" : ""))
                                    .font(.caption.weight(.semibold))
                                Text("\(pokemon.nature ?? "—") · \(pokemon.rarity.rawValue) · final #\(pokemon.finalSpeciesID)")
                                    .font(.caption2).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Image(systemName: chosen ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(chosen ? Color.accentColor : .secondary)
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .padding(5)
                    .background(chosen ? Color.accentColor.opacity(0.10) : Color.secondary.opacity(0.06))
                    .clipShape(RoundedRectangle(cornerRadius: 7))
                    .disabled(trade.selfLocked)
                }
            }
        }
    }

    private var offerEditor: some View {
        HStack {
            Text("Game tokens")
            TextField("0", text: $tokenText)
                .textFieldStyle(.roundedBorder)
                .frame(width: 110)
                .multilineTextAlignment(.trailing)
            Spacer()
            Button("Update Offer") {
                trade.updateOffer(pokemon: Array(selectedPokemon),
                                  tokens: Int(tokenText.filter(\.isNumber)) ?? 0)
            }
            .disabled(trade.selfLocked)
        }
        .controlSize(.small)
    }

    private var offerSummary: some View {
        HStack(alignment: .top, spacing: 8) {
            offerCard(title: "YOU GIVE", offer: trade.selfOffer, pokemon: owned)
            offerCard(title: "YOU RECEIVE", offer: trade.peerOffer, pokemon: trade.peerCollection)
        }
    }

    private func offerCard(title: String, offer: TradeProtocol.Offer,
                           pokemon: [TradePokemon]) -> some View {
        let byID = Dictionary(uniqueKeysWithValues: pokemon.map { ($0.id, $0) })
        return VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.caption2.weight(.bold)).foregroundStyle(.secondary)
            if offer.pokemon.isEmpty { Text("No Pokémon").font(.caption2) }
            ForEach(offer.pokemon, id: \.self) { id in
                Text(byID[id].map(pokemonName) ?? String(id.uuidString.prefix(8)))
                    .font(.caption).lineLimit(1)
            }
            Text("\(TokenFormatter.grouped(offer.tokens)) tokens")
                .font(.caption.weight(.semibold))
        }
        .padding(8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.secondary.opacity(0.08))
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    private var tradeActions: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack {
                if trade.selfLocked {
                    Button("Unlock Offer") { trade.unlockOffer() }
                } else {
                    Button("Lock Offer") { trade.lockOffer() }
                        .disabled(trade.selfOffer.isEmpty)
                }
                Spacer()
                Text("You \(trade.selfLocked ? "locked" : "editing") · Peer \(trade.peerLocked ? "locked" : "editing")")
                    .font(.caption2).foregroundStyle(.secondary)
            }
            if trade.selfLocked && trade.peerLocked {
                Text("Final trade summary").font(.caption.weight(.bold))
                Text("Both offers are locked. Confirm only after checking exactly what you give and receive above.")
                    .font(.caption2).foregroundStyle(.secondary)
                Button(trade.selfConfirmed ? "Waiting for other trainer…" : "Confirm Trade") {
                    trade.confirm()
                }
                .buttonStyle(.borderedProminent)
                .disabled(trade.selfConfirmed)
            }
            if trade.committed {
                Label("Trade committed and saved", systemImage: "checkmark.seal.fill")
                    .font(.caption).foregroundStyle(.green)
            }
        }
        .controlSize(.small)
    }

    // MARK: Sync

    private var syncContent: some View {
        @Bindable var sync = sync
        let reachable = Set(sync.reachableTrustedPeers.map(\.deviceID))
        return VStack(alignment: .leading, spacing: 12) {
            statusCard(title: "Profile & devices", status: sync.status,
                       error: sync.errorMessage)
            VStack(alignment: .leading, spacing: 3) {
                Text("My profile: PTB Profile \(multiplayer.identity.profileID.uuidString.prefix(8))")
                Text("This device: \(multiplayer.displayName) · macOS")
            }
            .font(.caption)

            HStack {
                TextField("Device display name", text: $deviceName)
                    .textFieldStyle(.roundedBorder)
                Button("Rename") {
                    try? multiplayer.renameThisDevice(deviceName)
                    deviceName = multiplayer.displayName
                }
            }
            .controlSize(.small)

            Toggle("Automatically sync with trusted local devices",
                   isOn: $sync.autoLocalSync)
                .font(.caption)

            HStack {
                Button("Host on LAN") { sync.hostLAN() }
                Button("Host on Internet") { sync.hostInternet() }
                Button("Cancel") { sync.cancel() }.disabled(sync.status == "Idle")
            }
            .controlSize(.small)

            joinRow(code: $syncCode, placeholder: "PTBSYNC1-…") {
                sync.join(code: syncCode)
            }

            if !sync.inviteCode.isEmpty {
                inviteCard(code: sync.inviteCode, label: "One-time sync code")
            }

            if let preview = sync.preview {
                Divider()
                VStack(alignment: .leading, spacing: 4) {
                    Text("Sync Summary").font(.subheadline.weight(.semibold))
                    Text("Events: +\(preview.incomingEventCount) incoming · \(preview.outgoingEventCount) outgoing")
                    Text("Progression: +\(TokenFormatter.compact(preview.progressionGained)) · Recovery XP: \(TokenFormatter.compact(preview.recoveryXP))")
                    Text("Pokémon: +\(preview.pokemonGained) / −\(preview.pokemonRemoved) · Trades: +\(preview.tradesGained)")
                    Text("Currency change: \(TokenFormatter.grouped(preview.currencyDelta))")
                    ForEach(preview.notes.map(\.message), id: \.self) { note in
                        Text("• \(note)")
                    }
                }
                .font(.caption)
                if sync.awaitingApproval {
                    Button("Apply Sync") { sync.approve() }
                        .buttonStyle(.borderedProminent)
                    Button("Cancel") { sync.cancel() }
                }
            }
            if sync.committed {
                Label("Both devices committed the same state", systemImage: "checkmark.icloud.fill")
                    .font(.caption).foregroundStyle(.green)
            }

            Divider()
            Text("Paired Devices").font(.subheadline.weight(.semibold))
            ForEach(multiplayer.deviceRecords, id: \.deviceID) { device in
                HStack {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(device.displayName).font(.caption.weight(.semibold))
                        Text("\(device.platform.rawValue) · \(device.revoked ? "Revoked" : (device.trustedLocal ? (reachable.contains(device.deviceID) ? "Trusted · reachable" : "Trusted locally") : "Known"))")
                            .font(.caption2).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if device.deviceID != multiplayer.identity.deviceID && !device.revoked {
                        TextField("Nickname", text: Binding(
                            get: { peerNames[device.deviceID] ?? device.displayName },
                            set: { peerNames[device.deviceID] = $0 }
                        ))
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 90)
                        .controlSize(.mini)
                        Button("Rename") {
                            try? multiplayer.renamePeer(
                                device.deviceID,
                                to: peerNames[device.deviceID] ?? device.displayName)
                        }
                        .controlSize(.mini)
                        Button("Sync") { sync.syncTrusted(deviceID: device.deviceID) }
                            .controlSize(.mini)
                            .disabled(!reachable.contains(device.deviceID))
                        Button("Revoke") { try? multiplayer.revoke(device.deviceID) }
                            .controlSize(.mini)
                    }
                }
            }

            Text("Internet sync always requires a new code. Import/export remains a separate manual backup and migration feature.")
                .font(.caption2).foregroundStyle(.secondary)
        }
    }

    // MARK: Shared presentation

    private func statusCard(title: String, status: String, error: String?) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.subheadline.weight(.semibold))
            Text(status).font(.caption).foregroundStyle(.secondary)
            if let error, !error.isEmpty {
                Text(error).font(.caption).foregroundStyle(.red)
                if error.localizedCaseInsensitiveContains("cloudflared") {
                    Text("Install with: brew install cloudflared")
                        .font(.caption2).textSelection(.enabled)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(9)
        .background(Color.secondary.opacity(0.08))
        .clipShape(RoundedRectangle(cornerRadius: 9))
    }

    private func joinRow(code: Binding<String>, placeholder: String,
                         action: @escaping () -> Void) -> some View {
        HStack {
            TextField(placeholder, text: code)
                .textFieldStyle(.roundedBorder)
                .font(.system(.caption, design: .monospaced))
            Button("Connect", action: action)
        }
        .controlSize(.small)
    }

    private func inviteCard(code: String, label: String) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(label).font(.caption.weight(.semibold))
            Text(code).font(.system(.caption2, design: .monospaced))
                .textSelection(.enabled).lineLimit(3)
            Button("Copy Code") { copy(code) }.controlSize(.small)
        }
        .padding(8)
        .background(Color.accentColor.opacity(0.10))
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    private func pokemonName(_ pokemon: TradePokemon) -> String {
        guard let names = pokemon.names?[pokemon.currentSpeciesID] else {
            return "#\(pokemon.currentSpeciesID)"
        }
        return companion.language.resolveName(names) ?? "#\(pokemon.currentSpeciesID)"
    }

    private func reloadOwned() {
        owned = (try? multiplayer.ownedPokemon().values.sorted {
            $0.currentSpeciesID < $1.currentSpeciesID
        }) ?? []
        selectedPokemon.formIntersection(Set(owned.map(\.id)))
    }

    private func copy(_ value: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(value, forType: .string)
    }
}
