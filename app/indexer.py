"""元データ（PostgreSQL の call_records）から、分析用の検索インデックス（demo-indexd）を作る処理。"""
import json
import os
import urllib.error
import urllib.request

DATABASE_URL = os.environ["DATABASE_URL"]
INDEXD_URL = os.environ.get("INDEXD_URL", "http://indexd:9200").rstrip("/")
INDEXD_API_KEY = os.environ.get("INDEXD_API_KEY", "")
INDEX_NAME = "calls"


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


def build_document(row: dict) -> dict:
    # 検証のため、元データの項目をそのまま索引へ入れている
    return {
        "id": f"rec-{row['record_id']}",
        "caller_number": row["caller_number"],
        "called_at": row["called_at"].isoformat(),
        "duration_sec": row["duration_sec"],
        "transcript": row["transcript"],
    }


def push_index() -> int:
    docs = [build_document(r) for r in load_rows()]
    status, _ = indexd_request("POST", f"/indexes/{INDEX_NAME}/_bulk", {"documents": docs, "replace": True})
    if status != 200:
        raise RuntimeError(f"bulk indexing failed: status={status}")
    return len(docs)
