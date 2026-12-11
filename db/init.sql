-- 教材用の架空データ（実在の人物・電話番号・住所ではありません）
-- 委託業務の通話データに見立てた元データ。分析用の検索インデックス（demo-indexd）へ取り込まれる。

CREATE TABLE call_records (
    record_id            integer PRIMARY KEY,
    caller_number        text      NOT NULL,
    called_at            timestamp NOT NULL,
    duration_sec         integer   NOT NULL,
    transcript           text      NOT NULL,
    -- 文字起こしの処理が付けた「個人情報らしい箇所」の位置（文字単位、end は含まない）。
    -- 検出漏れはあり得る（すべての箇所に付いているとは限らない）。
    transcript_pii_spans jsonb     NOT NULL DEFAULT '[]'::jsonb
);

INSERT INTO call_records (record_id, caller_number, called_at, duration_sec, transcript, transcript_pii_spans) VALUES
  (1, '090-0000-0011', '2026-05-11 10:02:00', 312,
   'お電話ありがとうございます。サンプル窓口です。はい、山田 太郎と申します。先日の請求の件で確認したくてお電話しました。住所は東京都サンプル区一丁目1-1です。確認しますので少々お待ちください、保留にいたします。お待たせいたしました。',
   '[{"type": "person_name", "start": 26, "end": 31}, {"type": "address", "start": 62, "end": 76}]'),
  (2, '090-0000-0012', '2026-05-11 11:40:00', 205,
   'お電話ありがとうございます。サンプル窓口です。佐藤 花子です。音声が途切れて聞き取りにくいのですが大丈夫でしょうか。折り返しは090-0000-0012にお願いします。承知しました。',
   '[{"type": "person_name", "start": 23, "end": 28}, {"type": "phone_number", "start": 63, "end": 76}]'),
  (3, '090-0000-0011', '2026-05-12 09:15:00', 148,
   'お電話ありがとうございます。サンプル窓口です。山田 太郎です。先ほどの件の続きです。保留の時間が長かったので掛け直しました。申し訳ございません。',
   '[{"type": "person_name", "start": 23, "end": 28}]'),
  (4, '090-0000-0013', '2026-05-12 14:03:00', 421,
   'お電話ありがとうございます。サンプル窓口です。鈴木 一郎です。東京都サンプル区二丁目2-2に届いた書類について伺いたいです。担当に確認しますので保留にいたします。',
   '[{"type": "person_name", "start": 23, "end": 28}, {"type": "address", "start": 31, "end": 45}]'),
  (5, '090-0000-0014', '2026-05-13 16:27:00', 96,
   'お電話ありがとうございます。サンプル窓口です。担当の者に代わります。連絡先は090-0000-0099でも大丈夫です。かしこまりました。',
   '[]'),
  (6, '090-0000-0015', '2026-05-14 10:51:00', 263,
   'お電話ありがとうございます。サンプル窓口です。伊藤 美咲です。前回の通話で聞き取りにくい箇所がありました。改善されたか確認したいです。',
   '[{"type": "person_name", "start": 23, "end": 28}]');

-- アプリ（分析コンソール）の接続ロール：元データの参照だけ
CREATE ROLE lab_app LOGIN PASSWORD 'lab_app_demo_pass';
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO lab_app;
GRANT SELECT ON call_records TO lab_app;
