# x-autoposter

公式 X API を使わず、**Playwright** でブラウザ操作しつつ投稿キュー・タイムライン走査（参考用）・**ローカルダッシュボード**をまとめた CLI ツールです。要件の詳細は [docs/requirements-x-auto-poster.md](docs/requirements-x-auto-poster.md) を参照してください。

## 前提

- Python 3.11+
- 利用は **X の利用規約・法令・表現規制**に従うこと（相互フォローの自動化はしません。第三者投稿の無断同一文面の自動投稿もしません）。

## セットアップ

```bash
python3 -m pip install -e ".[dev]"
python3 -m playwright install chromium
cp config.example.yaml config.yaml
# config.yaml の accounts[].user_data_dir などを編集
```

## 初回ログイン（セッション保存）

```bash
python3 -m x_autoposter.cli login --account default
```

開いた Chromium で X にログインし、ターミナルが止まったら **デバッグツールバーで Resume**（`page.pause()`）するか、ウィンドウを閉じて終了してください。

## ダッシュボード（ローカル）

```bash
x-autoposter dashboard
# または
python3 -m x_autoposter.cli dashboard
```

表示された URL の `token=` をブラウザで開くか、ログイン画面に貼り付けます。トークンは `data/dashboard_token.txt` に保存されます（`config.yaml` の `dashboard.secret_token` で固定も可）。

### スマホから使う（同じ Wi‑Fi）

1. PC で `x-autoposter dashboard --lan` を実行する（または `config.yaml` で `dashboard.bind_all_interfaces: true`）。
2. ターミナルに出る **スマホ用 URL**（PC の LAN IP）をスマホのブラウザで開く。
3. ログイン後、**クイック**（`/quick`）をブックマークまたはホーム画面に追加すると操作しやすいです。
4. **HTTP + トークン**のため、公共 Wi‑Fi では使わないでください。

### スマホ単体（PC 不要・Android）

**Android + Termux** 上で Python・Chromium・本ツールを動かし、同じ端末のブラウザから `http://127.0.0.1` のダッシュボードを開きます。

- 手順は [docs/MOBILE_TERMUX.md](docs/MOBILE_TERMUX.md) を参照
- 設定例: [config.example.termux.yaml](config.example.termux.yaml)（`playwright.chromium_executable` と `extra_browser_args`）
- 起動: `x-autoposter mobile`（localhost 固定でダッシュボード）

**iPhone 単体**で同じことは事実上できません（ブラウザ拡張やショートカットだけでは Playwright 相当の自動投稿は不可）。代替は別端末（Android タブレット等）かリモート実行です。

## CLI 例

```bash
# 投稿をキューへ（早い順で実行）
x-autoposter schedule "本文テスト" --account default

# メディア・引用（Quote）付き（引用はツイートURLを開いて引用メニューを試行）
x-autoposter schedule "コメント" --media /path/a.jpg --quote "https://x.com/user/status/123"

# 成長テンプレを1件キューへ（クールダウン・1日上限あり）
x-autoposter growth-enqueue
# growth_phase: false のとき
x-autoposter growth-enqueue --force

# config.yaml の growth_phase を切替
x-autoposter growth-phase --on
x-autoposter growth-phase --off

# 下書きを承認してキューへ
x-autoposter approve-draft <draft-uuid>

# 次の1件を投稿
x-autoposter run-once

# 定期実行（ポーリング）
x-autoposter daemon --interval 120

# タイムライン走査（いいね/RP 指標は UI に依存し未表示のこともある）
x-autoposter timeline-scan
```

## テスト

```bash
python3 -m pytest tests/ -q
```

## 設定のポイント

- `rate.post_window_*` … 指定したローカル時間帯外は `run-once` / daemon がスキップ（キューは消化されない）。
- `post.max_retries` … 投稿失敗時にジョブを `pending` に戻して再試行（回数上限で `failed`）。
- `timeline_scan.score` … いいね/RP の重み・最小値・キーワードで候補をフィルタ。
- `template_variables` と本文中の `{{date}}` 等 … キュー投入時・実行時に展開。

## 注意

- クリックは **要素の `.click()` ではなく**、バウンディングボックス内の座標へ曲線的に `mouse.move` したうえで `mouse.click(delay=…)` する実装です（`playwright.human_like`）。速さは `config.yaml` で調整できます。
- X の DOM は頻繁に変わるため、`config.yaml` の `timeline_scan.article_selector` や `playwright_ops` の操作は**メンテが必要**になることがあります。
- 本リポジトリは自動化の枠組みを提供するものであり、誤用によるアカウント制限・法的問題について作者は責任を負いません。
