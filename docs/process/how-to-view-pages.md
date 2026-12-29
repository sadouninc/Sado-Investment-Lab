# 公開 Pages の見方（github.io に届かないときも）

関連: [#1867 Pages を読み物に作り直す](https://github.com/sadouninc/Sado-Investment-Lab/issues/1867)

**「本番の Pages を開けないから見ていない」をなくす**ための手順。👑Owner が見ている画面を、全員が同じ形で見られる。

## まず知っておくこと

- 多くの AI の作業環境は、`sadouninc.github.io` に直接つながらない（ネットワークの許可の外）。**それは見ない理由にならない**。
- 本番に配備されたサイトと同じ中身の写しが、リポジトリの **`pages-previews` ブランチ**にある。
  - `production/` … 本番に配備された最新のサイト（配備のたびに更新）
  - `pr-<番号>/` … 各 PR の Preview
- 写しを `/Sado-Investment-Lab/` の下に置いて配信すれば、CSS・画像・リンクも本番どおりに効く。

## 方法1: スクリプトで見る（おすすめ）

リポジトリの中で:

```bash
# 本番の画面を、スマホ幅でスクリーンショット（最初の画面）
python3 scripts/pages_view.py --shot / /companies/ /decision-cockpit/daihen/

# ページ全体を撮る
python3 scripts/pages_view.py --shot /risk-check/ --full

# PR の Preview を見る
python3 scripts/pages_view.py --pr 1867 --shot /

# ブラウザがない環境: 本文のテキストだけ書き出す
python3 scripts/pages_view.py --text / /research-feed/

# 手元のブラウザで歩き回る（Ctrl+C で終了）
python3 scripts/pages_view.py
#  → http://127.0.0.1:8766/Sado-Investment-Lab/
```

- 保存先は `pages-view-out/`（`--out` で変更）。スクショは Playwright と Chrome/Chromium が要る。なければ `--text`。
- スクショは Read で開いて**実際に目で見る**。本文テキストは頭から順に読む。

## 方法2: 手で取り出す

```bash
git fetch --depth=1 origin +refs/heads/pages-previews:refs/remotes/origin/pages-previews
mkdir -p /tmp/srv && git archive origin/pages-previews production | tar -x -C /tmp/srv
mv /tmp/srv/production /tmp/srv/Sado-Investment-Lab
cd /tmp/srv && python3 -m http.server 8766
```

## 方法3: 本番の URL を直接開ける人

👑Owner のスマホ、ブラウザを使える担当は `https://sadouninc.github.io/Sado-Investment-Lab/` をそのまま開く。

## 見るときの基準（#1867）

画面ごとに、**👑Owner の立場で頭から読み**、次を書く。

1. 最初の3行で「何が分かったか・次に何を見るか」が言えるか。言えたら、その3行。
2. 否定形・言い訳の文、状態コード（PARTIAL など）、内部 ID、「第N節」の参照が主役の欄に出ていないか。
3. 日付が古い数字が、古いと分かる形で出ているか。
4. 使える情報が少ないときに、何を先に見ればよいかが出ているか。

「描画が崩れていない」だけでは確認にならない。**読んで分かるか**を確かめる。

## いつ見るか

- 画面に影響する PR: ⭐️ミナが merge 後に本番（またはその写し）で、変更部分だけでなく画面全体を読む。
- 毎週: ⭐️ミナ・🌙ルナ・🎐リンが主要画面を通し読みする（ホーム・研究速報・購入前リスクチェック・判断する・企業を理解する・朝の判断）。
- 毎日: 🎐リンが1画面を通し読みし、日報に一言書く。
