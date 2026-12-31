import Foundation

/// The quantity/unit convention (decision Q2) as the app needs to know it:
/// what to offer in a picker, and how to read an amount out of free text.
///
/// The vocabulary is a *convenience*, never a gate — `unit` stays a plain
/// String everywhere so a unit the server knows and this build doesn't can
/// still be typed, sent and displayed.
enum MealsUnits {
    /// Metric first (canonical g/ml, plus the kg/l the API converts for us),
    /// then spoons (stored as ml and shown back as spoons, Q28), then the
    /// natural counts people actually shop in.
    static let common = ["g", "kg", "ml", "l", "tsp", "tbsp", "item", "tin", "pack", "clove", "bunch", "slice", "jar", "bottle"]

    /// Units the API rejects, with the conversion it will quote back. Checked
    /// as the user types so the correction arrives at the field rather than
    /// after the whole meal or recipe fails to save, and before a quick add is
    /// queued: the offline queue drops whatever the server refuses (Q11).
    ///
    /// Every key of the backend's `BANNED_UNITS` (`app/services/units.py`),
    /// plurals included, each with the conversion quoted there. There is no
    /// iOS job in CI, so `backend/tests/unit/test_ios_units.py` keeps the two
    /// in step from the side that does run.
    static let rejected: [String: String] = [
        "cup": "1 cup = 240 ml",
        "cups": "1 cup = 240 ml",
        "oz": "1 oz = 28 g",
        "ounce": "1 oz = 28 g",
        "ounces": "1 oz = 28 g",
        "lb": "1 lb = 454 g",
        "lbs": "1 lb = 454 g",
        "pound": "1 lb = 454 g",
        "pounds": "1 lb = 454 g",
        "pint": "1 UK pint = 568 ml",
        "pints": "1 UK pint = 568 ml",
        "fl oz": "1 fl oz = 28 ml",
        "floz": "1 fl oz = 28 ml",
        "quart": "1 quart = 946 ml",
        "gallon": "1 gallon = 3785 ml",
    ]

    /// The words a quick add reads as a unit: "2 tins tomatoes" is tins, "2 red
    /// onions" is two of something called red onions (#338). Only for reading
    /// free text. The amount fields take any word, as the server does.
    ///
    /// The server's own vocabulary (`app/services/units.py`), every plural and
    /// synonym spelled out, with `rejected` read as units too so that "2 cups
    /// flour" is answered with the conversion. `backend/tests/unit/
    /// test_ios_quick_add.py` keeps the two in step.
    static let known: Set<String> = [
        "g", "gram", "grams", "kg", "kilogram", "kilograms", "ml", "milliliter", "millilitre", "milliliters",
        "millilitres", "l", "liter", "litre", "liters", "litres",
        "tsp", "tsps", "teaspoon", "teaspoons", "tbsp", "tbsps", "tablespoon", "tablespoons",
        "bag", "bags", "ball", "balls", "block", "blocks", "bottle", "bottles", "bunch", "bunches", "can",
        "cans", "carton", "cartons", "clove", "cloves", "cube", "cubes", "dash", "dashes", "fillet",
        "fillets", "glass", "glasses", "handful", "handfuls", "head", "heads", "item", "items", "jar", "jars",
        "knob", "knobs", "leaf", "leaves", "nest", "nests", "pack", "package", "packages", "packet",
        "packets", "packs", "pinch", "pinches", "pot", "pots", "pouch", "pouches", "punnet", "punnets",
        "rasher", "rashers", "sachet", "sachets", "sheet", "sheets", "slice", "slices", "sprig", "sprigs",
        "stalk", "stalks", "stick", "sticks", "tin", "tins", "tub", "tubs", "wedge", "wedges",
        "tinned", "pc", "pcs", "piece", "pieces", "x",
        // Plurals of a banned unit that the server lets through as a count.
        "gallons", "quarts",
    ]

    static func isKnown(_ word: String) -> Bool {
        let word = word.lowercased()
        return known.contains(word) || rejected[word] != nil
    }

    /// A stick is a count of celery or cinnamon and 113 g of butter (#187),
    /// so the server refuses it only when the food is butter. Earlier builds
    /// refused every stick, which was stricter than the server but never
    /// queued anything it would drop.
    static let butterStick = "1 stick of butter = 113 g"

    /// What a spoon holds; the server stores spoons as ml at these (Q28).
    static let spoonML: [String: Double] = ["tsp": 5, "tbsp": 15]

    /// nil when the unit is fine; otherwise the conversion to show.
    ///
    /// Past the banned list, the server takes any word at all as a natural
    /// unit, in any script, with spaces or hyphens inside it. What it refuses
    /// is anything else ("l.", "2kg"), so that is refused here too; a word
    /// this build has never heard of is still the server's business.
    static func rejection(for unit: String?, of name: String? = nil) -> String? {
        guard let unit else { return nil }
        let cleaned = unit.lowercased().trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty else { return nil }
        if let conversion = rejected[cleaned] { return conversion }
        if cleaned == "stick" || cleaned == "sticks", isButter(name) { return butterStick }
        let word = cleaned.filter { $0 != " " && $0 != "-" }
        guard !word.isEmpty, word.allSatisfy(\.isLetter) else { return "“\(cleaned)” isn't a unit" }
        return nil
    }

    /// Mirrors `is_butter` in `app/services/units.py`: the whole word, so
    /// buttermilk and butternut squash are still counted in sticks.
    static func isButter(_ name: String?) -> Bool {
        guard let name else { return false }
        let words = name.lowercased().split { !$0.isLetter }
        return words.contains("butter") || words.contains("margarine")
    }

    /// nil when the API will take the amount; otherwise what to say. Zero and
    /// negatives are refused there, and so is what `Double` will happily read
    /// out of "inf" or "nan": neither can even be written as JSON.
    static func rejection(forAmount quantity: Double?) -> String? {
        guard let quantity else { return nil }
        return quantity.isFinite && quantity > 0 ? nil : "An amount has to be a number above zero"
    }

    /// How an amount is written, in the app's own lists and in the editor's
    /// field: "2", "1.5", and "1e+20" for the absurd. Never `Int(value)` on its
    /// own, which traps past Int.max and on infinity. The server stores and
    /// serves amounts that large, so one such line would crash the Shopping
    /// tab on every phone in the household. Plain rather than localised, so
    /// the editor can read back what it wrote.
    static func amountText(_ value: Double) -> String {
        if let whole = Int(exactly: value) { return String(whole) }
        return String(value)
    }

    /// "×1.5", to two decimal places. One portion of a recipe for six is
    /// stored as 0.16666666666666666, which is right for the sums and silly to
    /// read. Display only: `amountText` stays exact, because editors read it back.
    static func scaleText(_ scale: Double) -> String {
        "×\(amountText((scale * 100).rounded() / 100))"
    }
}

/// Reads "200 g frozen peas" (and, since #30, "frozen peas 200g") into its
/// parts. Used by the shopping list's quick add and by the meal editor's side
/// entry, which is why it lives here rather than in either view.
///
/// The glued form is the one people type off a packet, and the old parser
/// silently folded it into the *name*, minting a canonical ingredient called
/// "frozen peas 200g". A word is a unit only if it is a known one
/// (`MealsUnits.known`); any other stays in the name, so "2 red onions" is a
/// count of red onions (#338). Anything genuinely ambiguous ("size 3 nappies")
/// still comes back as a bare name: the explicit amount fields are the answer
/// there, not more guessing.
enum QuantityParser {
    static func parse(_ text: String) -> (name: String, quantity: Double?, unit: String?) {
        let words = text.split(separator: " ").map(String.init)
        guard words.count >= 2 else { return (text, nil, nil) }

        // "frozen peas 200 g", and "milk 10 fl oz"
        for length in [2, 1] where words.count >= length + 2 {
            let unit = words.suffix(length).joined(separator: " ")
            // "rice 1 kg," is still an amount, refused below for its comma
            // rather than saved as a food called "rice 1 kg,".
            let bare = unit.trimmingCharacters(in: .punctuationCharacters)
            if MealsUnits.isKnown(bare), let quantity = number(words[words.count - length - 1]) {
                return (words.dropLast(length + 1).joined(separator: " "), quantity, unit)
            }
        }
        // "200 g frozen peas"
        for length in [2, 1] where words.count >= length + 2 {
            let unit = words[1...length].joined(separator: " ")
            if MealsUnits.isKnown(unit), let quantity = number(words[0]) {
                return (words.dropFirst(length + 1).joined(separator: " "), quantity, unit)
            }
        }
        // "frozen peas 200g"
        if let glued = splitGlued(words[words.count - 1]) {
            return (words.dropLast().joined(separator: " "), glued.0, glued.1)
        }
        // "200g frozen peas"
        if let glued = splitGlued(words[0]) {
            return (words.dropFirst().joined(separator: " "), glued.0, glued.1)
        }
        // "6 eggs", "2 red onions": a count of a thing, which is a natural
        // unit (Q2). Without this the whole string becomes an ingredient
        // named "6 eggs".
        if let quantity = number(words[0]) {
            return (words.dropFirst().joined(separator: " "), quantity, "item")
        }
        return (text, nil, nil)
    }

    /// "200g" → (200, "g"). nil for anything that isn't digits then a unit:
    /// "7up" is a drink.
    private static func splitGlued(_ word: String) -> (Double, String)? {
        let digits = word.prefix { $0.isNumber || $0 == "." || $0 == "," }
        let rest = String(word.dropFirst(digits.count))
        guard MealsUnits.isKnown(rest), let quantity = number(String(digits)) else { return nil }
        return (quantity, rest)
    }

    /// An amount as people type one: "2", "1.5", "1,5". Only digits, so the
    /// "nan" of "nan bread" isn't the number `Double` would make of it. A sign
    /// is read so that "-1 l" is refused rather than becoming a name.
    ///
    /// A comma before exactly three digits groups thousands ("1,500 g"), except
    /// after a zero ("0,250 kg"). Left in the name it would be worse than a
    /// wrong guess: the server cuts a name at its first comma, and saves a food
    /// called "1". The web app reads it the same.
    private static func number(_ word: String) -> Double? {
        if word.wholeMatch(of: /[1-9]\d{0,2},\d{3}/.asciiOnlyDigits()) != nil {
            return Double(word.replacing(",", with: ""))
        }
        guard word.wholeMatch(of: /-?(\d+(\.\d*)?|\.\d+|\d+,\d{1,2}|0,\d+|\d+,\d{4,})/.asciiOnlyDigits()) != nil
        else { return nil }
        return Double(word.replacing(",", with: "."))
    }
}
