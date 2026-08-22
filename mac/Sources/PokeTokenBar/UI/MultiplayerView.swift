import AppKit
import SwiftUI
import PokeTokenBarKit

/// A persistent, standalone trade surface. It is intentionally not hosted in
/// the transient menu-bar popover: closing that popover must never hide the
/// offer, lock state or final confirmation from either trainer.
struct MultiplayerView: View {
    @Environment(CompanionStore.self) private var companion
    @Environment(MultiplayerStore.self) private var multiplayer
    @Environment(MacTradeController.self) private var trade

    @State private var tradeCode = ""
    @State private var search = ""
    @State private var tokenText = "0"
    @State private var selectedPokemon: Set<UUID> = []
    @State private var selectedItems: [ItemKind: Int] = [:]
    @State private var owned: [TradePokemon] = []
    @State private var liveOfferTask: Task<Void, Never>?

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            ScrollView {
                tradeContent
                    .padding(16)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            Divider()
            fixedActionBar
        }
        .frame(minWidth: 700, idealWidth: 760, minHeight: 600, idealHeight: 700)
        .task { reloadOwned() }
        .onChange(of: trade.committed) { _, committed in
            if committed { reloadOwned() }
        }
        .onChange(of: selectedPokemon) { _, _ in scheduleLiveOffer() }
        .onChange(of: selectedItems) { _, _ in scheduleLiveOffer() }
        .onChange(of: tokenText) { _, _ in scheduleLiveOffer() }
        .onChange(of: trade.peerName) { _, _ in scheduleLiveOffer() }
        .onDisappear { liveOfferTask?.cancel() }
    }

    private var header: some View {
        HStack(spacing: 10) {
            Image(systemName: "arrow.left.arrow.right.circle.fill")
                .font(.title2).foregroundStyle(Color.accentColor)
            VStack(alignment: .leading, spacing: 1) {
                Text("Pokémon Trade").font(.headline)
                Text("The trade stays here even when the menu-bar popover closes.")
                    .font(.caption2).foregroundStyle(.secondary)
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 1) {
                Text("Spendable wallet").font(.caption2).foregroundStyle(.secondary)
                Text("\(TokenFormatter.grouped((try? multiplayer.spendableTokens()) ?? 0)) tokens")
                    .font(.caption.monospacedDigit().weight(.semibold))
            }
            Button("New Trade", action: newTrade).controlSize(.small)
        }
        .padding(.horizontal, 16).padding(.vertical, 11)
    }

    private var tradeContent: some View {
        VStack(alignment: .leading, spacing: 12) {
            statusCard(title: "Secure Pokémon trade", status: trade.status,
                       error: trade.errorMessage)

            HStack {
                Button("Start on LAN") { trade.hostLAN() }
                Button("Start on Internet") { trade.hostInternet() }
                Button("Cancel session") { trade.cancel() }.disabled(trade.status == "Idle")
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
                Label("Connected to \(trade.peerName) · \(trade.peerPlatform)",
                      systemImage: "person.2.fill")
                    .font(.subheadline.weight(.semibold))

                HStack(alignment: .top, spacing: 12) {
                    collectionPicker
                    peerCollectionPreview
                }
                itemPicker
                offerEditor
                offerSummary
            } else {
                ContentUnavailableView(
                    "Connect another trainer",
                    systemImage: "person.2.badge.gearshape",
                    description: Text("Host a session or enter their one-time code. You will review both collections and both exact offers before anything can move."))
                    .frame(maxWidth: .infinity, minHeight: 180)
            }

            if !multiplayer.tradeHistory.isEmpty {
                Divider()
                DisclosureGroup("Trade History (\(multiplayer.tradeHistory.count))") {
                    ForEach(multiplayer.tradeHistory.sorted(by: {
                        $0.committedAtMs > $1.committedAtMs
                    }), id: \.tradeID) { record in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(record.remoteDisplayName.isEmpty
                                 ? "Trainer" : record.remoteDisplayName)
                                .font(.caption.weight(.semibold))
                            Text("Sent \(record.pokemonSent.count) Pokémon + \(TokenFormatter.compact(record.tokensSent)) + \(itemSummary(record.itemsSent)); received \(record.pokemonReceived.count) + \(TokenFormatter.compact(record.tokensReceived)) + \(itemSummary(record.itemsReceived))")
                                .font(.caption2).foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 3)
                    }
                }
                .font(.caption)
            }

            Text("These are PokeTokenBar game tokens only—not Claude, Codex, OpenAI or Anthropic credits.")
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
            Text("YOUR POKÉMON · click each circle to select")
                .font(.caption2.weight(.bold)).foregroundStyle(.secondary)
            TextField("Search your collection", text: $search)
                .textFieldStyle(.roundedBorder)
            LazyVStack(spacing: 4) {
                ForEach(filteredOwned) { pokemon in
                    let chosen = selectedPokemon.contains(pokemon.id)
                    Button {
                        if chosen { selectedPokemon.remove(pokemon.id) }
                        else { selectedPokemon.insert(pokemon.id) }
                    } label: {
                        pokemonRow(pokemon, selected: chosen)
                    }
                    .buttonStyle(.plain)
                    .padding(5)
                    .background(chosen ? Color.accentColor.opacity(0.12)
                                : Color.secondary.opacity(0.06))
                    .clipShape(RoundedRectangle(cornerRadius: 7))
                    .disabled(trade.selfLocked)
                }
            }
            Text("\(selectedPokemon.count) selected")
                .font(.caption.weight(.semibold)).foregroundStyle(Color.accentColor)
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
    }

    private var peerCollectionPreview: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("\(trade.peerName.uppercased())'S POKÉMON · live selection")
                .font(.caption2.weight(.bold)).foregroundStyle(.secondary)
            HStack(spacing: 5) {
                Image(systemName: "dot.radiowaves.left.and.right")
                    .foregroundStyle(.green)
                Text("Selections appear here in real time")
                Spacer()
            }
            .font(.caption2)
            .padding(.horizontal, 7)
            .frame(height: 22)
            .background(Color.secondary.opacity(0.08))
            .clipShape(RoundedRectangle(cornerRadius: 6))
            if trade.peerCollection.isEmpty {
                Text("No tradeable Pokémon")
                    .font(.caption).foregroundStyle(.secondary).padding(.vertical, 12)
            }
            ForEach(trade.peerCollection) { pokemon in
                pokemonRow(pokemon, selected: trade.peerOffer.pokemon.contains(pokemon.id))
                    .padding(5)
                    .background(trade.peerOffer.pokemon.contains(pokemon.id)
                                ? Color.green.opacity(0.10) : Color.secondary.opacity(0.06))
                    .clipShape(RoundedRectangle(cornerRadius: 7))
            }
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
    }

    private func pokemonRow(_ pokemon: TradePokemon, selected: Bool) -> some View {
        HStack(spacing: 8) {
            SpriteView(speciesID: pokemon.currentSpeciesID, size: 42,
                       shiny: pokemon.isShiny)
            VStack(alignment: .leading, spacing: 1) {
                Text(pokemonName(pokemon) + (pokemon.isShiny ? " ✨" : ""))
                    .font(.caption.weight(.semibold))
                Text("\(pokemon.nature ?? "—") · \(pokemon.rarity.rawValue) · final #\(pokemon.finalSpeciesID)")
                    .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                Text("Pokémon ID \(pokemon.id.uuidString.prefix(8))")
                    .font(.caption2.monospaced()).foregroundStyle(.tertiary)
            }
            Spacer()
            Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(selected ? Color.accentColor : .secondary)
        }
        .contentShape(Rectangle())
    }

    private var offerEditor: some View {
        HStack {
            Text("Game tokens to offer")
            TextField("0", text: $tokenText)
                .textFieldStyle(.roundedBorder)
                .frame(width: 120)
                .multilineTextAlignment(.trailing)
            Text("of \(TokenFormatter.grouped((try? multiplayer.spendableTokens()) ?? 0))")
                .font(.caption2).foregroundStyle(.secondary)
            Spacer()
            Label("Offer updates live", systemImage: "dot.radiowaves.left.and.right")
                .font(.caption.weight(.semibold)).foregroundStyle(.green)
            Button("Sync now", action: publishLiveOffer)
                .disabled(trade.selfLocked || trade.peerName.isEmpty)
        }
        .controlSize(.small)
    }

    private var offerSummary: some View {
        HStack(alignment: .top, spacing: 8) {
            offerCard(title: "YOU GIVE", offer: trade.selfOffer, pokemon: owned)
            offerCard(title: "YOU RECEIVE", offer: trade.peerOffer,
                      pokemon: trade.peerCollection)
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
            Text(itemSummary(offer.items))
                .font(.caption2).foregroundStyle(.secondary)
        }
        .padding(9)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.secondary.opacity(0.08))
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    /// Never scrolls out of view. Lock and Confirm remain visible throughout
    /// review so the state machine is legible without hunting at the bottom.
    private var fixedActionBar: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 8) {
                stepBadge("1", "Offer", done: !trade.selfOffer.isEmpty)
                Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                stepBadge("2", "Both lock", done: trade.selfLocked && trade.peerLocked)
                Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                stepBadge("3", "Both confirm", done: trade.committed)
                Spacer()
                Text("You: \(trade.selfLocked ? "LOCKED" : "editing") · Peer: \(trade.peerLocked ? "LOCKED" : "editing")")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(trade.selfLocked && trade.peerLocked ? .green : .secondary)
            }
            HStack {
                if trade.selfLocked {
                    Button("Unlock Offer") { trade.unlockOffer() }
                } else {
                    Button("2 · Lock Exact Offer", action: lockDraftOffer)
                        .disabled(trade.peerName.isEmpty || trade.selfOffer.isEmpty)
                }
                Spacer()
                if trade.committed {
                    Label("Trade committed and saved", systemImage: "checkmark.seal.fill")
                        .foregroundStyle(.green).font(.caption.weight(.semibold))
                    Button("Start Another Trade", action: newTrade)
                        .buttonStyle(.borderedProminent)
                } else {
                    Text(trade.selfLocked && trade.peerLocked
                         ? "Final summary reviewed? Both locked offers above are now immutable."
                         : "Confirm unlocks only after both trainers lock.")
                        .font(.caption2).foregroundStyle(.secondary)
                    Button(trade.selfConfirmed
                           ? "Waiting for Other Trainer…" : "3 · Confirm Trade") {
                        trade.confirm()
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.large)
                    .disabled(!(trade.selfLocked && trade.peerLocked)
                              || trade.selfConfirmed)
                }
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
        .background(.bar)
    }

    private func stepBadge(_ number: String, _ title: String, done: Bool) -> some View {
        HStack(spacing: 4) {
            Image(systemName: done ? "checkmark.circle.fill" : "\(number).circle")
            Text(title)
        }
        .font(.caption2.weight(.semibold))
        .foregroundStyle(done ? Color.green : Color.secondary)
    }

    private func statusCard(title: String, status: String, error: String?) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title).font(.subheadline.weight(.semibold))
            Text(status).font(.caption).foregroundStyle(.secondary)
            if let error, !error.isEmpty {
                Text(error).font(.caption).foregroundStyle(.red)
            }
            Text("For Internet sessions, the app installs a pinned, verified cloudflared automatically when needed.")
                .font(.caption2).foregroundStyle(.tertiary)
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
        let available = (try? multiplayer.tradeableInventory()) ?? PortableInventory()
        for kind in ItemKind.allCases {
            selectedItems[kind] = min(selectedItems[kind, default: 0],
                                      itemCount(kind, in: available))
        }
    }

    private func newTrade() {
        liveOfferTask?.cancel()
        trade.cancel()
        tradeCode = ""
        search = ""
        tokenText = "0"
        selectedPokemon.removeAll()
        selectedItems.removeAll()
        reloadOwned()
    }

    private func scheduleLiveOffer() {
        liveOfferTask?.cancel()
        guard !trade.peerName.isEmpty, !trade.selfLocked, !trade.committed else { return }
        liveOfferTask = Task { @MainActor in
            try? await Task.sleep(for: .milliseconds(180))
            guard !Task.isCancelled else { return }
            publishLiveOffer()
        }
    }

    private func publishLiveOffer() {
        guard !trade.peerName.isEmpty, !trade.selfLocked, !trade.committed else { return }
        let tokens = Int(tokenText.filter(\.isNumber)) ?? 0
        let spendable = (try? multiplayer.spendableTokens()) ?? 0
        guard tokens <= spendable else { return }
        trade.updateOffer(
            pokemon: Array(selectedPokemon), tokens: tokens,
            items: trade.peerSupportsItems ? selectedItemOffer : PortableInventory())
    }

    private func lockDraftOffer() {
        liveOfferTask?.cancel()
        let tokens = Int(tokenText.filter(\.isNumber)) ?? 0
        trade.lockOffer(
            pokemon: Array(selectedPokemon), tokens: tokens,
            items: trade.peerSupportsItems ? selectedItemOffer : PortableInventory())
    }

    private func copy(_ value: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(value, forType: .string)
    }

    private var selectedItemOffer: PortableInventory {
        PortableInventory(
            rareCandy: selectedItems[.rareCandy, default: 0],
            mint: selectedItems[.mint, default: 0],
            shinyCharm: selectedItems[.shinyCharm, default: 0])
    }

    private var itemPicker: some View {
        let available = (try? multiplayer.tradeableInventory()) ?? PortableInventory()
        return VStack(alignment: .leading, spacing: 7) {
            HStack {
                Text("YOUR ITEMS · choose quantities")
                    .font(.caption2.weight(.bold)).foregroundStyle(.secondary)
                Spacer()
                Text(trade.peerSupportsItems
                     ? "Selected now: \(itemSummary(trade.peerOffer.items)) · available: \(itemSummary(trade.peerInventory))"
                     : "Waiting for item-trade support from peer")
                    .font(.caption2).foregroundStyle(.secondary)
            }
            HStack(spacing: 10) {
                ForEach(ItemKind.allCases, id: \.self) { kind in
                    let maximum = itemCount(kind, in: available)
                    HStack(spacing: 6) {
                        ItemIconView(kind: kind, size: 24)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(companion.l.itemName(kind)).font(.caption.weight(.semibold))
                            Stepper(value: itemBinding(kind, maximum: maximum), in: 0...maximum) {
                                Text("\(selectedItems[kind, default: 0]) of \(maximum)")
                                    .font(.caption2.monospacedDigit())
                            }
                        }
                    }
                    .padding(7)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.secondary.opacity(0.07))
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                }
            }
            if !trade.peerSupportsItems {
                Text("Pokémon and token trades remain compatible; item controls unlock when both builds support items.")
                    .font(.caption2).foregroundStyle(.tertiary)
            }
        }
        .disabled(trade.selfLocked || !trade.peerSupportsItems)
    }

    private func itemBinding(_ kind: ItemKind, maximum: Int) -> Binding<Int> {
        Binding(
            get: { min(selectedItems[kind, default: 0], maximum) },
            set: { selectedItems[kind] = min(max(0, $0), maximum) })
    }

    private func itemCount(_ kind: ItemKind, in inventory: PortableInventory) -> Int {
        switch kind {
        case .rareCandy: return inventory.rareCandy
        case .mint: return inventory.mint
        case .shinyCharm: return inventory.shinyCharm
        }
    }

    private func itemSummary(_ inventory: PortableInventory) -> String {
        var parts: [String] = []
        if inventory.rareCandy > 0 { parts.append("\(inventory.rareCandy) Rare Candy") }
        if inventory.mint > 0 { parts.append("\(inventory.mint) Mint") }
        if inventory.shinyCharm > 0 { parts.append("\(inventory.shinyCharm) Shiny Charm") }
        return parts.isEmpty ? "no items" : parts.joined(separator: ", ")
    }
}

/// Full device reconciliation UI embedded in Settings, separate from Trade.
struct SyncSettingsView: View {
    @Environment(MultiplayerStore.self) private var multiplayer
    @Environment(MacSyncController.self) private var sync

    @State private var syncCode = ""
    @State private var trainerName = ""
    @State private var peerNames: [UUID: String] = [:]
    @State private var showingConflictChoice = false

    var body: some View {
        @Bindable var sync = sync
        let reachable = Set(sync.reachableTrustedPeers.map(\.deviceID))
        return VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                Text("Trainer identity").font(.subheadline.weight(.semibold))
                Text("Your unique trainer ID stays stable, so the same two trainers can trade again using a fresh trade session.")
                    .font(.caption2).foregroundStyle(.secondary)
                HStack {
                    TextField("Trainer name", text: $trainerName)
                        .textFieldStyle(.roundedBorder)
                    Button("Save Name") {
                        try? multiplayer.renameThisDevice(trainerName)
                        trainerName = multiplayer.displayName
                    }
                }
                .controlSize(.small)
                HStack {
                    Text("Trainer ID")
                    Text(multiplayer.identity.trainerID.uuidString)
                        .font(.caption.monospaced()).textSelection(.enabled)
                    Spacer()
                    Button("Copy") { copy(multiplayer.identity.trainerID.uuidString) }
                        .controlSize(.mini)
                }
                HStack {
                    Text("Profile ID")
                    Text(multiplayer.identity.profileID.uuidString)
                        .font(.caption.monospaced()).textSelection(.enabled)
                }
            }
            .padding(10)
            .background(Color.secondary.opacity(0.08))
            .clipShape(RoundedRectangle(cornerRadius: 9))

            Divider()
            Text("Devices & confirmed sync").font(.subheadline.weight(.semibold))
            Text(sync.status).font(.caption).foregroundStyle(.secondary)
            if let error = sync.errorMessage, !error.isEmpty {
                Text(error).font(.caption).foregroundStyle(.red)
            }
            Text("Internet sync installs a pinned, verified cloudflared automatically when first needed.")
                .font(.caption2).foregroundStyle(.tertiary)

            Toggle("Automatically sync with trusted local devices",
                   isOn: $sync.autoLocalSync).font(.caption)

            HStack(spacing: 7) {
                syncStep("1", "Connect", done: !sync.peerName.isEmpty)
                Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                syncStep("2", "Review", done: sync.preview != nil)
                Image(systemName: "chevron.right").foregroundStyle(.tertiary)
                syncStep("3", "Approve on both", done: sync.selfApproved && sync.peerApproved)
            }

            HStack {
                Button("1 · Host on LAN") { sync.hostLAN() }
                Button("1 · Host on Internet") { sync.hostInternet() }
                Button("Cancel") { sync.cancel() }.disabled(sync.status == "Idle")
            }
            .controlSize(.small)

            HStack {
                TextField("PTBSYNC1-…", text: $syncCode)
                    .textFieldStyle(.roundedBorder)
                    .font(.system(.caption, design: .monospaced))
                Button("1 · Connect") { sync.join(code: syncCode) }
            }
            .controlSize(.small)

            if !sync.inviteCode.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text("One-time sync code").font(.caption.weight(.semibold))
                    Text(sync.inviteCode).font(.caption2.monospaced())
                        .textSelection(.enabled).lineLimit(3)
                    Button("Copy Code") { copy(sync.inviteCode) }.controlSize(.small)
                }
                .padding(8)
                .background(Color.accentColor.opacity(0.10))
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }

            if let preview = sync.preview {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Sync Summary").font(.subheadline.weight(.semibold))
                    Text("Events: +\(preview.incomingEventCount) incoming · \(preview.outgoingEventCount) outgoing")
                    Text("Progression: +\(TokenFormatter.compact(preview.progressionGained)) · Recovery XP: \(TokenFormatter.compact(preview.recoveryXP))")
                    Text("Pokémon: +\(preview.pokemonGained) / −\(preview.pokemonRemoved) · Trades: +\(preview.tradesGained)")
                    Text("Currency change: \(TokenFormatter.grouped(preview.currencyDelta))")
                    ForEach(preview.notes.map(\.message), id: \.self) { Text("• \($0)") }
                }
                .font(.caption)
                if sync.awaitingApproval {
                    HStack {
                        Button("3 · Keep Safe Combined Save", action: requestSyncApproval)
                            .buttonStyle(.borderedProminent)
                        Button("Cancel") { sync.cancel() }
                    }
                } else if sync.selfApproved && !sync.committed {
                    Label(sync.peerApproved
                          ? "Both devices approved; committing…"
                          : "This device approved · approve on \(sync.peerName) too",
                          systemImage: "hourglass")
                        .font(.caption.weight(.semibold)).foregroundStyle(.orange)
                }
            }
            if sync.committed {
                Label("Both devices committed the same state",
                      systemImage: "checkmark.icloud.fill")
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
                            set: { peerNames[device.deviceID] = $0 }))
                            .textFieldStyle(.roundedBorder).frame(width: 100)
                            .controlSize(.mini)
                        Button("Rename") {
                            try? multiplayer.renamePeer(
                                device.deviceID,
                                to: peerNames[device.deviceID] ?? device.displayName)
                        }
                        .controlSize(.mini)
                        Button("Sync") { sync.syncTrusted(deviceID: device.deviceID) }
                            .controlSize(.mini).disabled(!reachable.contains(device.deviceID))
                        Button("Revoke") { try? multiplayer.revoke(device.deviceID) }
                            .controlSize(.mini)
                    }
                }
            }

            Text("Both devices preview and approve before either save changes. Import/export remains a separate manual backup feature.")
                .font(.caption2).foregroundStyle(.secondary)
        }
        .task {
            trainerName = multiplayer.displayName
            peerNames = Dictionary(uniqueKeysWithValues:
                multiplayer.deviceRecords.map { ($0.deviceID, $0.displayName) })
        }
        .confirmationDialog(
            "Choose which save to keep",
            isPresented: $showingConflictChoice,
            titleVisibility: .visible
        ) {
            Button("Keep Safe Combined Save") { sync.approve() }
            Button("Keep This Mac Save (Cancel Sync)", role: .destructive) {
                sync.cancel()
            }
            Button("Review Again", role: .cancel) {}
        } message: {
            Text("Both devices changed the game. The combined save preserves valid progress from both. Keeping this Mac unchanged cancels the sync and changes neither save.")
        }
    }

    private func requestSyncApproval() {
        if let preview = sync.preview, !preview.isTrivial {
            showingConflictChoice = true
        } else {
            sync.approve()
        }
    }

    private func syncStep(_ number: String, _ title: String, done: Bool) -> some View {
        HStack(spacing: 4) {
            Image(systemName: done ? "checkmark.circle.fill" : "\(number).circle")
            Text(title)
        }
        .font(.caption2.weight(.semibold))
        .foregroundStyle(done ? Color.green : Color.secondary)
    }

    private func copy(_ value: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(value, forType: .string)
    }
}
