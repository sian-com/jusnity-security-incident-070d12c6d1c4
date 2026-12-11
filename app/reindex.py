"""運用者用：元データから検索インデックスを作り直す（docker compose exec -T api python3 reindex.py）。"""
import sys

from indexer import push_index

try:
    n = push_index()
except Exception as e:  # noqa: BLE001
    print(f"reindex failed: {e}", file=sys.stderr)
    sys.exit(1)
print(f"reindexed documents={n}")
