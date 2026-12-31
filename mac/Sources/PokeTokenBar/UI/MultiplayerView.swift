import SwiftUI
import PokeTokenBarKit

/// The trade window stays alive across popover dismissals. A draft belongs
/// to just one connection and must never leak into a later session.
struct MultiplayerView: View {
    @Environment(CompanionStore.self) private var companion
    @Environment(MultiplayerStore.self) private var multiplayer
    @Environment(MacTradeController.self) private var trade
    @Environment(MacSyncController.self) private var sync

    @State private var search = ""
    @State private var peerSearch = ""
    @State private var tokenText = "0"
    @State private var selectedPokemon: Set<UUID> = []
    @State private var selectedItems: [ItemKind: Int] = [:]
    @State private var owned: [TradePokemon] = []
    @State private var loadError: String?
    @State private var cancelling = false

    private var l: L { companion.l }
    private var spendable: Int { (try? multiplayer.spendableTokens()) ?? 0 }
    private var available: PortableInventory { (try? multiplayer.tradeableInventory()) ?? PortableInventory() }
    private var connected: Bool { trade.isActive && !trade.peerName.isEmpty && !trade.committed }
    private var locked: Bool { trade.selfLocked && trade.peerLocked }
    private var editing: Bool { connected && !trade.selfLocked }
    private var draft: TradeProtocol.Offer? {
        guard editing, let amount = SessionInput.tokens(tokenText, available: spendable) else { return nil }
        return TradeProtocol.Offer(
            pokemon: selectedPokemon.sorted { $0.uuidString < $1.uuidString },
            tokens: amount,
            items: trade.peerSupportsItems ? selectedItemOffer : PortableInventory())
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if let message = loadError ?? trade.errorMessage ?? multiplayer.errorMessage {
                        Label(message, systemImage: "exclamationmark.triangle.fill")
                            .font(.callout).foregroundStyle(.red).textSelection(.enabled)
                    }
                    if trade.committed {
                        Label(l.session("Trade saved", "Intercambio guardado"), systemImage: "checkmark.seal.fill")
                            .font(.headline)
                        summary
                        history
                    } else if connected {
                        if !locked {
                            HStack(alignment: .top, spacing: 12) {
                                collection(mine: true, query: $search)
                                collection(mine: false, query: $peerSearch)
                            }
                            Divider()
                            offerEditor
                            Divider()
                        }
                        if locked {
                            Label(l.session("Review both offers before confirming", "Revisa las dos ofertas antes de confirmar"),
                                  systemImage: "lock.fill")
                                .font(.headline)
                        }
                        summary
                    } else {
                        lobby
                    }
                }
                .padding(.horizontal, 16).padding(.vertical, 12)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .id(trade.committed ? "done" : locked ? "review" : connected ? "edit" : "lobby")
            Divider()
            actions
        }
        .frame(minWidth: 560, idealWidth: 620, minHeight: 300, idealHeight: 360)
        .environment(\.locale, companion.language.displayLocale)
        .onChange(of: connected, initial: true) { _, isConnected in
            if isConnected { loadCollection() }
            else { resetDraft() }
        }
        .task(id: draft) {
            guard let proposal = draft, proposal != trade.selfOffer else { return }
            try? await Task.sleep(for: .milliseconds(180))
            guard !Task.isCancelled, editing, proposal == draft else { return }
            trade.updateOffer(pokemon: proposal.pokemon, tokens: proposal.tokens, items: proposal.items)
        }
        .alert(l.session("Cancel this trade?", "¿Cancelar el intercambio?"), isPresented: $cancelling) {
            Button(l.session("Keep trading", "Continuar"), role: .cancel) {}
            Button(l.session("Cancel trade", "Cancelar intercambio"), role: .destructive) { trade.cancel() }
        }
    }

    private var header: some View {
        HStack(spacing: 8) {
            Label(multiplayer.displayName, systemImage: "person.crop.circle")
                .lineLimit(1).fontWeight(.medium)
            if connected || trade.committed {
                Image(systemName: "arrow.left.arrow.right").foregroundStyle(.secondary)
                Text("\(trade.peerName) · \(trade.peerPlatform)").lineLimit(1)
            }
            Spacer()
            Text(l.gameBalance).foregroundStyle(.secondary)
            Text(TokenFormatter.grouped(spendable))
                .fontWeight(.semibold).monospacedDigit().fixedSize()
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
    }

    @ViewBuilder private var lobby: some View {
        if sync.isActive {
            Label(l.sessionBusy, systemImage: "lock")
        } else {
            if trade.status == "Cancelled by the other trainer" {
                Label(l.session("The other trainer cancelled.", "El otro entrenador ha cancelado."),
                      systemImage: "person.crop.circle.badge.xmark")
            }
            SessionControls(kind: .trade, active: trade.isActive, invite: trade.inviteCode,
                            hostLAN: trade.hostLAN, hostInternet: trade.hostInternet,
                            join: trade.join, cancel: trade.cancel)
            if !trade.isActive {
                Text(l.session("Both trainers can see collections, items and balances. Both must confirm the trade.",
                               "Ambos veréis las colecciones, los objetos y los saldos. El intercambio requiere dos confirmaciones."))
                    .font(.callout).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        history
    }

    @ViewBuilder private var history: some View {
        if !multiplayer.tradeHistory.isEmpty {
            DisclosureGroup(l.session("Trade history", "Historial de intercambios") + " · \(multiplayer.tradeHistory.count)") {
                LazyVStack(alignment: .leading, spacing: 6) {
                    ForEach(multiplayer.tradeHistory.sorted { $0.committedAtMs > $1.committedAtMs }, id: \.tradeID) { record in
                        Divider()
                        HStack {
                            Text(record.remoteDisplayName).fontWeight(.semibold)
                            Spacer()
                            Text(Date(timeIntervalSince1970: Double(record.committedAtMs) / 1000),
                                 format: .dateTime.day().month().year().hour().minute())
                        }
                        Label(historyDetail(record.pokemonSent.count, record.tokensSent, record.itemsSent),
                              systemImage: "arrow.up.right")
                        Label(historyDetail(record.pokemonReceived.count, record.tokensReceived, record.itemsReceived),
                              systemImage: "arrow.down.left")
                    }
                }.font(.callout)
            }.font(.callout)
        } else if !trade.isActive && !trade.committed {
            Divider()
            Label(l.session("No trades yet", "Todavía no hay intercambios"), systemImage: "clock.arrow.circlepath")
                .font(.callout).foregroundStyle(.secondary)
        }
    }

    private func historyDetail(_ count: Int, _ tokens: Int, _ items: PortableInventory) -> String {
        "\(count) Pokémon · \(TokenFormatter.grouped(tokens)) \(l.gameBalance.lowercased()) · \(itemSummary(items))"
    }

    private func collection(mine: Bool, query: Binding<String>) -> some View {
        let list = mine ? owned : trade.peerCollection
        let chosen = mine ? selectedPokemon : Set(trade.peerOffer.pokemon)
        let needle = query.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines)
        let filtered = needle.isEmpty ? list : list.filter {
            let text = "\(pokemonName($0)) #\($0.currentSpeciesID) \($0.nature ?? "") \($0.rarity.rawValue)"
            return text.localizedCaseInsensitiveContains(needle)
        }
        return VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(mine ? l.session("Your collection", "Tu colección") : trade.peerName)
                    .font(.headline).lineLimit(1)
                Spacer()
                Label("\(chosen.count) / \(list.count)", systemImage: "checkmark.circle.fill")
                    .font(.callout.monospacedDigit()).foregroundStyle(.secondary)
            }
            TextField(l.searchDex, text: query).textFieldStyle(.roundedBorder)
            ScrollView {
                LazyVStack(spacing: 1) {
                    ForEach(filtered) { pokemon in
                        let selected = chosen.contains(pokemon.id)
                        if mine {
                            Button {
                                if selected { selectedPokemon.remove(pokemon.id) }
                                else { selectedPokemon.insert(pokemon.id) }
                            } label: { pokemonRow(pokemon, selected: selected) }
                            .buttonStyle(.plain)
                            .disabled(!editing)
                        } else {
                            pokemonRow(pokemon, selected: selected)
                        }
                    }
                }
            }.frame(height: 115).id(needle)
            .overlay {
                if filtered.isEmpty {
                    Text(list.isEmpty ? l.session("No Pokémon available", "Sin Pokémon disponibles") : l.noResults)
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
        }
    }

    private func pokemonRow(_ pokemon: TradePokemon, selected: Bool) -> some View {
        HStack(spacing: 8) {
            SpriteView(speciesID: pokemon.currentSpeciesID, size: 30, shiny: pokemon.isShiny)
            VStack(alignment: .leading, spacing: 2) {
                Text(pokemonName(pokemon) + (pokemon.isShiny ? " ✨" : "")).font(.callout.weight(.semibold))
                Text("\(pokemon.nature ?? "—") · \(pokemon.rarity.rawValue) · \(pokemon.id.uuidString.prefix(8))")
                    .font(.caption).foregroundStyle(.secondary)
            }.lineLimit(1)
            Spacer()
            Image(systemName: selected ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(selected ? Color.accentColor : Color.secondary)
        }
        .padding(.horizontal, 4).padding(.vertical, 3)
        .background(selected ? Color.accentColor.opacity(0.13) : Color.clear, in: RoundedRectangle(cornerRadius: 5))
        .accessibilityAddTraits(selected ? .isSelected : [])
        .contentShape(Rectangle()).help("#\(pokemon.currentSpeciesID) · \(pokemon.id.uuidString)")
    }

    private var offerEditor: some View {
        let inventory = available
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(l.gameBalance).font(.headline)
                TextField("0", text: $tokenText)
                    .textFieldStyle(.roundedBorder).frame(width: 112).multilineTextAlignment(.trailing)
                    .accessibilityLabel(l.gameBalance)
                Spacer()
                if editing && draft == nil {
                    Text(l.session("Enter a whole number from 0 to", "Escribe un número entero entre 0 y")
                         + " " + TokenFormatter.grouped(spendable)).foregroundStyle(.red).font(.callout)
                } else {
                    Text(l.session("Changes unlock both offers.", "Cualquier cambio desbloquea las dos ofertas."))
                        .foregroundStyle(.secondary).font(.callout)
                }
            }
            if trade.peerSupportsItems {
                HStack(spacing: 8) {
                    ForEach(ItemKind.allCases, id: \.self) { kind in
                        let maximum = itemCount(kind, in: inventory)
                        HStack(spacing: 6) {
                            ItemIconView(kind: kind, size: 20)
                            Stepper(value: itemBinding(kind, maximum: maximum), in: 0...maximum) {
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(l.itemName(kind)).font(.callout.weight(.medium))
                                    Text("\(selectedItems[kind, default: 0]) / \(maximum)").font(.caption.monospacedDigit())
                                }
                            }.disabled(maximum == 0)
                        }.frame(maxWidth: .infinity).controlSize(.small)
                    }
                }
                Text("\(trade.peerName) · \(TokenFormatter.grouped(trade.peerSpendable)) · \(itemSummary(trade.peerInventory))")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                Text(l.session("This version supports Pokémon and tokens only.",
                               "Esta versión solo admite Pokémon y fichas.")).font(.caption)
            }
        }.disabled(!editing)
    }

    private var summary: some View {
        HStack(alignment: .top, spacing: 12) {
            offerCard(l.session("You give", "Entregas"), trade.selfOffer, owned, trade.selfLocked, confirmed: trade.selfConfirmed)
            offerCard(l.session("You receive", "Recibes"), trade.peerOffer, trade.peerCollection, trade.peerLocked, confirmed: trade.peerConfirmed)
        }
    }

    private func offerCard(_ title: String, _ offer: TradeProtocol.Offer,
                           _ pokemon: [TradePokemon], _ isLocked: Bool, confirmed: Bool) -> some View {
        let ids = Set(offer.pokemon)
        return VStack(alignment: .leading, spacing: 7) {
            HStack {
                Text(title).font(.headline)
                Spacer()
                if !trade.committed && confirmed {
                    Label(l.session("Confirmed", "Confirmada"), systemImage: "checkmark.seal.fill")
                        .font(.callout.weight(.medium)).foregroundStyle(.secondary)
                } else if !trade.committed {
                    Label(isLocked ? l.session("Locked", "Bloqueada") : l.session("Editing", "En edición"),
                          systemImage: isLocked ? "lock.fill" : "pencil")
                        .font(.caption.weight(.medium)).foregroundStyle(.secondary)
                }
            }
            Text("\(offer.pokemon.count) Pokémon · \(TokenFormatter.grouped(offer.tokens)) \(l.gameBalance.lowercased())")
                .monospacedDigit()
            Text(itemSummary(offer.items)).foregroundStyle(.secondary)
            ForEach(pokemon.filter { ids.contains($0.id) }) { row in
                Text("\(pokemonName(row))\(row.isShiny ? " ✨" : "") · \(row.id.uuidString.prefix(8))")
                    .font(.callout).textSelection(.enabled)
            }
        }.frame(maxWidth: .infinity, alignment: .leading)
    }

    private var actions: some View {
        HStack(spacing: 12) {
            if trade.committed {
                Spacer()
                Button(l.session("New trade", "Nuevo intercambio")) { trade.cancel() }
                    .buttonStyle(.borderedProminent)
                    .disabled(trade.isActive)
            } else if connected {
                if !trade.selfConfirmed {
                    Button(l.cancel) { cancelling = true }
                }
                Spacer()
                if locked {
                    if trade.selfConfirmed {
                        Label(l.session("Waiting for confirmation…", "Esperando confirmación…"), systemImage: "hourglass")
                    } else {
                        Button(l.session("Unlock", "Desbloquear")) { trade.unlockOffer() }
                        Button(l.session("Confirm trade", "Confirmar intercambio")) { trade.confirm() }
                            .buttonStyle(.borderedProminent)
                    }
                } else if trade.selfLocked {
                    Text(l.session("Waiting for the other trainer to lock", "Esperando el bloqueo del otro entrenador"))
                        .foregroundStyle(.secondary)
                    Button(l.session("Unlock", "Desbloquear")) { trade.unlockOffer() }
                } else {
                    Text(trade.peerLocked ? l.session("Their offer is locked", "Su oferta está bloqueada")
                         : l.session("Both must lock before confirming.", "Ambos debéis bloquear antes de confirmar."))
                        .font(.callout).foregroundStyle(.secondary)
                    Button(l.session("Lock offer", "Bloquear oferta")) {
                        guard let draft, !draft.isEmpty else { return }
                        trade.lockOffer(pokemon: draft.pokemon, tokens: draft.tokens, items: draft.items)
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(draft?.isEmpty != false || loadError != nil)
                }
            } else {
                Label(l.session("Game tokens are separate from API usage and billing.",
                                "Las fichas del juego son independientes del consumo y la facturación de API."),
                      systemImage: "info.circle").font(.caption).foregroundStyle(.secondary)
                Spacer()
            }
        }.padding(.horizontal, 16).padding(.vertical, 10)
    }

    private func resetDraft() {
        search = ""
        peerSearch = ""
        selectedPokemon = []
        selectedItems = [:]
        tokenText = "0"
        cancelling = false
        loadError = nil
    }

    private func loadCollection() {
        do {
            owned = try multiplayer.ownedPokemon().values.sorted {
                ($0.currentSpeciesID, $0.id.uuidString) < ($1.currentSpeciesID, $1.id.uuidString)
            }
        } catch {
            owned = []
            loadError = error.localizedDescription
        }
    }

    private func pokemonName(_ pokemon: TradePokemon) -> String {
        let names = pokemon.names?[pokemon.currentSpeciesID] ?? [:]
        return companion.language.resolveName(names) ?? "#\(pokemon.currentSpeciesID)"
    }

    private var selectedItemOffer: PortableInventory {
        PortableInventory(
            rareCandy: selectedItems[.rareCandy, default: 0],
            mint: selectedItems[.mint, default: 0],
            shinyCharm: selectedItems[.shinyCharm, default: 0])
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
        let parts: [String] = ItemKind.allCases.compactMap { kind in
            let count = itemCount(kind, in: inventory)
            return count > 0 ? "\(count) × \(l.itemName(kind))" : nil
        }
        return parts.isEmpty ? l.session("No items", "Sin objetos") : parts.joined(separator: ", ")
    }
}
