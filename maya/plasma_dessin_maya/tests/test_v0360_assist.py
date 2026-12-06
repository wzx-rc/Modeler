"""v0.36.0 : bouton Assist (Romain, 6 déc 2026 19 h 04 : « l'abonnement Claude
Max dispose maintenant de 100$ de crédit API [...] comment les lier dans le
script pour assister » ; carte 20 h 13 : « Bouton Assist »). Claude regarde la
vue et propose des Tube Path, Bevel Path et traits ; W les garde, Échap les
retire. Tout est testé avec un faux client : aucun appel réseau."""
import os
import sys
import unittest
from types import SimpleNamespace as NS

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from plasma_dessin.core import assist  # noqa: E402
from plasma_dessin.core.session import CANCEL, CLASSIC, TUBE_PATH, VALIDATE  # noqa: E402
from test_v0320_tube import session  # noqa: E402

SIZE = (800, 600)


def tool(name, **inp):
    return NS(type="tool_use", name=name, input=inp, id="t")


def text(t):
    return NS(type="text", text=t)


def reply(*blocks, stop="tool_use"):
    return NS(content=list(blocks), stop_reason=stop)


class FakeClient:
    def __init__(self, response=None, error=None):
        self.calls = []
        self.response, self.error = response, error
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        if self.error is not None:
            raise self.error
        return self.response


class TestRequest(unittest.TestCase):
    def test_request_carries_the_capture_the_context_and_strict_tools(self):
        kw = assist.build_request(b"\x89PNG..", SIZE, {"scan": "jerrycan", "view": "front (+Z)",
                                                      "bbox": ((0, 0, 0), (1, 2, 3)),
                                                      "drawings": {"Tube Path": 1}}, "le manche")
        self.assertEqual(kw["model"], "claude-opus-5-5")
        self.assertNotIn("thinking", kw)
        self.assertNotIn("tool_choice", kw)            # forced tool choice is refused with thinking on
        img, txt = kw["messages"][0]["content"]
        self.assertEqual(img["type"], "image")
        self.assertEqual(img["source"]["media_type"], "image/png")
        self.assertIn("800 x 600", txt["text"])
        self.assertIn("jerrycan", txt["text"])
        self.assertIn("1 Tube Path", txt["text"])
        self.assertIn("le manche", txt["text"])
        for t in kw["tools"]:
            self.assertTrue(t["strict"])
            self.assertFalse(t["input_schema"]["additionalProperties"])
            self.assertEqual(set(t["input_schema"]["required"]), set(t["input_schema"]["properties"]))


class TestParse(unittest.TestCase):
    def test_tool_calls_become_proposals_inside_the_capture(self):
        r = reply(text("Je propose le manche."),
                  tool("place_tube_path", x=100, y=50, why="manche"),
                  tool("place_bevel_path", x=900, y=50, why="hors image"),          # dropped
                  tool("draw_line", points=[[10, 10], [20, 10], [20, 20], [-5, 3]], closed=True, why="face"),
                  tool("draw_line", points=[[10, 10]], closed=False, why="un seul point"),  # dropped
                  tool("unknown_tool", x=1, y=1))
        props, words = assist.parse(r, SIZE)
        self.assertEqual([p["kind"] for p in props], ["tube", "line"])
        self.assertEqual(props[0]["px"], [(100.0, 50.0)])
        self.assertEqual(len(props[1]["px"]), 3)
        self.assertTrue(props[1]["closed"])
        self.assertEqual(words, "Je propose le manche.")

    def test_refusal_is_said(self):
        with self.assertRaises(assist.AssistError):
            assist.parse(reply(stop="refusal"), SIZE)

    def test_at_most_twelve(self):
        r = reply(*[tool("place_tube_path", x=i, y=i, why="") for i in range(30)])
        self.assertEqual(len(assist.parse(r, SIZE)[0]), assist.MAX_PROPOSALS)


class TestAsk(unittest.TestCase):
    def test_ask_goes_through_the_client(self):
        c = FakeClient(reply(tool("place_tube_path", x=5, y=6, why="w")))
        props, _w = assist.ask(b"png", SIZE, {}, "", client=c)
        self.assertEqual(len(c.calls), 1)
        self.assertEqual(props[0]["kind"], "tube")

    def test_failure_is_a_message(self):
        c = FakeClient(error=RuntimeError("boom"))
        with self.assertRaises(assist.AssistError) as cm:
            assist.ask(b"png", SIZE, {}, "", client=c)
        self.assertIn("Assist", str(cm.exception))


def down(x, y):
    return ((x, y, 100.0), (0.0, 0.0, -1.0))


class TestSession(unittest.TestCase):
    def proposed(self):
        s = session()
        props = [{"kind": "tube", "px": [(0, 0)], "closed": False, "why": "manche"},
                 {"kind": "line", "px": [(0, 0)] * 3, "closed": False, "why": "guide"},
                 {"kind": "tube", "px": [(0, 0)], "closed": False, "why": "dans le vide"}]
        rays = [[down(5.0, 0.0)], [down(2.0, 0.0), down(5.0, 0.0), down(8.0, 0.0)], [down(40.0, 40.0)]]
        n = s.assist_build(props, rays, view=(0.0, 0.0, -1.0), words="Voici.")
        return s, n

    def test_proposals_shown_in_purple_until_w(self):
        s, n = self.proposed()
        self.assertEqual(n, 2)                          # the one in the void is said, not kept
        self.assertIn("1 not readable", s.message)
        ov = s.overlay()
        self.assertGreaterEqual([k for _l, k in ov.bevel3d].count("assist"), 4)
        self.assertEqual(s.scene.created, [])           # nothing made yet
        self.assertTrue(s.on_key(VALIDATE))
        types = [d["type"] for d in s.scene.created]
        self.assertEqual(types, [TUBE_PATH, CLASSIC])
        self.assertGreater(s.scene.created[0]["tube_path"]["end"] - s.scene.created[0]["tube_path"]["start"], 10)
        self.assertEqual(len(s.scene.created[1]["classic"]["points"]), 3)
        self.assertIsNone(s.assist)
        self.assertNotIn("assist", [k for _l, k in s.overlay().bevel3d or []])

    def test_esc_drops_them(self):
        s, _n = self.proposed()
        self.assertTrue(s.on_key(CANCEL))
        self.assertEqual(s.scene.created, [])
        self.assertIsNone(s.assist)

    def test_nothing_usable(self):
        s = session()
        n = s.assist_build([{"kind": "bevel", "px": [(0, 0)], "closed": False, "why": ""}],
                           [[down(40.0, 40.0)]], view=(0.0, 0.0, -1.0))
        self.assertEqual(n, 0)
        self.assertIsNone(s.assist)
        self.assertIn("nothing usable", s.message)


if __name__ == "__main__":
    unittest.main()


class TestFixes0361(unittest.TestCase):
    """v0.36.1 (essai PC de la 0.36.0)."""

    def test_no_key_said_plainly(self):
        err = TypeError('"Could not resolve authentication method. Expected one of api_key, auth_token, '
                        'or credentials to be set."')
        with self.assertRaises(assist.AssistError) as cm:
            assist.ask(b"png", SIZE, {}, "", client=FakeClient(error=err))
        self.assertEqual(str(cm.exception), assist.NO_KEY)

    def test_click_beside_the_tube_tried_around(self):
        s = session()
        # the click itself off the scan, the rays around it on the tube
        n = s.assist_build([{"kind": "tube", "px": [(0, 0)], "closed": False, "why": ""}],
                           [[down(5.0, 3.0), down(5.0, 2.5), down(5.0, 0.4)]], view=(0.0, 0.0, -1.0))
        self.assertEqual(n, 1)
