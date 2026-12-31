// The words that are units, and the shopping list's quick-add box, which needs
// to know them: "2 tins tomatoes" is two tins, "2 red onions" is two onions
// (#338). The server owns the vocabulary (backend/app/services/units.py) and
// accepts any word as a unit, so a wrong guess here is stored rather than
// refused. test_web_client.py keeps this list in step with it.
//
// It includes the ones the server turns down, cups and ounces, because the
// refusal says what to convert to; as part of a name they would slip through.
export const UNIT_WORDS = new Set(
  `
  g gram grams kg kilogram kilograms
  ml millilitre millilitres milliliter milliliters l litre litres liter liters
  mm cm in inch inches
  tsp tsps teaspoon teaspoons tbsp tbsps tablespoon tablespoons
  item items x pc pcs piece pieces
  bag bags ball balls block blocks bottle bottles bunch bunches can cans
  carton cartons clove cloves cube cubes dash dashes fillet fillets
  glass glasses handful handfuls head heads jar jars knob knobs leaf leaves
  nest nests pack packs package packages packet packets pinch pinches pot pots
  pouch pouches punnet punnets rasher rashers sachet sachets sheet sheets
  slice slices sprig sprigs stalk stalks stick sticks tin tins tinned tub tubs
  wedge wedges
  cup cups oz ounce ounces floz lb lbs pound pounds
  pint pints quart quarts gallon gallons
  `
    .trim()
    .split(/\s+/)
    .concat("fl oz"),
);

/** "2 l milk", "500g flour", "2 tins of chopped tomatoes", "6 eggs" or plain
 *  "milk", as the body of an add. A number with no unit after it is a count,
 *  which the API calls "item". */
export function parseQuick(text) {
  const amount = text.match(/^(\d+(?:[.,]\d+)?)(\s*)(.+)$/);
  // A comma is a decimal point ("1,5 kg") unless it groups thousands, as in
  // "1,500 g". Not after a zero: "0,250 kg" is a quarter. Left in the name it
  // would be worse than a wrong guess, because the server cuts a name at its
  // first comma and saves a food called "1". The iPhone app reads it the same.
  const point = amount && /^[1-9]\d{0,2},\d{3}$/.test(amount[1]) ? "" : ".";
  const quantity = amount ? parseFloat(amount[1].replace(",", point)) : 0;
  if (!(quantity > 0)) return { name: text }; // "milk", and "00 flour"
  const [, , space, rest] = amount;

  // A unit is only one with a food after it, so "4 rashers" stays countable.
  const measured = rest.match(/^(fl\.?\s*oz|[a-z]+)\.?\s+(?:of\s+)?(.+)$/i);
  if (measured) {
    const unit = measured[1].toLowerCase().replace(/^fl\.?\s*oz$/, "fl oz");
    if (UNIT_WORDS.has(unit)) return { name: measured[2], quantity, unit, raw: text };
  }
  // "7up" and "100% cocoa" are names that start with a number.
  return space ? { name: rest, quantity, unit: "item", raw: text } : { name: text };
}
