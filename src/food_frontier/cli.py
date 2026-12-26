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
    update = commands.add_parser("refresh", help="Apply daily changes or refresh the full database")
    update.add_argument("--previous", type=Path, default=DIST / "food.sqlite")
    update.add_argument("--full", action="store_true", help="Force a new Parquet snapshot")
    update.add_argument("--parent-run", help="Actions run supplying the previous database")
    site = commands.add_parser("site", help="Assemble the current site from processed data")
    site.add_argument(
        "snapshot", type=Path, help="Directory with food.sqlite, products.csv and products.js"
    )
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
    elif args.command == "refresh":
        from .refresh import refresh

        refresh(RAW, DIST, args.previous, full=args.full, parent_run=args.parent_run)
    elif args.command == "site":
        from .build import assemble

        assemble(args.snapshot, DIST)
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
