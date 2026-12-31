import SwiftUI

enum ProjectLinks {
    static let multiplayer = "https://github.com/\(UpdateChecker.repository)"
    static let original = "https://github.com/chattymin/PokeTokenBar"
    static let windows = "https://github.com/NMHK-134711/PokeTokenBar-for-Windows"
}

@MainActor
struct ProjectCreditsView: View {
    @Environment(CompanionStore.self) private var companion
    private var l: L { companion.l }

    var body: some View {
        VStack(spacing: 6) {
            if AppEnv.isBundledApp {
                Image(nsImage: NSApp.applicationIconImage)
                    .resizable().frame(width: 56, height: 56).accessibilityHidden(true)
            } else {
                Image(systemName: "arrow.left.arrow.right.circle.fill")
                    .font(.system(size: 42)).foregroundStyle(Color.accentColor)
            }
            Text("PokeTokenBar Multiplayer").font(.title3.bold())
            if AppEnv.isBundledApp,
               let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String {
                Text("v\(version)").font(.caption.monospacedDigit()).foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 4)
        InsetSection(title: nil) {
            credit(l.multiplayerAuthor, "Capoeira do code", ProjectLinks.multiplayer)
            InsetDivider()
            credit(l.originalProject, "PokeTokenBar · chattymin", ProjectLinks.original)
            InsetDivider()
            credit(l.windowsPort,
                   "PokeTokenBar for Windows · NMHK-134711", ProjectLinks.windows)
        }
    }

    private func credit(_ role: String, _ author: String, _ address: String) -> some View {
        Link(destination: URL(string: address)!) {
            HStack(spacing: 6) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(role).font(.caption).foregroundStyle(Color.secondary)
                    Text(author).font(.callout.weight(.medium)).foregroundStyle(Color.primary).fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 0)
                Image(systemName: "arrow.up.right").font(.caption).foregroundStyle(Color.accentColor)
                    .accessibilityHidden(true)
            }
            .padding(.vertical, 9).padding(.horizontal, 12)
            .contentShape(Rectangle())
        }.help(address)
    }
}
