"""Local web server for the page. Only this computer can reach it."""
import base64
import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import game as g
from .archive import AssetError

WEB = Path(__file__).parent / "web"
STATIC = {"/app.js": "text/javascript", "/look.js": "text/javascript", "/sound.js": "text/javascript", "/import.js": "text/javascript", "/paint.js": "text/javascript",
          "/style.css": "text/css"}
MAX_BODY = 192 << 20  # room for pictures, painted textures and models


class App:
    def __init__(self, config_path=None):
        self.token = secrets.token_urlsafe(24)
        self.config_path = config_path
        self.game = None

    def open(self, folder):
        self.game = g.Game(folder)
        if self.config_path:
            try:
                g.write_atomic(self.config_path, g.json_bytes({"game": str(self.game.folder)}))
            except OSError:
                pass  # only a convenience for the next start

    def open_saved(self):
        """Open the folder used last time, else the only one we can find."""
        try:
            folder = json.loads(self.config_path.read_text("utf-8"))["game"]
            return self.open(folder)
        except (g.CreatorError, OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        found = g.find_games()
        if len(found) == 1:
            try:
                self.open(found[0])
            except (g.CreatorError, OSError):
                pass

    def need(self):
        if not self.game:
            raise g.CreatorError("Choose the game folder first.")
        return self.game

    # GET
    def get(self, path, query):
        if path == "/api/state":
            if not self.game:
                return {"game": None, "found": [str(p) for p in g.find_games()]}
            return {"game": str(self.game.folder), "characters": self.game.characters()}
        if path == "/api/data":
            game = self.need()
            return {"bases": game.bases(), "evilities": game.evilities(), "acts": game.acts(),
                    "lists": {k: {"label": v[0], "names": v[1]} for k, v in g.LISTS.items()},
                    "numbers": {k: v[0] for k, v in g.NUMBERS.items()},
                    "maxEvilities": g.MAX_EVILITIES, "maxActs": g.MAX_ACTS}
        if path == "/api/template":
            try:
                base = int(query["base"][0])
            except (KeyError, ValueError):
                raise g.CreatorError("Choose a base character.") from None
            return self.need().template(base)
        if path == "/api/image":
            try:
                ident, kind = int(query["id"][0]), query["kind"][0]
            except (KeyError, ValueError):
                raise g.CreatorError("There is no such picture.") from None
            return {"data": base64.b64encode(self.need().image(ident, kind)).decode("ascii")}
        if path == "/api/paints":
            try:
                return self.need().paints(int(query["id"][0]))
            except (KeyError, ValueError):
                raise g.CreatorError("That character no longer exists.") from None
        if path == "/api/imports":
            return self.need().imports()
        if path == "/api/treasures":
            return self.need().treasure_list()
        if path == "/api/voices":
            return self.need().voice_list()
        if path == "/api/sound":
            try:
                kind, ident, lang = query["kind"][0], int(query["id"][0]), query["lang"][0]
            except (KeyError, ValueError):
                raise g.CreatorError("There is no such sound.") from None
            return self.need().sound(kind, ident, lang)
        return None

    # POST
    def post(self, path, body):
        if path == "/api/open":
            self.open(body.get("folder", ""))
            return {}
        if path == "/api/reload":
            self.open(self.need().folder)
            return {}
        if path == "/api/save":
            return self.need().save(body.get("spec"), body.get("id"), body.get("images"), body.get("paints"))
        if path == "/api/texture":
            return self.need().texture(body.get("spec"), body.get("name"))
        if path == "/api/preview":
            return self.need().preview(body.get("spec"))
        if path == "/api/import_read":
            return self.need().import_read(body.get("files"), body.get("model"))
        if path == "/api/import_save":
            return self.need().import_save(body.get("key"), body.get("name"), body.get("sets"))
        if path == "/api/import_change":
            return self.need().import_change(body.get("id"), body.get("name"), body.get("map"), body.get("facing"))
        if path == "/api/import_remove":
            return self.need().import_remove(body.get("id"))
        if path == "/api/skills":
            return self.need().skills(body.get("spec"), body.get("skills"))
        if path == "/api/move":
            return self.need().move(body.get("spec"), body.get("move"))
        if path == "/api/effects":
            return self.need().effects(body.get("spec"), body.get("move"))
        if path == "/api/scenery":
            return self.need().scenery(body.get("spec"), body.get("move"))
        if path == "/api/sounds":
            return self.need().heard(body.get("spec"), body.get("move"), body.get("enemy"), body.get("many") is True)
        if path == "/api/screen":
            return self.need().screen(body.get("spec"), body.get("move"))
        if path == "/api/enemies":
            return self.need().enemies(body.get("spec"), body.get("move"), body.get("enemy"), body.get("many") is True)
        if path == "/api/enemy":
            return self.need().enemy(body.get("enemy"))
        if path == "/api/voice":
            return self.need().voice(body.get("base"), body.get("voice"))
        if path == "/api/remove":
            self.need().remove(body.get("id"))
            return {}
        return None


def make_server(app, port=0):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, data, kind="application/json"):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", kind + ("" if kind.endswith("stream") else "; charset=utf-8"))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(data)

        def allowed(self, api):
            # The Host check stops other websites from reaching us through DNS tricks,
            # the token stops them from sending requests blindly.
            port = self.server.server_address[1]
            if self.headers.get("Host") not in ("127.0.0.1:%d" % port, "localhost:%d" % port):
                return False
            given = self.headers.get("X-D7CC-Token", "").encode("utf-8", "replace")
            return not api or secrets.compare_digest(given, app.token.encode())

        def run(self, work):
            try:
                result = work()
            except (g.CreatorError, AssetError) as error:
                return self.reply(400, {"error": str(error)})
            except PermissionError as error:
                return self.reply(500, {"error": "Windows did not allow writing %s. Close the game, or run "
                                                 "this tool as administrator." % (error.filename2 or error.filename)})
            except OSError as error:
                return self.reply(500, {"error": "File problem: %s" % error})
            if result is None:
                return self.reply(404, {"error": "Not found."})
            self.reply(200, result, "application/octet-stream" if isinstance(result, bytes) else "application/json")

        def do_GET(self):
            url = urlsplit(self.path)
            api = url.path.startswith("/api/")
            if not self.allowed(api):
                return self.reply(403, {"error": "Not allowed. Reload the page."})
            if url.path == "/":
                page = (WEB / "index.html").read_text("utf-8").replace("{{token}}", app.token)
                return self.reply(200, page.encode("utf-8"), "text/html")
            if url.path in STATIC:
                return self.reply(200, (WEB / url.path[1:]).read_bytes(), STATIC[url.path])
            self.run(lambda: app.get(url.path, parse_qs(url.query)))

        def do_POST(self):
            if not self.allowed(True):
                self.close_connection = True
                return self.reply(403, {"error": "Not allowed. Reload the page."})
            try:
                size = int(self.headers.get("Content-Length", ""))
                if not 0 <= size <= MAX_BODY:
                    raise ValueError
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                self.close_connection = True
                return self.reply(400, {"error": "The request could not be read."})
            self.run(lambda: app.post(self.path, body))

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
