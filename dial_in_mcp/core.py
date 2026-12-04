"""Espresso and pour-over math: a Python port of the Dial In app (dialin-coffee-app, Dart → Python).

- Dial-in assistant: lib/feature/dial_in.dart (DialIn.advise, moveGrind, moveYield, asksPuck), after Barista Hustle's
  Espresso Compass: taste tells extraction (sour = under, bitter = over), body tells strength (weak / strong).
- Shot comparison and drift: lib/feature/shot_compare.dart.
- Brew ratio and shot style: lib/feature/models.dart, dial_in.dart (shotStyle).
- Built-in pour-over recipes and scaling: lib/feature/recipes.dart, models.dart (Recipe.scaled).
- Bean freshness by roast level: lib/feature/models.dart (Bean.restDays, peakEndDays, freshDays).

Pure functions, no I/O.
"""
import math
import re
from dataclasses import dataclass

# --- dial-in assistant (DialIn) ---

FAST_BELOW = 22.0  # s: a classic shot runs about 25–30 s; outside 22–35 s the time itself is a clue
SLOW_ABOVE = 35.0
DOSE_STEP = 0.5  # g
DRIFT_SECONDS = 3.0  # ShotComparison.driftSeconds

DIAGNOSES = {
    "under_extracted": "Under-extracted",
    "over_extracted": "Over-extracted",
    "too_weak": "Too weak",
    "too_strong": "Too strong",
    "uneven": "Uneven extraction",
    "ran_fast": "Ran fast",
    "ran_slow": "Ran slow",
    "overshot": "Went past the sweet spot",
    "dialed_in": "Dialed in",
    "need_taste": "Taste first",
}
CHANGES = {
    "grind_finer": "Grind finer",
    "grind_coarser": "Grind coarser",
    "more_yield": "Pull a longer shot",
    "less_yield": "Pull a shorter shot",
    "more_dose": "Use more coffee",
    "less_dose": "Use less coffee",
    "puck_prep": "Fix the puck prep",
    "keep": "Keep this recipe",
    "taste": "How did it taste?",
}
# The app's own texts (lib/l10n/app_en.arb).
WHY = {
    "grind_finer": "A finer grind slows the shot and extracts more: less sour, more sweetness and body.",
    "grind_coarser": "A coarser grind speeds the shot up and extracts less: less bitter and harsh.",
    "more_yield": "More water through the same coffee extracts more and softens the intensity.",
    "less_yield": "Less water makes a stronger, sweeter shot and cuts the bitter tail.",
    "more_dose": "More coffee for the same yield gives a stronger, fuller shot.",
    "less_dose": "Less coffee for the same yield gives a lighter, more extracted shot.",
    "puck_prep": "Water found an easy path through the puck. Break up clumps (WDT), level the bed and tamp flat before "
                 "changing the grind.",
    "keep": "Sweet, balanced, the right body. Keep this recipe for this bean.",
    "taste": "Sour means under-extracted, bitter means over-extracted. Pick one and the assistant tells you what to "
             "change.",
}
WHY_NOTE = {
    "halfway_to_bitter": "The last change took it from sour to bitter, so the sweet spot is in between: go halfway "
                         "back.",
    "halfway_to_sour": "The last change took it from bitter to sour, so the sweet spot is in between: go halfway back.",
    "fine_tune": "The sweet spot is between two steps of your grinder, so keep the grind and fine-tune with the yield.",
    "puck_holes": "Holes and cracks in the puck usually mean water found an easy path. Break up clumps (WDT), level "
                  "the bed and tamp flat before changing the grind.",
    "puck_soupy": "A fast shot with a soupy puck often means too much space above the coffee. Fill the basket a little "
                  "more.",
}
HINTS = {
    "puck_question": "An odd shot: ask what the spent puck looked like (dry and firm, soupy and wet, or holes and "
                     "cracks). A clue, not proof: taste decides.",
    "very_fresh": "Very fresh beans still give off gas, so shots can gush and taste sour. Espresso usually settles "
                  "after 7–14 days of rest.",
    "no_grind_number": "Give the grind setting of this shot and the assistant names the exact number.",
    "no_grinder": "This counts a lower number as finer. Give the grinder's step and direction to be sure.",
}


@dataclass(frozen=True)
class Grinder:
    step: float = 1.0
    finer_is_lower: bool = True


@dataclass(frozen=True)
class Shot:
    dose: float
    yield_g: float
    time: float = 0.0
    grind: str = ""
    temp: float | None = None
    taste: str | None = None  # sour | balanced | bitter
    strength: str | None = None  # weak | good | strong
    channeling: bool = False
    astringent: bool = False
    puck: str | None = None  # dry | soupy | holes

    @property
    def ratio(self) -> float:
        return 0.0 if self.dose <= 0 else self.yield_g / self.dose


@dataclass(frozen=True)
class Advice:
    diagnosis: str
    change: str
    alternative: str | None = None
    grind: str | None = None
    dose: float | None = None
    yield_g: float | None = None
    note: str = "none"  # none | halfway | fine_tune | puck_holes | puck_soupy

    @property
    def has_numbers(self) -> bool:
        return self.grind is not None or self.dose is not None or self.yield_g is not None


def _round_half_up(x: float) -> float:
    """Dart's roundToDouble: halves away from zero (Python's round() goes to even)."""
    return float(math.floor(abs(x) + 0.5)) * (1 if x >= 0 else -1)


def _fixed(v: float, places: int) -> str:
    return f"{v:.{places}f}"


# The app's Bounds.numberIn: digits, one dot or comma, digits. "1-4-2" or "fine" are settings but not numbers.
_NUMBER = re.compile(r"^[0-9]+([.,][0-9]*)?$")


def parse_grind(grind: str) -> float | None:
    t = grind.strip()
    if not _NUMBER.match(t):
        return None
    return float(t.replace(",", "."))


def _number(grind: str, grinder: Grinder | None) -> float | None:
    value = parse_grind(grind)
    if value is None:
        return None
    if grinder is None and abs(value * 2 - _round_half_up(value * 2)) > 1e-9:
        return None
    return value


def _step_of(grind: str, grinder: Grinder | None) -> float:
    if grinder is not None:
        return grinder.step
    return 0.5 if "." in grind.strip().replace(",", ".") else 1.0


def _places_of(grind: str) -> int:
    t = grind.strip().replace(",", ".")
    return len(t.split(".")[-1]) if "." in t else 0


def _decimals_of(v: float) -> int:
    for places in range(3):
        scaled = v * 10 ** places
        if abs(scaled - _round_half_up(scaled)) < 1e-9:
            return places
    return 3


def move_yield(shot: Shot, more: bool) -> float:
    """About a fifth of the dose (18 g → 4 g), 2 to 8 g; never below the dose."""
    delta = min(max(_round_half_up(shot.dose * 0.2), 2.0), 8.0)
    nxt = shot.yield_g + (delta if more else -delta)
    return shot.dose if nxt < shot.dose else nxt


def move_grind(grind: str, finer: bool, grinder: Grinder | None = None) -> str | None:
    """One grinder step finer or coarser; None when the setting is not a plain number (or, without a grinder profile,
    a decimal that isn't a half: "2.3" can be 2 turns and 3 marks on a hand grinder)."""
    text = grind.strip().replace(",", ".")
    value = _number(text, grinder)
    if value is None:
        return None
    decimals = len(text.split(".")[-1]) if "." in text else 0
    step = _step_of(text, grinder)
    lower = grinder.finer_is_lower if grinder else True
    nxt = value + (-step if finer == lower else step)
    if nxt < 0:
        return None
    return _fixed(nxt, max(decimals, _decimals_of(step)))


def _make(d: str, change: str, alternative: str, shot: Shot, grinder: Grinder | None) -> Advice:
    if change in ("grind_finer", "grind_coarser"):
        return Advice(d, change, alternative, grind=move_grind(shot.grind, change == "grind_finer", grinder))
    if change in ("more_yield", "less_yield"):
        return Advice(d, change, alternative, yield_g=move_yield(shot, change == "more_yield"))
    if change in ("more_dose", "less_dose"):
        return Advice(d, change, alternative, dose=shot.dose + (DOSE_STEP if change == "more_dose" else -DOSE_STEP))
    return Advice(d, change, alternative)


def _norm_grind(g: str) -> str:
    return g.strip().replace(",", ".").lower()


@dataclass(frozen=True)
class Comparison:
    """ShotComparison: what moved from one shot to the next with the same bean and grinder."""
    before: Shot
    after: Shot

    @property
    def grind_changed(self) -> bool:
        return _norm_grind(self.before.grind) != _norm_grind(self.after.grind)

    @property
    def dose_changed(self) -> bool:
        return abs(self.after.dose - self.before.dose) >= 0.05

    @property
    def yield_changed(self) -> bool:
        return abs(self.after.yield_g - self.before.yield_g) >= 0.05

    @property
    def temp_changed(self) -> bool:
        b, a = self.before.temp, self.after.temp
        return b is not None and a is not None and abs(a - b) >= 0.25

    @property
    def time_delta(self) -> float:
        return self.after.time - self.before.time if self.before.time > 0 and self.after.time > 0 else 0.0

    @property
    def same_recipe(self) -> bool:
        return not (self.grind_changed or self.dose_changed or self.yield_changed or self.temp_changed)

    @property
    def drifted(self) -> bool:
        return self.same_recipe and abs(self.time_delta) >= DRIFT_SECONDS


def _overshoot(shot: Shot, previous: Shot | None, grinder: Grinder | None) -> Advice | None:
    now, before = shot.taste, previous.taste if previous else None
    if previous is None or now is None or before is None:
        return None
    if not ((now == "sour" and before == "bitter") or (now == "bitter" and before == "sour")):
        return None
    c = Comparison(previous, shot)
    if c.dose_changed or c.yield_changed or c.temp_changed:
        return None
    a = _number(previous.grind, grinder)
    b = _number(shot.grind, grinder)
    if a is None or b is None or a == b:
        return None
    mid = (a + b) / 2
    lower = grinder.finer_is_lower if grinder else True
    change = "grind_finer" if (mid < b) == lower else "grind_coarser"
    if change != ("grind_finer" if now == "sour" else "grind_coarser"):
        return None
    step = _step_of(shot.grind, grinder)
    k = abs(mid - b) / step
    fits = abs(k - _round_half_up(k)) < 1e-9
    if not fits or abs(mid - b) < 1e-9:
        more = now == "sour"
        return Advice("overshot", "more_yield" if more else "less_yield", yield_g=move_yield(shot, more),
                      note="fine_tune")
    places = max(_places_of(previous.grind), _places_of(shot.grind), _decimals_of(mid))
    return Advice("overshot", change, grind=_fixed(mid, places), note="halfway",
                  alternative="more_yield" if now == "sour" else "less_yield")


def advise(shot: Shot, grinder: Grinder | None = None, previous: Shot | None = None) -> Advice:
    """DialIn.advise: the one change for the next shot."""
    taste = shot.taste
    strength = shot.strength or "good"
    fast = 0 < shot.time < FAST_BELOW
    slow = shot.time > SLOW_ABOVE

    if shot.puck == "holes" and not shot.channeling:
        return Advice("uneven", "puck_prep", "grind_finer" if fast else "grind_coarser", note="puck_holes")

    if shot.channeling or shot.astringent or (taste == "bitter" and fast):
        return Advice("uneven", "puck_prep", "grind_coarser")

    if not (taste == "sour" and slow):
        halfway = _overshoot(shot, previous, grinder)
        if halfway is not None:
            return halfway

    if shot.puck == "soupy" and fast and taste != "bitter" and shot.strength != "strong":
        d = "under_extracted" if taste == "sour" else "ran_fast"
        return Advice(d, "more_dose", "grind_finer", dose=shot.dose + DOSE_STEP, note="puck_soupy")

    if taste is None:
        if fast:
            return _make("ran_fast", "grind_finer", "less_yield", shot, grinder)
        if slow:
            return _make("ran_slow", "grind_coarser", "more_yield", shot, grinder)
        if shot.strength == "weak":
            return _make("too_weak", "more_dose", "less_yield", shot, grinder)
        if shot.strength == "strong":
            return _make("too_strong", "more_yield", "less_dose", shot, grinder)
        return Advice("need_taste", "taste")

    if taste == "sour":
        if slow or strength == "strong":
            return _make("under_extracted", "more_yield", "grind_finer", shot, grinder)
        return _make("under_extracted", "grind_finer", "more_yield", shot, grinder)
    if taste == "bitter":
        if strength == "weak":
            return _make("over_extracted", "less_yield", "grind_coarser", shot, grinder)
        if strength == "strong":
            return _make("over_extracted", "grind_coarser", "less_dose", shot, grinder)
        return _make("over_extracted", "grind_coarser", "less_yield", shot, grinder)
    # balanced
    if strength == "weak":
        return _make("too_weak", "more_dose", "less_yield", shot, grinder)
    if strength == "strong":
        return _make("too_strong", "more_yield", "less_dose", shot, grinder)
    return Advice("dialed_in", "keep")


def asks_puck(shot: Shot, advice: Advice) -> bool:
    """DialIn.asksPuck: an odd shot (fast, slow, dry finish) not dialed in, with no puck answer and no channeling."""
    if shot.puck is not None or shot.channeling:
        return False
    if advice.diagnosis in ("dialed_in", "need_taste"):
        return False
    return (shot.time > 0 and (shot.time < FAST_BELOW or shot.time > SLOW_ABOVE)) or shot.astringent


def why(shot: Shot, advice: Advice) -> str:
    if advice.note == "halfway":
        return WHY_NOTE["halfway_to_bitter" if shot.taste == "bitter" else "halfway_to_sour"]
    if advice.note in WHY_NOTE:
        return WHY_NOTE[advice.note]
    return WHY[advice.change]


# --- brew ratio and shot style ---

def shot_style(ratio: float) -> str:
    """Barista Hustle's ratio naming: ristretto up to 1:1.5, normale to 1:2.5, lungo beyond."""
    return "ristretto" if ratio <= 1.5 else "normale" if ratio <= 2.5 else "lungo"


def ratio_text(dose: float, out: float) -> str:
    """Espresso: one decimal, "1:2.0"."""
    return "1:–" if dose <= 0 else f"1:{out / dose:.1f}"


def brew_ratio_text(dose: float, water: float) -> str:
    """Pour-over as brewers write it: "1:16", "1:16.7"."""
    if dose <= 0:
        return "1:–"
    r = f"{water / dose:.1f}"
    return "1:" + (r[:-2] if r.endswith(".0") else r)


# --- pour-over recipes (BuiltInRecipes) ---

@dataclass(frozen=True)
class Step:
    at: int  # s from the start
    kind: str  # bloom | pour | stir | swirl | press
    water: float | None = None  # total water on the scale after this step

    @property
    def pours(self) -> bool:
        return self.kind in ("bloom", "pour")


@dataclass(frozen=True)
class Recipe:
    id: str
    method: str
    name: str
    grind: str
    dose: float
    water: float
    temp_c: float
    steps: tuple
    total: int  # s, cup ready

    @property
    def ratio(self) -> float:
        return 0.0 if self.dose <= 0 else self.water / self.dose

    def scaled(self, new_dose: float) -> "Recipe":
        """Recipe.scaled: water and every pour scale with the dose (rounded to whole grams), times stay."""
        if self.dose <= 0 or new_dose == self.dose:
            return self
        k = new_dose / self.dose
        r = lambda v: _round_half_up(v * k)  # noqa: E731
        return Recipe(self.id, self.method, self.name, self.grind, new_dose, r(self.water), self.temp_c,
                      tuple(Step(s.at, s.kind, None if s.water is None else r(s.water)) for s in self.steps),
                      self.total)


RECIPES = {
    "v60": Recipe("builtin_v60", "v60", "V60 · one cup", "Medium-fine, like table salt", 15, 250, 94,
                  (Step(0, "bloom", 45), Step(45, "pour", 150), Step(75, "pour", 250), Step(105, "swirl")), 210),
    "kalita": Recipe("builtin_kalita", "kalita", "Kalita Wave · pulse pours", "Medium", 20, 320, 94,
                     (Step(0, "bloom", 50), Step(40, "pour", 120), Step(70, "pour", 190), Step(100, "pour", 260),
                      Step(130, "pour", 320)), 210),
    "chemex": Recipe("builtin_chemex", "chemex", "Chemex · two cups", "Medium-coarse", 30, 500, 95,
                     (Step(0, "bloom", 75), Step(45, "pour", 250), Step(90, "pour", 400), Step(135, "pour", 500),
                      Step(165, "swirl")), 270),
    "aeropress": Recipe("builtin_aeropress", "aeropress", "AeroPress · classic", "Fine to medium", 15, 230, 90,
                        (Step(0, "pour", 230), Step(10, "stir"), Step(120, "swirl"), Step(150, "press")), 180),
    "french_press": Recipe("builtin_french_press", "french_press", "French press · clean cup", "Coarse, like sea salt",
                           30, 500, 95, (Step(0, "pour", 500), Step(240, "stir"), Step(300, "press")), 330),
}

BREW_ADVICE = {
    "sour": "Sour means under-extracted: grind a little finer for the next brew.",
    "bitter": "Bitter means over-extracted: grind a little coarser for the next brew.",
    "balanced": "Balanced: keep the same grind for the next brew.",
}


def clock(seconds: int) -> str:
    s = abs(seconds)
    return f"{'-' if seconds < 0 else ''}{s // 60}:{s % 60:02d}"


def c_to_f(c: float) -> float:
    return c * 9 / 5 + 32


# --- bean freshness (Bean) ---

FRESH_DAYS = 5  # under this many days off roast espresso still gasses out
REST_DAYS = {"light": 10, "medium": 7, "dark": 3}


def peak_end_days(roast: str) -> int:
    return 21 if roast == "dark" else 30


def freshness(days_off_roast: int, roast: str) -> str:
    if days_off_roast < REST_DAYS[roast]:
        return "resting"
    if days_off_roast <= peak_end_days(roast):
        return "peak"
    return "fading"


FRESHNESS_LABEL = {"resting": "Resting", "peak": "At its peak", "fading": "Past its peak"}
FRESHNESS_BODY = {
    "resting": "At its best for espresso from {day}. Until then, shots can gush and taste sour.",
    "peak": "At its best for espresso until {day}: a good time to dial it in.",
    "fading": "Past its best after {day}: shots run faster, so grind a little finer, and get a fresh bag soon.",
}
FRESHNESS_HOW = ("Light roasts rest about 10 days, medium 7, dark 3. Most beans stay at their peak for about a month, "
                 "dark roasts about three weeks.")
