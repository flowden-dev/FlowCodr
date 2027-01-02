"""A small server that answers like the ones of GitHub and others, for tests of wire.py."""

import base64
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OID = "a" * 40
OTHER = "b" * 40
USER, WORD = "ada", "open" + "-sesame"


def packet(text: str) -> bytes:
    data = text.encode()
    return f"{len(data) + 4:04x}".encode() + data


class GitServer:
    """`refs` are its branches and tags. The switches make it behave like different servers."""

    def __init__(self):
        self.refs = {"refs/heads/main": OID, "refs/heads/side": OTHER, "refs/tags/v1": OID}
        # paths that need a sign-in
        self.private: set[str] = set()
        self.modern = True
        self.moved: dict[str, str] = {}
        self.status = 0
        self.kind = "application/x-git-upload-pack-advertisement"
        self.close_after = 0
        self.garbage = b""
        # (method, path, whether it came with a sign-in)
        self.asked: list[tuple[str, str, bool]] = []
        self.connections = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                super().setup()
                outer.connections += 1
                self.served = 0

            def log_message(self, *args):
                pass

            def answer(self, status, body=b"", **headers):
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name.replace("_", "-"), value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.served += 1
                if outer.close_after and self.served >= outer.close_after:
                    # without a word, as servers do after a while
                    self.close_connection = True

            def allowed(self, path) -> bool:
                wanted = base64.b64encode(f"{USER}:{WORD}".encode()).decode()
                return self.headers.get("Authorization") == f"Basic {wanted}"

            def handle_any(self, method):
                path, _, query = self.path.partition("?")
                outer.asked.append((method, self.path, "Authorization" in self.headers))
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size)
                place = path.removesuffix("/info/refs").removesuffix("/git-upload-pack")
                if outer.status:
                    return self.answer(outer.status)
                if place in outer.moved:
                    target = path.replace(place, outer.moved[place], 1)
                    return self.answer(301, Location=f"{target}?{query}" if query else target)
                if place in outer.private and not self.allowed(place):
                    return self.answer(401, WWW_Authenticate='Basic realm="Git"')
                if outer.garbage:
                    return self.answer(200, outer.garbage, Content_Type=outer.kind)
                if method == "POST":
                    return self.answer(200, outer.listing(body))
                return self.answer(200, outer.announcement(), Content_Type=outer.kind)

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def announcement(self) -> bytes:
        begin = packet("# service=git-upload-pack\n") + b"0000"
        if self.modern:
            return begin + packet("version 2\n") + packet("ls-refs=unborn\n") + b"0000"
        rows = [f"{oid} {name}" for name, oid in self.refs.items()]
        rows[0] += "\0multi_ack side-band-64k"
        # an annotated tag has a second line for its commit
        rows.append(f"{OID} refs/tags/v1^{{}}")
        return begin + b"".join(packet(f"{row}\n") for row in rows) + b"0000"

    def listing(self, body: bytes) -> bytes:
        wanted = [
            line.split(b"ref-prefix ")[1] for line in body.split(b"\n") if b"ref-prefix" in line
        ]
        found = [(n, o) for n, o in self.refs.items() if n.encode().startswith(tuple(wanted))]
        return b"".join(packet(f"{oid} {name}\n") for name, oid in found) + b"0000"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
