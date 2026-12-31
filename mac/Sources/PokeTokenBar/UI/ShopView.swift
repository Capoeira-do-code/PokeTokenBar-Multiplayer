import SwiftUI

struct ShopView: View {
    @Environment(MacTradeController.self) private var trade
    @Environment(MacSyncController.self) private var sync
    @Environment(MultiplayerStore.self) private var multiplayer
    let store: CompanionStore
    let nav: PopoverNavigation

    // Keep a single inline confirmation, including the extra shiny safeguard.
    // Presenting a sheet from a transient popover can leave it orphaned.
    @State private var selection: ShopEntry?
    @State private var shinyWarning = false
    private var l: L { store.l }
    private var busy: Bool { trade.isActive || sync.isActive }

    var body: some View {
        let entries = store.shopEntries
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(l.gameBalance).font(.callout).foregroundStyle(.secondary)
                    Text(TokenFormatter.compact(store.availableTokens))
                        .font(.system(size: 24, weight: .semibold)).monospacedDigit()
                        .help(TokenFormatter.grouped(store.availableTokens))
                    Text(l.shopHint).font(.caption).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 4)

                VStack(spacing: 0) {
                    ForEach(entries, id: \.self) { entry in
                        if entry != entries.first { Divider().padding(.leading, 50) }
                        InventoryRow(entry: entry, l: l, count: quantity(entry), showOwnership: true) {
                            controls(entry).disabled(busy)
                        }
                    }
                }
                .background(Color.secondary.opacity(0.07), in: RoundedRectangle(cornerRadius: 10))
            }
        }
        .frame(maxHeight: 480)
        .fixedSize(horizontal: false, vertical: true)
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
        case .egg(let tier): shinyWarning ? l.freshEggShinyWarning : l.eggConfirm(store.displayName, l.eggName(tier))
        }
    }

    @ViewBuilder
    private func controls(_ entry: ShopEntry) -> some View {
        if case .item(let kind) = entry, kind.isPassive, store.itemCount(kind) > 0 {
            Label(l.ownedAlready, systemImage: "checkmark.circle.fill")
                .font(.caption).foregroundStyle(.secondary)
        } else {
            let confirming = selection == entry && canBuy(entry)
            if confirming {
                Text(prompt(entry)).font(.callout.weight(.medium))
                    .foregroundStyle(shinyWarning ? Color.orange : Color.primary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            HStack(spacing: 8) {
                Text("\(l.shopPriceLabel) \(TokenFormatter.compact(entry.price))")
                    .font(.caption).monospacedDigit().foregroundStyle(.secondary)
                    .accessibilityLabel(l.shopPriceLabel + " " + TokenFormatter.grouped(entry.price))
                    .help(TokenFormatter.grouped(entry.price))
                Spacer(minLength: 0)
                if confirming {
                    Button(l.cancel) { reset() }
                    if shinyWarning {
                        Button(l.freshEggDiscardShiny, role: .destructive) { commit(entry) }
                    } else {
                        Button(l.buy) { commit(entry) }.buttonStyle(.borderedProminent)
                    }
                } else if canBuy(entry) {
                    Button(l.buy) {
                        shinyWarning = false
                        selection = entry
                    }
                } else {
                    Text(l.notEnoughTokens).font(.caption).foregroundStyle(.secondary)
                }
            }
            .controlSize(.small)
        }
    }

    private func reset() {
        selection = nil
        shinyWarning = false
    }

    private func commit(_ entry: ShopEntry) {
        guard !busy, canBuy(entry) else { reset(); return }
        switch entry {
        case .item(let kind):
            reset()
            multiplayer.buy(kind)
        case .egg(let tier):
            if store.currentIsShiny && !shinyWarning {
                shinyWarning = true
                return
            }
            reset()
            if multiplayer.buyEgg(tier) { nav.tab = .home }
        }
    }
}
