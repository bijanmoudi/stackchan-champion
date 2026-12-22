import unittest
from champion.game import GameEngine, spoken_color
from champion.sessions import Sessions

def say(result):
    return [a["clip"] for a in result["actions"] if a["type"]=="say"]

class GameTests(unittest.TestCase):
    def setUp(self):
        self.engine = GameEngine()

    def event(self, type, **args):
        return self.engine.handle({"type":type, **args})

    def test_colors_correct_and_encouraging_wrong(self):
        self.assertEqual(say(self.event("start",game="colors")), ["colors_start_red"])
        wrong = self.event("touch",color="blue")
        self.assertEqual(say(wrong), ["colors_wrong_blue_for_red"])
        self.assertEqual(wrong["state"]["score"], 0)
        correct = self.event("speech",text="قرمز!")
        self.assertEqual(say(correct), ["colors_correct_red_then_blue"])
        self.assertEqual(correct["state"]["target"],"blue")
        self.assertEqual(correct["state"]["score"],1)
        self.assertEqual(say(self.event("speech",text="آبی یا زرد")), ["colors_retry"])
        self.assertEqual(self.engine.state.score,1)

    def test_persian_normalization(self):
        self.assertEqual(spoken_color("اَبی!"),"blue")
        self.assertEqual(spoken_color("این قرمز است"),"red")
        self.assertIsNone(spoken_color("نه قرمز"))
        self.assertIsNone(spoken_color("آبی یا قرمز"))
        self.assertIsNone(spoken_color("زَزز"))

    def test_peekaboo_no_false_positive(self):
        self.event("start",game="peekaboo")
        self.event("face",present=False)
        self.event("face",present=False)
        self.assertEqual(self.engine.state.phase,"seeking_face")
        for present in (True,False,True,True):
            self.assertNotIn("peekaboo_found",say(self.event("face",present=present)))
        self.assertEqual(self.engine.state.phase,"waiting_hide")
        self.event("face",present=False)
        self.event("face",present=True)
        self.assertEqual(self.engine.state.phase,"waiting_hide")
        for present in (False,False,True):
            self.assertNotIn("peekaboo_found",say(self.event("face",present=present)))
        self.assertEqual(say(self.event("face",present=True)),["peekaboo_found"])
        self.assertEqual(self.engine.state.score,1)
        self.assertEqual(say(self.event("face",present=True)),[])

    def test_peekaboo_timeout_and_spoken_dali_not_success(self):
        self.event("start",game="peekaboo")
        for i,present in enumerate([True,True,False,False]):
            self.engine.handle({"type":"face","present":present},now=i)
        self.assertNotIn("peekaboo_found",say(self.event("speech",text="دالی")))
        # Speech does not advance face state.
        result = self.engine.handle({"type":"face","present":True},now=16)
        self.assertIn("peekaboo_retry",say(result))
        result = self.engine.handle({"type":"face","present":True},now=17)
        self.assertNotIn("peekaboo_found",say(result))
        self.assertEqual(self.engine.state.score,0)

    def test_switch_stop_validation(self):
        self.event("start",game="peekaboo")
        self.event("speech",text="رنگ‌ها")
        self.assertEqual(self.engine.state.game,"colors")
        self.event("stop")
        self.assertEqual(self.engine.state.game,"idle")
        for event in ({"type":"face","present":1},{"type":"touch","color":"green"},{"type":"invalid"}):
            with self.assertRaises(ValueError):
                self.engine.handle(event)

    def test_sessions_isolated_and_bounded(self):
        now=[0.0]
        sessions=Sessions(capacity=2,ttl_seconds=5,clock=lambda:now[0])
        sessions.event("a",{"type":"start","game":"colors"})
        self.assertEqual(sessions.get("b")["state"]["game"],"idle")
        sessions.get("c")
        self.assertEqual(sessions.get("a")["state"]["game"],"idle")
        sessions.event("a",{"type":"start","game":"colors"})
        now[0]=6.0
        self.assertEqual(sessions.get("a")["state"]["game"],"idle")
        with self.assertRaises(ValueError):
            sessions.get("../bad")
