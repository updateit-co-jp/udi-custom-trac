# AGENTS.md — udi-custom-trac

本書はフォークしたtracについてのAIコーディング共通規則。既存仕様・互換性・利用者の変更を守り、根拠のある最小修正を行う。詳細は対象コードの既存実装を正とする。

## 作業原則

- 開始前に「何をするか」を1行で述べる。設計判断を伴う作業はPlan Mode（なければ簡潔な計画）を使う。
- 修正前に命名・依存・呼出元/先・例外処理・類似実装を調査する。存在しないAPIや仕様を推測して実装しない。
- 不具合は再現条件・原因・影響範囲を特定し、根本原因を修正する。場当たり的な回避策、無関係なリファクタリング、大規模整形、依存更新は行わない。
- 既存の振る舞い・公開API・保存データ・ログ・UIを維持する。仕様に影響する不明点は質問するが、既存コードから判断できる軽微な事項では停止しない。
- エラー処理・後始末・異常系まで実装する。期待されるエラーの扱いが判断できなければ質問する。例外の握りつぶしや根拠のない成功扱いは禁止。
- タスク範囲外の問題は報告し、無断で修正しない。

### 作業場所と一時ファイル

- コマンドの作業ディレクトリと、作業対象のファイルは、リポジトリのルート（`./`）またはその配下に限る。シンボリックリンクを使う場合も参照先をリポジトリ内に限る。
- 作業用スクリプトは `./one-shot-scripts/`、一時ファイルは `./temp/` に置く。各ディレクトリは必要に応じて作成し、どちらのファイルもコミットに含めない。macOS の `/private/tmp/`（`/tmp/` を含む）を作業場所や一時ファイルの置き場に使わない。
- ローカルで uv やテストを実行する前に、リポジトリルートで `mkdir -p ./temp` を実行し、`TMPDIR="$PWD/temp"`、`UV_CACHE_DIR="$PWD/temp/uv-cache"`、`UV_PYTHON_INSTALL_DIR="$PWD/temp/uv-python"` を環境変数として設定する。

## プロジェクト構成

- 本体は `trac/`（`ticket/`、`wiki/`、`web/`、`versioncontrol/` など）。オプションのコンポーネントと Git・Subversion バックエンドは `tracopt/`。
- 共通 Jinja2 テンプレートは `trac/templates/`、機能別テンプレートは各機能の `templates/`。静的ファイルは `trac/htdocs/`、翻訳は `trac/locale/`、同梱 Wiki ページは `trac/wiki/default-pages/`。
- 共通テストは `trac/tests/`、機能別テストは各パッケージの `tests/`。テスト資料は `doc/dev/`、サンプルプラグインは `sample-plugins/`、保守用スクリプトは `contrib/`。

## ビルド・テスト・ローカル開発

- ローカル開発・テストは uv が導入済みの環境を前提とする。対応は Python 3.13 以上で、`.python-version` で推奨の 3.14 を指定している。初回は `uv sync --no-install-project` → `make PYTHON="uv run --no-sync python" compile` → `uv sync` の順で実行し、Trac 本体のインストール前に翻訳をコンパイルする。
- 開発用環境は `uv run trac-admin ./temp/test-env initenv` で作成し、`make PYTHON="uv run python" server env=./temp/test-env port=8000` でローカルサーバーを起動する。
- AI はタスクに必要なテストを実行できる。単体テストは `make PYTHON="uv run python" unit-test`、個別実行の例は `make PYTHON="uv run python" test=trac/ticket/tests/model.py`。ブラウザテストは `make PYTHON="uv run --group functional python" functional-test` を使い、両方を実行する場合はターゲットを `test` にする。
- wheel のビルドは GitHub Actions が担当する。wheel の生成とインストールを含む `contrib/uv-smoke.sh` も GitHub Actions で実行する。
- リリース時はリモートの `main` の先端に正式版なら `vX.Y.Z`、日付付き開発版なら `vX.Y.Z-dev-YYYYMMDD` のタグを付けて push する。タグ専用ワークフローが翻訳込みの wheel を GitHub Releases のドラフトに添付する。日付付き開発版の wheel バージョンは `X.Y.Z.devYYYYMMDD` となり、ドラフトはプレリリースに設定される。公開は手動で行う。

## コーディングスタイルと命名規則

Python はスペース4個で字下げし、関数名・変数名は `snake_case`、クラス名は `CapWords` とする。JavaScript とテンプレートの字下げは周囲に合わせる。Python のチェックは `uv run --with pylint make pylint module=trac.ticket`、テンプレートのチェックは `make PYTHON="uv run python" jinja` を使う。

## テストの書き方

`unittest.TestCase` に `test_*` メソッドを追加し、新規テストケースは該当する `test_suite()` に登録する。Trac 環境が必要な単体テストでは `trac.test.EnvironmentStub` を使う。`trac/tests/functional/` のブラウザテストは Selenium と Firefox を使う。CI のテスト依存関係は `.github/requirements.txt` を参照する。`uv run --with coverage make coverage START=` で単体テストの分岐カバレッジレポートを生成する。

## コミット

- 作業ブランチの指定があれば従う。対象の GitHub Issue に作業ブランチが割り当てられている場合は、そのブランチにコミットする。どちらもなければ `main` への直接コミットと push を許可する。
- push、Issue やプルリクエストの作成などの GitHub 操作は、依頼された操作を依頼の範囲内で実施する。対象は `updateit-co-jp/udi-custom-trac` に限り、push 先は `git@github.com:updateit-co-jp/udi-custom-trac.git` とする。フォーク元への push やプルリクエストの作成は禁止する。
- Codex が GitHub のプルリクエストにコメントを投稿・編集するときは、通常コメント、レビュー本文、差分へのインラインコメント、返信のすべてで、本文の最終行に `by Codex` を装飾なしの独立した1行として必ず付ける。投稿・保存の直前に、署名が末尾に1回だけ入っていることを確認する。

## Copyright

フォーク元が`Trac is licensed under the modified BSD license.`となるため、

```
Copyright (C) 2003-2026 Edgewall Software.
Copyright (c) 2006-2026 update it, Inc.
All rights reserved.
```

という表記の扱いとなり、`Copyright (C) 2003-20XX Edgewall Software.` の部分は改変禁止.

## 完了報告（必須）

- `Status: COMPLETE / PARTIAL / BLOCKED`
- `Summary:` 原因、実装内容、維持した互換性
- `Changed Files:` **タスク全体**の対象を `A`（追加）/`M`（変更）/`D`（削除）+ 相対パスで列挙。0件なら`None`。
- `Verification:` 実施項目と結果（PASS/FAIL/NOT RUN/BLOCKED）を記載する。未実行の項目には理由を添える。ビルドの結果を確認した場合は GitHub Actions の実行結果を記載する。
- `Risks / Human Verification:` 残課題、手動確認項目、必要なビルド/テスト手順。
