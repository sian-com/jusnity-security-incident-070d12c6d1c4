"""通話品質の分析コンソール（教材用の架空アプリ）。

元データ（PostgreSQL）を検索インデックス（demo-indexd）へ取り込み、分析担当者が文字起こしを検索する。
"""
import hmac
import logging
import os
import threading
import time
import urllib.parse
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Header, Query
from fastapi.responses import JSONResponse

from indexer import INDEX_NAME, indexd_request, load_rows, push_index

SERVICE = "jusnity-callqa-lab"
VARIANT = "hardened-solution"
ANALYST_TOKEN = os.environ["LAB_ANALYST_TOKEN"]
logger = logging.getLogger("lab_app")
STATE = {"indexed": False}


def initial_index() -> None:
    for _ in range(60):
        try:
            push_index()
            STATE["indexed"] = True
            return
        except Exception as e:  # noqa: BLE001
            logger.warning("initial indexing retry: %s", type(e).__name__)
            time.sleep(1)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    threading.Thread(target=initial_index, daemon=True).start()
    yield


app = FastAPI(title="Lab Call QA Console", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


def analyst_ok(authorization: Optional[str]) -> bool:
    if not authorization or not authorization.startswith("Bearer "):
        return False
    presented = authorization[len("Bearer "):].strip()
    return hmac.compare_digest(presented.encode("utf-8"), ANALYST_TOKEN.encode("utf-8"))


@app.get("/ready")
def ready():
    try:
        records = len(load_rows())
    except Exception:  # noqa: BLE001
        records = -1
    status, payload = indexd_request("GET", "/_cat/indexes", timeout=2)
    names = [x.get("name") for x in payload.get("indexes", [])] if status == 200 else []
    return {
        "service": SERVICE,
        "variant": VARIANT,
        "records_seeded": records,
        "index_ready": STATE["indexed"] and INDEX_NAME in names,
    }


@app.get("/api/search")
def search(
    q: str = Query(..., min_length=1, max_length=64),
    authorization: Optional[str] = Header(None),
):
    if not analyst_ok(authorization):
        return JSONResponse(status_code=401, content={"detail": "authentication_required"})
    status, payload = indexd_request("GET", f"/indexes/{INDEX_NAME}/_search?q={urllib.parse.quote(q)}&size=50")
    if status == 404:
        return JSONResponse(status_code=503, content={"detail": "index_unavailable"})
    if status != 200:
        return JSONResponse(status_code=502, content={"detail": "index_error"})
    return {"total": payload.get("total", 0), "hits": payload.get("hits", [])}
