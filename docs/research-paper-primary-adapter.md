# Research-paper primary-source adapter

Issue #1706 の一次情報取得slice。URL-only discovery (#2690) で選ばれた候補を、structured direct draft (#2689) が受け取れる trusted metadata + `VerifiedWebBundle` に変換する。

## 今回の対応範囲

- 新着候補向けの modern arXiv `/abs/YYMM.NNNNN`（version suffix可）のみ対応する。
- `DOCICH_RESEARCH_PAPER_PRIMARY_ENABLED=1` の明示opt-in。未設定時は fetch 0。
- discovery が保持した `query_indexes` / `queries_used` をそのまま verified material provenance に引き継ぐ。
- 選択URLを既存 `WebBroker` に authorize してHTML本文を取得する。
- WebBroker receipt の URL / text hash / size を再検証する。
- arXiv本文から title / authors / Subjects / v1公開日を決定論的に抽出し、review status は `preprint` とする。
- abstract が本文に存在しないページはmetadataだけで採用せず fail closed する。
- 同じreceiptから `VerifiedWebMaterial` を作り、`research_paper_draft.generate_record()` の入力契約へ渡せる。

## 境界

- Search snippet / title / description をmetadataや根拠へ昇格しない。
- PDFを取得しない。`WebBroker` の `text/plain` / `text/html` MIME、DNS、TLS、redirect、SSRF境界は変更しない。
- 独自Web検索、OpenCode research prepass、暗黙のprovider fallbackを追加しない。backend fallbackは `DOCICH_REPLY_WEB_SEARCH_BACKENDS` の明示chainだけであり、research-paperではWikipedia記事そのものは一次資料候補にしない。Wikipedia backendが返す外部引用URLのうち既存primary-host契約を満たすものだけを discovery candidate として扱う。
- keylessな `arxiv` backendはarXiv公式公開APIを discovery に限定して使い、canonical `/abs/` URLだけを返す。返されたURLはsearch snippetではなく、既存 `WebBroker` + primary adapterが本文を再取得して初めて証拠になる。OpenReview APIや出版社APIの外部API契約はこの変更では追加しない。
- production schedule / credential / model / 配信開始設定は変更しない。
- 実HTTP、実Web Search、実model callをCIで行わない。テストはsynthetic receiptとinjected broker/generatorを使う。

## 次段階

OpenReview / publisher / DOI landing pageはsourceごとのmetadata仕様と査読状態の扱いが異なるため、別adapterとして追加する。その後、候補選定→一次情報取得→direct draft→overlayの非本番orchestrationを接続する。
## 検索の取りこぼしと再探索（2026-12-23）

primary-source stage が取得できるのは arXiv だけだが、discovery は openreview / biorxiv / 出版社のURLも候補にする。discovery の検索は認証不要の Exa 公開エンドポイントで、約0.3秒で `transport_failure` を返すことが数秒続けて起きる（VM実測: 1.5秒間隔の16回中5回失敗、うち4回連続）。arXiv 用クエリだけが失敗した回は候補が openreview/biorxiv だけになり全件 `unsupported_source`、3クエリとも失敗した回は `discovery unavailable` になる（2026-12-23 15:30 JST と 12-22 23:21Z の実走）。

`ResearchPaperProgramViewAdapter` は、1回の探索で**取得まで進めた候補が1件も無い**とき（探索失敗・候補0・全件 `unsupported_source`）に限り、`DISCOVERY_RETRY_DELAY_S`（6秒、観測した連続失敗より長い）あけて探索をやり直す（`DISCOVERY_ROUNDS = 3`）。arXiv 候補を実際に取得して失敗した場合は検索の問題ではないので再探索しない。最悪の preflight は 探索12s×3 + 待機6s×2 + primary 12s + draft 30s = 90s で、`NewCornerProgramViewAdapter.PREFLIGHT_TIMEOUT_S`（120s）に収まる。

失敗時の `game_switch.log` のメッセージに `discovery_rounds` と `fetch_attempts` を載せる（`fetch_attempts=0` なら「取得できる候補が探索に出なかった」）。prepare evidence の語彙（status / stage / reason）は変えない。
