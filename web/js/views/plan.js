// The plan: a pool of meals you'd be happy to cook, no days attached (Q1/Q4).
// Rendered as the menu card from the marketing site, because that is what it
// is. Adding and removing meals reshapes the shopping list server-side; we
// just say so.

import { api } from "../api.js";
import { compareSlotLists, mealMakeup, mealThumb } from "./meals.js";
import { action, confirmDialog, emptyState, fmtRel, html, openDialog, page, parseUtc, render, searchPicker, skeleton, toast } from "../dom.js";

export const renderPlan = page(async (root, planId = null) => {
  render(root, skeleton());

  let plan = null;
  if (planId) {
    plan = await api(`/plans/${planId}`);
  } else {
    try {
      plan = await api("/plans/current");
    } catch (error) {
      if (error.status !== 404) throw error;
    }
  }
  const [archived, active] = await Promise.all([
    api("/plans", { query: { status: "archived" } }),
    api("/plans", { query: { status: "active" } }),
  ]);
  // Re-render whichever plan this page is showing, not always the current one.
  const reload = () => renderPlan(root, planId);

  if (!plan) {
    render(root, html`
      <div class="page narrow">
        ${emptyState("🍲", "No plan on the go", "A plan is a handful of meals you'd be happy to cook — in any order, no days attached.", html`<button class="btn" data-new-plan>Start a plan</button>`)}
        ${previousPlans(archived, null)}
      </div>
    `);
    root.querySelector("[data-new-plan]").onclick = () => newPlanDialog(root, null, reload);
    return;
  }

  const isActive = plan.status === "active";
  const uncooked = plan.meals.filter((m) => !m.cooked_at).length;

  render(root, html`
    <div class="page narrow">
      <div class="page-head">
        <div>
          <h1>${isActive ? "The plan" : "Previous plan"}</h1>
          <p class="sub">${isActive ? "" : `wrapped up ${fmtRel(plan.archived_at)} · `}cook them in any order, or don't</p>
        </div>
        <div class="page-actions">
          ${isActive
            ? html`
                <button class="btn" data-add>＋ Add a meal</button>
                <button class="btn ghost" data-new-plan>New plan</button>
                <button class="btn ghost" data-archive>Wrap up</button>
              `
            : html`<a class="btn ghost" href="#/plan">Back to the current plan</a>`}
        </div>
      </div>

      <div class="menu-card">
        <div class="menu-title-row">
          <div>
            ${isActive
              ? html`<button type="button" class="menu-title" data-label title="Click to rename">${plan.label}</button>`
              : html`<div class="menu-title">${plan.label}</div>`}
            <p class="menu-sub">${plan.meals.length} ${plan.meals.length === 1 ? "option" : "options"} · no days attached</p>
          </div>
        </div>
        ${plan.meals.length === 0
          ? emptyState("🫕", "Nothing on the menu yet", "Add a few meals and the shopping list writes itself.")
          : slotSections(plan.meals).map(
              (section) => html`
                <section class="menu-section">
                  <h3 class="menu-section-head">${section.label}</h3>
                  <ul class="menu-list">${section.meals.map((pm) => planMeal(pm, plan, isActive))}</ul>
                </section>
              `,
            )}
        ${plan.meals.length > 0 && html`<p class="menu-foot">${uncooked === 0 ? "all cooked — nicely done" : `${uncooked} still to cook`}</p>`}
      </div>

      ${isActive && otherActivePlans(active, plan.id)}
      ${previousPlans(archived, plan.id)}
    </div>
  `);

  if (!isActive) return;

  root.querySelector("[data-add]").onclick = () => addMealDialog(plan, reload);
  root.querySelector("[data-new-plan]").onclick = () => newPlanDialog(root, plan, reload);
  const archive = root.querySelector("[data-archive]");
  archive.onclick = () => action(archive, async () => {
    const ok = await confirmDialog({
      title: "Wrap up this plan?",
      body: "It moves to your previous plans, with its meals and their cooked history. Its meals come off the shopping list; anything added by hand stays.",
      confirmLabel: "Wrap up",
    });
    if (!ok) return;
    await api(`/plans/${plan.id}/archive`, { method: "POST" });
    toast(`“${plan.label}” wrapped up.`, "ok");
    reload();
  });

  const label = root.querySelector("[data-label]");
  label.onclick = () => renameInline(label, plan, reload);

  for (const button of root.querySelectorAll("[data-cooked]")) {
    button.onclick = () => action(button, async () => {
      await api(`/plans/${plan.id}/meals/${button.dataset.cooked}/cooked`, { method: "POST" });
      toast("Marked cooked — it goes on the record.", "ok");
      reload();
    });
  }
  // Un-cook (#51): the counts come back down server-side, so re-rendering the
  // plan is the whole update.
  for (const button of root.querySelectorAll("[data-uncooked]")) {
    button.onclick = () => action(button, async () => {
      await api(`/plans/${plan.id}/meals/${button.dataset.uncooked}/cooked`, { method: "DELETE" });
      toast("Off the record again.", "ok");
      reload();
    });
  }
  for (const button of root.querySelectorAll("[data-remove]")) {
    button.onclick = () => action(button, async () => {
      await api(`/plans/${plan.id}/meals/${button.dataset.remove}`, { method: "DELETE" });
      toast("Removed — its share left the shopping list.", "ok");
      reload();
    });
  }
});

// The plan in sections, one per combination of slots ("Breakfast", "Lunch or
// dinner"), in meal-of-the-day order, the same sections the iPhone app shows.
// A meal with no slot goes under "Other". Meals keep the server's order within
// a section, which is what puts the cooked ones last.
function slotSections(planMeals) {
  const sections = new Map();
  for (const pm of planMeals) {
    const slots = pm.meal.slots.length ? pm.meal.slots : ["other"];
    const key = slots.join(" or ");
    if (!sections.has(key)) sections.set(key, { slots, meals: [] });
    sections.get(key).meals.push(pm);
  }
  return [...sections.entries()]
    .sort(([, a], [, b]) => compareSlotLists(a.slots, b.slots))
    .map(([key, section]) => ({ label: key.charAt(0).toUpperCase() + key.slice(1), meals: section.meals }));
}

function planMeal(pm, plan, isActive) {
  const meal = pm.meal;
  return html`
    <li class="menu-item ${pm.cooked_at ? "cooked" : ""}">
      ${mealThumb(meal)}
      <div class="m-main">
        <a class="m-name" href="#/meals/${meal.id}">${meal.name}</a>
        <div class="m-meta">
          ${(meal.from_freezer ?? []).map(
            (line) => html`<span class="chip butter" title="Already cooked: take it out of the freezer to eat">🧊 ${line.label} ×${line.portions}</span>`,
          )}
          ${cookedChip(pm, meal)}
        </div>
      </div>
      ${isActive &&
      html`
        <div class="m-actions">
          ${pm.cooked_at
            ? html`<button class="icon-btn" data-uncooked="${pm.id}" title="Take it back off the record — for a mis-click, not for un-eating it">↶ not cooked</button>`
            : html`<button class="icon-btn" data-cooked="${pm.id}" title="Mark cooked">✓ cooked</button>`}
          <button class="icon-btn warm" data-remove="${pm.id}" title="Remove from plan">remove</button>
        </div>
      `}
    </li>
  `;
}

function cookedChip(pm, meal) {
  if (pm.cooked_at) return html`<span class="chip green">cooked ${fmtRel(pm.cooked_at)}</span>`;
  if (meal.times_cooked === 0) return html`<span class="chip green">new</span>`;
  const chips = [html`<span class="chip red">cooked ${meal.times_cooked}×</span>`];
  if (meal.last_cooked_at && Date.now() - parseUtc(meal.last_cooked_at) > 28 * 86_400_000) {
    chips.push(html`<span class="chip butter">not in a while</span>`);
  }
  return chips;
}

function planRow(p, emoji, note = "") {
  return html`
    <a class="row-card" href="#/plans/${p.id}">
      <span class="rc-emoji" aria-hidden="true">${emoji}</span>
      <div class="rc-main">
        <div class="rc-title">${p.label}</div>
        <div class="rc-sub">${p.meal_count} ${p.meal_count === 1 ? "meal" : "meals"}${note}</div>
      </div>
    </a>
  `;
}

// Every active plan feeds the shopping list, not just the newest one this page
// opens on, so the others are listed here rather than left adding to it out of
// sight. Open one to wrap it up.
function otherActivePlans(active, currentId) {
  const others = active.filter((p) => p.id !== currentId);
  if (others.length === 0) return "";
  return html`
    <div class="section" data-other-active>
      <h2>Also on the go</h2>
      <ul class="row-list">${others.map((p) => planRow(p, "🍲", " · on the shopping list too"))}</ul>
    </div>
  `;
}

function previousPlans(archived, currentId) {
  const others = archived.filter((p) => p.id !== currentId);
  if (others.length === 0) return "";
  return html`
    <div class="section" data-previous>
      <h2>Previous plans</h2>
      <ul class="row-list">${others.slice(0, 8).map((p) => planRow(p, "🗂️"))}</ul>
    </div>
  `;
}

function renameInline(label, plan, reload) {
  const input = document.createElement("input");
  input.type = "text";
  input.value = plan.label;
  input.setAttribute("aria-label", "Plan name");
  label.replaceWith(input);
  input.focus();
  input.select();
  let closed = false;
  const done = async (save, fromKeyboard = false) => {
    if (closed) return; // Enter triggers blur too — settle once
    closed = true;
    const typed = input.value.trim();
    if (save && typed && typed !== plan.label) {
      try {
        await api(`/plans/${plan.id}`, { method: "PATCH", body: { label: typed } });
        reload();
        return;
      } catch (error) {
        toast(error.detail || error.message, "error");
      }
    }
    input.replaceWith(label); // nothing changed, so the old name goes back
    if (fromKeyboard) label.focus();
  };
  input.onkeydown = (e) => {
    if (e.key === "Enter") done(true, true);
    if (e.key === "Escape") done(false, true);
  };
  input.onblur = () => done(true);
}

// A new plan replaces the one on screen, which is wrapped up first: every
// active plan feeds the shopping list, so leaving it open would count each
// carried-over meal twice. The API allows more than one active plan, so it
// won't do this for us. First, too, because an archived plan doesn't count
// against a plan allowance, so this order is the one that leaves room.
function newPlanDialog(root, currentPlan, reload) {
  const dialog = openDialog(html`
    <h2>Start a new plan</h2>
    ${currentPlan && html`<p class="sub">“${currentPlan.label}” wraps up first, and its meals come off the shopping list unless you carry them over.</p>`}
    <form data-f>
      <label class="field"><span>Label</span>
        <input type="text" name="label" required placeholder="Next week" autofocus></label>
      ${currentPlan &&
      html`<label class="check-line">
        <input type="checkbox" name="carry"> carry over the meals from “${currentPlan.label}”
      </label>`}
      <div class="dialog-actions">
        <button class="btn ghost" type="button" data-x>Cancel</button>
        <button class="btn" type="submit">Start plan</button>
      </div>
    </form>
  `);
  dialog.querySelector("[data-x]").onclick = () => dialog.close();
  dialog.querySelector("[data-f]").onsubmit = async (event) => {
    event.preventDefault();
    const data = new FormData(event.target);
    const body = { label: data.get("label").trim() };
    // Checked before anything is archived, so a label the API would refuse
    // can't leave the old plan wrapped up and no new one started.
    if (!body.label) {
      toast("Give the new plan a label.", "error");
      return;
    }
    if (currentPlan && data.get("carry")) body.copy_from_plan_id = currentPlan.id;
    const submit = event.target.querySelector('[type="submit"]');
    submit.disabled = true;
    let wrapped = false;
    try {
      if (currentPlan) {
        await api(`/plans/${currentPlan.id}/archive`, { method: "POST" });
        wrapped = true;
      }
      await api("/plans", { method: "POST", body });
      dialog.close();
      toast(currentPlan ? `New plan started, and “${currentPlan.label}” wrapped up.` : "New plan started.", "ok");
      if (window.location.hash === "#/plan") renderPlan(root);
      else window.location.hash = "#/plan";
    } catch (error) {
      submit.disabled = false;
      toast(error.detail || error.message, "error");
      // Archiving an archived plan is a no-op, so trying again from this
      // dialog is safe; the page behind it just has to stop offering the old
      // plan as if it were still open.
      if (wrapped) reload();
    }
  };
}

async function addMealDialog(plan, reload) {
  const inPlan = new Set(plan.meals.map((pm) => pm.meal.id));
  const dialog = openDialog(html`
    <h2>Add a meal</h2>
    <input type="search" placeholder="Search meals…" data-q autocomplete="off">
    <ul class="picker-list" data-results>${skeleton()}</ul>
    <p class="login-foot">or <a href="#/meals/new" data-close>make a new meal</a></p>
  `);
  dialog.querySelector("[data-close]").onclick = () => dialog.close();

  const results = dialog.querySelector("[data-results]");
  const query = dialog.querySelector("[data-q]");
  const draw = (meals) => {
    render(results, html`
      ${meals.length === 0 && html`<li><span class="p-sub">Nothing matches — make a new meal?</span></li>`}
      ${meals.map(
        (meal) => html`
          <li>
            ${mealThumb(meal)}
            <div class="p-main">
              <div class="p-title">${meal.name}</div>
              <div class="p-sub">
                ${mealMakeup(meal)}
                ${meal.times_cooked > 0 ? ` · cooked ${meal.times_cooked}×` : " · new"}
              </div>
            </div>
            ${inPlan.has(meal.id)
              ? html`<span class="chip green">on the menu</span>`
              : html`<button class="btn small" data-pick="${meal.id}">Add</button>`}
          </li>
        `,
      )}
    `);
    for (const button of results.querySelectorAll("[data-pick]")) {
      button.onclick = () => action(button, async () => {
        await api(`/plans/${plan.id}/meals`, { method: "POST", body: { meal_id: button.dataset.pick } });
        dialog.close();
        toast("Added — its ingredients just joined the shopping list.", "ok");
        reload();
      });
    }
  };
  const find = (search) => api("/meals", { query: { search } });
  await searchPicker({ input: query, results, find, draw })();
  query.focus();
}
