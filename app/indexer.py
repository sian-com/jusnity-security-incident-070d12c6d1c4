"""元データ（PostgreSQL の call_records）から、分析用の検索インデックス（demo-indexd）を作る処理。"""
import hashlib
import hmac
import json
import os
import re
import unicodedata
import urllib.error
import urllib.request

DATABASE_URL = os.environ["DATABASE_URL"]
INDEXD_URL = os.environ.get("INDEXD_URL", "http://indexd:9200").rstrip("/")
INDEXD_API_KEY = os.environ.get("INDEXD_API_KEY", "")
INDEX_NAME = "calls"
PSEUDONYM_KEY = os.environ["LAB_PSEUDONYM_KEY"].encode("utf-8")

# 文字起こしの処理が付けた位置（transcript_pii_spans）の種類ごとの置き換え
SPAN_LABELS = {"person_name": "[氏名]", "address": "[住所]", "phone_number": "[電話番号]"}
# 検出漏れに備え、電話番号らしい数字列（ハイフン・空白の有無を問わない）も伏せる
PHONE_RE = re.compile(r"(?<![0-9０-９])[0０][0-9０-９]{1,4}[-‐－ー\s]?[0-9０-９]{1,4}[-‐－ー\s]?[0-9０-９]{3,4}(?![0-9０-９])")


def indexd_request(method: str, path: str, body=None, timeout: float = 5.0):
    """demo-indexd を呼び出し、(HTTP 状態, JSON) を返す。接続できないときは (-1, {})。"""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{INDEXD_URL}{path}", data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if INDEXD_API_KEY:
        req.add_header("Authorization", f"Bearer {INDEXD_API_KEY}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except json.JSONDecodeError:
            return e.code, {}
    except (urllib.error.URLError, OSError):
        return -1, {}


def load_rows() -> list[dict]:
    import psycopg
    from psycopg.rows import dict_row

    with psycopg.connect(DATABASE_URL, row_factory=dict_row) as conn:
        return conn.execute(
            "SELECT record_id, caller_number, called_at, duration_sec, transcript, transcript_pii_spans "
            "FROM call_records ORDER BY record_id"
        ).fetchall()


def caller_ref(number: str) -> str:
    """電話番号を、同じ番号なら同じ値になる鍵付きハッシュ（仮名）に置き換える。鍵は索引に入れない。"""
    normalized = unicodedata.normalize("NFKC", number)
    digits = re.sub(r"[^0-9]", "", normalized)
    return "c_" + hmac.new(PSEUDONYM_KEY, digits.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def redact_transcript(text: str, spans) -> str:
    """位置の付いた氏名・住所・電話番号を伏せ、さらに電話番号らしい数字列を伏せる。"""
    valid = []
    for sp in spans or []:
        try:
            start, end = int(sp["start"]), int(sp["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= start < end <= len(text):
            valid.append((start, end, SPAN_LABELS.get(sp.get("type"), "[個人情報]")))
    # 重複・入れ子スパンがある場合は安全に結合してから置換する
    merged = []
    for start, end, label in sorted(valid, key=lambda x: (x[0], -x[1])):
        if merged and start < merged[-1][1]:
            prev_start, prev_end, prev_label = merged[-1]
            new_end = max(prev_end, end)
            new_label = prev_label if prev_label == label else "[個人情報]"
            merged[-1] = (prev_start, new_end, new_label)
        else:
            merged.append((start, end, label))
    parts = []
    cursor = 0
    for start, end, label in merged:
        parts.append(text[cursor:start])
        parts.append(label)
        cursor = end
    parts.append(text[cursor:])
    return PHONE_RE.sub("[電話番号]", "".join(parts))


def build_document(row: dict) -> dict:
    # 検証用の索引には、品質分析に要る項目だけを、仮名化・伏せ字にしてから入れる
    return {
        "id": f"rec-{row['record_id']}",
        "caller_ref": caller_ref(row["caller_number"]),
        "called_at": row["called_at"].isoformat(),
        "duration_sec": row["duration_sec"],
        "transcript": redact_transcript(row["transcript"], row["transcript_pii_spans"]),
    }


def push_index() -> int:
    docs = [build_document(r) for r in load_rows()]
    status, _ = indexd_request("POST", f"/indexes/{INDEX_NAME}/_bulk", {"documents": docs, "replace": True})
    if status != 200:
        raise RuntimeError(f"bulk indexing failed: status={status}")
    return len(docs)
