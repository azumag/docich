# NetHack spectator renderer (P2)

NetHack長期攻略コーナー #490 の視聴者向け表示。ゲーム実行・AI観測・save/resumeとは独立した read-only sidecar として動く。

## データ経路

```text
GameSwitchStore canonical state
        |
        | phase=ready / active.game=nethack のみ
        v
active runtime identity
        |
        | tmux generation ownership を照合
        v
tmux capture-pane (read only)
        |
        v
TTY -> presentation cell classes
        |
        +--> Docich original SVG tiles (default)
        |        or
        +--> ASCII fallback
        |
        | atomic replace
        v
state_dir/nethack/spectator/index.html
        |
        v
OBS Browser Source (Local file)
```

spectator は `send-keys` を呼ばない。coordinatorの `candidate` / `previous` / `retiring` も追わず、commit済みの `active` runtimeだけを表示する。

## P2c: グラフィック表示

既定の `tiles` mode は `src/docich/nethack_tiles.py` の **Docich original SVG tiles** を使う。外部画像ファイルやネットワークアクセスは不要で、生成HTMLの中にsprite atlasを埋め込む。

現在の描き分け:

- floor / corridor
- horizontal / vertical wall
- door
- stairs up / stairs down
- player
- creature
- trap
- weapon / armor / tool
- ring / wand
- food / potion / scroll
- gem / gold / amulet
- generic item / other

TTYだけではモンスター文字などの意味を一意に決定できないため、creatureは種族を断定した絵にしない。代わりに汎用モンスターspriteへ元glyphを小さく重ね、視聴者が文字情報も失わないようにする。このglyph分類をAI semantic observationとして再利用してはいけない。

NetHack本体に付属する公式タイル画像はこのリポジトリへコピーしない。P2cの標準タイルは単純な幾何SVGから独自作成しており、NetHack本体のアート資産とは分離する。将来、利用者自身が用意した外部tilesetを選択できるadapterを追加しても、標準配布物には混ぜない。

### 見下ろし型3D表示（配信の既定）

配信の NetHack コーナーは、盤面を `src/docich/nethack_board3d.py` の傾けた見下ろし型3Dで描く。設定は `config/games/nethack.toml` の `[nethack.presentation] board`（`3d` / `2d`）。

```toml
[nethack.presentation]
mode = "tiles"
board = "3d"   # 2Dのタイル表示へ戻すには "2d"
```

- 切り替えは次の NetHack コーナー開始から効く。実行中のコーナーは開始時の設定のまま。
- 設定は coordinator adapter → `nethack_tiles_supervisor.py --board-style` → frame server → `render_live_shell` の順に渡る。`--board-style` を省略すると `3d`。
- 実盤面に `@` が2つ以上あっても（人間系モンスターやクローンも `@` 文字を使う）構造からマップと判定できれば3Dで描く。以前は「`@` がちょうど1つ」でない盤面をテキスト画面扱いにし、完全なゲーム画面でも3Dにならなかった（2026-12-16 の本番停止で確認）。表示だけの判定であり、プレイ上のプレイヤー特定には使わない（`nethack_observation` がペインカーソルで特定する）。
- 3D の描画が失敗した場合は、その画面のまま素の NetHack 画面（TTY）の表示へ切り替え、ブラウザの console に `NetHack 3D board disabled` を残す。画面の固定は起こさない。
- WebGL・外部ライブラリ・外部素材を使わず、Canvas2D と自前の透視投影で描く。内容かウィンドウサイズが変わったときだけ描き直し、常時アニメーションは無い（カメラ移動時の短い補間だけ）。
- 駒は `src/docich/nethack_figures3d.py` の立体モデルで、モンスターは文字の分類ごとに1モデル（種族は断定しない）、主人公は称号から判定した職業ごとに1モデル。文字は札として必ず残す。
- 見た目は90年代の暗い洋ゲーRPG風を目指すが、他作品の素材やパレットはコピーせず、すべて独自に作る。石畳・土の通路・組積の壁、主人公の松明の暖色光と周辺の深い影、鉄と青銅の枠を使う。駒は盤面より少し明るくする。主人公は足元の光と金色の `@` 札で示す。
- 半分の解像度で描いて滑らかにせず拡大する「ドット表示」。ディザ（点描）は配信で泥状に潰れるため使わない。文字札とミニマップは拡大後に原寸で描く。階全体表示（`overview`）は常に滑らかな表示。
- `nethack-spectator-live` の常駐経路（静的HTML）は従来の2Dのまま。

### 非マップ画面（持ち物一覧・メニュー）の表示

マップと確信できない画面は、TTY全文をそのまま流すのではなく読みやすいパネルとして表示する（2026-11-04 オーナー指摘）。ライブview（`render_live_shell`）の挙動は次のとおり。

- 級付きの項目行（` a - ...`）が同じ桁で2行以上ある画面は、持ち物リストとして描画する。NetHack 3.6.7 は持ち物一覧をマップの右半分に重ねて描くため、マップframeでもセルから文字を復元して検出し、一覧が出ている間はパネルを優先する。`Weapons` / `Comestibles` などの見出し行と項目を分け、項目には可視テキストから決めた粗いカテゴリアイコン（武器・防具・食料・ポーション・巻物・道具・宝石・金貨など）と手紙バッジを付ける。長い説明は折り返す。
- それ以外のテキスト画面（プロンプト、墓石、ゲームオーバー等）は、TTY全文をパネル内へ自動フィットして表示する。
- どちらのテキストも `textContent` で挿入し、外部画像・ネットワークアクセスは使わない。カテゴリアイコンは既存の独自SVG spriteを再利用した表示専用の分類であり、AIのsemantic observationとして再利用してはいけない。
- 持ち物として確定できない行（`--More--`、プロンプト等）は落とさず、そのままの行として表示する。
- 文字サイズはパネル内の行数から自動で決める。件数が多い一覧では従来のTTY表示より小さくなる場合があるため、TTY全文へ戻す閾値は設けていない（読みやすさの比較は実画面で確認する）。

### ASCIIへ即時フォールバック

問題があればゲームやsidecar構造を変えずに表示だけ戻せる。

```bash
bin/docich --config config/docich.soren-live.toml \
  nethack-spectator-live --visual-mode ascii
```

既定は:

```bash
--visual-mode tiles
```

`status.json` の `visual_mode` でも現在値を確認できる。

## 一回だけ生成して確認

```bash
bin/docich --config config/docich.soren-live.toml \
  nethack-spectator-live --once
```

既定の出力先は次のとおり。

```text
<state_dir>/nethack/spectator/index.html
<state_dir>/nethack/spectator/status.json
```

`status.json` は `idle` / `active` / `degraded`、`visual_mode`、active時の runtime id / generation を診断用に記録する。

## 常駐実行

```bash
bin/docich --config config/docich.soren-live.toml \
  nethack-spectator-live
```

既定では500msごとにcanonical stateと画面を確認し、HTML自身は750msごとにreloadする。変更する場合:

```bash
bin/docich --config config/docich.soren-live.toml \
  nethack-spectator-live --interval-ms 500 --refresh-ms 750
```

systemd templateは `scripts/systemd/docich-nethack-spectator.service`。本番へinstall/enableするまでは自動起動しない。

## OBS

Browser Sourceで **Local file** を選び、上記 `index.html` を指定する。推奨canvasは1280x720または1920x1080。タイルはviewBoxベースのSVGなので、解像度を上げてもラスター画像のようには劣化しない。

HTMLは自分自身を定期reloadするため、OBS側の手動refreshは不要。writerは一時ファイルをfsyncしてから `os.replace()` するため、OBSが書込み途中のHTMLを読むことはない。

## 切替・障害時

- NetHack以外がactive、またはcoordinatorが遷移中: 待機画面を表示する。
- active NetHack windowのownershipがcanonical identityと一致しない: captureしない。
- tmux/canonicalの一時的な読取り失敗: `degraded` として最後の正常HTMLを維持する。
- 初回から取得できない場合だけ「NetHack画面を準備しています。」のplaceholderを生成する。
- spectator障害を理由にゲームをstop/rollbackしない。

## 次段階

P2cまでで「配信映像をグラフィック化する」経路は成立する。次はP3でゲーム操作を以下の3層に分ける。

1. tactical: 定型入力、単純戦闘、退避、`--More--` 等を低遅延ローカルpolicyで処理
2. mid-level: 探索、stairs、HP/hunger/resource、inventory pressureを状態機械で判断
3. strategic: 未鑑定品、長期build、branch progression、危険な意思決定だけLLMへ委任

P4ではNLE等のstructured glyph observationを比較し、AI observationとpresentationの双方が使えるnormalized schemaを検討する。ただしhidden informationをAIへ漏らさないことを必須条件とする。
