import XCTest
@testable import PokeTokenBar

final class ModelPricingTests: XCTestCase {
    func testGPT55ListPriceIncludesCachedPrompt() {
        XCTAssertEqual(
            ModelPricing.cost(model: "gpt-5.5", input: 1_000_000,
                              output: 1_000_000, cacheWrite: 0,
                              cacheRead: 1_000_000),
            35.5, accuracy: 0.000_001)
    }

    func testCodexUsesCodingModelPriceInsteadOfGenericGPTFallback() {
        let expected = ModelRate.perMillion(1.25, 10, 0, 0.125)
        XCTAssertEqual(ModelPricing.rate(for: "gpt-5-codex"), expected)
        XCTAssertEqual(ModelPricing.rate(for: "gpt-5.5-codex"), expected)
        XCTAssertEqual(ModelPricing.rate(for: "codex"), expected)
    }

    func testCurrentCodexModelFamiliesHaveExplicitRates() {
        XCTAssertEqual(ModelPricing.rate(for: "gpt-5.6-sol").output, 30 / 1_000_000)
        XCTAssertEqual(ModelPricing.rate(for: "gpt-5.6-terra").output, 15 / 1_000_000)
        XCTAssertEqual(ModelPricing.rate(for: "gpt-5.6-luna").output, 6 / 1_000_000)
    }
}
