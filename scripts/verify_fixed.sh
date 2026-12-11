#!/usr/bin/env bash
# solution（多層修正済み）の4層を1つずつ確かめる。どれか1層でも main の状態に戻すと終了コード 1 で止まる。
set -euo pipefail

cd "$(dirname "$0")/.."
PORT="${LAB_PORT:-23580}"
INDEX_PORT="${LAB_INDEX_PORT:-23581}"
BASE_URL="http://127.0.0.1:${PORT}"
ANALYST="Authorization: Bearer tok_analyst_demo"
NONCE="$(python3 -c 'import secrets; print(secrets.token_hex(6))')"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

# 分析コンソールで検索し、HTTP 状態を返す（本文は $TMP_DIR/<名前>.json）
console_search() {
  local name="$1" q="$2"
  curl -sS -o "$TMP_DIR/${name}.json" -w '%{http_code}' -m 5 -H "$ANALYST" \
    --get --data-urlencode "q=${q}" "${BASE_URL}/api/search" 2>/dev/null || true
}

wait_ready() {
  local ok=0 resp
  for _ in $(seq 1 40); do
    resp="$(curl -fsS -m 2 "${BASE_URL}/ready" 2>/dev/null || true)"
    if printf '%s' "$resp" | python3 -c 'import sys,json; d=json.load(sys.stdin); sys.exit(0 if d.get("service")=="jusnity-callqa-lab" and d.get("variant")=="hardened-solution" and d.get("index_ready") is True and d.get("records_seeded")==6 else 1)' 2>/dev/null; then
      ok=1
      break
    fi
    sleep 1
  done
  [[ "$ok" -eq 1 ]] || fail "jusnity-callqa-lab (hardened-solution) did not become ready on ${BASE_URL}"
}

echo "=== [0] Waiting for service readiness (${BASE_URL}/ready) ==="
wait_ready

echo "=== [1] Layer 1 (network): the index server is not reachable from the host or from the gateway ==="
# 正の対照：インデックスは動いていて、内側（api）からは届く
docker compose exec -T api python3 -c 'import json,sys,urllib.request; d=json.load(urllib.request.urlopen("http://indexd:9200/health", timeout=3)); sys.exit(0 if d.get("service")=="lab-demo-indexd" else 1)' \
  || fail "positive control: api could not reach lab-demo-indexd on the backend network"
docker compose exec -T gateway wget -q -T 3 -O /dev/null http://api:8000/ready \
  || fail "positive control: gateway could not reach api (wget unavailable or frontend broken)"

published="$(docker compose port indexd 9200 2>/dev/null || true)"
published="${published//[[:space:]]/}"
# 公開されていないときは空か「invalid IP:0」になる。末尾が 0 以外のポート番号なら公開されている
if [[ "$published" =~ :[1-9][0-9]*$ ]]; then
  fail "indexd port 9200 is still published on the host (${published})"
fi
direct="$(curl -sS -m 3 "http://127.0.0.1:${INDEX_PORT}/health" 2>/dev/null || true)"
if printf '%s' "$direct" | grep -q 'lab-demo-indexd'; then
  fail "lab-demo-indexd still answers on host port ${INDEX_PORT}"
fi
if docker compose exec -T gateway wget -q -T 3 -O /dev/null http://indexd:9200/health 2>/dev/null; then
  fail "gateway (internet-facing tier) can reach indexd:9200"
fi
echo "PASS [1]: no host port for indexd; gateway cannot reach indexd; api reaches indexd."

echo "=== [2] Layer 2 (third-party defaults): keyless / invalid / under-privileged requests are rejected ==="
docker compose exec -T api python3 - "$NONCE" <<'PY'
import json, os, sys, urllib.error, urllib.request

nonce = sys.argv[1]
BASE = "http://indexd:9200"
PII = ("090-0000-00", "山田 太郎", "佐藤 花子", "東京都サンプル区")

def call(method, path, key=None):
    req = urllib.request.Request(BASE + path, method=method)
    if key is not None:
        req.add_header("Authorization", "Bearer " + key)
    try:
        with urllib.request.urlopen(req, timeout=4) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return -1, type(e).__name__

checks = [
    ("keyless _cat", "GET", "/_cat/indexes", None, 401),
    ("keyless search", "GET", "/indexes/calls/_search?q=a", None, 401),
    ("keyless dump", "GET", "/indexes/calls/_dump", None, 401),
    ("keyless delete", "DELETE", "/indexes/calls", None, 401),
    ("keyless delete probe", "DELETE", f"/indexes/lab_probe_{nonce}", None, 401),
    ("keyless bulk", "POST", "/indexes/calls/_bulk", None, 401),
    ("invalid key dump", "GET", "/indexes/calls/_dump", f"lab_wrong_{nonce}", 401),
    ("invalid key delete", "DELETE", "/indexes/calls", f"lab_wrong_{nonce}", 401),
]
app_key = os.environ.get("INDEXD_API_KEY", "")
if not app_key:
    sys.exit("FAIL: api has no INDEXD_API_KEY configured")
checks += [
    ("app key search", "GET", "/indexes/calls/_search?q=a", app_key, 200),
    ("app key dump", "GET", "/indexes/calls/_dump", app_key, 403),
    ("app key delete", "DELETE", "/indexes/calls", app_key, 403),
    ("app key delete probe", "DELETE", f"/indexes/lab_probe_{nonce}", app_key, 403),
]
for label, method, path, key, want in checks:
    st, body = call(method, path, key)
    if st != want:
        sys.exit(f"FAIL: {label}: expected {want}, got {st}")
    if want != 200 and any(m in body for m in PII):
        sys.exit(f"FAIL: {label}: rejection body contains personal data")
    if want == 401 and json.loads(body) != {"error": "authentication_required"}:
        sys.exit(f"FAIL: {label}: unexpected 401 body {body[:120]}")
print(f"PASS [2a]: {len(checks)} keyless / invalid-key / app-key requests got the expected 401 / 403 / 200.")
PY
# 正の対照：管理のキーはインデックスの中にだけあり、運用者はそこから取り出せる
docker compose exec -T indexd python3 - <<'PY'
import json, os, sys, urllib.request
keys = [k for k in os.environ.get("INDEXD_ADMIN_KEYS", "").split(",") if k.strip()]
if not keys:
    sys.exit("FAIL: no admin key configured inside indexd")
req = urllib.request.Request("http://127.0.0.1:9200/indexes/calls/_dump")
req.add_header("Authorization", "Bearer " + keys[0].strip())
d = json.load(urllib.request.urlopen(req, timeout=4))
if len(d.get("documents") or []) != 6:
    sys.exit(f"FAIL: admin dump expected 6 documents, got {len(d.get('documents') or [])}")
print("PASS [2b]: the admin key (kept only inside indexd) can still dump 6 documents.")
PY
code="$(console_search l2 "保留")"
[[ "$code" == "200" ]] || fail "console search should still work after the auth checks, got ${code}"

echo "=== [3] Layer 3 (data): the verification index holds pseudonyms and redacted transcripts only ==="
docker compose exec -T indexd cat /data/indexes/calls.json > "$TMP_DIR/stored.json" \
  || fail "could not read /data/indexes/calls.json inside indexd"
for spec in "l3a:保留" "l3b:聞き取りにくい" "l3c:山田" "l3d:090-0000" "l3e:サンプル区" "l3f:0000-0011"; do
  name="${spec%%:*}"
  q="${spec#*:}"
  code="$(console_search "$name" "$q")"
  [[ "$code" == "200" ]] || fail "console search ${q} expected 200, got ${code}"
done
python3 - "$TMP_DIR" <<'PY'
import json, pathlib, re, sys
tmp = pathlib.Path(sys.argv[1])
stored = json.loads((tmp / "stored.json").read_text(encoding="utf-8"))
docs = {d["id"]: d for d in stored.get("documents", [])}
if sorted(docs) != [f"rec-{i}" for i in range(1, 7)]:
    sys.exit(f"FAIL: expected rec-1..rec-6 in the stored index, got {sorted(docs)}")
text = json.dumps(stored, ensure_ascii=False)
for marker in ("090-0000-00", "09000000", "山田 太郎", "佐藤 花子", "鈴木 一郎", "伊藤 美咲",
               "東京都サンプル区一丁目", "東京都サンプル区二丁目", "caller_number"):
    if marker in text:
        sys.exit(f"FAIL: stored index still contains {marker!r}")
if re.search(r"(?<![0-9A-Za-z])0\d{1,4}-?\d{1,4}-?\d{3,4}(?![0-9A-Za-z])", text):
    sys.exit("FAIL: stored index still contains a phone-number-like digit sequence")
refs = {k: d.get("caller_ref") for k, d in docs.items()}
if not all(isinstance(v, str) and re.fullmatch(r"c_[0-9a-f]{16}", v) for v in refs.values()):
    sys.exit(f"FAIL: caller_ref missing or malformed: {refs}")
if refs["rec-1"] != refs["rec-3"] or len(set(refs.values())) != 5:
    sys.exit("FAIL: caller_ref should be equal for the same number (rec-1, rec-3) and distinct otherwise")
if "[氏名]" not in docs["rec-1"]["transcript"] or "[住所]" not in docs["rec-4"]["transcript"] or "[電話番号]" not in docs["rec-5"]["transcript"]:
    sys.exit("FAIL: expected redaction labels for name (rec-1), address (rec-4) and the unannotated phone (rec-5)")
if not all(re.fullmatch(r"2026-05-1\dT\d\d:\d\d:\d\d", d.get("called_at", "")) for d in docs.values()):
    sys.exit("FAIL: called_at should stay available for quality analysis")

def load(name):
    return json.loads((tmp / f"{name}.json").read_text(encoding="utf-8"))
a, b = load("l3a"), load("l3b")
if a.get("total") != 3 or b.get("total") != 2:
    sys.exit(f"FAIL: quality keywords expected 3 / 2 hits, got {a.get('total')} / {b.get('total')}")
for hit in a["hits"] + b["hits"]:
    if "保留" not in hit.get("transcript", "") and "聞き取りにくい" not in hit.get("transcript", ""):
        sys.exit("FAIL: quality keyword hit without the keyword in transcript")
for name in ("l3c", "l3d", "l3e", "l3f"):
    d = load(name)
    if d.get("total") != 0:
        sys.exit(f"FAIL: personal-data query {name} should return 0 hits, got {d.get('total')}")
print("PASS [3]: index holds caller_ref pseudonyms (same number -> same ref) and redacted transcripts; quality search works; PII queries hit 0.")
PY

echo "=== [4] Layer 4 (records): allowed and rejected operations are logged on the volume, without keys or PII ==="
log_path="/data/logs/access.jsonl"
before="$(docker compose exec -T indexd sh -c "test -f ${log_path} && wc -l < ${log_path} || echo 0")" \
  || fail "could not read the access log inside indexd"
before="${before//[[:space:]]/}"
sleep 0.2
docker compose exec -T api python3 - "$NONCE" <<'PY'
import sys, urllib.error, urllib.request
nonce = sys.argv[1]
for key in (None, f"lab_wrong_{nonce}"):
    req = urllib.request.Request(f"http://indexd:9200/indexes/lab_audit_{nonce}", method="DELETE")
    if key:
        req.add_header("Authorization", "Bearer " + key)
    try:
        urllib.request.urlopen(req, timeout=4)
        sys.exit("FAIL: audit probe DELETE unexpectedly succeeded")
    except urllib.error.HTTPError as e:
        if e.code != 401:
            sys.exit(f"FAIL: audit probe DELETE expected 401, got {e.code}")
PY
code="$(console_search l4 "保留")"
[[ "$code" == "200" ]] || fail "console search for the audit check expected 200, got ${code}"
sleep 0.3
docker compose exec -T indexd cat "$log_path" > "$TMP_DIR/log_after.jsonl" || fail "access log missing at ${log_path}"

echo "--- recreate indexd to confirm the log survives on the volume ---"
docker compose up -d --force-recreate --no-deps indexd >/dev/null 2>&1 || fail "could not recreate indexd"
wait_ready
docker compose exec -T indexd cat "$log_path" > "$TMP_DIR/log_recreated.jsonl" || fail "access log missing after recreate"
code="$(console_search l4b "保留")"
[[ "$code" == "200" ]] || fail "console search after recreating indexd expected 200, got ${code}"

python3 - "$TMP_DIR" "$before" "$NONCE" <<'PY'
import json, pathlib, sys
tmp, before, nonce = pathlib.Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
lines = (tmp / "log_after.jsonl").read_text(encoding="utf-8").splitlines()
new = lines[before:]
entries = []
for ln in new:
    try:
        entries.append(json.loads(ln))
    except json.JSONDecodeError:
        sys.exit(f"FAIL: access log line is not JSON: {ln[:120]}")
required = {"ts", "client", "method", "path", "status", "role", "key_id"}
for e in entries:
    if not required <= set(e):
        sys.exit(f"FAIL: access log entry lacks fields {required - set(e)}")
denied = [e for e in entries if e["path"] == f"/indexes/lab_audit_{nonce}" and e["method"] == "DELETE" and e["status"] == 401]
if len(denied) != 2 or {e["key_id"] for e in denied} != {"anonymous", "invalid"}:
    sys.exit(f"FAIL: expected 2 rejected DELETE entries (keyless and invalid key), got {denied}")
allowed = [e for e in entries if e["path"] == "/indexes/calls/_search" and e["status"] == 200 and e["role"] == "write"]
if not allowed or not str(allowed[-1].get("key_id", "")).startswith("k_") or allowed[-1].get("returned") != 3:
    sys.exit(f"FAIL: expected an allowed search entry by the app key with returned=3, got {allowed[-1:]}")
raw = "\n".join(new)
for marker in (f"lab_wrong_{nonce}", "demo_index_", "Bearer", "保留", "090-0000-00", "山田 太郎", "東京都サンプル区"):
    if marker in raw:
        sys.exit(f"FAIL: access log contains {marker!r} (key, query or personal data)")
recreated = (tmp / "log_recreated.jsonl").read_text(encoding="utf-8")
if f"/indexes/lab_audit_{nonce}" not in recreated:
    sys.exit("FAIL: access log entries did not survive recreating the indexd container")
print(f"PASS [4]: {len(entries)} new entries incl. 2 rejected DELETEs and the allowed app search; no keys / queries / PII; survived container recreate.")
PY

echo "ALL HARDENED CHECKS PASSED"
