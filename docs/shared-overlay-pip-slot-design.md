# shared overlay 右レールの PiP スロット設計調査（ADR 0009 段階 1）

[ADR 0009](./adr/0009-sorengame-background-play.md) §5.4 の配置契約に従い、
`docich-shared-overlay` の右レール（x=960..1280）に yield 中だけ使う PiP 専用スロットを
確保するための現行レイアウト棚卸しと最小設計案。**この段階では調査・設計のみ。
コード・設定・本番は変更しない。**

## 1. 現行レイアウトの棚卸し（`overlays/direct_broadcast_overlay.html`）

オーバーレイ全体は 1280x720。コーナー矩形 `(0, 90, 960, 540)` の外側は3領域:

| 領域 | 配置 | サイズ | 内容 |
| --- | --- | --- | --- |
| `#top-rail` | (0,0) | 960x90 | `#summary`（2列サマリ）、`#speedrun-timer`、`#work`（作業中表示）、`#gen-top` |
| `#bottom-rail` | (0,630) | 960x90 | `#toast-grid` 等 |
| `#broadcast-sidebar` | (960,0) | **320x720** | 右レール本体（下表） |

右レール `#broadcast-sidebar` は `position: absolute; left: 960px; width: 320px; height: 720px`、
padding 8px。内訳（上から）:

| 要素 | 高さ | 表示条件 | 内容 |
| --- | --- | --- | --- |
| `.feed-head` | 30px | 常時 | レール見出し |
| `#next-corner` | 64px | `data-next-corner="1"` の時だけ表示 | 次コーナー予告 |
| `#prediction-round` | 58px | `data-prediction-active="1"` の時だけ表示 | Twitch 予想パネル |
| `#feed` | 最大 642px（残り全部） | 常時 | 縦積み flex カラム。`#feed-g` / `#feed-s` / `#monitor-observer` / `#feed-i` のパネル群。`panel-s` は `flex: 0 0 190px`、半熟アクティブ時は `panel-g` が `flex: 0 0 390px` まで伸びる等、コーナー種別で配分が変わる |

特徴:

- **高さは事実上の総取り合い**: `#feed` が残り全部を flex で配分する構造で、固定の空きはない。
- `#next-corner` / `#prediction-round` は条件つき表示で、非表示時は高さを食わない。
- 横幅 320px に対し PiP 300x169（16:9）は横にほぼ収まる（padding 8+7=15px を引くと内幅 305px）。

## 2. PiP スロットの最小設計案

### 2.1 スロット矩形

- 第一候補サイズ: **300x169**（16:9。内幅 305px に収まる）
- 配置: 右レールの**最上段**（`.feed-head` の直下、y≈8+30=38 から 169px 分。絶対座標では x=968..1268, y≈38..207）
- 最上段に置く理由: 条件つき要素（`#next-corner` / `#prediction-round`）や feed 配分が
  下に積まれる現行構造を壊さず、「上にスロットを挿入し、下の要素を 169px 分だけ下げる」
  一方向の変形で済むため。

### 2.2 既存要素の詰め方（かき消し禁止の遵守）

yield 中（PiP 表示時）のみ、overlay の `<html>` に `data-soren-pip="1"` 属性を立て、
CSS で次を行う:

1. `#broadcast-sidebar` にスロット用の固定高ブロック `#soren-pip-slot`（300x169）を
   先頭に挿入する（DOM 順で最上段）。
2. `#feed` の高さを `642px - 169px ≈ 473px` に縮める。feed 内の flex 配分は
   現行比率のまま縮むため、**要素を消さずに済む**（各パネルは min-height:0 で縮小可能）。
   ただし半熟時 `panel-g` 390px 固定などコーナー依存の固定高があるため、
   pip 表示中は固定高を緩める fallback ルールが要る可能性（段階 3 の実装時に検証）。
3. `#next-corner` / `#prediction-round` は表示条件のまま維持する。両方出ると
   feed がさらに 122px 縮むが、flex なので破綻はしない。視認性が問題になる場合は
   段階 5 の UX 検証で判断する（この段階では折りたたみは設計しない）。

### 2.3 表示状態の制御

- `data-soren-pip="1"` は「yield 中かつ `pip_mode=show` のコーナー」でのみ立つ。
  それ以外ではスロット自体を DOM ごと非表示（fail-closed。ADR §5.4 の非表示契約）。
- PiP ウィンドウ（sorengame 既存 X11 ウィンドウの縮小移動）は overlay より上、
  presenter より上の `above` 層に置き、スロット矩形に正確に重ねる。
  overlay 側はあくまで「空き矩形の確保と枠の装飾」だけを担当し、
  映像自体は X11 ウィンドウが描く（ADR 0003 のレイヤリング契約の範囲内）。

### 2.4 フルスクリーン系コーナー（weather・jiji-news 等）との関係

- 共通オーバーレイは全面で覆われるため、このスロットは (a) 矩形系コーナーにのみ効く。
- フルスクリーン系は既定 `pip_mode = hidden`（ADR §5.4）。表示したいコーナーは
  コーナー側レイアウトに予約枠を設ける別設計とし、この文書の対象外。

## 3. 未決事項（段階 3 の実装時に検証）

- 半熟アクティブ時の `panel-g` 固定高（390px）と PiP スロットの両立: 合計が 720px を
  超える組合せでの挙動を実機レイアウトで確認し、必要なら pip 表示中の固定高緩和ルールを入れる。
- PiP ウィンドウの X スタック順（presenter との上下関係）の実機確認。
- 300x169 の視認性（盤面の駒が読めるか）。だめなら 320x180（内幅いっぱい）を検討。
