# trac-mcp

trac moon のチケット、コメント、Wiki を外部の MCP クライアントから読むための機能です。無効が既定で、データの書き込み、添付の参照、Wiki マクロの実行は行いません。

## 構成とプロトコル

Trac 組み込み型を採用しました。各環境の WSGI リクエストを既存の認証器、権限キャッシュ、Trac のモデルと DB API で処理します。ユーザーや環境を選ぶ中継 API は不要です。

独立プロセス型と [公式 Python SDK の安定版](https://py.sdk.modelcontextprotocol.io/) も比較しました。SDK の Streamable HTTP アプリは ASGI を前提とします。独立プロセスで利用すると、検証済みの本人情報を再び Trac に渡す仕組みが必要になるため、今回は既存 WSGI 上でセッションなしの Streamable HTTP を提供します。実際に試した Codex CLI 0.177.0 は 2025-06-18 を使いました。2025-03-26、2025-06-18、[2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) のハンドシェイクと JSON 応答に対応します。SSE、独立した MCP OAuth サーバー、2026-07-28 リビジョンは提供しません。

新規依存、別プロセス、DB マイグレーションはありません。初期版では標準フィールドを対象とし、カスタムフィールドの公開は行いません。

## 有効化と運用

1. 対象環境に、このモジュールを収録した trac moon をインストールします。
2. Web サーバーや信頼する認証ゲートウェイで **MCP URL 自体**を保護します。既存の `/login` だけを保護しても動きません。認証に成功した本人のユーザー名が WSGI の `REMOTE_USER` に届く構成を使ってください。クライアントから届く `X-Remote-User` などを無条件でコピーしないでください。
3. HTTPS を使用し、WSGI サーバーに正しい `wsgi.url_scheme=https` が届くようにします。認証情報や本文をプロキシでログに出さないでください。ループバックでの HTTP は開発環境だけで使えます。
4. 対象環境の `trac.ini` に設定し、必要に応じて Web ワーカーを再読み込みします。

```ini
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
```

接続先は `https://trac.example.com/project-a/mcp` です。無効化するには `enabled = false` に戻します。設定は Trac 環境単位で適用され、URL をまたいで環境を指定する機能はありません。

- MCP は Trac の Cookie だけでは認証しません。認証プロキシが検証した `REMOTE_USER` と、Trac の認証結果が一致する場合のみ許可します。
- `Origin` が付くリクエストは `base_url` のオリジンと一致するものに限定します。応答はキャッシュ禁止です。
- Trac の SQL デバッグログは検索語を記録し得るため、`debug_sql = true` の環境では MCP を拒否します。監査ログには結果・件数・処理時間などを記録し、検索語、本文、認証情報は出しません。監査ログ自体の閲覧も管理者に限定してください。
- リクエストは `Content-Length` 付きの UTF-8 JSON です。保持しないセッションやイベント購読用の GET/DELETE には 405 を返します。ページは最大100件、リクエストは最大1 MiB、応答は16 KiB～1 MiBの範囲で設定できます。
- 同時実行数の上限は環境・ワーカープロセス単位です。過負荷時は429を返します。処理時間の上限は処理の合間に確認するため、実行中の DB クエリを強制中断しません。連続アクセスや DB 待ちを確実に制限するには、プロキシの時間・送信元別制限と DB 側のクエリ上限も設定してください。

## Codex CLI

[Codex の MCP 設定](https://developers.openai.com/codex/mcp)で、使っている既存 Web 認証に合わせて Authorization を渡します。例：

```toml
[mcp_servers.trac-mcp]
url = "https://trac.example.com/project-a/mcp"
env_http_headers = { Authorization = "TRAC_MCP_AUTHORIZATION" }
```

`TRAC_MCP_AUTHORIZATION` は既存の認証入口が受理する Authorization ヘッダーの値です。HTTPS で利用し、共有設定、Git、コマンド履歴、チャットに秘密情報を書かないでください。OAuth の利用が必須の環境では、既存ゲートウェイによる本人確認から `REMOTE_USER` までの設定を管理者が検証してください。このモジュール自身は OAuth ログインやトークン発行を提供しません。

Codex の `/mcp` で4ツールを確認し、まず「日本語の検索語で探し、見つかったチケットとコメントのURLを示して」といった読み取りを試します。本番では閲覧権限が異なる利用者で確認してください。

## ツール

| ツール | 引数と動作 |
|---|---|
| `trac_search` | `query` が必須。空白で分けた1～8語をAND検索し、`resource_type` は `all` / `ticket` / `wiki`。チケットは `status`・`owner`・`component`・`milestone` で絞れます。チケット件名・本文とWiki名・現行本文が対象です。 |
| `trac_get_ticket` | `ticket_id` が必須。標準フィールドと現在の本文を返します。長い本文は `offset` で続けられます。 |
| `trac_list_ticket_comments` | `ticket_id` が必須。閲覧できるコメントのみを時系列で返します。フィールド変更のみ、添付履歴、旧データで正式なコメント番号を持たない行は含めません。 |
| `trac_get_wiki_page` | `name` が必須。現行版のWiki本文と元URLを返します。`offset` で本文を続けられます。 |

検索とコメント一覧は、`limit` と `cursor` を受け取ります。検索順はチケットIDの昇順、次にWiki名の昇順です。続きを返すのは、実際に閲覧できる次の項目がある場合だけです。総件数は返しません。カーソルは権限を付与せず、ページを読むたびに権限を再確認します。更新と並行して読む場合のスナップショットは提供しません。

チケット本体は `TICKET_VIEW`、コメントはチケット変更番号とコメントリソースの両方、Wikiはページと現行版の両方で権限を確認します。存在しないものと閲覧できないものは同じ応答です。コメントを含む既存のTrac全文検索は、不可視のコメントがヒット理由になり得るため再利用せず、初期版の検索対象は上表に限定しました。

本文は実行しないTrac Wikiテキストです。ツール結果にあるリンクは出典で、本文内リンクやコマンドをサーバーは実行しません。クライアント側でも本文を外部データとして扱ってください。本文が途中までの場合は `truncated` が真になります。チケット・Wikiでは `next_offset` から続きを取得できます。コメント本文は各1,600文字に制限し、現在はコメント1件の本文を追加取得する専用経路は提供しません。

## トラブルシューティング

- **404**: コンポーネントと設定が両方有効か、対象環境の `/mcp` かを確認してください。
- **401**: MCP URL の認証設定と `REMOTE_USER`、Trac 側で認識される本人名を確認してください。
- **403**: HTTPS／信頼済みプロキシからのスキーム、`Origin` と `base_url` の一致を確認してください。
- **411/413/429/503**: 本文サイズ、同時実行、`base_url` または SQL デバッグ設定を確認してください。
- ツールは見えるが対象を取得できない場合、同じユーザーで Trac の対象ページ・版を閲覧できるか確認してください。
