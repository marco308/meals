// Repeatable ingredient-line rows, shared by the recipe editor and the meal
// editor's loose ingredients. Quantities follow the server's convention:
// metric (g/kg/ml/l), spoons (stored as ml, Q28) or a count of a natural
// unit — the API's 422 explains any conversion, so the editor doesn't police
// units itself.

import { api } from "../api.js";
import { html, render, toast } from "../dom.js";

const UNIT_SUGGESTIONS = ["g", "kg", "ml", "l", "tsp", "tbsp", "item", "tin", "clove", "bunch", "head", "pack", "jar", "slice", "stick", "sprig", "leaf", "sheet", "sausage", "egg"];

const SPOON_ML = { tsp: 5, tbsp: 15 };

// A line written in spoons comes back as ml with the spoon beside it (Q28):
// edit it in the spoons it was written in, so saving it unchanged keeps them.
export function editable(line) {
  const size = line.unit === "ml" && line.quantity !== null ? SPOON_ML[line.display_unit] : undefined;
  return size ? { quantity: line.quantity / size, unit: line.display_unit } : { quantity: line.quantity, unit: line.unit };
}

// Reordering compares amounts across units, so put each on one footing first:
// kg and l in grams and millilitres, spoons in millilitres. A count ("2 tins")
// stays a count. It is a rough comparison on purpose, only good enough to put
// the big amounts at the top.
const TO_BASE = { kg: 1000, g: 1, l: 1000, ml: 1, ...SPOON_ML };
const foldName = (name) => name.trim().toLowerCase();

// #278: measured lines first, then lines with no amount, then the household's
// staples, biggest amount first within each group. Array sort is stable, so
// ties (and every unmeasured line) keep the order they had.
export function reorderLines(lines, isStaple) {
  const group = (line) => (isStaple(line) ? 2 : line.quantity !== null ? 0 : 1);
  const amount = (line) =>
    line.quantity === null ? -Infinity : line.quantity * (TO_BASE[foldName(line.unit ?? "")] ?? 1);
  return [...lines].sort((a, b) => group(a) - group(b) || amount(b) - amount(a));
}

export function linesEditor(container, initial = [], { reorder = false } = {}) {
  let lines = initial.map((line) => ({
    name: line.name,
    ...editable(line),
    raw: line.raw ?? null,
    dirty: false,
    // What the server said about this ingredient, valid while the name is
    // still the one it said it about.
    staple: line.is_staple ? foldName(line.name) : null,
  }));
  if (lines.length === 0) lines.push(blank());

  function blank() {
    return { name: "", quantity: null, unit: null, raw: null, dirty: true, staple: null };
  }

  // A wholly blank row is dropped by read(), so it must never block submit;
  // `required` on the name only guards rows that would otherwise lose typed
  // qty/unit data silently.
  const hasContent = (line) => line.quantity !== null || (line.unit ?? "").trim() !== "" || line.name.trim() !== "";

  function draw() {
    render(container, html`
      <datalist id="unit-suggestions">
        ${UNIT_SUGGESTIONS.map((u) => html`<option value="${u}"></option>`)}
      </datalist>
      ${lines.map(
        (line, index) => html`
          <div class="line-row" data-index="${index}">
            <input type="number" step="any" min="0" placeholder="qty" value="${line.quantity ?? ""}" data-k="quantity" aria-label="Quantity">
            <input type="text" placeholder="unit" value="${line.unit ?? ""}" list="unit-suggestions" data-k="unit" aria-label="Unit">
            <input type="text" placeholder="ingredient" value="${line.name}" data-k="name" aria-label="Ingredient" ${hasContent(line) ? "required" : ""}>
            <button type="button" class="icon-btn warm" data-drop tabindex="-1" title="Remove line">✕</button>
          </div>
        `,
      )}
      <div class="line-actions">
        <button type="button" class="icon-btn" data-more>＋ another ingredient</button>
        ${reorder && html`<button type="button" class="icon-btn" data-reorder title="Amounts first, biggest at the top, then lines with no amount, then staples. Nothing is saved until you press Save.">↕ Reorder ingredients</button>`}
      </div>
    `);

    for (const row of container.querySelectorAll(".line-row")) {
      const index = Number(row.dataset.index);
      for (const input of row.querySelectorAll("[data-k]")) {
        input.oninput = () => {
          const key = input.dataset.k;
          lines[index][key] = key === "quantity" ? (input.value === "" ? null : Number(input.value)) : input.value;
          // Hand-edited lines drop their scraped raw text — it no longer
          // describes what the row says.
          lines[index].dirty = true;
          row.querySelector('[data-k="name"]').required = hasContent(lines[index]);
        };
        if (input.dataset.k === "name") {
          input.onkeydown = (event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              if (index === lines.length - 1) {
                lines.push(blank());
                draw();
                container.querySelectorAll('[data-k="quantity"]')[lines.length - 1].focus();
              }
            }
          };
        } else {
          // Enter moves along the row. Left alone it submits the whole form,
          // halfway through writing an ingredient (#341).
          input.onkeydown = (event) => {
            if (event.key !== "Enter") return;
            event.preventDefault();
            input.nextElementSibling.focus();
          };
        }
      }
      row.querySelector("[data-drop]").onclick = () => {
        lines.splice(index, 1);
        if (lines.length === 0) lines.push(blank());
        draw();
      };
    }
    const reorderButton = container.querySelector("[data-reorder]");
    if (reorderButton) reorderButton.onclick = () => reorderDraft(reorderButton);
    container.querySelector("[data-more]").onclick = () => {
      lines.push(blank());
      draw();
      container.querySelectorAll('[data-k="quantity"]')[lines.length - 1].focus();
    };
  }

  // A row typed in (or renamed) here has no staple flag from the server, so
  // the household's staples are fetched once, the first time it is pressed.
  let staples = null;
  async function reorderDraft(button) {
    if (!staples) {
      button.disabled = true;
      try {
        const found = await api("/ingredients", { query: { staples_only: true } });
        staples = new Set(found.map((ingredient) => foldName(ingredient.name)));
      } catch {
        staples = new Set(); // fall back on what the rows already know
      } finally {
        button.disabled = false;
      }
    }
    const isStaple = (line) => staples.has(foldName(line.name)) || line.staple === foldName(line.name);
    const blanks = lines.filter((line) => !hasContent(line));
    const reordered = reorderLines(lines.filter(hasContent), isStaple);
    const moved = reordered.some((line, index) => line !== lines[index]);
    lines = [...reordered, ...blanks];
    if (lines.length === 0) lines.push(blank());
    draw();
    toast(moved ? "Reordered. Press Save to keep this order." : "Already in that order.", moved ? "ok" : "");
  }

  draw();

  return {
    read() {
      return lines
        .filter((line) => line.name.trim() !== "")
        .map((line) => ({
          name: line.name.trim(),
          quantity: line.quantity,
          // An amount with no unit is a count, which the API calls "item".
          unit: line.unit?.trim() || (line.quantity !== null ? "item" : null),
          raw: line.dirty ? null : line.raw,
        }));
    },
  };
}
