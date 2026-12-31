import hashlib
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import AuthToken
from app.routers import pages as pages_router
from app.routers import skill as skill_router
from tests.conftest import create_meal, create_plan


class TestMeta:
    async def test_healthz(self, client):
        response = await client.get("/healthz")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    async def test_root_redirects_browsers_to_the_web_app(self, client):
        """No marketing_url set (the self-hosted default): browsers land on the
        web app now that one ships in the image. /docs remains the fallback
        only for a build without web/."""
        response = await client.get("/", headers={"accept": "text/html,application/xhtml+xml"})
        assert response.status_code == 307
        assert response.headers["location"] == "/app/"

    async def test_root_redirects_browsers_to_the_marketing_site_when_set(self, client, monkeypatch):
        """A deployment with a public face sends browsers there instead of the docs."""
        # Patch the instance the route actually reads: `app.main` binds the
        # settings object at import, and other tests clear the lru_cache, so
        # get_settings() here can be a different object entirely.
        from app import main as app_main

        monkeypatch.setattr(app_main.settings, "marketing_url", "https://example.test/yamp/")

        response = await client.get("/", headers={"accept": "text/html,application/xhtml+xml"})
        assert response.status_code == 307
        assert response.headers["location"] == "https://example.test/yamp/"

        # The JSON landing is a machine surface: unchanged shape, plus an
        # additive pointer so assistants can cite the website too.
        landing = (await client.get("/")).json()
        assert landing["website"] == "https://example.test/yamp/"
        assert landing["skill"] == "http://test/skill"

    async def test_root_landing_has_no_website_field_by_default(self, client):
        assert "website" not in (await client.get("/")).json()

    async def test_root_landing_advertises_the_ai_surfaces(self, client):
        """Assistants pointed at the server discover the skill from the root (issue #5)."""
        response = await client.get("/")  # httpx sends Accept: */* — the non-browser path
        assert response.status_code == 200
        landing = response.json()
        assert landing["skill"] == "http://test/skill"
        assert landing["prompt_pack"] == "http://test/prompt-pack"
        assert landing["openapi"] == "http://test/openapi.json"

    async def test_openapi_spec_serves(self, client):
        """The OpenAPI spec is the AI layer's floor (decision Q14) — it must render."""
        response = await client.get("/openapi.json")
        assert response.status_code == 200
        spec = response.json()
        assert "/recipes/ingest" in spec["paths"]
        assert "/shopping-list" in spec["paths"]
        assert "/skill" in spec["paths"]
        assert "/prompt-pack" in spec["paths"]


class TestSkillPublishing:
    """Issue #5: the server publishes its own operating manual, no auth needed."""

    async def test_skill_served_as_markdown(self, client):
        response = await client.get("/skill")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/markdown")
        assert "name: meal-planner" in response.text

    async def test_prompt_pack_renders_base_url(self, client):
        response = await client.get("/prompt-pack")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/markdown")
        assert "{{API_URL}}" not in response.text
        assert "http://test/openapi.json" in response.text
        # The token placeholder stays for the reader — tokens are never embedded.
        assert "{{YOUR_API_TOKEN}}" in response.text

    async def test_prompt_pack_honours_reverse_proxy_headers(self, client):
        """Behind Traefik the rendered URLs must say https://<host>, not the pod-local origin."""
        response = await client.get(
            "/prompt-pack",
            headers={"x-forwarded-proto": "https", "x-forwarded-host": "meals.example.com"},
        )
        assert "https://meals.example.com/openapi.json" in response.text
        assert "http://test" not in response.text

    @pytest.mark.parametrize("path", ["/skill", "/prompt-pack", "/skill/version"])
    async def test_public_url_wins_over_the_headers(self, client, settings_override, path):
        """#252: with PUBLIC_URL set, no header a caller (or a proxy passing
        theirs through) sends can choose what an assistant is told to follow."""
        settings_override(PUBLIC_URL="https://meals.example.org/")
        response = await client.get(
            path, headers={"x-forwarded-proto": "http", "x-forwarded-host": "evil.example", "host": "evil.example"}
        )
        assert response.status_code == 200
        assert re.search(r"https://meals\.example\.org/", response.text)
        assert "evil.example" not in response.text
        assert "http://test" not in response.text

    async def test_the_landing_follows_public_url_too(self, client, settings_override):
        settings_override(PUBLIC_URL="https://meals.example.org")
        landing = (await client.get("/", headers={"x-forwarded-host": "evil.example"})).json()
        assert landing["skill"] == "https://meals.example.org/skill"

    @pytest.mark.parametrize("path", ["/skill", "/prompt-pack", "/skill/version"])
    async def test_never_stored_by_a_shared_cache(self, client, path):
        response = await client.get(path)
        assert response.headers["cache-control"] == "no-store"

    async def test_missing_skill_files_404_not_500(self, client, monkeypatch):
        """A build that forgot to ship skill/ fails loud but clean."""
        monkeypatch.setattr(skill_router, "_SKILL_DIRS", (Path("/nonexistent"),))
        response = await client.get("/skill")
        assert response.status_code == 404
        assert "not shipped" in response.json()["detail"]


class TestPublicPages:
    """The App Store's privacy and support URLs point here. If these 404, the
    listing is broken — and a broken privacy URL is a rejection, not a warning."""

    async def test_privacy_policy_renders_as_html(self, client):
        response = await client.get("/privacy")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert "<h1" in response.text
        assert "Privacy policy" in response.text
        # Rendered, not dumped: raw markdown would leave the source syntax behind.
        assert "## The short version" not in response.text

    async def test_support_page_renders_as_html(self, client):
        response = await client.get("/support")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert "server URL" in response.text

    async def test_terms_page_renders_as_html(self, client):
        """Not an App Store URL, but the page somebody reads before paying and
        the one they reach for when they want to stop."""
        response = await client.get("/terms")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert "<h1" in response.text
        assert "Terms and refunds" in response.text
        assert "## What is on offer" not in response.text  # rendered, not dumped

    async def test_the_terms_are_true_on_a_server_that_sells_nothing(self, client):
        """Every deployment serves this page, including every self-hosted one,
        so it has to open by saying that almost none of it is about them."""
        text = (await client.get("/terms")).text
        assert "If you self-host, almost none of this applies" in text
        # The hosted service is on sale, so the page names who it is from and
        # the merchant of record, rather than promising one later.
        assert "Nothing is on sale yet" not in text
        assert "Stripe Managed Payments" in text

    async def test_credits_page_renders_as_html(self, client):
        """What this server is built on. Not an App Store URL and not required
        by any licence here, but the page a self-hoster should be able to reach
        without cloning the repo."""
        response = await client.get("/credits")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert "<h1" in response.text
        assert "Credits" in response.text
        assert "## What the server is built on" not in response.text  # rendered, not dumped

    async def test_the_credits_are_a_table_of_licences(self, client):
        """Its substance is in the tables, same as the privacy policy, so a
        renderer without them would drop the whole point of the page."""
        text = (await client.get("/credits")).text
        assert "<table>" in text
        assert "BSD-3-Clause" in text
        assert "sqlalchemy" in text

    async def test_the_credits_are_honest_about_the_clients(self, client):
        """Neither client ships third-party code, and a credits page that let
        somebody assume otherwise would be the one lie it could tell."""
        text = (await client.get("/credits")).text
        assert "no build step" in text
        assert "no Swift package" in text

    async def test_the_privacy_policy_is_straight_about_money(self, client):
        """`/privacy` is a live App Store URL and it promises this project holds
        no payment details. That promise needs a section, not a silence.

        The tense moved from "will never" to "never" when #121 named the
        processor and built the checkout: the section stopped describing a
        future and started describing what the code does."""
        text = (await client.get("/privacy")).text
        assert 'id="paying-for-hosting"' in text
        assert "Card details never reach this server or its author" in text
        # And who the merchant of record is, which the section promised to say
        # before any money moved.
        assert "Stripe Managed Payments" in text

    async def test_tables_survive_the_render(self, client):
        """Most of what the privacy policy actually promises lives in its tables,
        so plain commonmark (which has none) would drop the substance."""
        response = await client.get("/privacy")
        assert "<table>" in response.text
        assert "Keychain" in response.text

    async def test_raw_html_in_the_markdown_is_shown_not_run(self, client, monkeypatch):
        """The pages render our own files, but a policy page has no business
        being an HTML passthrough, and the commonmark preset is one."""
        source = "# Privacy policy\n\n<script>alert(1)</script>\n\nA line with <img src=x onerror=alert(1)> in it.\n"
        monkeypatch.setattr(pages_router, "_load", lambda _filename: source)
        text = (await client.get("/privacy")).text
        assert "<script>alert" not in text
        assert "<img" not in text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text

    async def test_headings_get_ids_so_in_document_links_work(self, client):
        """GitHub anchors headings and markdown-it doesn't, so a link that works
        in the repo would be silently dead here."""
        response = await client.get("/privacy")
        assert 'id="contact"' in response.text

    async def test_every_link_works_from_both_copies(self, client):
        """Each page is read here and on GitHub, and a relative link can only be
        right in one of them: `[SECURITY.md](SECURITY.md)` resolved in the repo
        and 404'd on `/support`, an App Store URL. So a link names its scheme or
        stays on the page."""
        for path in ("/privacy", "/support", "/terms", "/credits"):
            text = (await client.get(path)).text
            for href in re.findall(r"<a href=[\"']([^\"']*)", text):
                assert href.startswith("#") or re.match(r"[a-z]+:", href), f"{path} links to {href!r}"

    async def test_pages_need_no_auth(self, client):
        """`client` is unauthenticated — Apple's reviewer opens these in a browser."""
        for path in ("/privacy", "/support", "/terms", "/credits"):
            assert (await client.get(path)).status_code == 200, path

    async def test_pages_wear_the_web_apps_name_and_icon(self, client):
        """Opened beside the web app, a page should read as the same product in
        the tab strip: `<Heading> · YAMP` with the same favicon."""
        index = (Path(pages_router.__file__).resolve().parents[3] / "web" / "index.html").read_text(encoding="utf-8")
        icon = re.search(r"<link rel=\"icon\" href=\"([^\"]+)\"", index).group(1)
        for path, heading in (
            ("/privacy", "Privacy policy"),
            ("/support", "Support"),
            ("/terms", "Terms and refunds"),
            ("/credits", "Credits"),
        ):
            text = (await client.get(path)).text
            assert f"<title>{heading} · YAMP</title>" in text, path
            assert icon in text, path

    async def test_missing_documents_404_not_500(self, client, monkeypatch):
        monkeypatch.setattr(pages_router, "_DOC_DIRS", (Path("/nonexistent"),))
        response = await client.get("/privacy")
        assert response.status_code == 404
        assert "not shipped" in response.json()["detail"]

    async def test_landing_advertises_them(self, client):
        """One fetch of / should surface every public surface this server has."""
        landing = (await client.get("/")).json()
        assert landing["privacy"] == "http://test/privacy"
        assert landing["support"] == "http://test/support"
        assert landing["terms"] == "http://test/terms"
        assert landing["credits"] == "http://test/credits"


# The playbook's guidance, pinned to the version that announces it. The digest
# covers both markdown files with every mention of the version number normalised
# away, so it tracks the guidance alone: editing what the playbook *says* moves
# the digest and fails the test below until the change is announced with a bump.
# Without this, guidance can ship under an unchanged number — which is exactly
# what happened when the premium/budget tools landed on v1: a stale v1 copy
# compared v1 to v1, found no drift, and never learned the tools existed.
PINNED_PLAYBOOK_VERSION = 27
PINNED_PLAYBOOK_DIGEST = "43d44dde1c2826b33a051d98609099fa639b28a13fc2501b5ded3dd269119d05"

_VERSION_STAMP = re.compile(r"<!--\s*playbook-version:\s*\d+\s*-->\n?")
_VERSION_PROSE = re.compile(r"playbook v\d+", re.IGNORECASE)


def playbook_digest() -> str:
    """sha256 over SKILL.md + prompt-pack.md with the version references neutralised.

    Stripping them keeps the two halves of the pin independent: a pure version
    bump doesn't perturb the digest, and a guidance edit doesn't hide behind one.
    """
    documents = []
    for filename in ("SKILL.md", "prompt-pack.md"):
        text = _VERSION_STAMP.sub("", skill_router._load(filename))
        documents.append(_VERSION_PROSE.sub("playbook vN", text))
    return hashlib.sha256("\0".join(documents).encode("utf-8")).hexdigest()


class TestPlaybookVersion:
    """Installed copies never self-update, so the live surfaces publish the current
    version and the shipped markdown carries the stamp to compare against."""

    def test_guidance_changes_are_announced_by_a_version_bump(self):
        """A stamp that doesn't move when the guidance does tells a stale copy nothing."""
        version, digest = skill_router.playbook_version(), playbook_digest()
        assert (version, digest) == (PINNED_PLAYBOOK_VERSION, PINNED_PLAYBOOK_DIGEST), (
            "The playbook changed. Assistants hold snapshots that never self-update and "
            "learn they are stale only from the version number, so announce the change — "
            f"raise the version above {version} in all four places:\n"
            "  1. skill/SKILL.md — the <!-- playbook-version: N --> stamp and the 'playbook vN' line\n"
            "  2. skill/prompt-pack.md — the same two\n"
            "  3. mcp/meals_mcp/server.py — PLAYBOOK_VERSION\n"
            "  4. this file — PINNED_PLAYBOOK_VERSION, plus the digest of the new guidance:\n"
            f'     PINNED_PLAYBOOK_DIGEST = "{digest}"'
        )

    def test_the_digest_tracks_guidance_not_the_version_number(self, monkeypatch):
        """Guard the normalisation, so the pin fires on the right event: a bump on its
        own must not move the digest, and any edit to the guidance must."""
        baseline = playbook_digest()
        original = skill_router._load

        def renumbered(filename: str) -> str:
            return re.sub(r"(?i)(playbook-version:\s*|playbook v)\d+", r"\g<1>99", original(filename))

        monkeypatch.setattr(skill_router, "_load", renumbered)
        assert playbook_digest() == baseline

        monkeypatch.setattr(skill_router, "_load", lambda filename: original(filename) + "\nBuy the posh oil.\n")
        assert playbook_digest() != baseline

    async def test_both_documents_carry_the_stamp(self, client):
        current = skill_router.playbook_version()
        assert current is not None
        for path in ("/skill", "/prompt-pack"):
            response = await client.get(path)
            assert f"<!-- playbook-version: {current} -->" in response.text, path

    async def test_skill_tells_a_stale_copy_where_to_refresh(self, client):
        """The instruction has to travel inside the snapshot — that's the only copy
        a user with a stale skill is reading."""
        response = await client.get("/skill")
        assert "http://test/skill/version" in response.text
        assert "{{API_URL}}" not in response.text

    async def test_version_endpoint_reports_the_stamp(self, client):
        response = await client.get("/skill/version")
        assert response.status_code == 200
        assert response.json() == {
            "version": skill_router.playbook_version(),
            "skill": "http://test/skill",
            "prompt_pack": "http://test/prompt-pack",
        }

    async def test_version_endpoint_404s_without_a_playbook(self, client, monkeypatch):
        monkeypatch.setattr(skill_router, "_SKILL_DIRS", (Path("/nonexistent"),))
        response = await client.get("/skill/version")
        assert response.status_code == 404

    async def test_landing_advertises_the_version(self, client, monkeypatch):
        response = await client.get("/")
        assert response.json()["playbook_version"] == skill_router.playbook_version()

        # A build without skill/ still serves a landing rather than a 500.
        monkeypatch.setattr(skill_router, "_SKILL_DIRS", (Path("/nonexistent"),))
        response = await client.get("/")
        assert response.status_code == 200
        assert response.json()["playbook_version"] is None


class TestExpiredTokens:
    async def test_expired_token_rejected(self, auth_client, engine):
        created = await auth_client.post("/auth/tokens", json={"label": "short-lived", "expires_in_days": 1})
        pat = created.json()

        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            await session.execute(
                update(AuthToken)
                .where(AuthToken.id == uuid.UUID(pat["id"]))
                .values(expires_at=datetime.now(UTC) - timedelta(days=1))
            )
            await session.commit()

        response = await auth_client.get("/recipes", headers={"Authorization": f"Bearer {pat['token']}"})
        assert response.status_code == 401
        assert "expired" in response.json()["detail"]


class TestNotFoundGuards:
    async def test_unknown_plan_endpoints_404(self, auth_client):
        ghost = "00000000-0000-0000-0000-000000000000"
        assert (await auth_client.get(f"/plans/{ghost}")).status_code == 404
        assert (await auth_client.patch(f"/plans/{ghost}", json={"label": "x"})).status_code == 404
        assert (await auth_client.post(f"/plans/{ghost}/archive")).status_code == 404
        assert (await auth_client.post(f"/plans/{ghost}/meals", json={"meal_id": ghost})).status_code == 404

    async def test_plan_meal_mismatch_404(self, auth_client):
        plan_a = await create_plan(auth_client, label="a")
        plan_b = await create_plan(auth_client, label="b")
        meal = await create_meal(auth_client)
        added = await auth_client.post(f"/plans/{plan_a['id']}/meals", json={"meal_id": meal["id"]})
        plan_meal_id = added.json()["meals"][0]["id"]

        # right plan-meal id, wrong plan
        response = await auth_client.delete(f"/plans/{plan_b['id']}/meals/{plan_meal_id}")
        assert response.status_code == 404
        response = await auth_client.post(f"/plans/{plan_b['id']}/meals/{plan_meal_id}/cooked")
        assert response.status_code == 404

    async def test_unknown_meal_endpoints_404(self, auth_client):
        ghost = "00000000-0000-0000-0000-000000000000"
        assert (await auth_client.patch(f"/meals/{ghost}", json={"name": "x"})).status_code == 404
        assert (await auth_client.delete(f"/meals/{ghost}")).status_code == 404

    async def test_unknown_recipe_endpoints_404(self, auth_client):
        ghost = "00000000-0000-0000-0000-000000000000"
        assert (await auth_client.patch(f"/recipes/{ghost}", json={"title": "x"})).status_code == 404
        assert (await auth_client.delete(f"/recipes/{ghost}")).status_code == 404

    async def test_ingredient_get_by_id_and_404(self, auth_client):
        created = await auth_client.post("/ingredients", json={"name": "milk"})
        fetched = await auth_client.get(f"/ingredients/{created.json()['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["name"] == "milk"
        ghost = "00000000-0000-0000-0000-000000000000"
        assert (await auth_client.get(f"/ingredients/{ghost}")).status_code == 404


class TestValidation:
    async def test_unit_without_quantity_422(self, auth_client):
        response = await auth_client.post(
            "/recipes", json={"title": "x", "ingredients": [{"name": "onion", "unit": "item"}]}
        )
        assert response.status_code == 422
        assert "quantity is required" in response.text

    async def test_blank_ingredient_name_422(self, auth_client):
        response = await auth_client.post("/recipes", json={"title": "x", "ingredients": [{"name": "   "}]})
        assert response.status_code == 422

    @pytest.mark.parametrize(
        "path,body,echoed",
        [
            ("/recipes", '{"title": "x", "servings": Infinity}', "Infinity"),
            ("/freezer", '{"label": "x", "portions": NaN}', "NaN"),
            (
                "/meals",
                '{"name": "x", "recipes": [{"recipe_id": "00000000-0000-0000-0000-000000000000", "scale": -Infinity}]}',
                "-Infinity",
            ),
        ],
        ids=["servings", "portions", "scale"],
    )
    async def test_a_number_json_cannot_spell_is_a_422_not_a_500(self, auth_client, path, body, echoed):
        """Python's JSON parser reads `Infinity` and `NaN` as floats, and every
        validation error echoes what it was sent. Starlette will not encode a
        float JSON has no spelling for, so a request that had been correctly
        refused came back as a 500 telling the caller it was not their fault."""
        response = await auth_client.post(path, content=body, headers={"Content-Type": "application/json"})
        assert response.status_code == 422
        assert response.json()["detail"][0]["input"] == echoed

    # Text fails the same way when the 422 echoes it: a body that isn't UTF-8,
    # or half a surrogate pair, raised while rendering and went out as a 500.

    async def test_a_body_that_is_not_utf8_is_a_422(self, auth_client):
        response = await auth_client.post(
            "/shopping-list/items", content=b"\xff\xfe", headers={"content-type": "text/plain"}
        )
        assert response.status_code == 422

    async def test_half_a_surrogate_pair_is_a_422(self, auth_client):
        response = await auth_client.post(
            "/shopping-list/items",
            content=b'{"name": "\\ud800 milk", "quantity": 1, "unit": "l"}',
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", "name"]

    async def test_every_other_refusal_keeps_fastapis_shape(self, auth_client):
        response = await auth_client.post("/recipes", json={"servings": 4})
        assert response.status_code == 422
        assert response.json() == {
            "detail": [{"type": "missing", "loc": ["body", "title"], "msg": "Field required", "input": {"servings": 4}}]
        }


class TestTextWithANulInIt:
    """#332: Postgres can't store a NUL in text or compare with one, so each of
    these was a 500 there, while SQLite (and so this suite) took it."""

    @pytest.mark.parametrize(
        ("path", "body", "where"),
        [
            ("/shopping-list/items", {"name": "mi\x00lk", "quantity": 1, "unit": "l"}, "'name'"),
            ("/recipes", {"title": "Chilli", "instructions": "Stir.\x00"}, "'instructions'"),
            ("/recipes", {"title": "Chilli", "ingredients": [{"name": "be\x00an"}]}, "'ingredients.0.name'"),
            ("/auth/tokens", {"label": "\x00"}, "'label'"),
        ],
    )
    async def test_in_a_body(self, auth_client, path, body, where):
        response = await auth_client.post(path, json=body)
        assert response.status_code == 422, response.text
        # One sentence, like every refusal the API writes itself: a phone's
        # queue drops the op and shows it (Q11), where a 500 is kept for ever.
        assert response.json()["detail"].startswith(f"{where} contains a NUL character")

    async def test_in_a_new_accounts_name(self, client):
        body = {"email": "a@example.com", "password": "a-strong-password", "display_name": "a\x00b"}
        assert (await client.post("/auth/register", json=body)).status_code == 422

    async def test_in_a_query_or_a_path(self, auth_client):
        response = await auth_client.get("/recipes", params={"q": "chi\x00lli"})
        assert response.status_code == 422
        assert response.json()["detail"].startswith("'q' contains a NUL")
        assert (await auth_client.get("/L/%00")).status_code == 422

    async def test_a_backslash_that_only_looks_like_one_is_kept(self, auth_client):
        response = await auth_client.post("/recipes", json={"title": "Chilli", "instructions": r"Not \u0000 one"})
        assert response.status_code == 201, response.text
        assert response.json()["instructions"] == r"Not \u0000 one"
