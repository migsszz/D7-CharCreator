import http.client
import json
import threading

from d7cc.server import App, make_server
from tests.test_game import Case


class Server(Case):
    def setUp(self):
        super().setUp()
        self.config = self.folder.parent / "config.json"
        self.app = App(self.config)
        self.server = make_server(self.app)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, **headers):
        headers = {"X-D7CC-Token": self.app.token, **{k.replace("_", "-"): v for k, v in headers.items()}}
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(link.close)
        link.request(method, path, body if body is None or isinstance(body, str) else json.dumps(body), headers)
        reply = link.getresponse()
        return reply.status, reply.read().decode("utf-8", "replace")

    def test_whole_flow(self):
        status, text = self.ask("GET", "/api/data")
        self.assertEqual((status, json.loads(text)["error"]), (400, "Choose the game folder first."))
        self.assertEqual(self.ask("POST", "/api/open", {"folder": str(self.folder)})[0], 200)
        self.assertEqual(json.loads(self.config.read_text())["game"], str(self.folder))
        self.assertEqual(len(json.loads(self.ask("GET", "/api/data")[1])["bases"]), 2)
        spec = json.loads(self.ask("GET", "/api/template?base=10")[1])["spec"]
        self.assertEqual(self.ask("POST", "/api/save", {"id": None, "spec": spec})[0], 200)
        self.assertEqual(len(json.loads(self.ask("GET", "/api/state")[1])["characters"]), 1)
        self.assertIn("swatches", json.loads(self.ask("POST", "/api/preview", {"spec": spec})[1]))
        self.assertEqual(json.loads(self.ask("POST", "/api/move", {"spec": spec, "move": 10000})[1])["frames"], 3)
        made = json.loads(self.ask("POST", "/api/texture", {"spec": spec, "name": "hero_other_0.nltx"})[1])
        self.assertEqual((made["width"], self.ask("POST", "/api/texture", {"spec": spec})[0]), (32, 400))
        painted = {**spec, "look": {**spec["look"], "paint": ["hero_other_0.nltx"]}}
        body = {"id": 12000, "spec": painted, "paints": {"hero_other_0.nltx": made["data"]}}
        self.assertEqual(self.ask("POST", "/api/save", body)[0], 200)
        self.assertEqual(json.loads(self.ask("GET", "/api/paints?id=12000")[1])["hero_other_0.nltx"], made)
        self.assertEqual(self.ask("GET", "/api/paints?id=x")[0], 400)
        skills = json.loads(self.ask("POST", "/api/skills", {"spec": spec, "skills": [500]})[1])
        self.assertEqual(skills[0]["name"], "Slash")
        scene = json.loads(self.ask("POST", "/api/effects", {"spec": spec, "move": "501.0"})[1])
        self.assertEqual(len(scene["draws"]), 2)
        self.assertEqual(self.ask("POST", "/api/effects", {"spec": spec})[0], 400)
        self.assertFalse(json.loads(self.ask("POST", "/api/scenery", {"spec": spec, "move": "501.0"})[1])["known"])
        self.assertFalse(json.loads(self.ask("POST", "/api/sounds", {"spec": spec, "move": "501.0"})[1])["known"])
        self.assertFalse(json.loads(self.ask("POST", "/api/screen", {"spec": spec, "move": "501.0"})[1])["known"])
        self.assertEqual(self.ask("POST", "/api/enemies", {"spec": spec, "move": "504.0", "enemy": 10, "many": True})[0], 200)
        self.assertEqual(self.ask("POST", "/api/enemy", {"enemy": 10})[0], 200)
        self.assertEqual(self.ask("POST", "/api/enemy", {"enemy": "x"})[0], 400)
        self.assertEqual(json.loads(self.ask("POST", "/api/voice", {"base": 1011, "voice": "own"})[1])["id"], 33)
        self.assertEqual(len(json.loads(self.ask("GET", "/api/voices")[1])), 2)
        self.assertEqual(self.ask("GET", "/api/sound?kind=se&id=5&lang=jp"), (200, "\0\0\ufffd?OggS made up"))
        status, text = self.ask("GET", "/api/image?id=12000&kind=portrait")
        self.assertEqual((status, "missing" in text), (400, True))
        self.assertEqual(self.ask("POST", "/api/remove", {"id": 12000})[0], 200)
        again = App(self.config)
        again.open_saved()
        self.assertEqual(again.game.folder, self.folder)

    def test_outsiders_are_refused(self):
        self.assertEqual(self.ask("GET", "/api/state", X_D7CC_Token="wrong")[0], 403)
        self.assertEqual(self.ask("POST", "/api/remove", {"id": 1}, X_D7CC_Token="")[0], 403)
        status, page = self.ask("GET", "/", Host="evil.example:%d" % self.port)
        self.assertEqual(status, 403)
        self.assertNotIn(self.app.token, page)

    def test_bad_requests(self):
        self.assertEqual(self.ask("GET", "/../game.py")[0], 404)
        self.assertEqual(self.ask("POST", "/api/save", "[1]")[0], 400)
        self.assertEqual(self.ask("POST", "/api/save", "nope")[0], 400)
        self.assertEqual(self.ask("GET", "/api/template?base=x")[0], 400)
        self.assertEqual(self.ask("GET", "/api/image?id=1")[0], 400)
        self.assertEqual(self.ask("GET", "/look.js")[0], 200)
        self.assertEqual(self.ask("GET", "/sound.js")[0], 200)
        self.assertEqual(self.ask("GET", "/api/sound?kind=se&id=x&lang=jp")[0], 400)
        self.assertIn(self.app.token, self.ask("GET", "/")[1])


del Case  # so its tests are not collected twice
