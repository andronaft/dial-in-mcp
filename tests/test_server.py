"""Control values from the Dial In app's own tests (test/dial_in_test.dart, test/puck_test.dart,
test/brew_taste_test.dart) and the site's espresso ratio calculator, through the MCP client the way ChatGPT or Claude
would call the tools.  Run: python -m unittest discover tests"""
import asyncio
import unittest

from dial_in_mcp import core as c


def call(tool, args):
    from mcp import Client

    from dial_in_mcp import server

    async def run():
        async with Client(server.server) as client:
            return await client.call_tool(tool, args)

    r = asyncio.run(run())
    return (not r.is_error, r.structured_content if not r.is_error else r.content[0].text)


def shot(grind="12", dose=18, out=36, time=28, **kw):
    return c.Shot(dose=dose, yield_g=out, time=time, grind=grind, **kw)


class Core(unittest.TestCase):
    def test_compass_rules(self):
        # dial_in_test.dart, group 'dial-in assistant (Espresso Compass rules)'.
        a = c.advise(shot(taste="sour"))
        self.assertEqual((a.diagnosis, a.change, a.grind, a.alternative),
                         ("under_extracted", "grind_finer", "11", "more_yield"))
        self.assertEqual(c.advise(shot(taste="bitter")).grind, "13")
        self.assertEqual(c.advise(shot(taste="sour", strength="strong")).yield_g, 40)  # 36 → 40 g
        self.assertEqual(c.advise(shot(taste="sour", time=40)).change, "more_yield")
        self.assertEqual(c.advise(shot(taste="bitter", strength="weak")).yield_g, 32)
        self.assertEqual(c.advise(shot(taste="bitter", strength="strong")).alternative, "less_dose")
        self.assertEqual(c.advise(shot(taste="balanced", strength="weak")).dose, 18.5)
        self.assertEqual(c.advise(shot(taste="balanced", strength="good")).change, "keep")

    def test_grinder_profile_and_decimals(self):
        # 'grinder profile: step size and direction', 'settings with decimals move by half a mark…'.
        self.assertEqual(c.advise(shot(taste="sour"), c.Grinder(2, False)).grind, "14")
        self.assertEqual(c.advise(shot(grind="15", taste="sour"), c.Grinder(0.5)).grind, "14.5")
        self.assertEqual(c.advise(shot(grind="2.5", taste="sour")).grind, "2.0")
        self.assertEqual(c.advise(shot(grind="3,5", taste="bitter")).grind, "4.0")
        a = c.advise(shot(grind="1-4-2", taste="sour"))
        self.assertEqual(a.change, "grind_finer")
        self.assertIsNone(a.grind)

    def test_puck_and_channeling(self):
        # 'channeling, astringency or fast-and-bitter → puck prep first', puck_test.dart.
        self.assertEqual(c.advise(shot(taste="sour", channeling=True)).change, "puck_prep")
        self.assertEqual(c.advise(shot(taste="bitter", time=18)).change, "puck_prep")
        dry = c.advise(shot(taste="balanced", strength="good", astringent=True))
        self.assertEqual((dry.diagnosis, dry.change), ("uneven", "puck_prep"))
        holes = c.advise(shot(time=18, taste="sour", puck="holes"))
        self.assertEqual((holes.change, holes.alternative, holes.note), ("puck_prep", "grind_finer", "puck_holes"))
        self.assertEqual(c.advise(shot(time=40, taste="bitter", puck="holes")).alternative, "grind_coarser")
        soupy = c.advise(shot(time=18, taste="sour", puck="soupy"))
        self.assertEqual((soupy.change, soupy.dose), ("more_dose", 18.5))
        self.assertTrue(c.asks_puck(shot(time=18, taste="sour"), c.advise(shot(time=18, taste="sour"))))
        self.assertFalse(c.asks_puck(shot(taste="sour"), c.advise(shot(taste="sour"))))

    def test_overshoot_halfway(self):
        # group 'the assistant remembers the shot before'.
        a = c.advise(shot(grind="12", taste="bitter"), c.Grinder(0.5), shot(grind="13", taste="sour"))
        self.assertEqual((a.diagnosis, a.change, a.grind, a.note), ("overshot", "grind_coarser", "12.5", "halfway"))
        a = c.advise(shot(grind="2.5", taste="sour"), c.Grinder(0.25), shot(grind="2.0", taste="bitter"))
        self.assertEqual((a.change, a.grind), ("grind_finer", "2.25"))
        a = c.advise(shot(grind="12", taste="bitter"), c.Grinder(1), shot(grind="13", taste="sour"))
        self.assertEqual((a.change, a.yield_g, a.note), ("less_yield", 32, "fine_tune"))
        self.assertEqual(c.advise(shot(grind="13", taste="sour"), None, shot(grind="14", taste="sour")).grind, "12")

    def test_no_taste_and_yield_floor(self):
        self.assertEqual(c.advise(shot(time=17)).change, "grind_finer")
        self.assertEqual(c.advise(shot(time=42)).change, "grind_coarser")
        self.assertEqual(c.advise(shot()).change, "taste")
        self.assertEqual(c.move_yield(shot(dose=18, out=20), more=False), 18)

    def test_style_recipes_freshness(self):
        # 'shot style by ratio', group 'recipes', 'freshness: under 5 days off roast is very fresh'.
        self.assertEqual([c.shot_style(r) for r in (1.2, 2.0, 3.0)], ["ristretto", "normale", "lungo"])
        self.assertEqual(c.ratio_text(18, 36), "1:2.0")
        for r in c.RECIPES.values():
            self.assertEqual([s for s in r.steps if s.pours][-1].water, r.water, r.id)
            self.assertTrue(15 <= r.ratio <= 17.5, r.id)
        v = c.RECIPES["v60"].scaled(20)
        self.assertEqual((v.water, v.steps[0].water, v.steps[1].water, v.steps[1].at, v.total), (333, 60, 200, 45, 210))
        self.assertEqual(c.brew_ratio_text(20, 320), "1:16")  # brew_taste_test: Kalita reads 1:16, not 1:16.0
        self.assertEqual(c.brew_ratio_text(15, 250), "1:16.7")
        self.assertEqual(c.freshness(9, "light"), "resting")
        self.assertEqual(c.freshness(22, "dark"), "fading")
        self.assertEqual(c.freshness(30, "medium"), "peak")


class Tools(unittest.TestCase):
    def test_advise_tool(self):
        ok, r = call("advise_next_espresso_shot", {"dose_g": 18, "yield_g": 36, "time_s": 28, "taste": "sour",
                                                   "grind_setting": "13"})
        self.assertTrue(ok, r)
        self.assertEqual(r["change"]["code"], "grind_finer")
        self.assertEqual(r["new_grind_setting"], "12")
        self.assertEqual(r["next_shot"]["grind_setting"], "12")
        self.assertEqual(r["brew_ratio"], "1:2.0")
        self.assertTrue(any("lower number as finer" in h for h in r["hints"]))
        self.assertIn("utm_source=mcp", r["more"]["app_page"])

    def test_advise_halfway_and_drift(self):
        ok, r = call("advise_next_espresso_shot", {
            "dose_g": 18, "yield_g": 36, "time_s": 31, "taste": "bitter", "grind_setting": "12", "grinder_step": 0.5,
            "previous_shot": {"grind_setting": "13", "taste": "sour", "time_s": 24}})
        self.assertTrue(ok, r)
        self.assertEqual((r["diagnosis"]["code"], r["new_grind_setting"]), ("overshot", "12.5"))
        self.assertIn("halfway", r["why"])
        ok, r = call("advise_next_espresso_shot", {
            "dose_g": 18, "yield_g": 36, "time_s": 32, "grind_setting": "12",
            "previous_shot": {"grind_setting": "12", "taste": "balanced", "time_s": 27}})
        self.assertTrue(ok, r)
        self.assertTrue(any("5 s slower" in h for h in r["hints"]), r["hints"])

    def test_ratio_tool(self):
        # Site page: 18 g at 1:1.5 → 27 g, 1:2 → 36 g, 1:2.5 → 45 g, 1:3 → 54 g.
        ok, r = call("calculate_espresso_ratio", {"dose_g": 18, "target_ratio": 2, "time_s": 28})
        self.assertTrue(ok, r)
        self.assertEqual((r["yield_g"], r["brew_ratio"], r["shot_style"]), (36, "1:2.0", "normale"))
        self.assertEqual(r["yields_by_ratio_g"], {"1:1.5": 27, "1:2": 36, "1:2.5": 45, "1:3": 54})
        ok, r = call("calculate_espresso_ratio", {"dose_g": 18, "yield_g": 27})
        self.assertEqual((r["ratio"], r["shot_style"]), (1.5, "ristretto"))
        ok, r = call("calculate_espresso_ratio", {"yield_g": 40, "target_ratio": 2})
        self.assertEqual(r["dose_g"], 20)

    def test_recipe_tool(self):
        ok, r = call("scale_pour_over_recipe", {"method": "v60", "dose_g": 20, "last_brew_taste": "sour"})
        self.assertTrue(ok, r)
        self.assertEqual((r["water_g"], r["steps"][0]["pour_g"], r["steps"][1]["pour_g"]), (333, 60, 140))
        self.assertEqual((r["water_temp_c"], r["water_temp_f"], r["ready_at"]), (94, 201, "3:30"))
        self.assertIn("finer", r["next_brew_advice"])
        ok, r = call("scale_pour_over_recipe", {"method": "chemex", "water_g": 1000})
        self.assertEqual((r["dose_g"], r["water_g"], r["brew_ratio"]), (60, 1000, "1:16.7"))

    def test_freshness_tool(self):
        ok, r = call("check_bean_freshness", {"roast_level": "light", "roast_date": "2026-11-20",
                                              "today": "2026-11-25"})
        self.assertTrue(ok, r)
        self.assertEqual((r["status"], r["days_off_roast"], r["peak_from"], r["very_fresh"]),
                         ("resting", 5, "2026-11-30", False))
        ok, r = call("check_bean_freshness", {"roast_level": "dark", "days_off_roast": 25})
        self.assertEqual(r["status"], "fading")
        self.assertIn("grind a little finer", r["advice"])

    def test_limits(self):
        for args in ({"dose_g": float("inf"), "yield_g": 36}, {"dose_g": float("nan"), "yield_g": 36},
                     {"dose_g": 1e9, "yield_g": 36}, {"dose_g": 18, "yield_g": 36, "grind_setting": "1" * 50},
                     {"dose_g": 18, "yield_g": 36, "time_s": 1e6}, {"yield_g": 36}):
            ok, _ = call("advise_next_espresso_shot", args)
            self.assertFalse(ok, args)
        ok, msg = call("advise_next_espresso_shot", {"dose_g": 18, "yield_g": 36, "grind_setting": "99999"})
        self.assertFalse(ok)
        self.assertIn("grind setting", msg)
        ok, msg = call("calculate_espresso_ratio", {"dose_g": 18})
        self.assertFalse(ok)
        self.assertIn("exactly two", msg)  # the reason reaches the model, not just "Error executing tool"
        ok, _ = call("scale_pour_over_recipe", {"method": "v60", "dose_g": float("inf")})
        self.assertFalse(ok)
        ok, msg = call("scale_pour_over_recipe", {"method": "v60"})
        self.assertFalse(ok)
        ok, msg = call("check_bean_freshness", {"roast_date": "2026-12-10", "today": "2026-12-01"})
        self.assertFalse(ok)
        self.assertIn("after today", msg)
        ok, _ = call("check_bean_freshness", {"days_off_roast": 10 ** 9})
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
