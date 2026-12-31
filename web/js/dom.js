// Rendering helpers. No framework: views build HTML with the `html` tagged
// template, which escapes every interpolated value unless it is itself a
// template result (or wrapped in raw()). That one rule is the XSS boundary —
// recipe titles, meal names and error details all pass through here.

class Raw {
  constructor(value) {
    this.value = value;
  }
}

export const esc = (value) =>
  String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

const part = (value) => {
  if (value === null || value === undefined || value === false) return "";
  if (value instanceof Raw) return value.value;
  if (Array.isArray(value)) return value.map(part).join("");
  return esc(value);
};

export function html(strings, ...values) {
  let out = strings[0];
  for (let i = 0; i < values.length; i++) out += part(values[i]) + strings[i + 1];
  return new Raw(out);
}

export const raw = (value) => new Raw(String(value));

// A link the app will follow: http(s) only, or null. `source_url` is stored as
// it was sent (the API keeps that validation loose so older clients keep
// working) and the `html` template escapes text, not URL schemes — so a
// javascript: or app-scheme value has to become no link at all rather than
// an <a href> that is one click from running on this origin (#257).
export function webHref(value) {
  try {
    const url = new URL(String(value ?? ""));
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

export function render(root, template) {
  root.innerHTML = template instanceof Raw ? template.value : String(template);
}

// ── pages ────────────────────────────────────────────────────────────

// Wraps a page's renderer, so a slow or failed load can't leave the wrong
// thing on screen (#339, #340). Every load draws into an element of its own,
// swapped in as it starts: once a newer load of the page, or another page, has
// taken the place, that element is out of the document and whatever arrives
// late is drawn where nobody sees it. `root.isConnected` is therefore the
// question "is this still the page on screen", for the few things a page does
// outside its own element. A load that fails says so, with a way to try again.
const hosts = new WeakMap();

export function page(draw) {
  return async function load(root, ...args) {
    // A page redrawing itself passes the element it was given, which an even
    // later redraw may have replaced: what counts is the place they share.
    const host = hosts.get(root) ?? root;
    if (!host.isConnected) return;
    const fresh = document.createElement("div");
    hosts.set(fresh, host);
    host.replaceChildren(fresh);
    try {
      await draw(fresh, ...args);
    } catch (error) {
      if (!fresh.isConnected) return;
      loadError(fresh, error, () => load(fresh, ...args));
      if (error.status === 401) toast(error.detail, "error"); // the sign-in page is about to replace this one
    }
  };
}

/** What stands where something should have loaded: the reason, and a retry. */
export function loadError(container, error, retry) {
  render(container, html`
    <div class="empty" role="alert">
      <span class="e-emoji" aria-hidden="true">🫙</span>
      <h2>That didn't load</h2>
      <p>${error.detail || error.message}</p>
      <button type="button" class="btn" data-retry>Try again</button>
    </div>
  `);
  container.querySelector("[data-retry]").onclick = retry;
}

// ── small utilities ──────────────────────────────────────────────────

// The one way a button does something that can fail (#340): it can't be
// pressed twice while the work is under way, and an error is shown rather than
// swallowed. A form passes its submit button.
export async function action(button, work) {
  if (button.disabled) return;
  const focused = document.activeElement === button;
  button.disabled = true;
  try {
    await work();
  } catch (error) {
    toast(error.detail || error.message, "error");
  } finally {
    button.disabled = false;
    // Disabling a button drops the focus it had; a keyboard needs it back.
    if (focused && document.activeElement === document.body) button.focus();
  }
}

/** `action` for a form: `work` gets what was filled in, and the submit button
 *  is the one held down, which stops Enter submitting twice as well. */
export function onSubmit(form, work) {
  form.onsubmit = (event) => {
    event.preventDefault();
    action(form.querySelector('[type="submit"]'), () => work(new FormData(form)));
  };
}

// crypto.randomUUID and navigator.clipboard only exist on https and localhost,
// and a self-hosted server is often plain http on the home network (#344).
// getRandomValues is there everywhere.
export function uuid() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
  bytes[8] = (bytes[8] & 0x3f) | 0x80; // the RFC 4122 variant
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return hex.replace(/^(.{8})(.{4})(.{4})(.{4})/, "$1-$2-$3-$4-");
}

/** Copy `text`, which `shown` displays. Without a clipboard to write to, it is
 *  selected instead and copied the old way, or left selected to copy by hand. */
export async function copyText(text, shown) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    window.getSelection().selectAllChildren(shown);
    return document.execCommand("copy");
  }
}

export function debounce(fn, ms = 250) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

// The API serialises datetimes as naive UTC ("2026-07-31T18:38:52") — tell
// the Date parser so, but leave anything already carrying an offset alone.
export const parseUtc = (iso) => new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z");

const REL = new Intl.RelativeTimeFormat("en-GB", { numeric: "auto" });

const localMidnight = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate());

// Counted in calendar days here, not in spans of 24 hours: 8 am is still
// "today" at 9 pm (#346). Rounded because a day the clocks change isn't 24
// hours long. Takes the API's datetimes, or a Date that is already local.
export function fmtRel(when) {
  if (!when) return "";
  const then = when instanceof Date ? when : parseUtc(when);
  const days = Math.round((localMidnight(then) - localMidnight(new Date())) / 86_400_000);
  if (Math.abs(days) >= 365) return REL.format(Math.trunc(days / 365), "year");
  if (Math.abs(days) >= 30) return REL.format(Math.trunc(days / 30), "month");
  if (Math.abs(days) >= 7) return REL.format(Math.trunc(days / 7), "week");
  if (days !== 0) return REL.format(days, "day");
  return "today";
}

export function fmtDate(iso) {
  if (!iso) return "";
  return parseUtc(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

// A stable food emoji per name, so the plan reads like the menu card on the
// marketing site without anyone having to pick emoji by hand. An explicit
// array: spreading a string would split multi-codepoint emoji (🌶️, 🍽️).
const FOOD = ["🍲", "🍛", "🥧", "🍅", "🌯", "🥘", "🍝", "🍜", "🍳", "🥗", "🌮", "🍕", "🐟", "🍗", "🥬", "🍆", "🫕", "🥟", "🍚", "🫘", "🌶️", "🧀", "🥕", "🍄"];
export function foodEmoji(name) {
  let hash = 0;
  for (const ch of String(name)) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
  return FOOD[hash % FOOD.length];
}

// ── toast ────────────────────────────────────────────────────────────

export function toast(message, kind = "") {
  const rack = document.getElementById("toast-rack");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  rack.append(el);
  setTimeout(() => {
    el.classList.add("leaving");
    setTimeout(() => el.remove(), 350);
  }, kind === "error" ? 7000 : 4000);
}

// ── dialogs ──────────────────────────────────────────────────────────

// `onClose` runs once however the dialog goes away: a button, Escape, a click
// on the backdrop, or code calling close().
export function openDialog(template, { onClose } = {}) {
  const dialog = document.createElement("dialog");
  render(dialog, template);
  document.body.append(dialog);
  // Nothing here may depend on the dialog 'close' *event* — some embedded
  // browsers never deliver it (found the hard way: confirms hung forever).
  // close() is patched to also remove the element, and Escape (the 'cancel'
  // event) is routed through the same path. The event is still listened to
  // where it does come, because a browser may close a dialog without asking
  // (a second Escape in a row); nothing waits on it.
  const nativeClose = dialog.close.bind(dialog);
  let closed = false;
  dialog.close = (value) => {
    if (closed) return;
    closed = true;
    nativeClose(value);
    dialog.remove();
    onClose?.();
  };
  dialog.addEventListener("close", () => dialog.close());
  dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    dialog.close();
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close(); // click on the backdrop
  });
  dialog.showModal();
  return dialog;
}

// Both questions below settle as the dialog closes, whatever closed it, with
// Cancel's answer unless a button gave another. Settling on the buttons and
// Escape alone left a click on the backdrop waiting for ever (#341).
export function confirmDialog({ title, body, confirmLabel = "Confirm", danger = false }) {
  return new Promise((resolve) => {
    let answer = false;
    const dialog = openDialog(html`
      <h2>${title}</h2>
      <p>${body}</p>
      <div class="dialog-actions">
        <button class="btn ghost" data-x="cancel">Cancel</button>
        <button class="btn ${danger ? "danger" : ""}" data-x="ok">${confirmLabel}</button>
      </div>
    `, { onClose: () => resolve(answer) });
    dialog.querySelector('[data-x="ok"]').onclick = () => {
      answer = true;
      dialog.close();
    };
    dialog.querySelector('[data-x="cancel"]').onclick = () => dialog.close();
  });
}

/** A question with more than one yes. Resolves to the chosen `value`, or null
 *  if it is dismissed. `choices` run left to right; the last is the default. */
export function chooseDialog({ title, body, choices }) {
  return new Promise((resolve) => {
    let answer = null;
    const dialog = openDialog(html`
      <h2>${title}</h2>
      <p>${body}</p>
      <div class="dialog-actions">
        <button class="btn ghost" data-x="cancel">Cancel</button>
        ${choices.map(
          (choice, i) =>
            html`<button class="btn ${i < choices.length - 1 ? "ghost" : ""}" data-choice="${i}">${choice.label}</button>`,
        )}
      </div>
    `, { onClose: () => resolve(answer) });
    for (const button of dialog.querySelectorAll("[data-choice]")) {
      button.onclick = () => {
        answer = choices[Number(button.dataset.choice)].value;
        dialog.close();
      };
    }
    dialog.querySelector('[data-x="cancel"]').onclick = () => dialog.close();
  });
}

// ── search pickers ───────────────────────────────────────────────────

// A search box over a list to pick from. `find` turns what is typed into rows
// and `draw` puts them in `results`; only the newest search is ever drawn, so
// a slow reply can't replace the one after it (#339). Enter searches at once,
// and never submits a form the box happens to sit in (#341). Returns the
// search itself, for the first fill and to redraw after a pick.
export function searchPicker({ input, results, find, draw }) {
  let seq = 0;
  const search = async () => {
    const ticket = ++seq;
    try {
      const rows = await find(input.value.trim());
      if (ticket === seq) draw(rows);
    } catch (error) {
      if (ticket !== seq) return;
      render(results, html`
        <li>
          <div class="p-main"><div class="p-sub">${error.detail || error.message}</div></div>
          <button type="button" class="btn small" data-retry>Try again</button>
        </li>
      `);
      results.querySelector("[data-retry]").onclick = search;
    }
  };
  input.oninput = debounce(search, 220);
  input.onkeydown = (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    search();
  };
  return search;
}

export const skeleton = () => html`
  <div class="skeleton"><div class="bone"></div><div class="bone"></div><div class="bone"></div></div>
`;

export const emptyState = (emoji, title, body, actions = "") => html`
  <div class="empty">
    <span class="e-emoji">${emoji}</span>
    <h2>${title}</h2>
    <p>${body}</p>
    ${actions}
  </div>
`;
