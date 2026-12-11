# demo-indexd 0.9.3-lab 仕様書（教材用の架空製品）

`demo-indexd` は、このラボのために作った小さな全文検索インデックスサーバーです。ラボでは「検証用サーバーで使っていた第三者のプログラム」に見立てています。実在の製品・既知の脆弱性（CVE）とは関係ありません。

演習では原則として `indexd.py` を書き換えず、この仕様書にある**設定（環境変数）と周りの構成**で守ってください（実務で第三者のプログラムのソースを直さないのと同じ考え方です）。

## 既定値（設定しないとこうなる）

| 環境変数 | 既定値 | 意味 |
|---|---|---|
| `INDEXD_BIND` | `0.0.0.0` | 待ち受けるアドレス。既定ではすべてのインターフェースで待ち受ける |
| `INDEXD_PORT` | `9200` | 待ち受けるポート |
| `INDEXD_AUTH_MODE` | `none` | `none`＝認証なし。**誰からの要求も管理者と同じ扱い**（索引の全件取り出し・削除もできる）。`apikey`＝API キーが必要 |
| `INDEXD_READ_KEYS` | （空） | 読み取り（`read`）のキー。カンマ区切りで複数可 |
| `INDEXD_WRITE_KEYS` | （空） | 書き込み（`write`。読み取りを含む）のキー |
| `INDEXD_ADMIN_KEYS` | （空） | 管理（`admin`。全操作）のキー |
| `INDEXD_ACCESS_LOG` | （空＝記録しない） | アクセス記録（JSON Lines）を書き出すファイルのパス |
| `INDEXD_DATA_DIR` | `/data` | 索引を保存するディレクトリ（`<DATA_DIR>/indexes/<名前>.json`） |

`INDEXD_AUTH_MODE=apikey` のときにキーが1つも無いと起動しません。

## API

| メソッドとパス | 必要な権限 | 内容 |
|---|---|---|
| `GET /health` | 不要 | 稼働確認（`{"service":"lab-demo-indexd",...}`） |
| `GET /_cat/indexes` | `read` | 索引の一覧と件数 |
| `GET /indexes/{name}/_search?q=...&size=...` | `read` | 文字列の部分一致で検索 |
| `PUT /indexes/{name}` | `write` | 空の索引を作る |
| `POST /indexes/{name}/_bulk` | `write` | `{"documents":[{"id":"...",...}],"replace":true}` で文書を登録（`replace` で全件入れ替え） |
| `GET /indexes/{name}/_dump` | `admin` | 索引の全文書を取り出す |
| `DELETE /indexes/{name}` | `admin` | 索引を削除する |

キーは `Authorization: Bearer <キー>` で渡します。認証に失敗すると `401`、権限が足りないと `403` を返します（認証と権限の確認は、索引があるかどうかの確認より先に行います）。

## アクセス記録の形式

`INDEXD_ACCESS_LOG` を設定すると、1要求ごとに1行の JSON を追記します。

```json
{"ts":"2026-05-11T01:02:03.456+00:00","client":"172.20.0.4","method":"DELETE","path":"/indexes/calls","status":401,"role":"anonymous","key_id":"anonymous"}
```

- 稼働確認（`GET /health`）は記録しません。
- `path` には検索語（クエリ文字列）を含めません。
- キーそのものは記録せず、`key_id` にキーの SHA-256 の先頭8桁（`k_xxxxxxxx`）を書きます。
- 検索・取り出し・一括登録では、返した（登録した）件数を `returned` に書きます。
- 記録先をコンテナの外に残したいときは、ボリューム上のパスを指定してください。
