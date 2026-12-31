"""The web client's half of the limits vocabulary (issue #120), the pages it
is the only route to, and how the plan page treats more than one active plan.

`web/` ships inside this image and calls `GET /limits` and `GET /client-config`
to tell a household what it is allowed. Both answer with the resource *names*
from `app/limits.py`, which makes that module the vocabulary and the web app a
second place where it is written down — the same shape as the aisle list and
the skill, and kept in step for the same reason.

Nothing here breaks if a name is missed: `resourceLabel` falls back to the raw
name with its underscores knocked out, and the signup note simply omits what it
has no phrase for. This is a lint so that the omission is loud rather than
shipped, exactly as the export test makes an unlisted column loud.

There is no JavaScript test harness in this repo (no build step is the whole
point of `web/`), so most of this reads the source. It asserts what is
*listed*, not what renders; whether the card looks right is a browser's job.
The two modules that import nothing, `dom.js` and `units.js`, are also run,
under plain `node` with a few lines standing in for the document, wherever
there is a `node` to run them (CI's runners have one).
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app import limits
from app.services import slots, units

JS = Path(__file__).resolve().parents[3] / "web" / "js"
WEB = JS / "views"

#: The two allowances that bound one meal or one plan rather than the household.
#: `GET /limits` reports them with `used: null`, the settings card gives them a
#: number and no bar, and the signup note leaves them out on purpose: they say
#: nothing about what an account holds.
PER_ITEM = ("meal_lines", "plan_meals")


def _block(source: Path, opener: str, after: int = 0) -> str:
    """The text of one object or array literal, from its opening brace to the
    matching close — enough to read the names out of without a JS parser."""
    text = source.read_text()
    start = text.index(opener, after) + len(opener) - 1
    depth = 0
    for index in range(start, len(text)):
        if text[index] in "{[":
            depth += 1
        elif text[index] in "}]":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    raise AssertionError(f"{opener} is never closed in {source.name}")


def test_settings_labels_every_resource():
    """A new limit must arrive with a name a person would recognise."""
    block = _block(WEB / "settings.js", "const RESOURCE_LABELS = {")
    labelled = set(re.findall(r"^\s*([a-z_]+):", block, re.MULTILINE))
    assert set(limits.RESOURCE_NAMES) - labelled == set(), (
        "web/js/views/settings.js RESOURCE_LABELS is missing a resource that app/limits.py enforces"
    )
    assert labelled - set(limits.RESOURCE_NAMES) == set(), "RESOURCE_LABELS names something that is not a limit"


def test_signup_note_covers_what_an_account_holds():
    """The signup note lists the household-wide allowances and only those."""
    block = _block(WEB / "login.js", "const ALLOWANCES = [")
    listed = set(re.findall(r'\["([a-z_]+)"', block))
    expected = set(limits.RESOURCE_NAMES) - set(PER_ITEM)
    assert listed == expected, (
        "web/js/views/login.js ALLOWANCES should phrase every household-wide limit and no per-meal one"
    )


@pytest.mark.parametrize("name", PER_ITEM)
def test_per_item_allowances_are_still_per_item(name):
    """The two the signup note leaves out are left out because of this flag, so
    if one ever becomes household-wide the note has to gain it."""
    assert limits.RESOURCES[name].household_wide is False


async def test_login_hides_the_reset_link_by_the_key_the_server_publishes():
    """A server with no SMTP answers 503 to POST /auth/password-reset, so the
    sign-in foot asks first rather than offering a door nobody can open — the
    same thing the iOS app does (issue #49). It has to read the key that is
    actually published, so a rename here fails rather than silently reverting
    the link to always-on."""
    from app.main import client_config

    published = await client_config()
    assert "password_reset_enabled" in published, "/client-config no longer publishes the key login.js reads"

    source = (WEB / "login.js").read_text()
    assert "config === null || config.password_reset_enabled === false" in source, (
        "web/js/views/login.js should withhold the reset link until /client-config settles, then "
        "hide it on an explicit false only — absent means an older server that does send reset codes"
    )
    assert ".catch(() => {\n      config = {};" in source, (
        "the failed fetch must still settle config, or a /client-config that errors hides the reset "
        "link for good rather than for a moment"
    )


def test_settings_links_every_page_this_server_publishes():
    """`/privacy`, `/support`, `/terms` and `/credits` are served by every
    deployment, and the web app is the only client that can reach all four
    (the iPhone app deliberately carries no link to the terms). A page the
    server renders and nothing links to is a page nobody reads, so the About
    card is linted against the router rather than against a list written here:
    adding a fifth page fails until somebody decides where it belongs.

    Relative hrefs, because `web/` is mounted at `/app/` on the same origin as
    the API and hardcoding a host would break every self-hosted install."""
    from app.routers import pages as pages_router

    published = {route.path for route in pages_router.router.routes}
    assert published, "the pages router serves nothing, so this would pass vacuously"

    source = (WEB / "settings.js").read_text()
    missing = [path for path in sorted(published) if f'href="..{path}"' not in source]
    assert missing == [], (
        f"web/js/views/settings.js links to none of {missing}, which this server renders. Add them to the About card."
    )


def test_a_new_plan_wraps_up_the_plan_it_replaces_first():
    """Every active plan feeds the shopping list, and the API allows more than
    one, so a "New plan" that only POSTed /plans left the old plan running out
    of sight: carrying its meals over counted each of them twice. The dialog
    archives the plan it replaces, and does so before creating the next one,
    because an archived plan is what frees a place under a plan allowance."""
    signature = re.search(r"function newPlanDialog\([^)]*\) \{", (WEB / "plan.js").read_text())
    assert signature, "web/js/views/plan.js no longer has a newPlanDialog"
    dialog = _block(WEB / "plan.js", signature.group(0))
    archive = dialog.find("api(`/plans/${currentPlan.id}/archive`")
    create = dialog.find('api("/plans", { method: "POST"')
    assert archive != -1, "web/js/views/plan.js newPlanDialog no longer wraps up the plan it replaces"
    assert create != -1, "newPlanDialog no longer POSTs /plans in the shape this lint reads; update the lint"
    assert archive < create, "newPlanDialog has to archive the current plan before it creates the next one"


def test_the_plan_page_lists_every_active_plan():
    """/plans/current is only the newest active plan. Any other keeps adding to
    the list, so the page asks for the active ones too instead of showing the
    archived plans alone and leaving the rest out of sight."""
    source = (WEB / "plan.js").read_text()
    assert 'api("/plans", { query: { status: "active" } })' in source
    assert "${isActive && otherActivePlans(active, plan.id)}" in source


def test_every_client_orders_slots_as_the_api_stores_them():
    """The plan is sectioned by slot on the web and on the iPhone, and both
    run breakfast, lunch, dinner, snack, other. iOS once sorted its sections
    alphabetically ("Breakfast, Dinner, Lunch"), and the order lives in three
    places with no shared code between them, so it is read back from each."""
    repo = Path(__file__).resolve().parents[3]
    web = re.search(r"const SUGGESTED_SLOTS = \[([^\]]*)\]", (WEB / "meals.js").read_text())
    ios = re.search(
        r"static let suggested = \[([^\]]*)\]",
        (repo / "ios" / "Meals" / "Meals" / "Models" / "Models.swift").read_text(),
    )
    assert web, "web/js/views/meals.js no longer declares SUGGESTED_SLOTS"
    assert ios, "Models.swift no longer declares MealSlots.suggested"
    for found in (web, ios):
        assert tuple(re.findall(r'"([^"]+)"', found.group(1))) == slots.SUGGESTED_SLOTS
    assert "compareSlotLists" in (WEB / "plan.js").read_text(), "the plan page no longer sorts its sections"


# Just enough of a document for dom.js. An element answers querySelector with
# the same stand-in every time, so a test can press the button it finds, and
# innerHTML is kept as the text it was given.
_FAKE_DOM = """
class El {
  constructor() { this.found = {}; this.on = {}; this.children = []; this.isConnected = false; this.innerHTML = "";
    this.classList = { add() {} }; }
  querySelector(s) { return (this.found[s] ??= new El()); }
  querySelectorAll() { return []; }
  addEventListener(type, fn) { (this.on[type] ??= []).push(fn); }
  fire(type, event = {}) { for (const fn of this.on[type] ?? []) fn({ preventDefault() {}, ...event }); }
  replaceChildren(...next) { for (const c of this.children) c.isConnected = false;
    this.children = next; for (const c of next) c.isConnected = this.isConnected; }
  append(el) { this.children.push(el); el.isConnected = true; }
  remove() { this.isConnected = false; }
  showModal() {} close() {} focus() {}
}
const rack = new El(), body = new El();
globalThis.document = { body, activeElement: null, createElement: () => new El(), getElementById: () => rack };
const toasts = () => rack.children.map((el) => el.textContent);
const later = () => { let done, fail; const promise = new Promise((a, b) => { done = a; fail = b; });
  return { promise, done, fail }; };
const tick = () => new Promise((r) => setImmediate(r));
"""


def _run_js(tmp_path: Path, module: str, script: str, **env: str):
    """Import web/js/<module> as `m`, run `script`, and return what it passes
    to `out`. Copied to .mjs so any version of node takes it as a module."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    (tmp_path / "m.mjs").write_text((JS / module).read_text())
    test = tmp_path / "test.mjs"
    # process.exit, because a toast leaves timers running for seconds.
    test.write_text(
        _FAKE_DOM
        + 'const m = await import("./m.mjs");\n'
        + "const out = (value) => { console.log(JSON.stringify(value)); process.exitCode = 0; };\n"
        + script
        + "\nprocess.exit();\n"
    )
    done = subprocess.run([node, str(test)], capture_output=True, text=True, timeout=60, env={**os.environ, **env})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


# ── pages, buttons and dialogs (#339, #340, #341) ──


def test_a_late_page_load_cannot_draw_over_the_current_one(tmp_path):
    """#339. Two loads of one place: the older answers last, and is drawn into
    an element that is no longer in the document. A page redrawing itself from
    the element it was given still lands, however often that was replaced."""
    result = _run_js(
        tmp_path,
        "dom.js",
        """
const view = new El(); view.isConnected = true;
const waits = [later(), later(), later()]; const roots = []; let n = 0;
const load = m.page(async (root, name) => { roots.push(root); await waits[n++].promise; root.innerHTML = name; });
const a = load(view, "old"), b = load(view, "new");
waits[1].done(); await b; waits[0].done(); await a;
const shown = view.children.map((c) => c.innerHTML);
const c = load(roots[0], "redrawn"); waits[2].done(); await c;
view.isConnected = false; await load(roots[2], "gone");
out({ shown, connected: roots[0].isConnected, redrawn: view.children[0].innerHTML, loads: n });
""",
    )
    assert result == {"shown": ["new"], "connected": False, "redrawn": "redrawn", "loads": 3}


def test_a_page_that_fails_to_load_offers_a_retry(tmp_path):
    result = _run_js(
        tmp_path,
        "dom.js",
        """
const view = new El(); view.isConnected = true; let tries = 0;
const load = m.page(async (root) => { if (++tries === 1) throw new Error("no <server>"); root.innerHTML = "fine"; });
await load(view); const failed = view.children[0].innerHTML;
await view.children[0].querySelector("[data-retry]").onclick();
out({ failed, then: view.children[0].innerHTML });
""",
    )
    assert "no &lt;server&gt;" in result["failed"] and "data-retry" in result["failed"]
    assert result["then"] == "fine"


def test_an_action_holds_its_button_and_shows_the_error(tmp_path):
    """#340 and the double click of #341."""
    result = _run_js(
        tmp_path,
        "dom.js",
        """
const button = new El(); button.disabled = false; const wait = later(); let runs = 0;
const work = () => { runs++; return wait.promise; };
const first = m.action(button, work); const held = button.disabled; await m.action(button, work);
wait.fail(new Error("refused")); await first;
out({ runs, held, after: button.disabled, toasts: toasts() });
""",
    )
    assert result == {"runs": 1, "held": True, "after": False, "toasts": ["refused"]}


def test_a_search_picker_draws_only_the_newest_search(tmp_path):
    result = _run_js(
        tmp_path,
        "dom.js",
        """
const input = new El(), results = new El(); const waits = { a: later(), ab: later() }; const drawn = [];
const search = m.searchPicker({ input, results, find: (q) => waits[q].promise, draw: (rows) => drawn.push(rows) });
input.value = "a"; const one = search(); input.value = "ab"; const two = search();
waits.ab.done("newest"); await two; waits.a.done("oldest"); await one;
let prevented = false; input.onkeydown({ key: "Enter", preventDefault() { prevented = true; } });
out({ drawn, prevented });
""",
    )
    assert result == {"drawn": ["newest"], "prevented": True}


@pytest.mark.parametrize(
    "dismiss",
    [
        'd.fire("click", { target: d })',  # the backdrop
        'd.fire("cancel")',  # Escape
        'd.fire("close")',  # closed by the browser without asking
        "d.close()",  # closed by code
        "(d.found['[data-x=\"cancel\"]']).onclick()",
    ],
)
def test_a_question_is_answered_however_it_is_dismissed(tmp_path, dismiss):
    """#341: a click on the backdrop closed the dialog and left whatever was
    waiting on it waiting for ever. The `close` event is one of the ways here,
    never one of the things relied on: the fake document doesn't send it."""
    result = _run_js(
        tmp_path,
        "dom.js",
        f"""
const settle = async (asked) => {{ const d = body.children.at(-1); {dismiss}; await tick();
  return Promise.race([asked, tick().then(() => "hung")]); }};
const confirmed = await settle(m.confirmDialog({{ title: "t", body: "b" }}));
const chosen = await settle(m.chooseDialog({{ title: "t", body: "b", choices: [{{ label: "x", value: 1 }}] }}));
const yes = m.confirmDialog({{ title: "t", body: "b" }}); body.children.at(-1).found['[data-x="ok"]'].onclick();
out({{ confirmed, chosen, yes: await yes }});
""",
    )
    assert result == {"confirmed": False, "chosen": None, "yes": True}


@pytest.mark.parametrize("source", sorted(WEB.glob("*.js")), ids=lambda path: path.name)
def test_no_button_fails_in_silence(source):
    """#340. A click or submit handler that waits on the API either goes
    through dom.js `action`/`onSubmit` or catches the error itself."""
    text = source.read_text()
    for match in re.finditer(r"(?:on(?:click|submit|change) = |addEventListener\([^;]*?, )async \([^)]*\) => \{", text):
        handler = _block(source, match.group(0), after=match.start())
        if "await api(" in handler:
            line = text[: match.start()].count("\n") + 1
            assert "catch" in handler or "action(" in handler, f"{source.name}:{line} drops a failed request silently"


def test_every_page_is_wrapped_in_page():
    """The router in main.js hands each of these an element and catches
    nothing: `page` is what keeps a late or failed load in its place."""
    routed = set(re.findall(r"=> (render\w+)\(root", (JS / "main.js").read_text()))
    assert routed, "main.js no longer lists its routes in the shape this lint reads"
    wrapped = {
        name for path in WEB.glob("*.js") for name in re.findall(r"export const (render\w+) = page\(", path.read_text())
    }
    assert routed == wrapped


# ── quick add (#338) ──


def test_the_web_knows_the_units_the_server_does():
    """The quick-add box takes a word for a unit only if it is one, so its
    list has to be services/units.py's: a missing word turns "2 punnets
    strawberries" into two "punnets strawberries". That includes the units the
    API refuses, because its refusal is what says how to convert them. "c" is
    left out: the API never refused it, and only recipe pages write it."""
    known = {
        *units.METRIC_UNITS,
        *units.METRIC_LENGTH_UNITS,
        *units.IMPERIAL_LENGTH_UNITS,
        *units.SPOON_UNITS,
        *units.unit_forms(units.NATURAL_UNITS | units.CONTAINER_UNITS | {"item"}),
        *units.UNIT_SYNONYMS,
        *units.BANNED_UNITS,
        *(set(units.INGEST_CONVERSIONS) - {"c"}),
    }
    source = (JS / "units.js").read_text()
    listed = re.search(r"UNIT_WORDS = new Set\(\s*`([^`]*)`", source)
    assert listed, "web/js/units.js no longer lists UNIT_WORDS in the shape this lint reads"
    words = set(listed.group(1).split()) | set(re.findall(r'\.concat\("([^"]+)"\)', source))
    assert words == known


@pytest.mark.parametrize(
    ("typed", "name", "quantity", "unit"),
    [
        ("milk", "milk", None, None),
        ("6 eggs", "eggs", 6, "item"),
        ("2 red onions", "red onions", 2, "item"),
        ("1,5 kg potatoes", "potatoes", 1.5, "kg"),
        ("0,250 kg rice", "rice", 0.25, "kg"),
        ("1,500 g flour", "flour", 1500, "g"),
        ("1,500g flour", "flour", 1500, "g"),
        ("500g flour", "flour", 500, "g"),
        ("2 Tins of chopped tomatoes", "chopped tomatoes", 2, "tins"),
        ("2x onions", "onions", 2, "x"),
        ("2 cups flour", "flour", 2, "cups"),
        ("8 fl oz milk", "milk", 8, "fl oz"),
        ("2 tbsp. oil", "oil", 2, "tbsp"),
        ("4 rashers", "rashers", 4, "item"),
        ("7up", "7up", None, None),
        ("00 flour", "00 flour", None, None),
        ("100% cocoa", "100% cocoa", None, None),
    ],
)
def test_quick_add_reads_what_was_typed(tmp_path, typed, name, quantity, unit):
    body = _run_js(tmp_path, "units.js", f"out(m.parseQuick({json.dumps(typed)}));")
    assert (body["name"], body.get("quantity"), body.get("unit")) == (name, quantity, unit)


# ── a meal's scale (#342) ──


def test_a_meal_sends_portions_only_when_they_were_changed():
    """The portions shown are the scale rounded, so sending them back with a
    rename changed the scale (×1.3 of a recipe for 4 came back as ×1.25)."""
    source = (WEB / "meals.js").read_text()
    assert "const rescaled = (entry) => entry.servings && entry.wanted !== entry.shown;" in source
    assert re.search(r"rescaled\(entry\)\s*\? \{ recipe_id: entry\.recipe_id, servings: entry\.wanted \}", source)
    assert "{ recipe_id: entry.recipe_id, scale: entry.scale }" in source


# ── the demo link (#343) ──


def test_a_demo_link_registers_nobody_on_an_ordinary_server():
    demo = _block(WEB / "login.js", "export async function startDemo(button = null) {")
    check, register = demo.find("if (!config?.demo_mode) {"), demo.find('api("/auth/register"')
    assert -1 < check < register, "startDemo has to ask whether this is a demo server before it makes an account"


# ── plain http (#344) ──


def test_nothing_needs_a_secure_context(tmp_path):
    """crypto.randomUUID is missing on http://192.168.x.x, where a self-hosted
    server often lives, and it broke adding to the shopping list."""
    for path in JS.rglob("*.js"):
        assert "crypto.randomUUID(" not in path.read_text(), f"{path.name}: use dom.js uuid()"
    made = _run_js(tmp_path, "dom.js", "out(Array.from({ length: 200 }, m.uuid));")
    assert len(set(made)) == 200
    assert all(
        re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", one) for one in made
    )


# ── the assistant's token (#345) ──


def test_a_new_assistant_token_keeps_automatic_preparation():
    """PUT /household/assistant takes a missing auto_prepare as off."""
    source = (WEB / "settings.js").read_text()
    assert 'auto_prepare: auto ? auto.checked : data.get("auto_prepare") === "on"' in source


# ── reachable by everybody (#346) ──


def test_a_phone_can_sign_out_and_the_sections_keep_their_names():
    css = (JS.parent / "app.css").read_text()
    assert not re.search(r"\.n-label \{[^}]*display: none", css), "a hidden label leaves the link with no name"
    assert "data-signout" in (WEB / "settings.js").read_text(), "the sidebar's sign out is hidden on a phone"


def test_a_tick_says_what_it_ticks_and_a_plan_can_be_renamed_by_keyboard():
    assert 'aria-label="Got ${what}"' in (WEB / "shopping.js").read_text()
    assert '<button type="button" class="menu-title" data-label' in (WEB / "plan.js").read_text()


@pytest.mark.parametrize(
    ("then", "said"),
    [
        ("2026-06-10T08:00:00Z", "today"),
        ("2026-06-09T23:30:00Z", "yesterday"),
        ("2026-06-11T00:30:00Z", "tomorrow"),
        ("2026-06-04T12:00:00Z", "6 days ago"),
        ("2026-06-03T23:00:00Z", "last week"),
    ],
)
def test_relative_dates_count_calendar_days(tmp_path, then, said):
    """8 am is still today at 9 pm: whole days on the calendar, not spans of
    24 hours rounded to the nearest."""
    now = 'Date.now = () => RealDate.parse("2026-06-10T21:00:00Z")'
    script = f"""
const RealDate = Date;
globalThis.Date = class extends RealDate {{
  constructor(...args) {{ super(...(args.length ? args : ["2026-06-10T21:00:00Z"])); }}
}};
{now};
out(m.fmtRel("{then}"));
"""
    assert _run_js(tmp_path, "dom.js", script, TZ="UTC") == said
