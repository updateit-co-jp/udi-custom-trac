MCP を有効化して運用する
================================

MCP は、Codex CLI などから Trac のチケット、コメント、Wiki を読み取るための任意機能です。
**既定は無効です。新規導入や本家 Trac 1.6.x からの移行では有効化しません。**
標準の Web 画面が動作してから、必要なプロジェクトだけで設定します。MCP のためのデータベース移行は不要です。

MCP が提供するのは読み取りだけです。チケットの更新、添付ファイルの取得、Wiki マクロの実行はできません。
Trac の閲覧権限はそのまま適用され、検索の対象はチケットの件名・本文と Wiki の名前・現行本文です。
コメントはチケットを指定して一覧を取得でき、全文検索の対象にはなりません。

1. 対応版と認証方式を確認する
--------------------------------------------

- MCP を収録した trac moon の wheel を使います。利用中の版のリリースノートで収録を確認してください。
  GitHub Pages にこのガイドがあることは、現在ダウンロードできる wheel に収録済みであることを意味しません。
- 例では公開 URL を ``https://trac.example.com/project-a`` とします。
  MCP の接続先は末尾に ``/mcp`` を付けた ``https://trac.example.com/project-a/mcp`` です。
- ``/mcp`` 自体を Web サーバーまたは信頼する認証ゲートウェイで保護します。認証された本人の名前を WSGI の
  ``REMOTE_USER`` に渡し、その名前が Trac の認証結果と一致する構成が必要です。
  クライアントが送るヘッダーをそのまま本人情報に使わないでください。Trac のログイン Cookie だけでは接続できません。
- 本番は HTTPS を使います。TLS を手前で終端する場合も、信頼できる設定から WSGI に
  ``wsgi.url_scheme=https`` が届き、バックエンドに外部から直接接続できないことを確認します。

.. important::

   `標準のインストール手順 <install.html>`__ と `HTTPS 公開ガイド <https.html>`__ の
   ``tracd --basic-auth`` は、単体では ``/login`` だけを認証します。
   HTTPS にしただけでも、Apache のリバースプロキシを追加しただけでも、``/mcp`` の認証条件は満たしません。
   既に認証済みユーザーを WSGI に渡せる基盤を使うか、管理者が先にその構成を用意してください。

標準の tracd 構成から進む場合
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

同じプロジェクトを Apache + mod_wsgi で配信する方法を、まず検証環境で試します。
標準インストール例を使った場合は、Trac の OS ユーザーで既存の作業ディレクトリに移動し、
対象プロジェクトの WSGI スクリプトを生成します。パスは実環境に合わせてください。

.. code-block:: sh

   cd ~/udi-custom-trac
   uv run --no-project trac-admin "$PWD/project" deploy "$PWD/wsgi-deploy"

生成された ``wsgi-deploy/cgi-bin/trac.wsgi`` を、Apache の ``WSGIScriptAlias`` で
対象の URL に割り当てます。詳しくは同梱の
`TracModWSGI のスクリプト生成と URL 割り当て <https://github.com/updateit-co-jp/udi-custom-trac/blob/main/trac/wiki/default-pages/TracModWSGI#L7-L82>`__ を参照してください。
mod_wsgi は Trac の仮想環境の元になった Python と同じインストールを使う必要があります。
デーモンモードでの仮想環境の指定方法と実行ユーザーの権限は、
`mod_wsgi の仮想環境の手順 <https://modwsgi.readthedocs.io/en/master/user-guides/virtual-environments.html>`__ を参照してください。

同じ URL を従来の ``ProxyPass`` と ``WSGIScriptAlias`` の両方には割り当てません。
切り替え前の設定を控え、検証用の URL で既存のログイン・閲覧権限・添付を確認してから切り替えます。
検証にはテスト用データを使い、本番の同じデータに両経路から同時に書き込ませないでください。

2. MCP の URL を保護する
--------------------------------------------

Apache が HTTPS と mod_wsgi の両方を担当し、対象の Trac がすでに ``/project-a`` に割り当てられている場合の例です。
認証に使うファイルは実環境のものに置き換えます。既存の LDAP や SSO を使う場合は、
下の Basic 認証に置き換えず、既存の認証が ``/mcp`` にも適用されるように設定してください。

.. code-block:: apache

   <LocationMatch "^/project-a/mcp$">
       AuthType Basic
       AuthName "Trac MCP"
       AuthBasicProvider file
       AuthUserFile /etc/trac/htpasswd
       AuthMerging And
       Require valid-user
   </LocationMatch>

この断片は、対象 URL に既存の許可条件と本人認証の両方を適用する例です。
Apache の既定の ``AuthMerging Off`` では、認可条件をこの節に書くと前の節の条件が置き換わる場合があります。
例の ``AuthMerging And`` は、Apache の設定の適用順で直前に有効な認可条件と組み合わせます。
既存の IP 制限やグループ制限が実際に適用されるか確認し、複数の制限がある場合は、必要な条件を
同じ節の ``<RequireAll>`` にまとめるなどして保持してください。
`Apache の AuthMerging の仕様 <https://httpd.apache.org/docs/2.4/mod/mod_authz_core.html#authmerging>`__ も参照してください。

Apache では ``sudo apache2ctl configtest`` の成功後に ``sudo systemctl reload apache2`` で反映します。
構文チェックだけで済ませず、許可された本人が接続でき、資格情報があっても既存の許可範囲外では接続できないことを検証します。
Apache が認証した利用者名は mod_wsgi が ``REMOTE_USER`` として渡すため、資格情報そのものを Trac に渡す必要はありません
（`mod_wsgi の認証資料 <https://modwsgi.readthedocs.io/en/master/user-guides/access-control-mechanisms.html#http-user-authentication>`__）。
リバースプロキシを経由する場合は、入口で認証するだけでなく、最終的な WSGI で本人名と HTTPS が認識されることを確認します。

3. 対象環境の trac.ini を変更する
--------------------------------------------

対象の ``conf/trac.ini`` を控えとして保存し、既存の各セクションに次の項目を追記または変更します。
たとえばプロジェクトごとに ``conf/trac.ini`` がある構成では、共通の継承設定ではなく対象環境のファイルで有効化します。
``base_url`` には ``/mcp`` を付けません。``debug_sql = true`` の環境では MCP は動作しません。

.. code-block:: ini

   [trac]
   base_url = https://trac.example.com/project-a
   debug_sql = false

   [components]
   tracopt.mcp.web_ui.* = enabled

   [trac-mcp]
   enabled = true
   max_page_size = 50
   max_request_bytes = 32768
   max_response_bytes = 262144
   request_timeout = 20
   max_concurrent_requests = 4
   audit_log = true

編集後、Trac を実行しているサービスまたは WSGI ワーカーを運用手順に従って再読み込みし、変更を反映します。
ブラウザーなどから ``Origin`` が送られる場合は、``base_url`` と同じスキーム・ホスト・ポートである必要があります。

4. Codex CLI から確認する
--------------------------------------------

`Codex の MCP 設定 <https://learn.chatgpt.com/docs/extend/mcp?surface=cli>`__ に従って、
利用者の ``~/.codex/config.toml`` に接続先を追加します。
次の例は既存の認証入口が ``Authorization`` ヘッダーを受け取る場合です。

.. code-block:: toml

   [mcp_servers.trac-mcp]
   url = "https://trac.example.com/project-a/mcp"
   env_http_headers = { Authorization = "TRAC_MCP_AUTHORIZATION" }

``TRAC_MCP_AUTHORIZATION`` には、認証入口が受け取るヘッダーの値を、承認済みの秘密情報管理手段で渡します。
共有設定、Git、履歴、チャットに値を書かないでください。この機能自体は OAuth のログインやトークン発行を提供しません。

1. Codex の ``/mcp`` に ``trac_search``、``trac_get_ticket``、
   ``trac_list_ticket_comments``、``trac_get_wiki_page`` が表示されることを確認します。
2. テストデータでチケットの検索・本文取得・コメント取得・Wiki の取得を試します。
   権限が異なる2人で同じ対象を開き、MCP と Web 画面で閲覧の可否が一致することを確認します。
   認証情報がない状態では取得できず、ほかの Trac 環境では意図せず有効になっていないことも確認します。
3. 本番データを読む前に、クライアントが検索結果や本文を送るモデルの接続先とログ・トレースの設定を確認します。
   Trac や Codex CLI が手元で動いていても、推論までローカルで行われるとは限りません。

5. 監視と切り戻し
--------------------------------------------

監査ログには利用者・結果・件数・処理時間などが記録されます。管理者に閲覧を限定し、
Web サーバーやプロキシでも認証情報やリクエスト本文を記録しないようにします。
``max_concurrent_requests`` は環境・ワーカー単位です。``request_timeout`` は実行中の DB クエリを中断しないため、
必要に応じて入口でのレート制限・タイムアウトや DB 側のクエリの実行上限も設定します。

- **401**: MCP の URL が認証対象か、``REMOTE_USER`` が Trac の利用者名と一致するかを確認します。
- **403**: HTTPS が WSGI に伝わっているか、``Origin`` と ``base_url`` のオリジンが一致するかを確認します。
- **404**: コンポーネントと ``enabled`` の両方、環境パスと ``/mcp`` を確認します。
- **405**: URL をブラウザーで直接開いてもツールの接続確認にはなりません。MCP クライアントは JSON を POST します。
- **429 / 503**: 429 は同時実行上限、503 は ``base_url`` の設定や ``debug_sql`` を確認します。

停止する場合は対象環境の ``[trac-mcp]`` を ``enabled = false`` に戻し、ワーカーを再読み込みします。
認証を通したクライアントからも MCP が使えず、標準の Web 画面は従来どおり使えることを確認します。
MCP 用に追加した Web サーバー設定や資格情報が不要になった場合は、ほかの用途に影響しない範囲で撤去します。

`実装仕様と設定の詳細 <https://github.com/updateit-co-jp/udi-custom-trac/blob/main/doc/trac-mcp.md>`__
