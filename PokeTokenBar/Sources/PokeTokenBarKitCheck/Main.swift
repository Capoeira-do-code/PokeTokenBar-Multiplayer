import Foundation
import PokeTokenBarKit

@main
struct KitCheck {
    static func main() {
        let check = Check()
        do {
            try CryptoChecks.run(check)
            try ReconcileChecks.run(check)
            try ConversionChecks.run(check)
            try CrossTradeChecks.run(check)
            try CrossSyncChecks.run(check)
        } catch {
            check.expect("suite completed", false, "\(error)")
        }
        check.finish()
    }
}
