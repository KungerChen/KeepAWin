"""Start the journal only on the local machine."""
import argparse
from pathlib import Path
import threading
import time
import urllib.request
import webbrowser
import secrets
import json

import uvicorn

from .app import create_app
from .service import ROOT


def main():
    parser=argparse.ArgumentParser(prog="python -m keepawin")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--demo",action="store_true")
    parser.add_argument("--no-open",action="store_true")
    parser.add_argument("--tour",action="store_true",help="Open an isolated multi-year sample archive")
    parser.add_argument("--mobile-origin",help="Explicit private HTTPS origin for an existing trusted proxy")
    parser.add_argument("--mobile-port",type=int,default=8791)
    parser.add_argument("--port",type=int)
    args=parser.parse_args()
    args.demo = args.demo or args.tour
    port=args.port or (8792 if args.tour else 8790 if args.demo else 8789)
    if not 1024<=port<=65535:
        parser.error("Invalid port")
    if not (ROOT/"web/dist/index.html").is_file():
        parser.error("Build the frontend with npm run build in web/ first.")
    app=create_app(args.data_dir,port=port,demo=args.demo,tour=args.tour,
                   mobile_port=args.mobile_port,mobile_origin=args.mobile_origin)
    address=f"http://127.0.0.1:{port}"
    print(f"KeepAWin · {'Demo' if args.demo else 'Local'}   {address}",flush=True)
    if not args.no_open:
        def launch():
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(100):
                try:
                    with opener.open(address+"/api/session",timeout=1) as result:
                        payload=json.load(result)
                        if payload.get("demo") is args.demo and secrets.compare_digest(payload.get("token",""),app.state.token):
                            webbrowser.open(address)
                            return
                except (OSError,ValueError):
                    pass
                time.sleep(.15)
        threading.Thread(target=launch,daemon=True).start()
    uvicorn.run(app,host="127.0.0.1",port=port,access_log=False,proxy_headers=False,log_level="warning")


if __name__=="__main__":
    main()
