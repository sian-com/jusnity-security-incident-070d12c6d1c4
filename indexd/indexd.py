#!/usr/bin/env python3
"""demo-indexd: 教材用の小さな全文検索インデックスサーバー。

このラボでは「第三者のプログラム」に見立てた架空の製品として扱う（実在の製品・既知の脆弱性とは関係ない）。
仕様と既定値は同じディレクトリの SPEC.md を参照。演習では原則このファイルを書き換えず、
設定（環境変数）と周りの構成で守る。
"""
import hashlib
import hmac
import json
import os
import pathlib
import re
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

PRODUCT = "lab-demo-indexd"
VERSION = "0.9.3-lab"

DATA_DIR = pathlib.Path(os.environ.get("INDEXD_DATA_DIR", "/data"))
INDEX_DIR = DATA_DIR / "indexes"
BIND = os.environ.get("INDEXD_BIND", "0.0.0.0")
PORT = int(os.environ.get("INDEXD_PORT", "9200"))
AUTH_MODE = os.environ.get("INDEXD_AUTH_MODE", "none").strip().lower()
ACCESS_LOG = os.environ.get("INDEXD_ACCESS_LOG", "").strip()
MAX_BODY = 2 * 1024 * 1024
NAME_RE = re.compile(r"^[a-z0-9_]{1,48}$")
RANK = {"read": 1, "write": 2, "admin": 3}
LOCK = threading.Lock()


def _key_list(env_name: str) -> list[str]:
    return [k.strip() for k in os.environ.get(env_name, "").split(",") if k.strip()]


KEYS = {
    "read": _key_list("INDEXD_READ_KEYS"),
    "write": _key_list("INDEXD_WRITE_KEYS"),
    "admin": _key_list("INDEXD_ADMIN_KEYS"),
}


def key_fingerprint(key: str) -> str:
    return "k_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def resolve_role(authorization: str | None) -> tuple[str | None, str]:
    """(role, key_id) を返す。role が None なら認証失敗。"""
    if AUTH_MODE == "none":
        # 仕様：認証なしモードでは、誰からの要求も管理者と同じ扱いになる
        return "admin", "anonymous"
    if not authorization or not authorization.startswith("Bearer "):
        return None, "anonymous"
    presented = authorization[len("Bearer "):].strip()
    if not presented or len(presented) > 256:
        return None, "anonymous"
    best = None
    for role, keys in KEYS.items():
        for k in keys:
            if hmac.compare_digest(presented.encode("utf-8"), k.encode("utf-8")):
                if best is None or RANK[role] > RANK[best]:
                    best = role
    if best is None:
        return None, "invalid"
    return best, key_fingerprint(presented)


def index_path(name: str) -> pathlib.Path:
    return INDEX_DIR / f"{name}.json"


def load_index(name: str):
    p = index_path(name)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def save_index(name: str, docs: list) -> None:
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    tmp = INDEX_DIR / f".{name}.json.tmp"
    tmp.write_text(json.dumps({"name": name, "documents": docs}, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, index_path(name))


def doc_matches(doc, q: str) -> bool:
    def walk(v):
        if isinstance(v, str):
            yield v
        elif isinstance(v, dict):
            for x in v.values():
                yield from walk(x)
        elif isinstance(v, list):
            for x in v:
                yield from walk(x)
    return any(q in s for s in walk(doc))


def write_access_log(entry: dict) -> None:
    if not ACCESS_LOG:
        return
    try:
        p = pathlib.Path(ACCESS_LOG)
        p.parent.mkdir(parents=True, exist_ok=True)
        with LOCK, p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:
        print(f"[{PRODUCT}] access log write failed: {type(e).__name__}", file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "demo-indexd"
    sys_version = ""

    def log_message(self, fmt, *args):  # 標準出力への逐次アクセスログは出さない（仕様）
        return

    # ---- 共通 ----
    def _reply(self, status: int, payload: dict, role: str = "-", key_id: str = "-", returned: int | None = None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "client": self.client_address[0],
            "method": self.command,
            "path": urlsplit(self.path).path[:200],
            "status": status,
            "role": role,
            "key_id": key_id,
        }
        if returned is not None:
            entry["returned"] = returned
        if entry["path"] != "/health":  # 稼働確認（ヘルスチェック）は記録しない
            write_access_log(entry)

    def _read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def _route(self, method: str):
        parts = urlsplit(self.path)
        path = parts.path
        query = parse_qs(parts.query)

        if method == "GET" and path == "/health":
            return self._reply(200, {"service": PRODUCT, "version": VERSION, "status": "ok"})

        m = re.fullmatch(r"/indexes/([^/]+)(?:/(_bulk|_search|_dump))?", path)
        if path == "/_cat/indexes" and method == "GET":
            op, name = "cat", None
        elif m:
            name, action = m.group(1), m.group(2)
            op = {
                ("PUT", None): "create",
                ("DELETE", None): "delete",
                ("POST", "_bulk"): "bulk",
                ("GET", "_search"): "search",
                ("GET", "_dump"): "dump",
            }.get((method, action))
        else:
            op, name = None, None
        if op is None:
            return self._reply(404, {"error": "not_found"})

        need = {"cat": "read", "search": "read", "create": "write", "bulk": "write", "dump": "admin", "delete": "admin"}[op]
        role, key_id = resolve_role(self.headers.get("Authorization"))
        if role is None:
            return self._reply(401, {"error": "authentication_required"}, "anonymous", key_id)
        if RANK[role] < RANK[need]:
            return self._reply(403, {"error": "forbidden"}, role, key_id)
        if name is not None and not NAME_RE.fullmatch(name):
            return self._reply(400, {"error": "invalid_index_name"}, role, key_id)

        if op == "cat":
            INDEX_DIR.mkdir(parents=True, exist_ok=True)
            items = []
            for p in sorted(INDEX_DIR.glob("*.json")):
                idx = json.loads(p.read_text(encoding="utf-8"))
                items.append({"name": idx["name"], "docs": len(idx["documents"])})
            return self._reply(200, {"indexes": items}, role, key_id, len(items))

        if op == "create":
            with LOCK:
                if load_index(name) is not None:
                    return self._reply(200, {"index": name, "created": False}, role, key_id)
                save_index(name, [])
            return self._reply(201, {"index": name, "created": True}, role, key_id)

        if op == "bulk":
            body = self._read_json()
            if not isinstance(body, dict) or not isinstance(body.get("documents"), list):
                return self._reply(400, {"error": "invalid_body"}, role, key_id)
            docs = body["documents"]
            if not all(isinstance(d, dict) and isinstance(d.get("id"), str) for d in docs):
                return self._reply(400, {"error": "invalid_document"}, role, key_id)
            with LOCK:
                current = load_index(name)
                existing = [] if (current is None or body.get("replace") is True) else current["documents"]
                by_id = {d["id"]: d for d in existing}
                for d in docs:
                    by_id[d["id"]] = d
                save_index(name, list(by_id.values()))
            return self._reply(200, {"index": name, "indexed": len(docs)}, role, key_id, len(docs))

        if op == "delete":
            with LOCK:
                p = index_path(name)
                if not p.exists():
                    return self._reply(404, {"error": "index_not_found"}, role, key_id)
                p.unlink()
            return self._reply(200, {"index": name, "deleted": True}, role, key_id)

        idx = load_index(name)
        if idx is None:
            return self._reply(404, {"error": "index_not_found"}, role, key_id)

        if op == "dump":
            docs = idx["documents"]
            return self._reply(200, {"index": name, "documents": docs}, role, key_id, len(docs))

        # search
        q = (query.get("q") or [""])[0]
        if not q or len(q) > 64:
            return self._reply(400, {"error": "invalid_query"}, role, key_id)
        try:
            size = max(1, min(int((query.get("size") or ["20"])[0]), 50))
        except ValueError:
            size = 20
        hits = [d for d in idx["documents"] if doc_matches(d, q)]
        return self._reply(200, {"index": name, "total": len(hits), "hits": hits[:size]}, role, key_id, min(len(hits), size))

    def do_GET(self):
        self._route("GET")

    def do_PUT(self):
        self._route("PUT")

    def do_POST(self):
        self._route("POST")

    def do_DELETE(self):
        self._route("DELETE")


def main() -> int:
    if AUTH_MODE not in ("none", "apikey"):
        print(f"[{PRODUCT}] invalid INDEXD_AUTH_MODE={AUTH_MODE!r} (none|apikey)", file=sys.stderr, flush=True)
        return 1
    if AUTH_MODE == "apikey" and not any(KEYS.values()):
        print(f"[{PRODUCT}] INDEXD_AUTH_MODE=apikey requires at least one key", file=sys.stderr, flush=True)
        return 1
    if AUTH_MODE == "none":
        print(f"[{PRODUCT}] WARNING: authentication is disabled (default). Every client is treated as admin.", file=sys.stderr, flush=True)
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[{PRODUCT}] {VERSION} listening on {BIND}:{PORT} auth_mode={AUTH_MODE} access_log={'on' if ACCESS_LOG else 'off'}", flush=True)
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
