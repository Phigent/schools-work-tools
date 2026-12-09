from __future__ import annotations

import os
from http.server import ThreadingHTTPServer

from .api import APIHandler
from .storage import init_storage


def main() -> None:
    init_storage()
    host = os.environ.get("BATCH_HOST", "127.0.0.1")
    port = int(os.environ.get("BATCH_PORT", "8765"))
    server = ThreadingHTTPServer((host, port), APIHandler)
    print(f"Batch grading workbench running at http://{host}:{port}")
    print("Demo tokens: admin-token / teacher-token / viewer-token")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
