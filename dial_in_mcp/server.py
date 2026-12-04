"""Dial In MCP: espresso dial-in advice, brew ratios, pour-over recipes and bean freshness as a read-only MCP server
(Python MCP SDK 2.x).

    pip install -r requirements.txt && python server.py      # http://127.0.0.1:8000/mcp
    python server.py --stdio                                 # for Claude Desktop, Cursor and other local clients
The Dre Dev MCP host imports this package next to the other apps' servers and mounts build_app() at /dial-in.

Pure arithmetic on the user's numbers: nothing is stored, nothing is logged with the inputs, nothing is sent anywhere.
"""
import os
import sys
from datetime import date, timedelta
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import core as c
from .links import AppLinks, WEBSITE_URL, app_links

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def _ro(title: str) -> ToolAnnotations:
    """READ_ONLY with the tool's title: directories (Claude's) read annotations.title."""
    return READ_ONLY.model_copy(update={"title": title})
CAVEAT = "A starting point from common barista practice, not a rule: your taste decides."

server = MCPServer(
    name="dial-in",
    title="Dial In: espresso dial-in assistant",
    version="0.1.0",
    website_url=WEBSITE_URL,
    instructions=(
        "Espresso and pour-over brewing help from the Dial In app: the one change for the next espresso shot from "
        "how the last one tasted (sour, bitter, balanced), its body, shot time and puck, with the new grind setting, "
        "dose or yield as a number; espresso brew ratio, yield and shot style (ristretto, normale, lungo); built-in "
        "V60, Kalita, Chemex, AeroPress and French press recipes scaled to any dose; and whether beans are resting, "
        "at their peak or past it for espresso. For shot advice, ask the user how the shot tasted if they did not "
        "say, and for the grind setting if they want the exact next number. Weights are grams of dry coffee in and "
        "liquid espresso out. It is brewing advice from published barista practice (Barista Hustle's Espresso "
        "Compass, SCA guidance), a starting point: taste decides."
    ),
)

Taste = Literal["sour", "balanced", "bitter"]
Body = Literal["weak", "good", "strong"]
Puck = Literal["dry", "soupy", "holes"]


class Label(BaseModel):
    code: str
    label: str


class PreviousShot(BaseModel):
    """The shot before this one with the same beans and grinder, to catch a grind change that overshot."""
    grind_setting: str = Field(max_length=20, description="Grinder setting of that shot, e.g. '13'")
    taste: Taste
    dose_g: float | None = Field(None, ge=3, le=40, allow_inf_nan=False, description="Defaults to this shot's dose")
    yield_g: float | None = Field(None, ge=1, le=200, allow_inf_nan=False,
                                  description="Defaults to this shot's yield")
    time_s: float = Field(0, ge=0, le=180, allow_inf_nan=False, description="0 = not timed")
    water_temp_c: float | None = Field(None, ge=60, le=100, allow_inf_nan=False)


class NextShot(BaseModel):
    grind_setting: str
    dose_g: float
    yield_g: float
    brew_ratio: str


class ShotAdvice(BaseModel):
    diagnosis: Label
    change: Label = Field(description="The one change to make on the next shot")
    why: str
    alternative: Label | None = Field(None, description="Second option when the first is not possible")
    new_grind_setting: str | None = Field(None, description="Set only when the change is a grind change and the "
                                                            "setting is a number")
    new_dose_g: float | None = None
    new_yield_g: float | None = None
    next_shot: NextShot
    brew_ratio: str
    shot_style: str
    hints: list[str]
    caveat: str
    method: str
    more: AppLinks


def _label(kind: dict, code: str) -> Label:
    return Label(code=code, label=kind[code])


@server.tool(title="Dial in an espresso shot: what to change next", annotations=_ro("Dial in an espresso shot: what to change next"))
def advise_next_espresso_shot(
    dose_g: float = Field(ge=3, le=40, allow_inf_nan=False, description="Dry coffee in the basket, g"),
    yield_g: float = Field(ge=1, le=200, allow_inf_nan=False, description="Liquid espresso in the cup, g"),
    time_s: float = Field(0, ge=0, le=180, allow_inf_nan=False, description="Shot time from pump start, s; 0 = not "
                                                                            "timed"),
    taste: Taste | None = Field(None, description="sour = under-extracted, bitter = over-extracted"),
    body: Body | None = Field(None, description="Strength or body: weak (thin, watery), good, strong (heavy)"),
    grind_setting: str = Field("", max_length=20,
                               description="Grinder setting as on the dial: '12', '2.5', '1-4-2'; empty if unknown"),
    channeling: bool = Field(False, description="Spurts, a jet from one spot, a blonde stream early"),
    astringent: bool = Field(False, description="Dry, drying finish"),
    puck: Puck | None = Field(None, description="What the spent puck looked like, if known"),
    grinder_step: float | None = Field(None, gt=0, le=100, allow_inf_nan=False,
                                       description="One click or mark on the grinder's dial (1, 0.5, 0.25…)"),
    finer_is_lower: bool = Field(True, description="False for grinders that get finer as the number goes up"),
    water_temp_c: float | None = Field(None, ge=60, le=100, allow_inf_nan=False),
    days_off_roast: int | None = Field(None, ge=0, le=3650, description="Days since the roast date, if known"),
    previous_shot: PreviousShot | None = None,
) -> ShotAdvice:
    """Espresso dial-in assistant: from the dose, yield, shot time, how the espresso tasted (sour, bitter, balanced)
    and its body, gives the diagnosis (under-extracted, over-extracted, channeling / uneven extraction, too weak, too
    strong, ran fast or slow) and the one change for the next shot with the new number: grind finer or coarser by one
    grinder step (e.g. 13 → 12), a longer or shorter shot (yield ± about 20 % of the dose, 2–8 g), or ±0.5 g of
    coffee. Rules after Barista Hustle's Espresso Compass: taste shows extraction, body shows strength; channeling,
    a dry finish or a puck with holes means fix puck prep (WDT, level, tamp) first; a soupy puck on a fast shot means
    a bigger dose; a shot that flipped sour ↔ bitter after a grind change goes halfway back. Time (25–30 s typical,
    under 22 s fast, over 35 s slow) is a clue only when no taste is given."""
    grinder = c.Grinder(grinder_step or 1.0, finer_is_lower) if (grinder_step is not None or not finer_is_lower) \
        else None
    shot = c.Shot(dose=dose_g, yield_g=yield_g, time=time_s, grind=grind_setting, temp=water_temp_c, taste=taste,
                  strength=body, channeling=channeling, astringent=astringent, puck=puck)
    for g in (grind_setting, previous_shot.grind_setting if previous_shot else ""):
        if (v := c.parse_grind(g)) is not None and v > 1000:
            raise ToolError("A grind setting above 1000 is not a grinder setting.")
    prev = None
    if previous_shot is not None:
        p = previous_shot
        prev = c.Shot(dose=p.dose_g if p.dose_g is not None else dose_g,
                      yield_g=p.yield_g if p.yield_g is not None else yield_g,
                      time=p.time_s, grind=p.grind_setting, temp=p.water_temp_c, taste=p.taste)
    a = c.advise(shot, grinder, prev)
    hints = []
    if c.asks_puck(shot, a):
        hints.append(c.HINTS["puck_question"])
    if a.diagnosis != "dialed_in" and days_off_roast is not None and days_off_roast < c.FRESH_DAYS:
        hints.append(c.HINTS["very_fresh"])
    if not grind_setting.strip() and a.change in ("grind_finer", "grind_coarser"):
        hints.append(c.HINTS["no_grind_number"])
    elif a.change in ("grind_finer", "grind_coarser") and a.grind is None:
        hints.append("The setting is not a plain number (or, without the grinder's step, not a whole or half "
                     "number): turn the dial one step by feel.")
    if a.grind is not None and grinder is None:
        hints.append(c.HINTS["no_grinder"])
    if prev is not None:
        cmp = c.Comparison(prev, shot)
        if cmp.drifted:
            secs = f"{abs(cmp.time_delta):g} s"
            hints.append(f"{secs} {'slower' if cmp.time_delta > 0 else 'faster'} with the same numbers. When nothing "
                         "changed on the grinder, look at the puck: even distribution and tamping, the exact dose, "
                         "and how fresh the beans are.")
    nd = a.dose if a.dose is not None else dose_g
    ny = a.yield_g if a.yield_g is not None else yield_g
    return ShotAdvice(
        diagnosis=_label(c.DIAGNOSES, a.diagnosis),
        change=_label(c.CHANGES, a.change),
        why=c.why(shot, a),
        alternative=_label(c.CHANGES, a.alternative) if a.alternative else None,
        new_grind_setting=a.grind, new_dose_g=a.dose, new_yield_g=a.yield_g,
        next_shot=NextShot(grind_setting=a.grind or grind_setting, dose_g=nd, yield_g=ny,
                           brew_ratio=c.ratio_text(nd, ny)),
        brew_ratio=c.ratio_text(dose_g, yield_g),
        shot_style=c.shot_style(shot.ratio),
        hints=hints,
        caveat=CAVEAT,
        method="Barista Hustle's Espresso Compass (taste → extraction, body → strength), one change per shot. Grind "
               "moves one grinder step (default 1, or 0.5 for settings with halves; lower = finer unless told), yield "
               "± round(dose × 0.2) clamped to 2–8 g and never below the dose, dose ± 0.5 g.",
        more=app_links("advise_shot"),
    )


class RatioResult(BaseModel):
    dose_g: float
    yield_g: float
    ratio: float = Field(description="Yield ÷ dose")
    brew_ratio: str
    shot_style: Literal["ristretto", "normale", "lungo"]
    style_ranges: str
    yields_by_ratio_g: dict[str, float] = Field(description="Yield for this dose at 1:1.5, 1:2, 1:2.5 and 1:3")
    time_note: str | None
    caveat: str
    more: AppLinks


@server.tool(title="Espresso brew ratio, yield and shot style", annotations=_ro("Espresso brew ratio, yield and shot style"))
def calculate_espresso_ratio(
    dose_g: float | None = Field(None, ge=3, le=40, allow_inf_nan=False, description="Dry coffee in, g"),
    yield_g: float | None = Field(None, ge=1, le=200, allow_inf_nan=False, description="Liquid espresso out, g"),
    target_ratio: float | None = Field(None, gt=0, le=20, allow_inf_nan=False,
                                       description="Yield per gram of coffee: 2 for 1:2"),
    time_s: float | None = Field(None, gt=0, le=180, allow_inf_nan=False, description="Shot time, to check it"),
) -> RatioResult:
    """Espresso brew ratio calculator: give two of dose (g coffee in), yield (g espresso out) and target ratio, get the
    third. Brew ratio = espresso out ÷ coffee in, by weight (18 g in, 36 g out = 1:2). Names the style by ratio:
    ristretto up to 1:1.5, normale 1:1.5–1:2.5, lungo above 1:2.5 (Barista Hustle's ratio naming), lists the yield
    for the dose at 1:1.5, 1:2, 1:2.5 and 1:3, and checks the shot time against the usual 25–30 s."""
    given = sum(v is not None for v in (dose_g, yield_g, target_ratio))
    if given != 2:
        raise ToolError("Give exactly two of dose_g, yield_g and target_ratio.")
    if target_ratio is None:
        dose, out = dose_g, yield_g
    elif yield_g is None:
        dose, out = dose_g, dose_g * target_ratio
    else:
        dose, out = yield_g / target_ratio, yield_g
        if not 3 <= dose <= 40:
            raise ToolError(f"That needs {dose:.1f} g of coffee: outside an espresso basket's 3–40 g.")
    ratio = out / dose
    note = None
    if time_s is not None:
        if time_s < c.FAST_BELOW:
            note = f"{time_s:g} s is fast (under {c.FAST_BELOW:g} s): if it tastes sour or thin, grind finer."
        elif time_s > c.SLOW_ABOVE:
            note = f"{time_s:g} s is slow (over {c.SLOW_ABOVE:g} s): if it tastes bitter or harsh, grind coarser."
        elif 25 <= time_s <= 30:
            note = f"{time_s:g} s is in the classic 25–30 s window. Taste decides."
        else:
            note = f"{time_s:g} s is close to the classic 25–30 s window. Taste decides."
    return RatioResult(
        dose_g=round(dose, 1), yield_g=round(out, 1), ratio=round(ratio, 2), brew_ratio=c.ratio_text(dose, out),
        shot_style=c.shot_style(ratio),
        style_ranges="Ristretto up to 1:1.5, normale 1:1.5–1:2.5, lungo above 1:2.5 (Barista Hustle). Other guides draw "
                     "the lines elsewhere (La Marzocco Home: ristretto 1:1–1:2, espresso 1:2–1:3, lungo 1:3–1:4).",
        yields_by_ratio_g={f"1:{r:g}": round(dose * r, 1) for r in (1.5, 2, 2.5, 3)},
        time_note=note,
        caveat="Weigh the shot, not millilitres: crema is mostly gas. " + CAVEAT,
        more=app_links("ratio"),
    )


class StepOut(BaseModel):
    at_s: int
    at: str = Field(description="m:ss from the start")
    action: str
    pour_g: float | None = Field(None, description="Water to pour in this step")
    total_water_g: float | None = Field(None, description="Water on the scale after this step")


class BrewRecipe(BaseModel):
    recipe: str
    method: str
    dose_g: float
    water_g: float
    brew_ratio: str
    water_temp_c: float
    water_temp_f: float
    grind: str
    steps: list[StepOut]
    ready_at: str = Field(description="m:ss, when the cup is ready")
    next_brew_advice: str | None
    caveat: str
    method_note: str
    more: AppLinks


@server.tool(title="Pour-over recipe scaled to your dose", annotations=_ro("Pour-over recipe scaled to your dose"))
def scale_pour_over_recipe(
    method: Literal["v60", "kalita", "chemex", "aeropress", "french_press"] = Field(
        description="Brewer: Hario V60, Kalita Wave, Chemex, AeroPress or French press"),
    dose_g: float | None = Field(None, ge=1, le=500, allow_inf_nan=False, description="Coffee to use, g"),
    water_g: float | None = Field(None, ge=10, le=5000, allow_inf_nan=False,
                                  description="Instead of dose: water (≈ ml) to brew with, g"),
    last_brew_taste: Taste | None = Field(None, description="How the last brew of this recipe tasted"),
) -> BrewRecipe:
    """Pour-over and immersion coffee recipe with a timed pour schedule: Hario V60 (15 g : 250 g, 94 °C), Kalita Wave
    (20 : 320), Chemex (30 : 500, 95 °C), AeroPress (15 : 230, 90 °C) or French press (30 : 500), scaled to your
    dose or water: every pour scales with the dose, rounded to whole grams, step times stay. Ratios 1:15.3–1:16.7
    within the SCA Golden Cup range (about 1:15–1:18), brew water 90–95 °C. Gives the bloom, each pour and total on
    the scale, grind size, and the grind change for the next brew if the last one tasted sour (finer) or bitter
    (coarser)."""
    if (dose_g is None) == (water_g is None):
        raise ToolError("Give dose_g or water_g (one of them).")
    base = c.RECIPES[method]
    dose = dose_g if dose_g is not None else round(water_g * base.dose / base.water, 1)
    if dose < 1:
        raise ToolError("That is under 1 g of coffee: give more water.")
    r = base.scaled(dose)
    steps, poured = [], 0.0
    for s in r.steps:
        pour = None
        if s.water is not None:
            pour, poured = s.water - poured, s.water
        steps.append(StepOut(at_s=s.at, at=c.clock(s.at), action=s.kind, pour_g=pour, total_water_g=s.water))
    return BrewRecipe(
        recipe=r.name, method=method, dose_g=r.dose, water_g=r.water, brew_ratio=c.brew_ratio_text(r.dose, r.water),
        water_temp_c=r.temp_c, water_temp_f=round(c.c_to_f(r.temp_c)), grind=r.grind, steps=steps,
        ready_at=c.clock(r.total),
        next_brew_advice=c.BREW_ADVICE[last_brew_taste] if last_brew_taste else None,
        caveat=CAVEAT,
        method_note="The Dial In app's built-in recipe, scaled: water and each pour × (your dose ÷ the recipe's dose), "
                    "rounded to whole grams; times unchanged. Bloom with about 2–3× the coffee's weight in water.",
        more=app_links("recipe"),
    )


class Freshness(BaseModel):
    status: Literal["resting", "peak", "fading"]
    label: str
    days_off_roast: int
    roast_level: str
    rest_days: int = Field(description="Days of rest before espresso is at its best")
    peak_end_day: int = Field(description="Last day off roast that still counts as the peak")
    peak_from: date | None = None
    peak_until: date | None = None
    advice: str
    very_fresh: bool = Field(description="Under 5 days off roast: shots can gush and taste sour")
    rule: str
    caveat: str
    more: AppLinks


@server.tool(title="Coffee bean freshness for espresso (days off roast)", annotations=_ro("Coffee bean freshness for espresso (days off roast)"))
def check_bean_freshness(
    roast_level: Literal["light", "medium", "dark"] = "medium",
    roast_date: date | None = Field(None, description="Roast date on the bag, YYYY-MM-DD"),
    today: date | None = Field(None, description="Defaults to the server's date"),
    days_off_roast: int | None = Field(None, ge=0, le=3650, description="Instead of roast_date"),
) -> Freshness:
    """Whether coffee beans are resting (still degassing), at their peak or past it for espresso, from the roast date
    and roast level: rest light roasts about 10 days, medium 7, dark 3 before espresso; peak until about 30 days off
    roast (dark roasts 21: the SCA counts whole beans fresh within about three weeks). Gives the peak window dates and
    what it means for the shot (very fresh beans gush and taste sour; past the peak, grind a little finer)."""
    if (roast_date is None) == (days_off_roast is None):
        raise ToolError("Give roast_date or days_off_roast (one of them).")
    if roast_date is not None:
        now = today or date.today()
        days = (now - roast_date).days
        if days < 0:
            raise ToolError("The roast date is after today.")
        if days > 3650:
            raise ToolError("The roast date is more than ten years ago.")
    else:
        days = days_off_roast
    status = c.freshness(days, roast_level)
    rest, end = c.REST_DAYS[roast_level], c.peak_end_days(roast_level)
    pf = roast_date + timedelta(days=rest) if roast_date else None
    pu = roast_date + timedelta(days=end) if roast_date else None
    day = {"resting": pf, "peak": pu, "fading": pu}[status]
    day_text = day.isoformat() if day else {"resting": f"day {rest} off roast", "peak": f"day {end} off roast",
                                            "fading": f"day {end} off roast"}[status]
    return Freshness(
        status=status, label=c.FRESHNESS_LABEL[status], days_off_roast=days, roast_level=roast_level,
        rest_days=rest, peak_end_day=end, peak_from=pf, peak_until=pu,
        advice=c.FRESHNESS_BODY[status].format(day=day_text),
        very_fresh=days < c.FRESH_DAYS,
        rule=c.FRESHNESS_HOW,
        caveat="Storage changes this: warm storage ages beans faster, sealed frozen beans much slower. A hint, not a "
               "rule: taste decides.",
        more=app_links("freshness"),
    )


# Plain-text routes next to /mcp: the OpenAI domain check and a health check for the proxy and uptime monitors.
from starlette.requests import Request
from starlette.responses import PlainTextResponse


@server.custom_route("/.well-known/openai-apps-challenge", methods=["GET"])
async def openai_apps_challenge(request: Request) -> PlainTextResponse:
    token = os.environ.get("OPENAI_APPS_CHALLENGE", "").strip()
    return PlainTextResponse(token, status_code=200 if token else 404)


@server.custom_route("/health", methods=["GET"])
async def health(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def build_app():
    """PUBLIC_HOST (e.g. mcp.zhukovskyi.space) is the Host the proxy passes; other hosts are refused (DNS rebinding
    protection). Without it only localhost works."""
    from mcp.server.transport_security import TransportSecuritySettings

    port = os.environ.get("PORT", "8000")
    hosts = ["127.0.0.1", f"127.0.0.1:{port}", "localhost", f"localhost:{port}"]
    origins = ["https://chatgpt.com", "https://chat.openai.com", "https://platform.openai.com", "https://claude.ai"]
    origins += [o.strip() for o in os.environ.get("EXTRA_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    public = os.environ.get("PUBLIC_HOST", "").strip()
    if public:
        hosts.append(public)
        origins.append(f"https://{public}")
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)
    app = server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security,
                                     host=os.environ.get("HOST", "127.0.0.1"),
                                     streamable_http_path=os.environ.get("MCP_PATH", "/mcp"))
    return NoStreamOnGet(app)  # .app is the inner Starlette app; the multi-server host starts its lifespan


class NoStreamOnGet:
    """Stateless JSON server: GET on the MCP path answers 405 at once instead of holding an event stream open."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"].rstrip("/").endswith("/mcp"):
            await PlainTextResponse("MCP endpoint: send JSON-RPC with POST.", status_code=405,
                                    headers={"Allow": "POST"})(scope, receive, send)
            return
        await self.app(scope, receive, send)


def main():
    if "--stdio" in sys.argv:
        server.run("stdio")
    else:
        import uvicorn

        uvicorn.run(build_app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")),
                    proxy_headers=True, forwarded_allow_ips="127.0.0.1", access_log=True)
