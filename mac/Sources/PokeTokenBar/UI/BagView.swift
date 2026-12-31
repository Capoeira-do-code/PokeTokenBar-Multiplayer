import SwiftUI

struct BagView: View {
    @Environment(MacTradeController.self) private var trade
    @Environment(MacSyncController.self) private var sync
    @Environment(MultiplayerStore.self) private var multiplayer
    let store: CompanionStore
    let nav: PopoverNavigation
    @State private var selection: ItemKind?

    private var l: L { store.l }
    private var busy: Bool { trade.isActive || sync.isActive }

    var body: some View {
        let items = store.ownedItems
        ScrollView {
            if items.isEmpty {
                VStack(spacing: 8) {
                    Text(l.bagEmptyTitle).font(.headline)
                    Text(l.shopHint).foregroundStyle(.secondary).font(.callout)
                        .multilineTextAlignment(.center)
                    Button(l.shop) { nav.tab = .shop }
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 24)
            } else {
                VStack(spacing: 10) {
                    VStack(spacing: 0) {
                        ForEach(items, id: \.kind) { item in
                            if item.kind != items.first?.kind { Divider().padding(.leading, 50) }
                            InventoryRow(entry: .item(item.kind), l: l, count: item.count) {
                                controls(item.kind).disabled(busy)
                            }
                        }
                    }
                    .background(Color.secondary.opacity(0.07), in: RoundedRectangle(cornerRadius: 10))

                    HStack(spacing: 10) {
                        if !store.hasActive && items.contains(where: { !$0.kind.isPassive }) {
                            Text(store.isEgg ? l.useAfterHatch : l.useNeedsPokemon)
                                .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 0)
                        Button(l.shop) { nav.tab = .shop }.buttonStyle(.borderless)
                    }
                    .font(.callout)
                    .padding(.horizontal, 4)
                }
            }
        }
        .frame(maxHeight: 480)
        .fixedSize(horizontal: false, vertical: true)
        .onChange(of: busy) { selection = nil }
        .onChange(of: store.displayName) { selection = nil }
    }

    private func canUse(_ kind: ItemKind) -> Bool {
        switch kind {
        case .rareCandy: store.canUseRareCandy
        case .mint: store.canUseMint
        case .shinyCharm: false
        }
    }

    @ViewBuilder
    private func controls(_ kind: ItemKind) -> some View {
        if kind.isPassive {
            Label(l.shinyCharmEffectHint, systemImage: "checkmark.circle.fill")
                .font(.caption).foregroundStyle(.secondary)
        } else if canUse(kind) {
            HStack(spacing: 8) {
                if selection == kind {
                    Text(l.useOnCurrent(store.displayName))
                        .font(.callout).fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    Button(l.cancel) { selection = nil }
                    Button(l.use) {
                        guard !busy, canUse(kind) else { return }
                        selection = nil
                        multiplayer.use(kind)
                        nav.tab = .home
                    }.buttonStyle(.borderedProminent)
                } else {
                    Text(kind == .rareCandy ? "+\(TokenFormatter.compact(RareCandy.xp)) XP" : l.mintEffectHint)
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer(minLength: 0)
                    Button(l.useItem) { selection = kind }
                }
            }
            .controlSize(.small)
        } else if store.hasActive {
            Text(l.useNeedsPokemon).font(.caption).foregroundStyle(.secondary)
        }
    }
}

/// Keep item artwork, names and quantities aligned in both inventory lists.
struct InventoryRow<Controls: View>: View {
    let entry: ShopEntry
    let l: L
    let count: Int
    var showOwnership = false
    @ViewBuilder let controls: () -> Controls

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .top, spacing: 10) {
                switch entry {
                case .item(let kind):
                    ItemIconView(kind: kind, size: 30).accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            Text(l.itemName(kind)).font(.body.weight(.semibold))
                            if count > 0 && !kind.isPassive {
                                Text(showOwnership ? l.ownedCount(count) : "×\(count)")
                                    .font(.caption.weight(.medium)).monospacedDigit()
                                    .foregroundStyle(.secondary)
                                    .accessibilityLabel(l.ownedCount(count))
                            }
                        }
                        Text(l.itemDescription(kind)).font(.callout).foregroundStyle(.secondary)
                    }
                case .egg(let tier):
                    SpriteView(speciesID: nil, size: 26).frame(width: 30, height: 30)
                        .accessibilityHidden(true)
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 6) {
                            Text(l.eggName(tier)).font(.body.weight(.semibold))
                            if let tier {
                                Circle().fill(rarityColor(tier)).frame(width: 7, height: 7)
                                    .help(l.rarityLabel(tier))
                            }
                        }
                        Text(l.eggDescription(tier)).font(.callout).foregroundStyle(.secondary)
                    }
                }
            }
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            controls()
        }
        .padding(10)
    }
}
