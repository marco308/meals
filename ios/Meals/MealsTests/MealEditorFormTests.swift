import XCTest
@testable import Meals

/// #347: the editor opened blank and filled in once the recipe library had
/// been fetched. Saving before then wiped the meal's recipes and sides.
@MainActor
final class MealEditorFormTests: XCTestCase {
    private let pie = RecipeSummary(
        id: UUID(), title: "Cottage pie", sourceUrl: nil, servings: 4, prepMinutes: nil, cookMinutes: nil, tags: [],
        scale: 1.5
    )

    private func meal() throws -> Meal {
        let peas = try APIClient.decoder().decode(RecipeLine.self, from: Data("""
            {"id": "\(UUID().uuidString)", "ingredient_id": "\(UUID().uuidString)", "name": "frozen peas",
             "aisle": "🧊", "aisle_label": "Frozen", "is_staple": false, "quantity": 200, "unit": "g",
             "display": "200 g", "prep_note": null, "raw": null}
            """.utf8))
        return Meal(
            id: UUID(), name: "Pie night", slot: "lunch", recipes: [pie], looseIngredients: [peas],
            slots: ["lunch", "dinner"]
        )
    }

    /// Nothing has been fetched here: this is the form's first frame, and what
    /// Save would send from it.
    func testTheFormHoldsTheWholeMealFromTheStart() throws {
        let form = MealEditorView(mode: .edit(try meal()), onSaved: { _ in }).snapshot
        XCTAssertEqual(form.name, "Pie night")
        XCTAssertEqual(form.slots, ["lunch", "dinner"])
        XCTAssertEqual(form.recipes, [pie.id])
        XCTAssertEqual(form.scales, [pie.id: 1.5])
        XCTAssertEqual(form.lines, ["frozen peas|200.0|g"])
    }

    func testANewMealStartsEmptyForDinner() {
        let form = MealEditorView(onSaved: { _ in }).snapshot
        XCTAssertEqual(form.name, "")
        XCTAssertEqual(form.slots, ["dinner"])
        XCTAssertTrue(form.recipes.isEmpty)
        XCTAssertTrue(form.lines.isEmpty)
    }

    func testTheMealsOwnRecipesAreOfferedBeforeTheLibraryLoads() throws {
        let meal = try meal()
        XCTAssertEqual(MealEditorView.recipeOptions(for: meal, library: []).map(\.title), ["Cottage pie"])
        XCTAssertEqual(
            MealEditorView.recipeOptions(for: meal, library: [pie]).count, 1, "and only once when it has"
        )
    }

    /// #351: the Meals tab's editor promised to add the meal to the plan, and
    /// didn't. The button says so exactly where saving does it.
    func testTheButtonPromisesThePlanOnlyWhereSavingAddsToIt() throws {
        for mode in [MealEditorView.Mode.create, .createForPlan, .edit(try meal())] {
            XCTAssertEqual(mode.saveLabel.contains("plan"), mode.addsToPlan, mode.saveLabel)
        }
        XCTAssertTrue(MealEditorView.Mode.createForPlan.addsToPlan)
        XCTAssertEqual(MealEditorView(onSaved: { _ in }).mode, .create, "the Meals tab's")
    }
}
