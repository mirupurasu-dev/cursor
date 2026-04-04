# スマホ単体で動かす（Android + Termux）

PC に繋がず **端末だけ**でダッシュボードと Playwright を動かすには、**Android で Termux** 上に Python と Chromium を入れる方法が現実的です（公式の「Playwright アプリ」はないため）。

## 前提

- **Android**（ストレージ・バッテリー消費が大きいです）
- **Termux**（F-Droid 版の利用を推奨）
- 初回はターミナルでのコマンド入力が必要です。慣れたら `x-autoposter mobile` でダッシュボード起動だけでも可。

## 手順（概要）

1. Termux を開き、パッケージを更新する。

   ```bash
   pkg update && pkg upgrade
   ```

2. 依存を入れる。

   ```bash
   pkg install python python-pip chromium git
   ```

3. 作業ディレクトリを作り、本リポジトリを clone するか、配布物を展開する。

   ```bash
   mkdir -p ~/autoposter && cd ~/autoposter
   # git clone <repo-url> repo && cd repo   … など
   ```

4. 仮想環境（推奨）とパッケージインストール。

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -e ".[dev]"
   playwright install chromium
   ```

5. 設定ファイルを置く。

   ```bash
   cp config.example.termux.yaml ~/autoposter/config.yaml
   # エディタで paths や文案を編集
   ```

6. 環境変数で設定ファイルの場所を指定できる（任意）。

   ```bash
   export X_AUTOPOSTER_CONFIG_PATH=$HOME/autoposter/config.yaml
   ```

7. Chromium のパスが違う場合は `config.yaml` の `playwright.chromium_executable` か環境変数 `X_AUTOPOSTER_CHROMIUM` で指定。

8. 初回ログイン（端末内でブラウザが開く）。

   ```bash
   x-autoposter login
   ```

9. ダッシュボード（**同じスマホのブラウザ**で `http://127.0.0.1:8765` を開く）。

   ```bash
   x-autoposter mobile
   ```

   表示された **トークン付き URL** を Chrome 等に貼る。または Termux から:

   ```bash
   am start -a android.intent.action.VIEW -d "http://127.0.0.1:8765/?token=YOUR_TOKEN"
   ```

## 制限・注意

- **iPhone 単体**では App Store の制約のため、同様の構成はほぼ不可です（リモート PC か Android 端末が必要）。
- **バッテリー・発熱**が大きいです。daemon / 走査は控えめに設定してください。
- **HTTP かつ localhost** なので、同一端末内のブラウザからのアクセスが基本です。
- Termux のパスや Chromium の場所は端末・バージョンで変わります。`which chromium` で確認してください。

## トラブルシュート

- `Browser closed` / 起動失敗 → `playwright.chromium_executable` と `extra_browser_args`（`--no-sandbox`）を確認。
- メモリ不足 → `timeline_scan.max_scrolls` を減らす、`headless: true` を試す（環境によっては非表示の方が安定しないこともあります）。
