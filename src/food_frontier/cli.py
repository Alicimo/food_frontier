import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .download import download

RAW = Path("data/raw")
DIST = Path("dist")


def main():
    parser = argparse.ArgumentParser(description="Explore foods reported for sale in Austria")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("download", help="Cache the latest Open Food Facts Parquet snapshot")
    commands.add_parser("build", help="Build SQLite, CSV and the static site offline")
    serve = commands.add_parser("serve", help="Preview the generated site locally")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "download":
        download(RAW)
    elif args.command == "build":
        from .build import build

        if not (RAW / "food.parquet").is_file():
            parser.error("Missing data/raw/food.parquet. Run food-frontier download first.")
        build(RAW, DIST)
    else:
        if not (DIST / "index.html").is_file():
            parser.error("Missing site. Run food-frontier build first.")
        handler = partial(SimpleHTTPRequestHandler, directory=str(DIST))
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
            print(f"Serving http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
