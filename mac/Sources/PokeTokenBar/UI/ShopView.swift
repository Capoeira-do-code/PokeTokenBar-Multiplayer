import SwiftUI

@MainActor
struct ShopView: View {
    @Environment(MacTradeController.self) private var trade
    @Environment(MacSyncController.self) private var sync
    @Environment(MultiplayerStore.self) private var multiplayer
    let store: CompanionStore
    let nav: PopoverNavigation

    // Keep a single inline confirmation, including the extra shiny safeguard.
    // Presenting a sheet from a transient popover can leave it orphaned.
    @State private var selection: ShopEntry?
    @State private var units = 1
    @State private var valuableWarning = false
    private var l: L { store.l }
    private var busy: Bool { trade.isActive || sync.isActive }

    var body: some View {
        let entries = store.shopEntries
        VStack(spacing: 10) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Label(l.gameBalance, systemImage: "circle.hexagongrid.fill").foregroundStyle(.secondary, Color.accentColor)
                Spacer(minLength: 0)
                Text(TokenFormatter.compact(store.availableTokens))
                    .font(.title2.weight(.semibold)).monospacedDigit()
                    .contentTransition(.numericText())
                    .help(TokenFormatter.grouped(store.availableTokens))
                    .accessibilityLabel(TokenFormatter.grouped(store.availableTokens))
            }
            .accessibilityElement(children: .combine)
            .padding(.horizontal, 4)
            .padding(.top, 2)

            ScrollView {
                InventoryList {
                    ForEach(entries, id: \.self) { entry in
                        if entry != entries.first { Divider().padding(.leading, 56) }
                        InventoryRow(entry: entry, l: l, count: quantity(entry)) {
                            offer(entry)
                        } confirmation: {
                            if case .egg = entry, !store.hasActive {
                                Text(l.eggShopLockedHint).font(.caption).foregroundStyle(.secondary)
                            }
                            if selection == entry && canBuy(entry) {
                                confirmation(entry)
                            }
                        }
                    }
                }
                .reservesScrollerLane()
            }

            if store.availableTokens == 0 {
                Text(l.shopHint).font(.caption).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 4)
            }
        }
        .frame(maxHeight: 480)
        .fixedSize(horizontal: false, vertical: true)
        .onChange(of: store.availableTokens) { reset() }
        .onChange(of: busy) { reset() }
        .onChange(of: store.displayName) { reset() }
    }

    private func quantity(_ entry: ShopEntry) -> Int {
        guard case .item(let kind) = entry else { return 0 }
        return store.itemCount(kind)
    }

    private func canBuy(_ entry: ShopEntry) -> Bool {
        switch entry {
        case .item(let kind): store.canBuy(kind)
        case .egg(let tier): store.canBuyEgg(tier)
        }
    }

    private func prompt(_ entry: ShopEntry) -> String {
        switch entry {
        case .item(let kind): l.buyConfirm(l.itemName(kind))
        case .egg(let tier):
            selection == entry && valuableWarning ? (store.rarity == .legendary ? l.freshEggLegendaryWarning : l.freshEggShinyWarning) : l.eggConfirm(store.displayName, l.eggName(tier))
        }
    }

    @ViewBuilder
    private func offer(_ entry: ShopEntry) -> some View {
        if case .item(let kind) = entry, kind.isPassive, store.itemCount(kind) > 0 {
            Image(systemName: "checkmark.circle.fill")
                .foregroundStyle(.green)
                .help(l.ownedAlready).accessibilityLabel(l.ownedAlready)
        } else {
            let available = canBuy(entry)
            VStack(spacing: 5) {
                Text(TokenFormatter.compact(store.price(of: entry)))
                    .font(.callout.weight(.medium)).monospacedDigit()
                    .accessibilityLabel(l.shopPriceLabel + " " + TokenFormatter.grouped(store.price(of: entry)))
                    .help(TokenFormatter.grouped(store.price(of: entry)))
                if selection != entry || !available {
                    Button {
                        units = 1
                        valuableWarning = false
                        selection = entry
                    } label: {
                        Text(l.buy)
                            .fontWeight(.medium)
                            .foregroundStyle(available && !busy ? Color.accentColor : Color.secondary)
                            .frame(minWidth: 48)
                    }
                    .controlSize(.small)
                    .buttonStyle(.bordered)
                    .tint(available && !busy ? Color.accentColor : Color.secondary)
                    .buttonBorderShape(.capsule)
                    .disabled(busy || !available)
                }
            }
            .help(busy ? l.sessionBusy : (available ? prompt(entry) : l.notEnoughTokens))
        }
    }

    private func confirmation(_ entry: ShopEntry) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(prompt(entry)).font(.callout.weight(.medium))
                .foregroundStyle(valuableWarning ? Color.orange : Color.primary)
            if case .item(let kind) = entry, store.maxBuyCount(kind) > 1 {
                Stepper(value: $units, in: 1...store.maxBuyCount(kind)) {
                    Text("×\(units)  ·  \(TokenFormatter.grouped(store.price(of: entry) * units))")
                        .font(.callout.monospacedDigit())
                        .accessibilityLabel(l.shopPriceLabel + " " + String(store.price(of: entry) * units))
                }
            }
            HStack(spacing: 8) {
                Spacer(minLength: 0)
                Button(l.cancel) { reset() }
                if valuableWarning {
                    Button(store.rarity == .legendary ? l.freshEggDiscardValuable : l.freshEggDiscardShiny, role: .destructive) { commit(entry) }
                        .disabled(busy)
                } else {
                    Button(l.buy) { commit(entry) }
                        .buttonStyle(.borderedProminent)
                        .disabled(busy)
                }
            }
            .controlSize(.small)
        }
    }

    private func reset() {
        selection = nil
        valuableWarning = false
    }

    private func commit(_ entry: ShopEntry) {
        guard !busy, canBuy(entry) else { reset(); return }
        switch entry {
        case .item(let kind):
            reset()
            multiplayer.buy(kind, count: units)
        case .egg(let tier):
            if store.isHighValueCompanion && !valuableWarning {
                valuableWarning = true
                return
            }
            reset()
            if multiplayer.buyEgg(tier) { nav.tab = .home }
        }
    }
}
