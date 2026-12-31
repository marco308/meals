import asyncio
import contextlib
import itertools
import math
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import client_gate, limits, mcp_mount, metrics, observability
from app.body_limit import BodyLimitMiddleware
from app.config import get_settings
from app.deps import refuse_nul
from app.observability import log_event
from app.routers import assistant as assistant_router
from app.routers import (
    auth,
    billing,
    freezer,
    household,
    ingredients,
    meals,
    oauth,
    oidc,
    pages,
    photos,
    plans,
    recipes,
    shopping,
    skill,
    supermarkets,
)
from app.routers import demo as demo_router
from app.routers import labels as labels_router
from app.routers import limits as limits_router
from app.routers.skill import base_url, playbook_version, warn_if_origin_unpinned
from app.services import demo, security

settings = get_settings()
observability.setup_logging()
# A typo in a LIMITS_* value should stop the container here, not surface as a
# 500 on somebody's fiftieth recipe.
limits.check_settings()
# Once per process: an OAuth or selling server still taking its origin from
# request headers (#252). Not a refusal, so a deployment without PUBLIC_URL
# keeps booting.
warn_if_origin_unpinned(settings)


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # The usage gauges only surface through /metrics, so with metrics off
    # there is nothing to refresh and no task to run. Tests drive the app
    # through ASGITransport, which skips lifespan — also on purpose.
    # Before the first request, so no login answer pays for it (security.warm_up).
    await security.warm_up()
    refresher: asyncio.Task | None = None
    if get_settings().metrics_token:
        refresher = asyncio.create_task(metrics.usage_gauge_refresher())
    # A demo server empties itself: every household goes after a day (services/demo.py).
    demo_reaper = asyncio.create_task(demo.reaper()) if get_settings().demo_mode else None
    # The /mcp route needs its session manager running for the life of the app
    # (a no-op when the mount is off). Tests skip lifespan, so a test that
    # exercises /mcp enters mcp_mount.running() itself.
    async with mcp_mount.running():
        yield
    for task in (refresher, demo_reaper):
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


app = FastAPI(
    lifespan=lifespan,
    dependencies=[Depends(refuse_nul)],
    title="Meals API",
    version="1.19.0",
    description=(
        "A meal *options* planner (not a rigid Mon–Sun grid) with a recipe library and an "
        "aisle-sorted shopping list. Designed to be driven by any AI assistant: every error "
        "explains what to do instead, writes are idempotent-friendly, and quantities follow a "
        "strict convention — metric (g/kg/ml/l) or a count of a natural unit ('2 tins', "
        "'3 cloves'). See /docs for the interactive spec. Assistants: fetch /skill (the "
        "operating manual) and /prompt-pack (portable instructions with this server's URL "
        "filled in) to onboard."
    ),
)

if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.middleware("http")
async def client_compatibility(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Reject clients older than `min_ios_build`, and tell every identified
    client where the floor is so it can nudge the user before that happens."""
    client = client_gate.parse_client_header(request.headers.get(client_gate.CLIENT_HEADER))
    request.state.client = client  # the access log reads this after the fact
    if client is None:  # curl, assistants, the MCP server — never gated
        return await call_next(request)

    config = get_settings()
    if client.platform == "ios" and client.build < config.min_ios_build and not client_gate.is_exempt(request.url.path):
        # Every one of these is an install locked out until its human updates
        # — the log is how the operator sees which builds are still knocking.
        log_event(
            "client.gated",
            platform=client.platform,
            build=client.build,
            min_build=config.min_ios_build,
            path=request.url.path,
        )
        return JSONResponse(
            status_code=426,  # Upgrade Required
            content={
                "detail": client_gate.upgrade_detail(client, config.min_ios_build, config.ios_upgrade_url),
                "min_ios_build": config.min_ios_build,
                "your_build": client.build,
                "upgrade_url": config.ios_upgrade_url,
            },
        )

    response = await call_next(request)
    response.headers["X-Meals-Min-Client-Build"] = str(config.min_ios_build)
    response.headers["X-Meals-Current-Client-Build"] = str(config.current_ios_build)
    return response


@app.middleware("http")
async def security_headers(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Defence-in-depth headers on every response (#258).

    `nosniff` stops a browser second-guessing a content type; the frame
    headers keep the web app, the rendered pages and /docs out of anybody
    else's iframe (the web app's own CSP is a <meta> tag, which cannot carry
    `frame-ancestors`); and `no-referrer` keeps this origin out of the
    headers of whatever a recipe's source link opens. `setdefault`, so a
    route that writes stricter ones (the OAuth consent page) keeps them. HSTS
    is not here on purpose: it belongs at the reverse proxy, which is what
    knows whether there is TLS at all (README, "Behind a reverse proxy").
    """
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
}


@app.exception_handler(limits.LimitExceeded)
async def limit_exceeded_handler(_: Request, exc: Exception) -> Response:
    """The one place a limit becomes a response.

    `app/limits.py` raises a domain error from the service layer and chooses the
    status code (402 for a tier cap, 403 for a fair-use ceiling — see that
    module); this turns it into the same `{"detail": ...}` shape every other 4xx
    uses, so the iOS app, the web app and an assistant reading through /mcp all
    show the sentence verbatim without knowing limits exist. The extra fields
    ride alongside for a caller that wants to reason about the numbers.
    """
    assert isinstance(exc, limits.LimitExceeded)
    return JSONResponse(status_code=exc.status_code, content=exc.payload())


@app.exception_handler(limits.InstanceFull)
async def instance_full_handler(_: Request, exc: Exception) -> Response:
    """A deployment that has run out of room, in the same shape as every other
    refusal.

    503 rather than a 4xx because nothing about the request is wrong: this
    server is simply full, and a waitlist means "later, yes" (see the instance
    ceilings section of `app/limits.py`). No `Retry-After` — when room appears
    is a decision somebody makes, not a duration we can predict, and a number
    invented here would only send clients back on a schedule.
    """
    assert isinstance(exc, limits.InstanceFull)
    return JSONResponse(status_code=exc.status_code, content=exc.payload())


@app.exception_handler(RequestValidationError)
async def request_validation_handler(_: Request, exc: Exception) -> Response:
    """FastAPI's own 422, in FastAPI's own shape, made safe to send.

    Python's JSON parser reads `Infinity`, `NaN` and an overflowing `1e400` as
    floats, and every validation error echoes the input it refused. Starlette
    will not encode a float JSON has no spelling for, so a request that had
    been correctly refused came back as a 500 telling the caller it was not
    their fault. Those floats are echoed as the strings "Infinity",
    "-Infinity" and "NaN" instead. Text failed the same way: half a surrogate
    pair has no UTF-8 encoding, and a non-JSON body that isn't UTF-8 made
    jsonable_encoder raise before that, so both are echoed with the bad part
    replaced.
    """
    assert isinstance(exc, RequestValidationError)
    errors = exc.errors()
    shown = [_echoed_error(error) for error in errors[:_MAX_ERRORS_SHOWN]]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(shown)})


# Every error echoes the input it refused, and for a missing field that input
# is the whole body: a large body with two fields missing was walked and
# re-encoded twice over, on the event loop, and sent back at twice its size.
# The echo is there to show a caller what they sent, which a sample does as
# well as the whole. The first errors say what to fix; the rest repeat them.
_MAX_ERRORS_SHOWN = 50
_MAX_ECHO_CHARS = 200
_MAX_ECHO_ITEMS = 20
_MAX_ECHO_DEPTH = 4


def _echoed_error(error: dict) -> dict:
    return {key: _encodable(value) for key, value in error.items()}


def _encodable(value: Any, depth: int = 0) -> Any:
    """`value` with anything JSON can't carry spelled out: a float by its name,
    text with what won't encode as UTF-8 replaced. It runs before
    jsonable_encoder, which is itself what fails on bytes that aren't UTF-8.
    Long text and large or deep containers are cut short, so what this costs
    does not grow with what was sent."""
    if isinstance(value, float) and not math.isfinite(value):
        return "NaN" if math.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
    if isinstance(value, bytes):
        return _shortened(value[: _MAX_ECHO_CHARS * 4].decode("utf-8", "replace"), len(value))
    if isinstance(value, str):
        return _shortened(value[: _MAX_ECHO_CHARS + 1].encode("utf-8", "replace").decode("utf-8"), len(value))
    if isinstance(value, dict | list | tuple):
        if depth >= _MAX_ECHO_DEPTH:
            return "…"
        if isinstance(value, dict):
            items = itertools.islice(value.items(), _MAX_ECHO_ITEMS)
            return {_encodable(key, depth + 1): _encodable(item, depth + 1) for key, item in items}
        shown = [_encodable(item, depth + 1) for item in value[:_MAX_ECHO_ITEMS]]
        return [*shown, "…"] if len(value) > _MAX_ECHO_ITEMS else shown
    return value


def _shortened(text: str, full_length: int) -> str:
    return text if full_length <= _MAX_ECHO_CHARS else text[:_MAX_ECHO_CHARS] + "…"


# Outside the gate and CORS so nothing reads a body it has not counted, and
# inside the access log so a 413 is a line like any other refusal.
app.add_middleware(
    BodyLimitMiddleware,
    max_bytes=settings.max_request_body_bytes,
    photo_max_bytes=settings.recipe_photo_max_bytes,
)

# Registered last so it is the *outermost* middleware (Starlette builds the
# stack in reverse): the access log must see every response, including 426s
# the gate above short-circuits, and it is the last resort for exceptions
# nothing else caught.
app.middleware("http")(observability.request_logging_middleware)


app.include_router(auth.router)
app.include_router(oidc.router)
app.include_router(ingredients.router)
app.include_router(recipes.router)
app.include_router(photos.router)
app.include_router(meals.router)
app.include_router(plans.router)
app.include_router(shopping.router)
app.include_router(supermarkets.router)
app.include_router(freezer.router)
app.include_router(labels_router.router)
app.include_router(skill.router)
app.include_router(pages.router)
app.include_router(limits_router.router)
app.include_router(household.router)
app.include_router(assistant_router.router)
app.include_router(demo_router.router)
app.include_router(billing.router)
app.include_router(oauth.router)

# The web client is served by the API itself so it is always same-origin with
# the endpoints it calls — no CORS, no second host to deploy or certify. Plain
# static files with no build step; hash routing means only /app/ itself and its
# assets need serving. In the Docker image web/ sits next to app/
# (/srv/meals/web); in a repo checkout it lives at the repo root. Same
# two-place lookup as the skill router, for the same reason.
_WEB_DIRS = (
    Path(__file__).resolve().parents[1] / "web",
    Path(__file__).resolve().parents[2] / "web",
)
_web_dir = next((path for path in _WEB_DIRS if path.is_dir()), None)


class _RevalidatedStaticFiles(StaticFiles):
    """`Cache-Control: no-cache` on every asset (revalidate, don't refetch).

    With no build step there are no hashed filenames, and the ES modules the
    shell imports carry no ?v= query — heuristic caching would keep a browser
    on weeks-stale JS after a deploy. ETag revalidation makes this cheap: the
    steady state is 304s, and a deploy shows up on the next load.
    """

    def file_response(self, *args: object, **kwargs: object) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers.setdefault("Cache-Control", "no-cache")
        return response


if _web_dir is not None:
    app.mount("/app", _RevalidatedStaticFiles(directory=_web_dir, html=True), name="webapp")


@app.get("/", include_in_schema=False)
async def root(request: Request) -> Response:
    # Browsers get the marketing site when this deployment has one, the web
    # app otherwise (it ships in the image, so a self-hosted bare domain lands
    # somewhere usable); assistants and curl get a JSON landing advertising
    # every machine-readable surface (issue #5).
    if "text/html" in request.headers.get("accept", ""):
        return RedirectResponse(settings.marketing_url or ("/app/" if _web_dir else "/docs"))
    base = base_url(request)
    landing = {
        "name": settings.app_name,
        "version": app.version,
        "description": "Meal options planner with an AI-first API — fetch the skill for the workflow guide.",
        "openapi": f"{base}/openapi.json",
        "docs": f"{base}/docs",
        "app": f"{base}/app/",
        "skill": f"{base}/skill",
        "prompt_pack": f"{base}/prompt-pack",
        # Lets an assistant spot a stale installed copy without a second request.
        "playbook_version": playbook_version(),
        "health": f"{base}/healthz",
        "privacy": f"{base}/privacy",
        "support": f"{base}/support",
        "terms": f"{base}/terms",
        "credits": f"{base}/credits",
    }
    if _mcp_attached:
        # This deployment serves the MCP endpoint itself, so an assistant can
        # connect without being told a second hostname.
        landing["mcp"] = f"{base}/mcp"
    if settings.marketing_url:
        landing["website"] = settings.marketing_url
    return JSONResponse(landing)


@app.get("/healthz", tags=["meta"])
async def healthcheck() -> dict:
    return {"status": "ok", "app": settings.app_name, "environment": settings.environment}


# Out of the OpenAPI schema on purpose: /docs is for API consumers and AIs,
# and this endpoint is for whoever operates the server.
@app.get("/metrics", include_in_schema=False)
async def metrics_endpoint(request: Request) -> Response:
    """Prometheus exposition, for the operator's scraper. Enabled by setting
    METRICS_TOKEN; the scraper sends it as `Authorization: Bearer <token>`."""
    token = get_settings().metrics_token
    if not token:
        # Indistinguishable from the endpoint not existing: an unset token
        # means this deployment has no metrics story, and there is nothing
        # useful to tell an anonymous caller about that.
        raise HTTPException(status_code=404, detail="Not Found")
    provided = request.headers.get("Authorization", "")
    scheme, _, credential = provided.partition(" ")
    # Compared as bytes: compare_digest raises TypeError on a str holding
    # anything outside ASCII, so one stray byte in the header was a 500 rather
    # than a 401. Starlette decodes headers as Latin-1, which is undone here to
    # get the bytes that were sent, and a scraper sends a token as UTF-8.
    offered = credential.strip().encode("latin-1")
    if scheme.lower() != "bearer" or not secrets.compare_digest(offered, token.encode()):
        raise HTTPException(
            status_code=401,
            detail="metrics are enabled on this server but need its METRICS_TOKEN: Authorization: Bearer <token>",
            headers={"WWW-Authenticate": "Bearer"},
        )
    body, content_type = metrics.render()
    return Response(content=body, media_type=content_type)


@app.get("/client-config", tags=["meta"])
async def client_config() -> dict:
    """What this deployment expects of native clients. The iOS app reads this
    at launch: below `min_ios_build` it is blocked (426 on everything except
    the offline-queue endpoints), below `current_ios_build` it shows a
    dismissible nudge. Unauthenticated, and never gated itself.

    `password_reset_enabled` says whether this server can send email at all. A
    client that shows "Forgot password?" regardless leads people to a 503 they
    can do nothing about, so it can ask here first and hide the door instead.

    `free_tier_limits` is what an account costs nothing here, so a signup page
    can show it before anyone has an account to authenticate with. Every value
    is null on a server that limits nothing, which is the same thing an
    authenticated `GET /limits` says in more detail.

    `billing_enabled` says whether this deployment sells anything at all, which
    is a different question from whether it limits anything: a server can cap
    what one household holds and have no way to take a penny, and almost every
    one does. It is the single answer to that question — a client that inferred
    it from the shape of the limits, or from a 404, would eventually disagree
    with the server about it.

    `oidc_enabled` says whether people can sign in through the operator's
    identity provider (Q33), and `oidc_provider_name` what to call it on the
    button ("Continue with Authentik"). A build that predates them never reads
    them, so it simply never shows the button.

    `recipe_photo_uploads` says whether a recipe photo may be uploaded here
    (`PUT /recipes/{id}/photo`), so a client shows its photo picker only then,
    and `recipe_photo_max_bytes` is the most one upload may weigh.

    `demo_mode` says this is a public demo server, where the web app offers
    "Try the demo" and every household is deleted after a day."""
    config = get_settings()
    return {
        "api_version": app.version,
        "min_ios_build": config.min_ios_build,
        "current_ios_build": config.current_ios_build,
        "upgrade_url": config.ios_upgrade_url,
        "password_reset_enabled": config.email_configured,
        "free_tier_limits": limits.free_tier_allowances(),
        "billing_enabled": config.billing_sells,
        "oidc_enabled": config.oidc_enabled,
        "oidc_provider_name": config.oidc_provider_name if config.oidc_enabled else None,
        "recipe_photo_uploads": config.recipe_photo_uploads_enabled,
        "recipe_photo_max_bytes": config.recipe_photo_max_bytes,
        "demo_mode": config.demo_mode,
    }


# Attached last so it can never shadow an API route, and so everything above
# (CORS, the client gate, the access log) wraps it exactly as it wraps the
# rest. This is what makes a single container the whole product: API, web
# client, skill, and the remote MCP endpoint on one origin. MCP_ENABLED=false
# removes it.
_mcp_attached = mcp_mount.attach(app)
