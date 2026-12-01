udi-custom-trac
===============

udi-custom-trac は、本家 Trac を基に update it が保守しているフォーク版です。
チケット管理、Wiki、Git / Subversion のリポジトリ連携という Trac の機能はそのままに、
性能と入力の安全性を中心に手を入れています。

本家 Trac とは別の配布物です。本家の情報は https://trac.edgewall.org/ を参照してください。

フォークの経緯
--------------

* 基点は本家 Trac 1.7.1dev 系のコミット ``fe3d8439f`` （2026-11-14）です。
* 2026-11-27 からフォーク独自の変更を加えています（基点以降で 120 コミット（マージを含む））。
* ``setup.cfg`` の版は ``1.8.0`` です。タグを使わないビルドの版は ``1.8.0.dev0`` になります。
  配布版の決め方は「バージョンと入手」の節を参照してください。

本家との主な違い
----------------

性能改善
~~~~~~~~

大きなデータを扱う画面の応答時間とメモリ使用量を減らすために、次の変更を入れています。

* チケット検索・レポートの結果をページ単位で取得し、件数の算出を同一リクエスト内で再利用
* タイムライン・検索・ロードマップ・Wiki 履歴をページング、または件数上限付きで取得
* 権限判定の索引化（主体ごとの権限割り当て索引、AuthzPolicy ルールの事前解析、権限キャッシュの再生成）
* 通知の一括処理、チケットイベントのスナップショットの再利用
* SQLite バックエンドでのチケット検索結果キャッシュ（DB 更新まで再利用）
* リポジトリ変更の一覧のキャッシュ、ZIP アーカイブのストリーミング生成

既存の画面・URL・表示内容は変えない方針ですが、件数や並び順の細部で本家と差が出る可能性があります。

入力の安全性
~~~~~~~~~~~~

フォーム送信（POST）の本文に上限を設けています。

* URL エンコード形式: 既定 8 MiB（ ``[trac] max_urlencoded_body_size`` ）
* マルチパート形式（添付ファイル等）: 既定 128 MiB（ ``[trac] max_multipart_body_size`` ）

上限を超える送信は 413 で拒否されます。本家では上限がないため、大きな添付ファイルを扱う運用では
この値を見直してください。また、不正な構造のマルチパート本文や途中で失敗したアップロードは、
一時ファイルを確実に後始末するように修正しています。

配布と CI
~~~~~~~~~

* PyPI ではなく GitHub Releases の wheel で配布します。
* ビルドワークフローは ``main`` への push でのみ実行されます。
* 本家の ``.github`` 配下のスクリプト（リリース用パッチ等）は整理し、リリース用ワークフローを追加しています。
* ``pyproject.toml`` と ``uv.lock`` を追加し、uv での環境構築に対応しています。
* 配布ページは ``ghpages_frontend/`` で管理し、GitHub Pages に公開します。

ドキュメント
~~~~~~~~~~~~

``INSTALL.rst`` と ``UPGRADE.rst`` は、PyPI ではなく本フォークの wheel を使う手順に書き換えています。
Wiki 同梱の ``TracInstall`` と ``TracUpgrade`` も同様です。本家 1.6.x からの移行手順を含みます。

バージョンと入手
----------------

リリースは Git タグで管理します。タグの書式と wheel のバージョンは、次のように別のルールです。

* 正式版: タグ ``vX.Y.Z`` → wheel のバージョン ``X.Y.Z``
* 開発版: タグ ``vX.Y.Z-dev-YYYYMMDD`` → wheel のバージョン ``X.Y.Z.devYYYYMMDD``

タグの ``-dev-`` は wheel では ``.dev`` に変換されます。タグ名から wheel の版を推測せず、
リリースワークフローが出力した版を使ってください。

* 開発版はタグを付けるとリリースワークフローが wheel を作り、GitHub Releases にプレリリースとして置きます。
* 正式版はまだ公開していません。
* ``setup.cfg`` の ``version = 1.8.0`` と ``[egg_info] tag_build = .dev0`` は、タグを使わないビルドの版（``1.8.0.dev0``）を決めるものです。リリースワークフローは ``tag_build`` を削除し、タグから版を設定するため、配布版には使われません。
* 動作には Python 3.13 以上が必要です。

ライセンス
----------

本フォークは本家と同じく **Modified BSD License** で配布します（ ``COPYING`` を参照）。

著作権表示は次のとおりです。

.. code-block:: text

   Copyright (C) 2003-2026 Edgewall Software
   Copyright (c) 2006-2026 update it, Inc.
   All rights reserved.

本家の著作権表示（Edgewall Software）は変更せず、update it, Inc. の表示を追加しています。
再配布や改変の際は、著作権表示・条件・免責の文言を保持し、著作権者の名前を推奨や宣伝に使わないでください。

依存パッケージは、それぞれ独自のライセンスで配布されています。詳細は ``uv.lock`` と各パッケージの配布物を確認してください。
なお、これは一般的な案内であり、法的な助言ではありません。

インストール
------------

インストール手順は ``INSTALL.rst`` を参照してください。アップグレードは ``UPGRADE.rst`` を参照してください。

開発者向けのビルドとテストは次のとおりです。

.. code-block:: console

   $ uv sync --no-install-project
   $ make PYTHON="uv run --no-sync python" compile
   $ uv sync
   $ make PYTHON="uv run python" unit-test     # 単体テスト
   $ make PYTHON="uv run python" wheel         # 翻訳込みの wheel を dist/ に生成

ブラウザテストは ``make functional-test`` 、両方は ``make test`` です。

開発環境の作成例は次のとおりです。

.. code-block:: console

   $ mkdir -p ./temp
   $ uv run trac-admin ./temp/test-env initenv
   $ make server env=./temp/test-env port=8000

貢献
----

変更は本リポジトリ（ ``github.com:updateit-co-jp/udi-custom-trac`` ）に対して行います。
本家 Trac へのプルリクエストは行いません。

本家 Trac
---------

* Web サイト: https://trac.edgewall.org/
* 本家のリリース情報と Wiki は本家サイトを参照してください。
