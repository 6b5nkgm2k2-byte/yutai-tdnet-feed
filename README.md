# 優待ナビのTDnet自動更新

このフォルダをGitHubの公開リポジトリとして登録すると、GitHub Actionsが日本時間の毎日19時にTDnetを取得します。MacやCodexの定期タスクを動かし続ける必要はありません。開始時刻はGitHub側の混雑で遅れる場合があります。

## 初回設定（Mac）

MacにHomebrewとGitHubアカウントを用意します。アーカイブを展開し、このREADMEがあるフォルダをターミナルで開いて実行します。

```sh
brew install gh
eval "$(/opt/homebrew/bin/brew shellenv)"
gh auth login --hostname github.com --web --git-protocol https --scopes workflow
git init -b main
git add -- .github/workflows/tdnet.yml scripts/tdnet-review.py tdnet.json README.md
git commit -m "Set up TDnet data refresh"
gh repo create yutai-tdnet-feed --public --source=. --remote=origin
git -c credential.helper= -c 'credential.helper=!gh auth git-credential' push -u origin main
gh repo view --web
```

Gitが名前とメールの未設定を知らせた場合は、このリポジトリで `git config user.name "自分の名前"` と `git config user.email "GitHubに登録したメールまたはGitHubのnoreplyアドレス"` を設定してから、コミット以降を再実行します。公開されるのはこのフォルダ内でコミットした取得スクリプト・設定・TDnet一覧だけです。サイト本体、IRの非公開レポート、認証情報は含めません。

GitHubで **Actions → Refresh TDnet disclosures → Run workflow** を選び、初回実行が成功したらリポジトリのURLを共有してください。優待ナビの配信先には `https://raw.githubusercontent.com/<アカウント>/yutai-tdnet-feed/main/tdnet.json` を設定します。以降のデータ更新にサイトの再公開は不要です。

## 運用

取得や検証に失敗した場合は、前回のJSONを保持します。同じ発表一覧の場合はコミットしません。取得した見出しと公式PDFリンクは公開されます。PDFの内容確認は別工程です。公開リポジトリの定期実行は長期間操作がないとGitHub側で停止する場合があり、その場合はActions画面で再開します。
