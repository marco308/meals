// The shopping list, in store-walking order. Every line knows why it exists
// (its sources), quantities are the server's derived truth, and checking off
// is optimistic — the strike-through should never wait for a round trip.

import { api, invalidateAisles } from "../api.js";
import { chooseDialog, emptyState, fmtDate, html, render, skeleton, toast } from "../dom.js";

let staplesMode = false;
let showExcluded = false;
let hideTicked = false;
const hideLabel = () => (hideTicked ? "👀 Show ticked" : "🙈 Hide ticked");

export async function renderShopping(root) {
  render(root, skeleton());
  const [list, markets] = await Promise.all([
    api("/shopping-list", {
      query: { include_staples: staplesMode || undefined, include_excluded: showExcluded || undefined },
    }),
    api("/supermarkets"),
  ]);

  // The staples check is its own screen: just the staples, nothing else,
  // matching the flow the skill teaches (include_staples → mark what's low).
  if (staplesMode) {
    renderStaplesCheck(root, list);
    return;
  }

  const ticked = list.items.filter((i) => i.checked && !i.excluded).length;
  const toGet = list.items.filter((i) => !i.excluded).length;
  const excluded = list.items.filter((i) => i.excluded);

  render(root, html`
    <div class="page ${hideTicked ? "hide-ticked" : ""}">
      <div class="page-head">
        <div>
          <h1>Shopping list</h1>
          <p class="sub">
            <span data-count>${toGet === 0 ? "nothing to get" : `${ticked} of ${toGet} in the trolley`}</span>
            ${list.hidden_staples > 0 ? ` · ${list.hidden_staples} ${list.hidden_staples === 1 ? "staple" : "staples"} waiting for a check` : ""}
            ${markets.length > 0
              ? html` · aisles for
                  <select class="market-pick" data-market aria-label="Sort the aisles for">
                    <option value="">default order</option>
                    ${markets.map((m) => html`<option value="${m.id}" ${m.is_active ? "selected" : ""}>${m.name}</option>`)}
                  </select>`
              : ""}
          </p>
        </div>
        <div class="page-actions">
          <button class="btn ghost" data-hide-ticked aria-pressed="${hideTicked ? "true" : "false"}">${hideLabel()}</button>
          <button class="btn ghost" data-staples>🧂 Staples check</button>
          <a class="btn ghost" href="#/list/archived">Previous shops</a>
          <button class="btn" data-new-list>New list</button>
        </div>
      </div>

      <form class="quick-add" data-add>
        <input type="text" name="q" placeholder="Add something — “milk”, “2 l milk”, “500 g flour”…" autocomplete="off">
        <button class="btn" type="submit">Add</button>
      </form>

      ${list.items.length === 0
        ? emptyState("🛒", "The list writes itself", "Add meals to the plan and their ingredients appear here, merged and sorted by aisle. Or add one-offs above.")
        : html`<div class="aisle-columns">${aisleGroups(list)}</div>`}
      <p class="menu-foot" data-all-ticked hidden>Everything on the list is in the trolley.</p>

      ${excluded.length > 0 &&
      html`
        <div class="section">
          <h2>Already have it (${excluded.length})</h2>
          <div>${excluded.map((item) => itemRow(item, true))}</div>
        </div>
      `}
      <p class="menu-foot">
        <button class="link-btn" data-show-excluded>
          ${showExcluded ? "hide the “already have it” pile" : "show the “already have it” pile"}
        </button>
      </p>
    </div>
  `);

  bind(root, list, markets);
  syncHidden(root);
}

function groupByAisle(items) {
  const groups = [];
  for (const item of items) {
    const last = groups[groups.length - 1];
    if (last && last.label === item.aisle_label) last.items.push(item);
    else groups.push({ emoji: item.aisle, label: item.aisle_label, items: [item] });
  }
  return groups;
}

function aisleGroups(list) {
  return groupByAisle(list.items.filter((i) => !i.excluded)).map(
    (group) => html`
      <section class="aisle-group">
        <div class="aisle-head">
          <span class="a-emoji" aria-hidden="true">${group.emoji}</span>
          <span class="a-label">${group.label}</span>
          <span class="a-count" data-aisle-count>${group.items.filter((i) => i.checked).length}/${group.items.length}</span>
        </div>
        <div>${group.items.map((item) => itemRow(item, false))}</div>
      </section>
    `,
  );
}

function itemRow(item, inExcludedPile) {
  const adhocOnly = item.sources.every((s) => s.ad_hoc);
  return html`
    <div class="shop-item ${item.checked ? "done" : ""}" data-item="${item.id}">
      <button class="tick" data-tick="${item.id}" aria-pressed="${item.checked}" aria-label="Got it"></button>
      <span class="qty">${item.display}</span>
      <div class="i-main">
        <span class="i-name">${item.name}</span>
        ${valueBadge(item)}
        ${item.is_staple && item.staple_needed && html`<span class="chip butter">low</span>`}
        <div class="i-why">${whyLine(item)}</div>
      </div>
      <div class="i-actions">
        ${inExcludedPile
          ? html`<button class="icon-btn" data-need="${item.id}">need it after all</button>`
          : html`<button class="icon-btn" data-have="${item.id}" title="Skip this shop without forgetting why it was needed">have it</button>`}
        ${!item.is_staple && html`<button class="icon-btn" data-make-staple="${item.ingredient_id}" data-name="${item.name}" title="Keep it at home: it waits in the staples check until you're low">staple</button>`}
        ${adhocOnly && html`<button class="icon-btn warm" data-del="${item.id}">delete</button>`}
      </div>
    </div>
  `;
}

function valueBadge(item) {
  if (item.value_tier === "premium") return html` <span class="value-badge" title="Worth paying up: ${item.value_note || "household verdict"}">⭐</span>`;
  if (item.value_tier === "budget") return html` <span class="value-badge" title="Own-brand is fine: ${item.value_note || "household verdict"}">💷</span>`;
  return "";
}

function whyLine(item) {
  const mealNames = [...new Set(item.sources.filter((s) => s.meal_name).map((s) => s.meal_name))];
  const adhoc = item.sources.some((s) => s.ad_hoc);
  const parts = [];
  if (mealNames.length > 0) parts.push(`for ${mealNames.slice(0, 2).join(" + ")}${mealNames.length > 2 ? ` + ${mealNames.length - 2} more` : ""}`);
  if (adhoc) parts.push(mealNames.length > 0 ? "and added by hand" : "added by hand");
  if (item.is_staple && !parts.length) parts.push("staple");
  return parts.join(" ");
}

function bind(root, list, markets) {
  root.querySelector("[data-staples]").onclick = () => {
    staplesMode = !staplesMode;
    renderShopping(root);
  };

  // "I'm in a different store today" — re-sort the walk without a settings trip.
  const picker = root.querySelector("[data-market]");
  if (picker) {
    picker.onchange = async () => {
      const activeId = markets.find((m) => m.is_active)?.id;
      try {
        if (picker.value) {
          await api(`/supermarkets/${picker.value}`, { method: "PATCH", body: { is_active: true } });
        } else if (activeId) {
          await api(`/supermarkets/${activeId}`, { method: "PATCH", body: { is_active: false } });
        }
        invalidateAisles();
        renderShopping(root);
      } catch (error) {
        toast(error.detail || error.message, "error");
      }
    };
  }
  // Hiding is a view of what is already on screen, so it flips in place: a
  // re-render would refetch the list and throw away the scroll position
  // halfway down an aisle. The other two toggles change the query, and do.
  const hideButton = root.querySelector("[data-hide-ticked]");
  hideButton.onclick = () => {
    hideTicked = !hideTicked;
    root.querySelector(".page").classList.toggle("hide-ticked", hideTicked);
    hideButton.textContent = hideLabel();
    hideButton.setAttribute("aria-pressed", String(hideTicked));
    syncHidden(root);
  };
  root.querySelector("[data-show-excluded]").onclick = () => {
    showExcluded = !showExcluded;
    renderShopping(root);
  };

  root.querySelector("[data-new-list]").onclick = async () => {
    // Counted from the page, not from `list`: ticks land here first.
    const rows = root.querySelectorAll(".aisle-columns .shop-item").length;
    const ticked = root.querySelectorAll(".aisle-columns .shop-item.done").length;
    const path = await chooseDialog(newListQuestion(ticked, rows - ticked));
    if (!path) return;
    try {
      const { kept_items: kept } = await api(path, { method: "POST" });
      toast(kept > 0 ? `New list started with ${kept} still to get.` : "Blank list started.", "ok");
      renderShopping(root);
    } catch (error) {
      toast(error.detail || error.message, "error");
    }
  };

  const addForm = root.querySelector("[data-add]");
  addForm.onsubmit = async (event) => {
    event.preventDefault();
    const text = addForm.q.value.trim();
    if (!text) return;
    try {
      await api("/shopping-list/items", {
        method: "POST",
        body: { ...parseQuick(text), id: crypto.randomUUID() },
      });
      addForm.q.value = "";
      renderShopping(root);
    } catch (error) {
      toast(error.detail || error.message, "error"); // e.g. the metric-units guidance
    }
  };

  // Optimistic tick: strike immediately, roll back if the server disagrees.
  for (const tick of root.querySelectorAll("[data-tick]")) {
    tick.onclick = async () => {
      const row = tick.closest("[data-item]");
      const was = tick.getAttribute("aria-pressed") === "true";
      tick.setAttribute("aria-pressed", String(!was));
      row.classList.toggle("done", !was);
      updateCounts(root);
      try {
        await api(`/shopping-list/items/${tick.dataset.tick}`, { method: "PATCH", body: { checked: !was } });
      } catch (error) {
        tick.setAttribute("aria-pressed", String(was));
        row.classList.toggle("done", was);
        updateCounts(root);
        toast(error.detail || error.message, "error");
      }
    };
  }
  for (const button of root.querySelectorAll("[data-have]")) {
    button.onclick = async () => {
      await api(`/shopping-list/items/${button.dataset.have}`, { method: "PATCH", body: { excluded: true } });
      renderShopping(root);
    };
  }
  for (const button of root.querySelectorAll("[data-need]")) {
    button.onclick = async () => {
      await api(`/shopping-list/items/${button.dataset.need}`, { method: "PATCH", body: { excluded: false } });
      renderShopping(root);
    };
  }
  for (const button of root.querySelectorAll("[data-make-staple]")) {
    button.onclick = async () => {
      try {
        await setStaple(button.dataset.makeStaple, true);
        toast(`${button.dataset.name} is a staple now: it waits in the staples check until you're low.`, "ok");
        renderShopping(root);
      } catch (error) {
        toast(error.detail || error.message, "error");
      }
    };
  }
  for (const button of root.querySelectorAll("[data-del]")) {
    button.onclick = async () => {
      try {
        await api(`/shopping-list/items/${button.dataset.del}`, { method: "DELETE" });
        renderShopping(root);
      } catch (error) {
        toast(error.detail || error.message, "error"); // the 409 names the meals that need it
      }
    };
  }
}

// The staples check: only the staples, run down like a pantry list. A staple
// marked low joins the main list in its aisle (staple_needed); the rest stay
// hidden from the shop. Staples appear here once something has ever put them
// on the list — that's the server's model, and the skill's.
//
// One row per staple, however many lines it has (salt in grams and salt "to
// taste" are still one thing to check), and no amount: whether you have it is
// the whole question (Q28). Marking it low marks every line of it.
function renderStaplesCheck(root, list) {
  const staples = stapleRows(list.items.filter((i) => i.is_staple));
  const low = staples.filter((i) => i.staple_needed).length;

  render(root, html`
    <div class="page narrow">
      <div class="page-head">
        <div>
          <h1>Staples check</h1>
          <p class="sub">${staples.length === 0 ? "nothing is marked as a staple yet" : `${staples.length} ${staples.length === 1 ? "staple" : "staples"} · ${low} on the list`}</p>
        </div>
        <div class="page-actions">
          <button class="btn leek" data-staples>Done — back to the list</button>
        </div>
      </div>

      <div class="staples-banner">
        <b>Pre-shop pantry sweep.</b> Staples live at home, so they stay off the
        list until you say you're low — anything you mark joins the shop in its
        aisle, the rest stay hidden.
      </div>

      <form class="quick-add" data-add-staple>
        <input type="text" name="q" placeholder="Add a staple: “olive oil”, “salt”, “rice”…" autocomplete="off">
        <button class="btn" type="submit">Add staple</button>
      </form>

      ${staples.length === 0
        ? emptyState("🧂", "No staples to check", "Add the things you keep at home above, or tap “staple” on any line of the shopping list.")
        : groupByAisle(staples).map(
            (group) => html`
              <section class="aisle-group">
                <div class="aisle-head">
                  <span class="a-emoji" aria-hidden="true">${group.emoji}</span>
                  <span class="a-label">${group.label}</span>
                  <span class="a-count">${group.items.filter((i) => i.staple_needed).length}/${group.items.length} low</span>
                </div>
                <div>${group.items.map((item) => stapleRow(item))}</div>
              </section>
            `,
          )}
    </div>
  `);

  root.querySelector("[data-staples]").onclick = () => {
    staplesMode = false;
    renderShopping(root);
  };
  // A staple only shows up here while it has a line on the list, so adding
  // one is two calls: flag the ingredient, then give it a (hidden) line,
  // unless the list already carries it.
  const addForm = root.querySelector("[data-add-staple]");
  addForm.onsubmit = async (event) => {
    event.preventDefault();
    const name = addForm.q.value.trim();
    if (!name) return;
    try {
      const ingredient = await api("/ingredients", { method: "POST", body: { name, is_staple: true } });
      if (!list.items.some((i) => i.ingredient_id === ingredient.id)) {
        await api("/shopping-list/items", { method: "POST", body: { name, id: crypto.randomUUID() } });
      }
      addForm.q.value = "";
      toast(`${ingredient.name} is a staple.`, "ok");
      renderShopping(root);
    } catch (error) {
      toast(error.detail || error.message, "error");
    }
  };
  for (const button of root.querySelectorAll("[data-unstaple]")) {
    button.onclick = async () => {
      try {
        await setStaple(button.dataset.unstaple, false);
        toast(`${button.dataset.name} is back on the list as an ordinary item.`, "ok");
        renderShopping(root);
      } catch (error) {
        toast(error.detail || error.message, "error");
      }
    };
  }
  for (const button of root.querySelectorAll("[data-low]")) {
    button.onclick = async () => {
      const needed = button.dataset.needed === "true";
      try {
        for (const id of button.dataset.low.split(",")) {
          await api(`/shopping-list/items/${id}`, { method: "PATCH", body: { staple_needed: !needed } });
        }
        if (!needed) toast("On the list, in its aisle.", "ok");
        renderShopping(root);
      } catch (error) {
        toast(error.detail || error.message, "error");
      }
    };
  }
}

// A staple's lines folded into one row, in list order: low if any line is.
function stapleRows(items) {
  const rows = new Map();
  for (const item of items) {
    const row = rows.get(item.ingredient_id);
    if (row) {
      row.ids.push(item.id);
      row.staple_needed ||= item.staple_needed;
      row.meals.push(...item.sources.map((source) => source.meal_name).filter(Boolean));
    } else {
      rows.set(item.ingredient_id, {
        ...item,
        ids: [item.id],
        meals: item.sources.map((source) => source.meal_name).filter(Boolean),
      });
    }
  }
  return [...rows.values()].map((row) => ({ ...row, meals: [...new Set(row.meals)].sort() }));
}

function stapleRow(item) {
  const ids = item.ids.join(",");
  return html`
    <div class="shop-item">
      <div class="i-main">
        <span class="i-name">${item.name}</span>${valueBadge(item)}
        ${item.meals.length > 0 && html`<div class="i-why">for ${item.meals.join(", ")}</div>`}
      </div>
      ${item.staple_needed
        ? html`
            <span class="chip butter">on the list</span>
            <button class="icon-btn" data-low="${ids}" data-needed="true">stocked after all</button>
          `
        : html`<button class="btn small" data-low="${ids}" data-needed="false">Low — add it</button>`}
      <button class="icon-btn" data-unstaple="${item.ingredient_id}" data-name="${item.name}">not a staple</button>
    </div>
  `;
}

// An aisle whose every line is in the trolley would leave its header floating
// over nothing once the rows are hidden, so the group goes with them — and when
// the whole list is done the page says so rather than looking empty. Only the
// aisles are touched: the “already have it” pile is a different question.
function syncHidden(root) {
  for (const group of root.querySelectorAll(".aisle-group")) {
    group.classList.toggle("all-ticked", group.querySelectorAll(".shop-item:not(.done)").length === 0);
  }
  const note = root.querySelector("[data-all-ticked]");
  if (note) {
    const rows = root.querySelectorAll(".aisle-columns .shop-item").length;
    const left = root.querySelectorAll(".aisle-columns .shop-item:not(.done)").length;
    note.hidden = !hideTicked || rows === 0 || left > 0;
  }
}

// The staple flag lives on the ingredient, not the list line, so it follows
// the food into every future list and recipe.
function setStaple(ingredientId, isStaple) {
  return api(`/ingredients/${ingredientId}`, { method: "PATCH", body: { is_staple: isStaple } });
}

// Keep the header and per-aisle tallies honest during optimistic ticking,
// without a full re-render that would cut the strike animation short.
function updateCounts(root) {
  for (const group of root.querySelectorAll(".aisle-group")) {
    const rows = group.querySelectorAll(".shop-item");
    const done = group.querySelectorAll(".shop-item.done").length;
    const count = group.querySelector("[data-aisle-count]");
    if (count) count.textContent = `${done}/${rows.length}`;
  }
  const rows = root.querySelectorAll(".aisle-columns .shop-item");
  const done = root.querySelectorAll(".aisle-columns .shop-item.done").length;
  const label = root.querySelector("[data-count]");
  if (label) label.textContent = rows.length === 0 ? "nothing to get" : `${done} of ${rows.length} in the trolley`;
  syncHidden(root);
}

// Keeping what's left is only a different answer from starting blank when some
// of the list was bought and some wasn't.
function newListQuestion(ticked, left) {
  const blank = { label: "Start blank", value: "/shopping-list/archive" };
  if (left === 0) {
    return { title: "Start a new list?", body: "This one moves to Previous shops and a blank list starts.", choices: [blank] };
  }
  const things = `${left} ${left === 1 ? "item" : "items"}`;
  if (ticked === 0) {
    return {
      title: "Start a blank list?",
      body: `Nothing is ticked off, so the ${things} still to get will move to Previous shops with this list.`,
      choices: [blank],
    };
  }
  return {
    title: "Start a new list?",
    body: `What's in the trolley moves to Previous shops. Keep the ${things} you didn't get, or start with nothing on the list.`,
    choices: [blank, { label: `Keep ${things}`, value: "/shopping-list/clear-basket" }],
  };
}

// "2 l milk" / "500g flour" / "2 tins of chopped tomatoes" / plain "milk".
// The server enforces the unit convention (metric or a natural count) and its
// 422 explains the conversion, so this parser can stay naive.
function parseQuick(text) {
  const match = text.match(/^(\d+(?:[.,]\d+)?)\s*([a-zA-Z]+)?\s+(.+)$/);
  if (!match) return { name: text };
  let name = match[3].trim();
  if (name.toLowerCase().startsWith("of ")) name = name.slice(3);
  return {
    name,
    quantity: parseFloat(match[1].replace(",", ".")),
    unit: match[2] || null,
    raw: text,
  };
}

export async function renderShoppingArchive(root) {
  render(root, skeleton());
  const lists = await api("/shopping-list/archived");
  render(root, html`
    <div class="page narrow">
      <div class="crumb"><a href="#/list">← Shopping list</a></div>
      <div class="page-head">
        <div>
          <h1>Previous shops</h1>
          <p class="sub">what a finished list looked like, for the record</p>
        </div>
      </div>
      ${lists.length === 0
        ? emptyState("🧾", "No previous shops yet", "Start a new list and the old one lands here.")
        : html`
            <div class="card">
              <table class="plain">
                <thead><tr><th>Shopped</th><th>Started</th><th>Items</th></tr></thead>
                <tbody>
                  ${lists.map(
                    (l) => html`
                      <tr>
                        <td>${fmtDate(l.archived_at)}</td>
                        <td>${fmtDate(l.created_at)}</td>
                        <td>${l.item_count}</td>
                      </tr>
                    `,
                  )}
                </tbody>
              </table>
            </div>
          `}
    </div>
  `);
}
