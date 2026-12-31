import SwiftUI

@MainActor
struct TradeHeading: View {
    let symbol: String
    let title: String
    let detail: String

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: symbol)
                .font(.system(size: 28, weight: .medium))
                .foregroundStyle(.tint)
                .frame(width: 38)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.title2.bold()).accessibilityAddTraits(.isHeader)
                Text(detail).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

@MainActor
struct SharedTradeCode: View {
    @Environment(CompanionStore.self) private var companion
    let code: String
    let expiry: Date
    let cancel: () -> Void

    var body: some View {
        let l = companion.l
        VStack(alignment: .leading, spacing: 18) {
            TradeHeading(symbol: "paperplane", title: l.session("Share your code", "Comparte tu código"),
                         detail: l.session("Copy the code and send it privately to the other person.",
                                           "Copia el código y envíaselo en privado a la otra persona."))
            InsetSection(title: nil) {
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        // Only the button copies the full invitation. A partial selection won't work.
                        Text(verbatim: String(code.prefix(17)) + "…" + String(code.suffix(9)))
                            .font(.system(.body, design: .monospaced)).lineLimit(1)
                            .truncationMode(.middle)
                        Spacer()
                        TimelineView(.explicit([Date.now, expiry])) { context in
                            CopyButton(value: code, title: l.session("Copy code", "Copiar código"))
                                .buttonStyle(.borderedProminent)
                                .disabled(context.date >= expiry)
                        }
                    }
                    HStack(spacing: 4) {
                        Image(systemName: "clock")
                        Text(l.session("One use · Expires in", "Un solo uso · Caduca en"))
                        Text(timerInterval: min(.now, expiry)...expiry, countsDown: true).monospacedDigit()
                    }.foregroundStyle(.secondary).font(.callout)
                }.padding(16)
            }
            Text(l.session("Ask them to open Trade, paste the code under “I have a code” and click Join.",
                           "La otra persona debe abrir Intercambio, pegar el código en «Tengo un código» y pulsar «Unirme»."))
                .fixedSize(horizontal: false, vertical: true)
            Divider()
            HStack {
                ProgressView().controlSize(.small)
                Text(l.session("Waiting for them to join. Keep this window open.",
                               "Esperando a que se una. Mantén esta ventana abierta."))
                    .font(.callout).foregroundStyle(.secondary)
                Spacer()
                Button(l.cancel, action: cancel)
            }
        }
    }
}
