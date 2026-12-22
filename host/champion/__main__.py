"""Run locally; a token is mandatory before exposing the service to LAN."""
import argparse
import os
import uvicorn

def main():
    parser = argparse.ArgumentParser(description="Champion Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.host not in ("127.0.0.1", "::1", "localhost") and len(os.getenv("CHAMPION_TOKEN","")) < 24:
        parser.error("LAN requires CHAMPION_TOKEN of at least 24 characters. Generate one with python -c \"import secrets; print(secrets.token_urlsafe(32))\"")
    from .server import create_app
    uvicorn.run(create_app(), host=args.host, port=args.port, access_log=False, ws_max_size=65536)

if __name__ == "__main__":
    main()
