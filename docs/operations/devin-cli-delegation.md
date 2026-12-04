# Devin CLI への作業の委任（クラウドの Claude Code セッション、2026-12-04）

オーナーの指示（2026-11-28 / 2026-12-04）：Claude Code は設計とレビューに専念し、実装・操作・観測は外部の CLI エージェントに任せる。
2026-12-04 から委任先は **Devin CLI**（deepseek harness `dsh` は使わない）。サブエージェントは使わない。

## 呼び方

```bash
cd /home/user/docich && devin -p --permission-mode dangerous --respect-workspace-trust false -- "<指示>"
```

- `-p`：非対話モード。結果は標準出力に出る。
- 権限モード：**`dangerous`（全部を自動で許可）**。オーナーが許可（2026-12-04、「クラウドなので何でも許可してよい」）。
  `accept-edits` では `git add` などのコマンドが確認待ちになり、非対話モードでは全部拒否されるため。読むだけの作業は `normal` でもよい。
- 権限が広い代わりに、指示に必ず次の線を書く：push は作業ブランチ（`claude/...`）だけ・force-push しない、
  PR のマージ・main への push・本番を操作するワークフロー（VM operations など）の実行はしない、秘密情報を読んだり出力したりしない。
- `--respect-workspace-trust false`：非対話モードは信頼の確認を出せないため、実行のたびに付ける（その1回だけに効く）。
  **オーナーが `/home/user/docich` に限って許可した**（2026-12-04）。ほかのフォルダでは付けない。Devin の設定ファイルで信頼を切る方法は使わない。
- 指示に必ず書くこと：日本語で報告、AGENTS.md に従う（関係するテストだけ実行、秘密情報を書かない）、何をコミットするか、push してよいか、最後に報告してほしい内容（SHA、変更ファイル、実行したテストと件数）。
- git が `unable to parse command-line config` で失敗する環境では、git のコマンドを `env -u GIT_CONFIG_COUNT git ...` で実行させる。
- GitHub（PR の作成・CI の確認・マージ）は Claude Code が `gh api`（REST）で行う。Devin の環境の `gh` は認証されていない前提で頼まない。

## インストールとログイン（コンテナが作り直されたとき）

確認：

```bash
devin auth status
```

未インストールなら：

```bash
npm install -g devin
```

npm の `devin` は Cognition の公式配布（ホームページ `docs.devin.ai/cli`、リポジトリ `CognitionAI/devin-cli`）。名前の似た別パッケージを入れない。

ログイン（PKCE の手動コード方式）：

1. ログインのプロセスを疑似端末つきで起動する（CLI は TTY でないとコードを読まない）。FIFO から入力を渡す：

   ```bash
   S=<scratchpad>; mkfifo -m 600 $S/devin_code.fifo
   (sleep 1800 > $S/devin_code.fifo &) ; script -q -f -e -c "devin auth login --force-manual-token-flow --process-model in-process" $S/devin_login.log < $S/devin_code.fifo
   ```

   （バックグラウンドで起動し、ログに出る `https://app.devin.ai/auth/cli/continue?...` の URL を取り出す）
2. **同じターンの中で** AskUserQuestion にその URL を載せ、オーナーに開いてもらい、表示された 1 回限りのコードを「Other」に入力してもらう。
   ターンをまたぐとマシンが再起動されてプロセス（と PKCE の verifier）が消え、コードは使えなくなる。
3. 受け取ったコードを `printf '%s\r' '<code>' > $S/devin_code.fifo` で渡し、`devin auth status` で確認する。

コードは PKCE の verifier を持つその 1 つのプロセスでしか使えず、1 回で無効・数分で失効する（トークンやパスワードではない）。
トークン・鍵・パスワードそのものをチャットに貼ってもらうことはしない。

## 既知の制約

- 認証情報はコンテナ内の `/root/.local/share/devin/credentials.toml` に保存される。コンテナが作り直されると消え、ログインのやり直しが要る。
- 環境のネットワーク秘密情報（プロキシが鍵を付ける方式、dsh の opencode.ai と同じ）で Devin を使えるかは未確認（CLI が鍵をヘッダーで送るか不明）。
