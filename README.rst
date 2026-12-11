trac moon
=========

trac moon は、本家 Trac を基に update it が保守しているフォーク版です。
チケット管理、Wiki、Git / Subversion のリポジトリ連携という Trac の機能はそのままに、
性能と入力の安全性を中心に手を入れています。

公式サイト: https://updateit-co-jp.github.io/udi-custom-trac/

本家 Trac とは別の配布物です。本家の情報は https://trac.edgewall.org/ を参照してください。

フォークの経緯
--------------

* 基点は本家 Trac 1.7.1dev 系のコミット ``fe3d8439f`` （2026-11-14）です。
* 2026-11-27 からフォーク独自の変更を加えています（基点以降で 120 コミット（マージを含む））。
* ``setup.cfg`` の版は ``1.8.0`` です。タグを使わないビルドの版は ``1.8.0.dev0`` になります。
  配布版の決め方は「バージョンと入手」の節を参照してください。

本家との主な違い
----------------

開発環境と実行環境に ``uv`` を導入しています（ ``pyproject.toml`` と ``uv.lock`` ）。

添付ファイル・リポジトリブラウザー・リビジョン差分のテキスト表示で、
「文字コード」から自動判定、システム設定、または Windows-31J (CP932) などを選べます。
差分ではファイルごとに変更前・変更後の文字コードを表示します。
自動判定では BOM などの手がかりを優先します。テキストとして認識されたファイルは、
バイトの並びと内容から判定できる場合に限り、BOM のない UTF-16 も表示します。
文字コードの判定結果は手動で変更できます。
切り替えは表示だけに反映され、元ファイルやダウンロード、差分ファイルには影響しません。

既存の Trac 認証と権限を使い、チケット・コメント・Wiki を読み取る
`trac-mcp <doc/trac-mcp.md>`_ を利用できます。既定では無効です。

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

日本語で新規セットアップするには、初期設定ファイル（例 ``./temp/ja.ini``）
に次の内容を記入します。

.. code-block:: ini

   [trac]
   default_language = ja

そのファイルを指定して環境を作成します。

.. code-block:: console

   $ uv run trac-admin ./temp/test-env-ja initenv "プロジェクト名" sqlite:db/trac.db --config=./temp/ja.ini

Wiki のトップページ、練習ページ、利用ガイドなどが日本語で作成されます。
日本語版が同梱されていないリファレンスは英語で利用できます。
既存環境で設定を変更した場合は、次回の ``wiki upgrade`` で同梱ガイドに反映されます。
編集用の ``WikiStart`` と ``SandBox`` は新規作成時にだけ設定されます。

貢献
----

変更は本リポジトリ（ ``github.com:updateit-co-jp/udi-custom-trac`` ）に対して行います。
本家 Trac へのプルリクエストは行いません。

本家 Trac
---------

* Web サイト: https://trac.edgewall.org/
* 本家のリリース情報と Wiki は本家サイトを参照してください。
