import argparse
import os
import sys
import webbrowser
from pathlib import Path

from .game import CreatorError
from .server import App, make_server


def config_path():
    root = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(root) / "D7CharCreator" / "config.json"


def main():
    parser = argparse.ArgumentParser(prog="d7cc", description="Disgaea 7 Character Creator")
    parser.add_argument("--game", help="folder with Disgaea7.exe")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    app = App(config_path())
    if args.game:
        try:
            app.open(args.game)
        except CreatorError as error:
            sys.exit(str(error))
    else:
        app.open_saved()
    server = make_server(app, args.port)
    url = "http://127.0.0.1:%d/" % server.server_address[1]
    print("Disgaea 7 Character Creator is running at %s" % url)
    print("Keep this window open while you use it. Close it when you are done.", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
