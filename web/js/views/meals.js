// Meals: the thing you actually put on a plan. One or more recipes (with an
// optional scale) plus loose ingredients — "cottage pie with peas & carrots".

import { api } from "../api.js";
import { action, confirmDialog, debounce, emptyState, fmtRel, foodEmoji, html, loadError, onSubmit, page, render, searchPicker, skeleton, toast } from "../dom.js";
import { linesEditor } from "./lines.js";

let query = { search: "", slot: "" };

// The slots every meal editor offers, in meal-of-the-day order — the same
// list and order the API stores them in (services/slots.py). A meal can fill
// any number of them: "breakfast or lunch" is one meal, not two.
const SUGGESTED_SLOTS = ["breakfast", "lunch", "dinner", "snack", "other"];

function bySlotOrder(slots) {
  return [...slots].sort(compareSlot);
}

// Suggested slots by their place in the day, anything else after them
// alphabetically.
function compareSlot(a, b) {
  const [i, j] = [SUGGESTED_SLOTS.indexOf(a), SUGGESTED_SLOTS.indexOf(b)];
  if (i >= 0 && j >= 0) return i - j;
  if (i >= 0 || j >= 0) return i >= 0 ? -1 : 1;
  return a < b ? -1 : a > b ? 1 : 0;
}

// A list of slots compares one slot at a time, so "breakfast" comes before
// "breakfast or lunch", which comes before "lunch". The plan page's sections
// run in this order, as the iPhone app's do (MealSlots in Models.swift).
export function compareSlotLists(a, b) {
  for (let k = 0; k < Math.min(a.length, b.length); k++) {
    const order = compareSlot(a[k], b[k]);
    if (order !== 0) return order;
  }
  return a.length - b.length;
}

function slotChips(meal) {
  return meal.slots.map((slot) => html`<span class="chip">${slot}</span>`);
}

// One portion of a recipe for six is stored as 0.16666666666666666, which is
// right for the sums and silly to read.
function scaleText(scale) {
  return `×${Number(scale.toFixed(2))}`;
}

// Whether the portions were changed in the form. The number shown is the scale
// rounded to whole portions (×1.3 of a recipe for 4 reads as 5), so sending it
// back untouched would change the scale: a rename has to leave it alone (#342).
const rescaled = (entry) => entry.servings && entry.wanted !== entry.shown;

// The multiplier behind a portion count, shown next to it because the
// shopping list works in multiples and "×1.5" is how batch cooking is said.
function timesLabel(entry) {
  const scale = rescaled(entry) ? entry.wanted / entry.servings : entry.scale;
  return scale === 1 ? "" : scaleText(scale);
}

// Up to four of the meal's recipe photos as the card's picture, so a meal
// looks like its food the way a recipe card does. A meal with no
// photographed recipe shows its emoji where the photo would be.
function mealPhotos(meal) {
  const urls = meal.recipes.map((r) => r.image_url).filter(Boolean).slice(0, 4);
  if (urls.length === 0) return html`<div class="r-img" aria-hidden="true">${foodEmoji(meal.name)}</div>`;
  return html`
    <div class="r-img photo-mosaic" data-n="${urls.length}" aria-hidden="true">
      ${urls.map((url) => html`<img src="${url}" alt="" loading="lazy">`)}
    </div>
  `;
}

// The small square a meal gets where it sits in a row (the plan, the add-a-meal
// picker): its first recipe photo, or its emoji when no recipe has one. One
// photo rather than the card's mosaic, because four at this size are noise.
export function mealThumb(meal) {
  const url = meal.recipes.map((r) => r.image_url).find(Boolean);
  return html`
    <span class="m-thumb" aria-hidden="true">${url ? html`<img src="${url}" alt="" loading="lazy">` : foodEmoji(meal.name)}</span>
  `;
}

// What a meal is made of, in one line: its recipes and whatever it takes from
// the freezer (Q30), or "loose ingredients" when it is only those.
export function mealMakeup(meal) {
  const frozen = (meal.from_freezer ?? []).map((line) => `🧊 ${line.label}`);
  return [...meal.recipes.map((r) => r.title), ...frozen].join(" + ") || "loose ingredients";
}

export const renderMeals = page(async (root) => {
  render(root, html`
    <div class="page">
      <div class="page-head">
        <div>
          <h1>Meals</h1>
          <p class="sub" data-count>&nbsp;</p>
        </div>
        <div class="page-actions"><a class="btn" href="#/meals/new">＋ New meal</a></div>
      </div>

      <div class="toolbar">
        <input type="search" placeholder="Search meals…  ( / )" value="${query.search}" data-search>
        <span class="facet-chips" data-slots></span>
      </div>

      <div data-results>${skeleton()}</div>
    </div>
  `);

  // Filter changes redraw the results (and the data-derived count and slot
  // chips) only — the toolbar stays put so typing in the search box never
  // loses the input, its focus, or the caret.
  const results = root.querySelector("[data-results]");
  const slotsBox = root.querySelector("[data-slots]");
  const count = root.querySelector("[data-count]");
  let seq = 0;
  const refresh = async () => {
    const ticket = ++seq;
    try {
      const meals = await api("/meals", {
        query: { search: query.search || undefined, slot: query.slot || undefined },
      });
      if (ticket !== seq) return; // a newer filter overtook this fetch
      count.textContent = `${meals.length} to choose from`;

      const slots = bySlotOrder([...new Set(meals.flatMap((m) => m.slots))]);
      render(slotsBox, html`${slots.map((slot) => html`<button class="chip click ${query.slot === slot ? "on" : ""}" data-slot="${slot}">${slot}</button>`)}`);
      for (const chip of slotsBox.querySelectorAll("[data-slot]")) {
        chip.onclick = () => {
          query.slot = query.slot === chip.dataset.slot ? "" : chip.dataset.slot;
          refresh();
        };
      }

      render(results, meals.length === 0
        ? emptyState("🍽️", "No meals yet", "A meal is a recipe (or a few) with any extras — make one and it becomes a plan option.", html`<a class="btn" href="#/meals/new">＋ New meal</a>`)
        : html`
            <div class="recipe-grid">
              ${meals.map(
                (meal) => html`
                  <a class="recipe-card" href="#/meals/${meal.id}">
                    ${mealPhotos(meal)}
                    <div class="r-body">
                      <div class="r-title">${meal.name}</div>
                      <div class="r-sub">
                        ${mealMakeup(meal)}
                        ${meal.loose_ingredients.length > 0 && (meal.recipes.length > 0 || meal.from_freezer?.length > 0) ? " + extras" : ""}
                      </div>
                      <div class="r-meta">
                        ${slotChips(meal)}
                        ${meal.times_cooked > 0
                          ? html`<span class="chip red">cooked ${meal.times_cooked}×</span>`
                          : html`<span class="chip green">new</span>`}
                      </div>
                    </div>
                  </a>
                `,
              )}
            </div>
          `);
    } catch (error) {
      if (ticket === seq) loadError(results, error, refresh);
    }
  };

  const search = root.querySelector("[data-search]");
  search.oninput = debounce(() => {
    query.search = search.value.trim();
    refresh();
  });

  await refresh();
});

export const renderMealDetail = page(async (root, mealId) => {
  render(root, skeleton());
  const meal = await api(`/meals/${mealId}`);

  render(root, html`
    <div class="page narrow">
      <div class="crumb"><a href="#/meals">← Meals</a></div>
      <div class="page-head">
        <div>
          <h1>${foodEmoji(meal.name)} ${meal.name}</h1>
          <div class="meta-chips">
            ${slotChips(meal)}
            ${meal.times_cooked > 0
              ? html`<span class="chip red">cooked ${meal.times_cooked}× · last ${fmtRel(meal.last_cooked_at)}</span>`
              : html`<span class="chip green">never cooked</span>`}
          </div>
        </div>
        <div class="page-actions">
          <button class="btn" data-to-plan>🍲 Put it on the plan</button>
          <a class="btn ghost" href="#/meals/${meal.id}/edit">Edit</a>
          <button class="btn danger" data-del>Delete</button>
        </div>
      </div>

      ${meal.recipes.length > 0 &&
      html`
        <div class="section">
          <h2>Recipes</h2>
          <ul class="row-list">
            ${meal.recipes.map(
              (recipe) => html`
                <a class="row-card" href="#/recipes/${recipe.id}">
                  <span class="rc-emoji" aria-hidden="true">📖</span>
                  <div class="rc-main">
                    <div class="rc-title">${recipe.title}${recipe.scale && recipe.scale !== 1 ? html` <span class="chip butter">${scaleText(recipe.scale)}</span>` : ""}</div>
                    <div class="rc-sub">${recipe.scaled_servings ?? recipe.servings ? `serves ${recipe.scaled_servings ?? recipe.servings}` : ""}${recipe.times_cooked > 0 ? ` · cooked ${recipe.times_cooked}×` : ""}</div>
                  </div>
                </a>
              `,
            )}
          </ul>
        </div>
      `}

      ${meal.from_freezer?.length > 0 &&
      html`
        <div class="section">
          <h2>From the freezer</h2>
          <ul class="row-list">
            ${meal.from_freezer.map(
              (line) => html`
                <a class="row-card" href="#/freezer">
                  <span class="rc-emoji" aria-hidden="true">🧊</span>
                  <div class="rc-main">
                    <div class="rc-title">${line.label} <span class="chip butter">×${line.portions}</span></div>
                    <div class="rc-sub">${line.freezer_item_id
                      ? `${line.portions_left} left in the freezer · frozen ${line.frozen_on} · nothing to buy`
                      : "eaten up, no longer in the freezer"}</div>
                  </div>
                </a>
              `,
            )}
          </ul>
        </div>
      `}

      ${meal.loose_ingredients.length > 0 &&
      html`
        <div class="section">
          <h2>Extras</h2>
          <div class="card">
            <ul class="ing-list">
              ${meal.loose_ingredients.map(
                (line) => html`<li><span class="qty">${line.display}</span><span>${line.aisle} ${line.name}</span></li>`,
              )}
            </ul>
          </div>
        </div>
      `}
    </div>
  `);

  const toPlan = root.querySelector("[data-to-plan]");
  toPlan.onclick = () => action(toPlan, async () => {
    let plan;
    try {
      plan = await api("/plans/current");
    } catch (error) {
      if (error.status !== 404) throw error;
      plan = await api("/plans", { method: "POST", body: { label: "This week" } });
    }
    try {
      await api(`/plans/${plan.id}/meals`, { method: "POST", body: { meal_id: meal.id } });
      toast("On the plan — ingredients joined the shopping list.", "ok");
    } catch (error) {
      if (error.status !== 409) throw error;
      toast("Already on the plan.", "ok");
    }
  });

  const del = root.querySelector("[data-del]");
  del.onclick = () => action(del, async () => {
    const ok = await confirmDialog({
      title: `Delete “${meal.name}”?`,
      body: "It comes off any plan it is on, and its share leaves the shopping list. Recipes stay in the library; cooked history stays on the record.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await api(`/meals/${meal.id}`, { method: "DELETE" });
    toast("Meal deleted.", "ok");
    if (root.isConnected) window.location.hash = "#/meals";
  });
});

export const renderMealEditor = page(async (root, mealId) => {
  render(root, skeleton());
  const [meal, stock] = await Promise.all([mealId ? api(`/meals/${mealId}`) : null, api("/freezer")]);
  // Freezer batches by id, portions this meal takes from each (0 = none). A
  // line whose batch has been eaten up has no id and is not offered again,
  // but it is sent back by its label so an edit never loses it.
  const frozen = new Map(stock.items.map((item) => [item.id, 0]));
  for (const line of meal?.from_freezer ?? []) {
    if (line.freezer_item_id && frozen.has(line.freezer_item_id)) frozen.set(line.freezer_item_id, line.portions);
  }
  const eatenUp = (meal?.from_freezer ?? [])
    .filter((line) => !line.freezer_item_id)
    .map(({ label, portions }) => ({ label, portions }));
  // `servings` is the recipe's own figure and never changes; `wanted` is how
  // many this meal is for, and `shown` what that was when it was drawn. When the recipe says how many it serves we ask in
  // portions and let the server do the division (issue #53) — a multiplier is
  // only the right question when there's nothing to divide by.
  let picked = meal
    ? meal.recipes.map((r) => ({
        recipe_id: r.id,
        title: r.title,
        servings: r.servings ?? null,
        scale: r.scale ?? 1,
        wanted: r.scaled_servings ?? r.servings ?? null,
        shown: r.scaled_servings ?? r.servings ?? null,
      }))
    : [];

  // A slot typed in before the picker existed ("batch-cook") stays on offer,
  // so saving the meal never drops it unasked.
  const chosen = meal?.slots ?? [];
  const slotOptions = bySlotOrder([...new Set([...SUGGESTED_SLOTS, ...chosen])]);

  render(root, html`
    <div class="page narrow">
      <div class="crumb"><a href="${meal ? `#/meals/${meal.id}` : "#/meals"}">← ${meal ? meal.name : "Meals"}</a></div>
      <div class="page-head"><h1>${meal ? "Edit meal" : "New meal"}</h1></div>
      <form class="card" data-f>
        <div class="form-row">
          <label class="field"><span>Name</span>
            <input type="text" name="name" required value="${meal?.name ?? ""}" placeholder="Cottage pie with peas"></label>
        </div>

        <fieldset class="field slot-picker">
          <legend class="field-label">When (pick any)</legend>
          ${slotOptions.map(
            (slot) => html`<label class="chip click"><input type="checkbox" name="slots" value="${slot}" ${chosen.includes(slot) ? "checked" : ""}>${slot}</label>`,
          )}
        </fieldset>

        <div class="field-label">Recipes</div>
        <div data-picked></div>
        <input type="search" placeholder="Search the library to add a recipe…" data-recipe-q autocomplete="off">
        <ul class="picker-list" data-recipe-results></ul>

        ${stock.items.length > 0 &&
        html`
          <div class="field-label">From the freezer (already cooked, nothing to buy)</div>
          <ul class="picker-list">
            ${stock.items.map(
              (item) => html`
                <li>
                  <span aria-hidden="true">🧊</span>
                  <div class="p-main">
                    <div class="p-title">${item.label}</div>
                    <div class="p-sub">${item.portions} left · frozen ${item.frozen_on}</div>
                  </div>
                  <label class="check-line" title="Portions this meal takes from the batch (0 for none)">portions
                    <input type="number" step="1" min="0" max="${Math.max(item.portions, frozen.get(item.id))}" value="${frozen.get(item.id)}" data-frozen="${item.id}" class="scale-input"></label>
                </li>
              `,
            )}
          </ul>
        `}

        <div class="field-label" data-extras-label>Extras (loose ingredients — the peas and carrots)</div>
        <div data-lines></div>

        <div class="dialog-actions">
          <a class="btn ghost" href="${meal ? `#/meals/${meal.id}` : "#/meals"}">Cancel</a>
          <button class="btn" type="submit">${meal ? "Save changes" : "Create meal"}</button>
        </div>
      </form>
    </div>
  `);

  const pickedBox = root.querySelector("[data-picked]");
  const drawPicked = () => {
    render(pickedBox, html`
      ${picked.length === 0 && html`<p class="sub">No recipes — a meal can be loose ingredients alone.</p>`}
      <ul class="picker-list">
        ${picked.map(
          (entry, index) => html`
            <li>
              <span aria-hidden="true">📖</span>
              <div class="p-main"><div class="p-title">${entry.title}</div></div>
              ${entry.servings
                ? html`<label class="check-line" title="How many this meal is for — the recipe serves ${entry.servings}">serves
                    <input type="number" step="1" min="1" max="${Math.max(100, entry.shown)}" value="${entry.wanted}" data-wanted="${index}" class="scale-input">
                    <span class="sub" data-times="${index}">${timesLabel(entry)}</span></label>`
                : html`<label class="check-line" title="Scale — ×2 for batch cooking">×
                    <input type="number" step="0.5" min="0.5" value="${entry.scale}" data-scale="${index}" class="scale-input"></label>`}
              <button type="button" class="icon-btn warm" data-unpick="${index}">remove</button>
            </li>
          `,
        )}
      </ul>
    `);
    for (const input of pickedBox.querySelectorAll("[data-scale]")) {
      input.oninput = () => {
        picked[Number(input.dataset.scale)].scale = Number(input.value) || 1;
      };
    }
    for (const input of pickedBox.querySelectorAll("[data-wanted]")) {
      input.oninput = () => {
        const index = Number(input.dataset.wanted);
        const entry = picked[index];
        entry.wanted = Number(input.value) || entry.shown;
        // Keep the multiplier visible: batch cooking is still how people talk
        // about it, and it's the number the shopping list actually uses.
        pickedBox.querySelector(`[data-times="${index}"]`).textContent = timesLabel(entry);
      };
    }
    for (const button of pickedBox.querySelectorAll("[data-unpick]")) {
      button.onclick = () => {
        picked.splice(Number(button.dataset.unpick), 1);
        drawPicked();
      };
    }
  };
  drawPicked();

  const results = root.querySelector("[data-recipe-results]");
  const recipeQuery = root.querySelector("[data-recipe-q]");
  const find = (search) => (search ? api("/recipes", { query: { search } }) : null);
  const draw = (recipes) => {
    if (!recipes) {
      render(results, "");
      return;
    }
    render(results, html`
      ${recipes.length === 0 && html`<li><span class="p-sub">Nothing in the library matches.</span></li>`}
      ${recipes.slice(0, 6).map((recipe) => {
        const already = picked.some((p) => p.recipe_id === recipe.id);
        return html`
          <li>
            <span aria-hidden="true">📖</span>
            <div class="p-main"><div class="p-title">${recipe.title}</div></div>
            ${already ? html`<span class="chip green">added</span>` : html`<button type="button" class="btn small" data-add-recipe="${recipe.id}" data-title="${recipe.title}" data-servings="${recipe.servings ?? ""}">Add</button>`}
          </li>
        `;
      })}
    `);
    for (const button of results.querySelectorAll("[data-add-recipe]")) {
      button.onclick = () => {
        const servings = Number(button.dataset.servings) || null;
        picked.push({
          recipe_id: button.dataset.addRecipe,
          title: button.dataset.title,
          servings,
          scale: 1,
          wanted: servings,
          shown: servings,
        });
        recipeQuery.value = "";
        searchRecipes(); // nothing typed: clears the results
        drawPicked();
      };
    }
  };
  const searchRecipes = searchPicker({ input: recipeQuery, results, find, draw });

  const lines = linesEditor(root.querySelector("[data-lines]"), meal?.loose_ingredients ?? []);

  const editor = root.querySelector("[data-f]");
  // Enter in a portions box means "that's the number", not "save the meal".
  editor.onkeydown = (event) => {
    if (event.key === "Enter" && event.target.matches(".scale-input")) event.preventDefault();
  };
  onSubmit(editor, async (form) => {
    const body = {
      name: form.get("name").trim(),
      slots: form.getAll("slots"),
      // One key or the other per recipe — the API refuses both together.
      recipes: picked.map((entry) =>
        rescaled(entry)
          ? { recipe_id: entry.recipe_id, servings: entry.wanted }
          : { recipe_id: entry.recipe_id, scale: entry.scale },
      ),
      loose_ingredients: lines.read(),
    };
    // Sent only when the picks changed, so renaming a meal or changing its
    // sides never rewrites what it takes from the freezer.
    const picks = [...root.querySelectorAll("[data-frozen]")].map((input) => ({
      freezer_item_id: input.dataset.frozen,
      portions: Math.max(0, Math.round(Number(input.value) || 0)),
    }));
    if (!meal || picks.some((pick) => pick.portions !== frozen.get(pick.freezer_item_id))) {
      body.from_freezer = [...picks.filter((pick) => pick.portions > 0), ...eatenUp];
    }
    const saved = meal
      ? await api(`/meals/${meal.id}`, { method: "PATCH", body })
      : await api("/meals", { method: "POST", body });
    toast(meal ? "Saved — any plan using it resyncs the list." : "Meal created.", "ok");
    if (root.isConnected) window.location.hash = `#/meals/${saved.id}`;
  });
});
