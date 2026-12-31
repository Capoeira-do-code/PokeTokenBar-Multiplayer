import SwiftUI

@MainActor
struct BagView: View {
    @Environment(MacTradeController.self) private var trade
    @Environment(MacSyncController.self) private var sync
    @Environment(MultiplayerStore.self) private var multiplayer
    let store: CompanionStore
    let nav: PopoverNavigation
    @State private var selection: ItemKind?

    @State private var candyCount = 1
    private var l: L { store.l }
    private var busy: Bool { trade.isActive || sync.isActive }

    var body: some View {
        let items = store.ownedItems
        ScrollView {
            if items.isEmpty {
                VStack(spacing: 8) {
                    Image(systemName: "bag")
                        .font(.largeTitle).foregroundStyle(.secondary)
                        .accessibilityHidden(true)
                    Text(l.bagEmptyTitle).font(.headline)
                    Text(l.shopHint).font(.callout).foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                    Button(l.shop) { nav.tab = .shop }.padding(.top, 4)
                }
                .padding(.horizontal, 24)
                .frame(maxWidth: .infinity, minHeight: 208)
            } else {
                VStack(spacing: 10) {
                    HStack {
                        Label(l.bag, systemImage: "bag.fill").foregroundStyle(.secondary, Color.accentColor)
                        Spacer()
                        Text(l.bagTotal(items.reduce(0) { $0 + $1.count }))
                            .font(.callout.weight(.medium)).monospacedDigit().foregroundStyle(.secondary)
                    }.padding(.horizontal, 4)
                    InventoryList {
                        ForEach(items, id: \.kind) { item in
                            if item.kind != items.first?.kind { Divider().padding(.leading, 56) }
                            InventoryRow(entry: .item(item.kind), l: l, count: item.count) {
                                if item.kind.isPassive {
                                    Image(systemName: "checkmark.circle.fill")
                                        .foregroundStyle(.green)
                                        .help(l.shinyCharmEffectHint)
                                        .accessibilityLabel(l.shinyCharmEffectHint)
                                } else if store.hasActive && selection != item.kind {
                                    Button(l.useItem) { candyCount = 1; selection = item.kind }
                                        .controlSize(.small)
                                        .disabled(busy || !canUse(item.kind))
                                        .help(item.kind == .rareCandy
                                              ? "+\(TokenFormatter.compact(RareCandy.xp)) XP"
                                              : l.mintEffectHint)
                                }
                            } confirmation: {
                                if selection == item.kind && canUse(item.kind) {
                                    if item.kind == .rareCandy { candyPreview }
                                    Text(l.useOnCurrent(store.displayName))
                                        .font(.callout.weight(.medium))
                                    HStack {
                                        Spacer()
                                        Button(l.cancel) { selection = nil }
                                        Button(l.use) { use(item.kind) }
                                            .buttonStyle(.borderedProminent)
                                            .disabled(busy)
                                    }
                                    .controlSize(.small)
                                }
                            }
                        }
                    }

                    HStack(spacing: 8) {
                        if !store.hasActive && items.contains(where: { !$0.kind.isPassive }) {
                            Text(store.isEgg ? l.useAfterHatch : l.useNeedsPokemon)
                                .font(.caption).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 0)
                        Button { nav.tab = .shop } label: {
                            HStack(spacing: 3) {
                                Text(l.shop)
                                Image(systemName: "chevron.forward").font(.caption.weight(.medium))
                            }
                            .foregroundStyle(Color.accentColor)
                        }
                        .buttonStyle(.borderless)
                        .font(.callout)
                    }
                    .padding(.horizontal, 4)
                }
                .reservesScrollerLane()
            }
        }
        .frame(maxHeight: 480)
        .fixedSize(horizontal: false, vertical: true)
        .onChange(of: busy) { selection = nil }
        .onChange(of: store.displayName) { selection = nil }
    }

    @ViewBuilder private var candyPreview: some View {
        if let plan = store.planRareCandyUse(count: candyCount) {
            if store.maxRareCandyUseCount > 1 {
                Stepper(value: $candyCount, in: 1...store.maxRareCandyUseCount) {
                    Text("×\(plan.count)  ·  +\(TokenFormatter.compact(plan.xp)) XP")
                        .font(.callout.monospacedDigit())
                }
            }
            if plan.graduates { Text(l.candyGraduates).font(.caption) }
            if plan.discardedXP > 0 {
                Text(l.candyDiscardedXP(TokenFormatter.compact(plan.discardedXP)))
                    .font(.caption).foregroundStyle(.orange)
            } else if plan.evolves && !plan.graduates {
                Text(l.candyCarryoverXP(TokenFormatter.compact(plan.carryoverXP)))
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func canUse(_ kind: ItemKind) -> Bool {
        switch kind {
        case .rareCandy: store.canUseRareCandy
        case .mint: store.canUseMint
        case .shinyCharm: false
        }
    }

    private func use(_ kind: ItemKind) {
        guard !busy, canUse(kind) else { return }
        selection = nil
        multiplayer.use(kind, count: kind == .rareCandy ? min(candyCount, store.maxRareCandyUseCount) : 1)
        nav.tab = .home
    }
}

@MainActor
struct InventoryList<Content: View>: View {
    @ViewBuilder let content: () -> Content

    var body: some View {
        VStack(spacing: 0) { content() }
            .background(Color.secondary.opacity(0.055), in: RoundedRectangle(cornerRadius: 12))
            .overlay {
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(Color(nsColor: .separatorColor).opacity(0.5), lineWidth: 0.5)
                    .allowsHitTesting(false)
            }
    }
}

/// Keep artwork and actions aligned, but give inline confirmations the full text column.
@MainActor
struct InventoryRow<Action: View, Confirmation: View>: View {
    let entry: ShopEntry
    let l: L
    let count: Int
    @ViewBuilder let action: () -> Action
    @ViewBuilder let confirmation: () -> Confirmation

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 10) {
                artwork.frame(width: 36, height: 36)
                    .background(Color.secondary.opacity(0.09), in: RoundedRectangle(cornerRadius: 9))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(alignment: .firstTextBaseline, spacing: 5) {
                        switch entry {
                        case .item(let kind):
                            Text(l.itemName(kind)).font(.headline)
                            if count > 0 && !kind.isPassive {
                                Text("×\(count)")
                                    .font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                                    .accessibilityLabel(l.ownedCount(count))
                            }
                        case .egg(let tier):
                            Text(l.eggName(tier)).font(.headline)
                            if let tier {
                                Circle().fill(rarityColor(tier)).frame(width: 7, height: 7)
                                    .help(l.rarityLabel(tier))
                            }
                        }
                    }
                    Text(detail).font(.caption).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                action().fixedSize()
            }
            .fixedSize(horizontal: false, vertical: true)
            confirmation()
                .padding(.leading, 46)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 12)
    }

    @ViewBuilder private var artwork: some View {
        switch entry {
        case .item(let kind): ItemIconView(kind: kind, size: 30)
        case .egg: SpriteView(speciesID: nil, size: 26)
        }
    }

    private var detail: String {
        switch entry {
        case .item(let kind): l.itemDescription(kind)
        case .egg(let tier): l.eggDescription(tier)
        }
    }
}
