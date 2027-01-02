"""#1399 (#1395 S3): 購入前リスクチェック /risk-check/ の Pages 生成。

担当: 🪐ソラ（SORA_SCHEDULED）
種別: Implementation

S1 の read model（``scripts/risk_check/build_security_risk_index.py`` が作る
``data/generated/public/security-risk-index.json``）を同じサイトの静的 JSON として
``site-src/risk-check/`` に置き、銘柄コードを入れるとその場で根拠を表示するページを作る。

守ること（#1395 公開範囲・#1399 仕様）:

* 入力は保存も送信もしない。ページの JavaScript が使う通信は、同じフォルダの
  ``security-risk-index.json`` を読む ``fetch`` 1 つだけ。ストレージ API・cookie・
  URL（query / hash / history）への書き込み、外部への送信はしない。入力欄には
  ``name`` を付けず ``autocomplete="off"`` にする（フォーム送信や入力履歴に残さない）。
* 表示の順番は #1395「表示（30秒の順番）」: ① 銘柄名・データ時刻・情報の充足状況
  → ② 直接 / 間接の根拠 → ③ 次に決まること → ④ 織り込み UNKNOWN。
* 情報源の MISSING / STALE、根拠が 0 件であることを「問題なし」に見せない。
* 売買推奨・判定ラベル・合成点数を出さない。
* 既存の Design System（``design-system.css`` の ``codex-*`` 部品とトークン）だけを使う。

#1403（#1395 S3b）読みやすさの改善:

* ① の充足状況は 1 行の要約（「欠けている情報源があります（古い n / 対象外 n /
  確認できた n）」）にし、情報源ごとの明細は ``codex-disclosure`` で折りたたむ。
  STALE / MISSING / 状態不明があるときの警告文は折りたたみの外に常に出す。
* 時刻は ``YYYY-MM-DD HH:MM JST``（#1051 slice E）。日付だけの値は日付のまま。
  タイムゾーンの無い時刻は推測で変換せず、そのまま出す。
* 結果領域のフォーカス枠を見えるようにし、根拠なし・入力エラーでも結果へ移す。
* 間接の行に関係そのものの鮮度（``via.freshness`` / ``age_days``。無ければ
  「未評価（UNKNOWN）」）と、根拠の発生元（``origin``）を出す。

#1411（#1395 S3b）情報源の状態と、この銘柄の調査範囲を分ける:

* ① の中を「情報源の状態」（全銘柄で同じ）と「この銘柄の調査範囲」（read model の
  ``research_scope``）の見出しで分ける。
* 関係データが 0 件（``NOT_CURATED``）なら、間接の根拠が出ていないのはそのためで、
  リスクがないという意味ではないことを折りたたみの外に出す。関係ファイルが読めない
  （``UNKNOWN``）ときは理由つきで「確認できませんでした」と出す。
* 直接の根拠が 0 件の情報源は「見つかっていません」と書き、情報源が STALE / MISSING
  ならその状態を併記する（0 件を「該当なし」と断定しない）。

#1424（#1395 S5b）投資仮説と、崩れる条件:

* ② の後・③ の前に、その銘柄の投資仮説を「崩れる条件」から先に出す。
* 先に ``hypotheses_source.status`` を見る。``OK`` でない・項目が無いときは「確認
  できませんでした」とし、登録が無いこと（``OK`` で 0 件）と混ぜない。
* 崩れたかどうかは判定しない。観測が 0 件でも問題なしに見せない。
* ``INVALIDATED`` / ``RETIRED`` は「過去の仮説」として、現在の仮説の後に分けて置く。

#1441（#1395 S6）登録されているつながり:

* 「間接の根拠」の先頭に、その銘柄が出てくる関係データ（``relations``）を全件出す。
  先に根拠が見つかっていないつながりも、経路そのものを読めるようにする。
* 確度を経路の文より前に文字で出す。「未確認」は「未確認の経路」とし、太字にしない。
* 新しい順に3件を外に出し、残りは件数と「未確認」の件数を見出しに書いて折りたたむ。
* ``relations`` がない・件数が ``research_scope`` と合わないときは「確認できません」。
  先の根拠が 0 件でも「影響なし」とは書かない。

#1431（#1395 S5d）観測の中身:

* 「観測の状況」の下に、観測を新しい順に出す（支持／反証・日付・発行元・出典・note）。
* 新しい 3 件を出し、残りは折りたたむ。反証は 4 件目以降でも、いちばん新しいものを
  折りたたみの外に出す。折りたたみの中にも反証があれば見出しに件数を書く。
* 件数（支持 N件 / 反証 N件）と中身が合わないときは、中身を出さずにそう書く。
* #1436: 「崩れる条件に当たる」（``INVALIDATES``）と分類された反証は呼び分け、いちばん新しい
  ものを必ず折りたたみの外に出す。仮説が崩れたと画面が判定したわけではない。
* 次の確認日が無ければ「日付の決まった確認点なし」（ダイヘンのコックピットと同じ言い方）。``observations`` の無い古い JSON では何も足さない。

#1447 結果の先頭から読めるようにし、未確認を隠さない:

* 結果を出したら、結果欄へフォーカスを移し、その先頭を固定ヘッダーの下に合わせる。
* 情報源が ``coverage_confirmed: false``（OK / STALE のとき）なら、その行と、この銘柄の
  0 件の行に「一部の銘柄は日程を確認できていません」と出し、要約も欠けている側にする。
  どの銘柄が未確認かは read model に無いので、この銘柄が未確認だとは言わない。
* S2: 欠けている情報源の名前を、理由ごとに1行で折りたたみの外に出す。未確認の文は、
  予定（``events:``）の情報源とそれ以外で分ける。
* S3: その行の日付は途中で折り返さない。根拠データに無い銘柄では、銘柄が無いことは
  「根拠なし」の枠で言う。情報源の要約は、欠けが無ければ見出し「情報源の状態」と範囲の説明
  （``coverage_note``）だけにし（#1488 でこの欄の繰り返しをやめた。注意の見た目は残す）、
  欠けがあれば「欠けている情報源があります」と欠けの注意を優先する。

#1639 この銘柄を確かめたかを、情報源の状態と分けて出す（#1636 の ``security_confirmed``）:

* 上の未確認の文を出す箇所（情報源の明細の行・この銘柄の 0 件の行・先頭の内訳の業績の変化）で、
  この銘柄の ``coverage[source].security_confirmed`` が ``true`` なら「この銘柄は一次資料で確認済み」、
  ``false`` なら「この銘柄はまだ確認できていません」と言う。キーが無い（不明）ときは今の文のまま。
* 情報源の明細の行は、``true`` でも「ほかに確認できていない銘柄が残っている」ことを残す。
* 要約の「欠けている側」の判定から外すのは ``true`` の情報源だけ。``false``・不明は今のまま。

#1488 先頭の要約に、この銘柄そのものの根拠と、登録されたつながりの件数を分けて出す:

* 根拠データにある銘柄で、つながりを確認でき 1 件以上あるときだけ、先頭に
  「この銘柄そのものの根拠: N件。登録されているつながり: N件（うち未確認 N件）」の1文を出す。

#1555 銘柄コード入りで開く（コックピットなどからの導線）:

* URL のフラグメント ``#code=XXXX`` を読む（クエリではなくフラグメントにする。フラグメントは
  サーバーへ送られないので、「入力値は送らない」性質を保つ）。読むだけで、URL は書き換えない。
* 値は ``normalizeCode`` で正規化し、``CODE_RE`` に合うときだけ使う。合わない・空のときは何もしない
  （空の状態のまま。エラーも出さない）。
* 合うときは入力欄にそのコードを入れ、データの読み込みが終わった後に「根拠を表示」と同じ
  ``render()`` で結果を出す。読み込みに失敗したときは、今の失敗表示になる。入力欄は今のまま編集できる。

#1557 #1555 の後続（レビュー P3）:

* 読み込みの完了前に利用者が別のコードを入れていたら、フラグメントのコードで入力欄を上書きしない
  （入力欄が空か、正規化してフラグメントと同じ値のときだけ入れて結果を出す）。
* 結果の見出し（銘柄名・基準日）の近くに「別の銘柄を調べる」を置く。押すと入力欄へ移ってフォーカスする
  （ページ内リンクの既定動作を止めるので、URL のフラグメントは書き換えない）。
* フラグメントからの表示で ``render()`` が例外を出したら、既存の「読み込めません」の表示にする
  （未処理の例外にしない。「根拠を表示」の経路は変えない）。

#1559 #1557 の後続（PR #1558 レビュー P3）:

* 読み込みの完了前（完了時に立てる ``loaded`` がまだ偽）に「根拠を表示」が押されたら、
  「読み込めません」ではなく読み込み中の表示（既存の ``alertBox`` の ``normal``）を出す。
* 読み込み中に表示要求があったら、読み込み完了時に**その時点の入力欄の値**で結果を出す
  （入力欄が空か、正規化してフラグメントと同じ値なら従来の ``showHashCode()`` と同じ表示）。
  読み込みに失敗したら既存の「読み込めません」。要求がなければ従来の ``showHashCode()`` だけ。二重描画しない。
* ``render()`` の呼び出しは ``safeRender()`` 1 か所にまとめ、フォーム送信・既知銘柄ボタン・
  フラグメント・完了後の描画のすべてで、例外時は既存の ``showLoadFailed()`` にする。

#1395 S-DR 発掘台帳（``discovery_registry`` / ``securities[code].discovery_records``）:

* 台帳にだけある銘柄（``research_scope.discovery_status.status == "DISCOVERED_ONLY"``）は、結果の先頭（30秒欄）に
  「発掘研究あり・購入前の根拠は未収録」を出す。直接の根拠の 0 件の文も「未収録」と言い、
  「リスクなし」「根拠0件」と同じ読み方にしない。既知銘柄の一覧でも「根拠未収録」と分かるようにする。
* 「投資仮説と、崩れる条件」の後（10分欄）に「発掘の記録（原研究）」として、研究の状態・発掘日・
  原研究（Issue・コメント）へのリンク（#1690: 文字は「#n のコメント（原研究）」などの短い日本語、href は元の URL）・補足を出す（発掘者は read model に無いので出さない。仮説の提案者と同じ扱い）。仮説や根拠がある銘柄にも、台帳に行があれば出す。
* 台帳を読めない（``discovery_registry.status`` が ``OK`` でない）ときは「確認できません」と理由を出し、
  発掘の記録が無いこととは混ぜない。``discovery_registry`` の無い古い index では何も足さない。
* 台帳は根拠ではないので、件数の要約・内訳・情報源の状態は変えない。

#1877（#1647 S4 続き）研究速報だけがある銘柄（``research_scope.feed_only``）:

* 検索で選べる。見出しのカードの「根拠の内訳」の段落の代わりに、見出し・基準日の直下へ
  「研究速報が N件あります。ほかの情報源の材料はまだ集めていません ↓」を1行（太字の普通の段落）で出し、
  カードのすぐ下に既存の「研究速報（レビュー前）」欄を続ける（#1867: 否定形の注釈を重ねない。⭐️ミナ 6537987602）。
* 名前が ``null`` の銘柄は見出しを「銘柄コード 4063（名前は未登録）」にする（推測で埋めない）。
* 「調べられる銘柄」では「根拠あり」に混ぜず、「研究速報のみ・根拠未収録（N件）」の閉じた入れ子に分ける。
* 速報は根拠ではないので、件数の要約・内訳・情報源の状態は変えない。``feed_only`` の無い古い index では何もしない。

#1995（#1195 D7 続き）予定の情報源（``events:*``）の確認結果（``security_checks``、#1967）。画面に1行で出すのは
決算（``coverage["events:earnings"].security_check``）の確認結果だけ:

* 「次に決まること」が0件の枠で、確認結果があれば、枠の中の情報源の行より先（「0件」の直下）に1行で言い切る
  （``DATE_NOT_POSTED``＝まだ載っていない／``UNREACHABLE``＝開けず確かめられていない／``DATE_POSTED``＝載っているが
  この画面の予定には未着）。時刻は JST、出典は ``https://`` のリンク、``note`` は文字として出す。確認結果が無いときは今までどおり。
* 確認の記録だけがある銘柄（``research_scope.check_only``。決算以外の ``events:*`` の確認だけの銘柄も含む）も検索で選べ、
  見出しのカードに状態の1行を出し、
  すぐ下に「次に決まること」の欄を続ける。名前が ``null`` なら「銘柄コード 6524（名前は未登録）」。
  「調べられる銘柄」では「根拠あり」に混ぜず、「予定の確認のみ・根拠未収録（N件）」の閉じた入れ子に分ける。
* 確認結果は根拠ではないので、件数の要約・内訳・情報源の状態は変えない。``check_only`` の無い古い index では何もしない。

#1997（⭐️ミナ Design Gate D-P2-1・D-P3-1・D-P3-2）:

* 決算以外の予定の情報源（``coverage["events:economic"]`` など）の ``security_check`` も、「次に決まること」0件の枠で
  決算の1行の後に1行ずつ出す（情報源・確認日時・結果・出典）。決算の1行の文言・判定は変えない。
* 確認の1行は枠の定型文（淡い色）と分けて、既存の本文色（``--codex-text-primary``）で出す。新しいトークンは作らない。
* 確認の1行を持つ情報源の行だけ、先頭の「この銘柄の日程は未確認です。」を、何が無いのかを言う文
  （「この画面の予定には、この銘柄の日程がまだ入っていません。」）に替える。確認の1行が無い情報源の行は従来どおり
  （⭐️ミナ D-P2-1 6589367622: 確かめていない決算の情報源から「未確認」を消さない）。
"""

from __future__ import annotations

import html
import json
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
INDEX_FILE = ROOT / "data" / "generated" / "public" / "security-risk-index.json"
SITE_DIR = ROOT / "site-src" / "risk-check"
PAGE_FILE = SITE_DIR / "index.md"
# The page fetches this file name relative to /risk-check/ (same site only).
DATA_FILE_NAME = "security-risk-index.json"
REPO_BLOB_BASE = "https://github.com/sadouninc/Sado-Investment-Lab/blob/main/"

SUPPORTED_SCHEMA_VERSION = 1
REQUIRED_INDEX_KEYS = ("schema_version", "as_of", "source_coverage", "securities")

# 日本語の表示名。index に無い情報源キーはキーのまま表示する（推測で名付けない）。
SOURCE_LABELS = {
    "news_theme": "テーマ・ニュース（🍁カエデ）",
    "earnings_change": "業績の変化（🌅アサヒ）",
    "developing_signals": "進行中のシグナル",
    "research_notes": "研究ノート（03_Companies）",
    "relations": "銘柄どうしの関係データ",
    "events:earnings": "決算の予定（🌅アサヒ）",
    "events:economic": "経済指標の予定",
    "events:market_calendar": "市場カレンダー",
    "events:policy": "政策の予定（🍁カエデ）",
    "events:*": "イベントの予定",
}

KIND_LABELS = {
    "THEME_EVIDENCE": "テーマ・ニュース",
    "EARNINGS_CHANGE": "業績の変化",
    "DEVELOPING_SIGNAL": "進行中のシグナル",
    "RESEARCH_NOTE": "研究ノート",
    "EVENT": "予定",
}

RELATION_LABELS = {
    "SUPPLIER": "仕入先",
    "CUSTOMER": "顧客",
    "COMPETITOR": "競合",
    "SAME_THEME": "同じテーマ",
    "EXECUTIVE": "経営者",
    "REGULATED_BY": "規制",
    "PARTNER": "提携先",
    "SHAREHOLDER": "株主",
}

# 情報源の状態 → 表示文言と Design System の data-state。
# OK でも「リスクがない」とは書かない（確認できた、だけを言う）。
COVERAGE_STATES = {
    "OK": {"label": "確認できた", "state": "normal"},
    "STALE": {"label": "古い（STALE）", "state": "stale"},
    "MISSING": {"label": "見られなかった（MISSING）", "state": "unavailable"},
    # 理由は行の本文（read model の note）に任せ、チップは短くする（意味は変えない）。
    "NOT_APPLICABLE": {"label": "対象外", "state": "unknown"},
}

# ① の 1 行要約に出す順番と呼び方（欠けている側を先に出す）。
COVERAGE_SUMMARY_ORDER = (
    ("MISSING", "見られなかった"),
    ("STALE", "古い"),
    ("UNKNOWN", "状態不明"),
    ("NOT_APPLICABLE", "対象外"),
    ("OK", "確認できた"),
)

# #1447 S2: 欠けている情報源の名前を出す行の順番と呼び方。
COVERAGE_GAP_LINES = (
    ("MISSING", "見られなかった"),
    ("STALE", "古い"),
    ("UNKNOWN", "状態不明"),
    ("UNCONFIRMED", "一部が未確認"),
)

# #1411: この銘柄の関係データの整備状況 → 見出しと Design System の data-state。
SCOPE_RELATION_STATES = {
    "CURATED": {"title": "関係データ: {count}件", "state": "normal"},
    "NOT_CURATED": {"title": "関係データ: 未整備", "state": "unknown"},
    "UNKNOWN": {"title": "関係データ: 確認できません", "state": "unavailable"},
}

# 関係そのものの鮮度が read model に無いとき（推測しない）。
VIA_FRESHNESS_UNKNOWN = "未評価（UNKNOWN）"

ORIGIN_TYPE_LABELS = {
    "SECURITY": "銘柄",
    "POLICY": "政策",
    "PERSON": "人物",
    "THEME": "テーマ",
    "COMPANY": "企業",
}

FRESHNESS_STATES = {
    "FRESH": {"label": "新しい", "state": "normal"},
    "STALE": {"label": "古い（STALE）", "state": "stale"},
    "UNKNOWN": {"label": "鮮度不明（UNKNOWN）", "state": "unknown"},
}

CONFIDENCE_LABELS = {
    "CONFIRMED": "確認済み",
    "SUPPORTING": "裏付けあり",
    "UNVERIFIED": "未確認",
    "UNKNOWN": "未評価（UNKNOWN）",
}

# #1504: 根拠カードの「確度」は、根拠の中身を誰かが評価したかどうか（予定日の確定とは別の軸）。
# つながり・関係の確度（CONFIDENCE_LABELS）とは言葉を分ける。未評価は推測で埋めない。
EVIDENCE_REVIEW_LABEL = "内容の評価"
EVIDENCE_REVIEW_LABELS = {
    "CONFIRMED": "確認済み",
    "SUPPORTING": "裏付けあり",
    "UNVERIFIED": "未確認",
    "UNKNOWN": "未評価",
}
# 辞書に無い値は生の値を出さず「不明」（日程の状態と同じ読み方。❤️レイ P3-1 / ⭐️ミナ N2）。
EVIDENCE_REVIEW_UNKNOWN = "不明"
# 「見出し: 値」の後ろに付ける補足。長いので折れない単位の外に置く（⭐️ミナ B1）。
EVIDENCE_REVIEW_NOTES = {"UNKNOWN": "（このページでは評価していません）"}

# #1504: 予定日の状態（供給ファイルの status）。英語の生の値は画面に出さない。
# ここに無い値・欠落は「日程の状態: 不明」（別の状態に上げない）。
EVENT_STATUS_LABELS = {
    "CONFIRMED": "日程: 会社発表で確定",
    "SCHEDULED": "日程: 予定（未確定）",
}
EVENT_STATUS_UNKNOWN = "日程の状態: 不明"

# #1424: 仮説の状態・観測の状態の呼び方はダイヘン コックピット（#130 H-B2）と同じ。
HYPOTHESIS_STATUSES = {
    "ACTIVE": {"label": "監視中（ACTIVE）", "state": "normal"},
    "PAUSED": {"label": "監視を一時停止（PAUSED）", "state": "unknown"},
    "INVALIDATED": {"label": "無効化の記録あり（INVALIDATED）", "state": "challenging"},
    "RETIRED": {"label": "監視を終了（RETIRED）", "state": "unknown"},
}
# 現在の仮説の後に分けて置く状態。
HYPOTHESIS_PAST_STATUSES = ("INVALIDATED", "RETIRED")
HYPOTHESIS_EVIDENCE_STATES = {
    "SUPPORTING_ONLY": "支持の観測のみ",
    "CONTRADICTING_ONLY": "反証の観測のみ",
    "BOTH_PRESENT": "支持・反証の両方あり",
    "UNDETERMINED": "分類済みの観測なし",
    "CONFLICT": "同じ記事が支持・反証の両方に分類されている",
}

# #1431: 観測 1 件の向き → 表示名と Design System の data-state。
OBSERVATION_STANCES = {
    "supporting": {"label": "支持", "state": "supportive"},
    "contradicting": {"label": "反証", "state": "challenging"},
}
# 折りたたまずに出す観測の件数（新しい順）。
OBSERVATIONS_SHOWN = 3

# #1441: つながりの確度 → Design System の data-state（言葉は CONFIDENCE_LABELS）。
# ここに無い値は unknown。
RELATION_CONFIDENCE_STATES = {"CONFIRMED": "normal", "SUPPORTING": "normal"}
# 折りたたまずに出すつながりの件数（新しい順）。
RELATIONS_SHOWN = 3

# #1395 S-DR: 発掘台帳の研究の状態 → 表示名と Design System の data-state。ここに無い値は「状態不明」。
DISCOVERY_RESEARCH_STATES = {
    "HYPOTHESIS": {"label": "仮説あり（HYPOTHESIS）", "state": "normal"},
    "RESEARCH_ONLY": {"label": "研究のみ・仮説は未作成（RESEARCH_ONLY）", "state": "unknown"},
    "WATCH": {"label": "監視の対象として記録（WATCH）", "state": "unknown"},
}

# #1860（#1647 S4）: 研究速報の状態 → 表示名と data-state。研究速報の画面（build_research_feed.STATUSES）と
# 同じ言葉・同じトークン（.github/pages/test_build_risk_check.py で一致を固定）。ここに無い値は「不明（値）」。
RESEARCH_FEED_STATUSES = {
    "flash": {"label": "速報", "state": "unknown"},
    "investigating": {"label": "調査中", "state": "unknown"},
    "review_waiting": {"label": "レビュー待ち", "state": "unknown"},
    "verified": {"label": "検証済み", "state": "normal"},
    "corrected": {"label": "訂正", "state": "challenging"},
    "retracted": {"label": "棄却", "state": "unavailable"},
}
# /risk-check/ から研究速報の一覧へ（同じサイトの相対パス。外部へは出ない）。
RESEARCH_FEED_PAGE = "../research-feed/"
# #1865（#1861 Design Gate P3-4）: 要約がこの文字数を超えたら、冒頭だけを見せて続きを閉じた開閉に入れる。
# 文字数は Unicode のコードポイントで数える。⭐️ミナの Design Gate で変えてよい。
RESEARCH_FEED_SUMMARY_LIMIT = 120
# #1862: index の research_feed_source.reason（内部の記録。scripts/risk_check/build_security_risk_index.py
# が書く文字列）→ 画面の理由の種類。ここに無い理由（読めない・不明）は「理由を確認できません」。
# 画面には内部の言葉（read model・契約）を出さない。
RESEARCH_FEED_REASONS = {
    "研究速報の read model: ファイルがない": "missing",
    "研究速報の read model: 読み込めない（JSONDecodeError）": "format",
    "研究速報の read model の形式が契約と違う": "format",
    "研究速報の read model の項目の形式が契約と違う": "format",
}

TEXT = {
    "not_found": "この銘柄の根拠はまだありません（リスクがないという意味ではありません）。",
    "invalid_code": "銘柄コードは4桁（例: 6622、285A）で入力してください。",
    "load_failed": "根拠データを読み込めませんでした。表示できるものがないだけで、リスクがないという意味ではありません。",
    # #1559（⭐️ミナ 6329897768 の文言案）: 読み込み中を「リスクなし」「根拠なし」と読める表現にしない。
    "loading_title": "読み込み中",
    "loading": "根拠データを読み込んでいます。表示されるまで少しお待ちください。",
    "no_direct": "この銘柄を直接名指しした根拠は見つかっていません（リスクがないという意味ではありません）。",
    "no_indirect": "つながりは登録されていますが、その先の根拠は見つかっていません（リスクがないという意味ではありません）。",
    "no_indirect_upcoming_only": "つながりは登録されていますが、その先で見つかったのは下の「次に決まること」の予定だけです（リスクがないという意味ではありません）。",
    "no_indirect_not_curated": "この銘柄の関係データはまだ整備されていないため、間接の根拠は出ていません（リスクがないという意味ではありません）。",
    "no_indirect_unknown": "関係データを確認できなかったため、間接の根拠を出せていません（リスクがないという意味ではありません）。",
    "no_upcoming": "日付つきの予定は見つかっていません（予定がないという意味ではありません）。",
    "coverage_gap": "情報源の一部が古いか、見られていません。下に項目がないことは「リスクなし」を意味しません。",
    "coverage_gap_unconfirmed": "情報源の一部に、確認できていない銘柄があります。下に項目がないことは「リスクなし」を意味しません。",
    "coverage_note": "確認できた情報源の範囲だけを表示しています。項目がないことは「リスクなし」を意味しません。",
    "coverage_gap_title": "欠けている情報源があります",
    "coverage_ok_title": "確認できた情報源",
    "coverage_details": "情報源ごとの明細",
    "source_status_title": "情報源の状態",
    "scope_title": "この銘柄の調査範囲",
    "scope_curated": "この銘柄が出てくる関係データは {count} 件です。間接の根拠は、この関係を1段たどったものだけです。",
    "scope_not_curated": "この銘柄の関係データはまだ整備されていません。間接の根拠が出ていないのはこのためで、リスクがないという意味ではありません。",
    "scope_unknown": "関係データを確認できませんでした（{reason}）。",
    "scope_unknown_reason": "根拠データに調査範囲がありません",
    "scope_relations_source": "関係データの情報源の状態: {status}",
    "scope_details": "情報源ごとの直接の根拠（この銘柄）",
    "scope_found": "{count}件",
    "scope_zero": "この情報源では、この銘柄の根拠は見つかっていません",
    "scope_zero_event": "この情報源では、この銘柄の今後の予定は見つかっていません",
    "coverage_unconfirmed": "一部の銘柄は日程を確認できていません（この銘柄に予定がないという意味ではありません）",
    "coverage_unconfirmed_other": "一部の銘柄は確認できていません（この銘柄に変化がないという意味ではありません）",
    # #1639: この銘柄を確かめたか（security_confirmed）。キーが無いときは上の2つのまま。
    # 最終文言は⭐️ミナの Design Gate で決める（PR では案）。
    "coverage_security_confirmed": "この銘柄は一次資料で確認済み",
    "coverage_security_confirmed_source": "この銘柄は一次資料で確認済み（ほかに確認できていない銘柄が残っています）",
    # #1642 仕様5: 予定の情報源（events:）は鮮度の確認と読まれないよう「日程」を主語にする（false 側と対）。
    "coverage_security_confirmed_event": "この銘柄の日程は一次資料で確認済み",
    "coverage_security_confirmed_event_source": "この銘柄の日程は一次資料で確認済み（ほかに確認できていない銘柄が残っています）",
    "coverage_security_unconfirmed": "この銘柄はまだ日程を確認できていません（予定がないという意味ではありません）",
    "coverage_security_unconfirmed_other": "この銘柄はまだ確認できていません（変化がないという意味ではありません）",
    "coverage_date_unknown": "更新日不明",
    # #1822（⭐️ミナ P2-2）: 「次に決まること」が0件のとき、同じカードに日程の情報源の状態を出す。
    "upcoming_source": "{source}の情報源: {status}・{updated}",
    "upcoming_source_updated": "最終更新 {date}",
    "upcoming_source_none": "予定の情報源: 状態不明（この銘柄にも全体にも予定の情報源の行がありません）。",
    # #1828（⭐️ミナ P3-1）: 0件の枠の1行目に「予定がないという意味ではありません」があるので、
    # 枠の中の情報源の行では未確認の注意を短くする（ほかの場所の coverage_security_unconfirmed は変えない）。
    "upcoming_source_security_unconfirmed": "この銘柄の日程は未確認です。",
    # #1997（⭐️ミナ D-P3-2）: 同じ枠に確認の1行があるときは「未確認」と言わず、何が無いのかを言う。
    "upcoming_source_security_missing": "この画面の予定には、この銘柄の日程がまだ入っていません。",
    "scope_not_applicable": "この情報源は銘柄に結び付く項目を持ちません",
    "scope_source_status": "情報源の状態: {status}",
    "scope_zero_summary": "（根拠が0件の情報源: {count}）",
    "rel_title": "登録されているつながり（{count}件）",
    "summary_relations": "この銘柄そのものの根拠: {direct}件。登録されているつながり: {relations}件（うち未確認 {unverified}件）。つながりは関係の記録で、この銘柄への影響を確かめたものではありません。",
    # #1631: 先頭の要約に出す「この銘柄そのものの根拠」の内訳（件数は scope_details の明細と同じ）。
    "summary_breakdown": "この銘柄そのものの根拠の内訳: {items}。",
    "summary_breakdown_item": "{label}{count}件",
    "summary_breakdown_none": "1件以上の根拠がある情報源はありません",
    "summary_breakdown_earnings": "{label}: {count}",
    "summary_breakdown_count_unknown": "件数不明",
    # #1635: 内訳の次に、この銘柄そのものの根拠のうち日付がいちばん新しい1件の種類・日付・鮮度を1行出す。
    # 種類は KIND_LABELS、日付は画面の他の日付と同じ formatJst、鮮度は FRESHNESS_STATES の label。
    "summary_latest_direct": "いちばん新しい直接の根拠: {kind}（{date}、{freshness}）。",
    # #1642 仕様1: 鮮度は情報源ファイルの更新ではなく根拠の日付の鮮度なので主語を付ける。
    # 主語と鮮度で1つの折れない単位にする（320px で「根拠の鮮 / 度」と語の途中で折れないように）。
    "summary_latest_direct_freshness": "根拠の鮮度: {label}",
    # #1642 仕様2: 種類（kind）が欠けている・null・未知のときの表示（undefined / null を画面に出さない）。
    "kind_unknown": "種類不明",
    # #1834 P2-1: 根拠カードの日付の見出し。occurred_at は情報源ごとに「何の日付か」が違う
    # （発表日・記録日など）ので「発生日」と言い切らない。どれを occurred_at にするかはデータ定義のまま。
    "evidence_date": "この根拠の日付: ",
    # #1834 P3-1: 鮮度の基準を「情報の充足状況」に1回だけ書く。値は index の freshness_rules から読む。
    "freshness_rule": "根拠は {item} 日、情報源は {source} 日を超えると「古い」と表示します。",
    "rel_unavailable_heading": "登録されているつながり",
    "rel_unavailable_title": "確認できません",
    "rel_unavailable": "登録されているつながりを確認できませんでした（{reason}）。つながりがないという意味ではありません。",
    "rel_reason_missing": "根拠データにつながりの一覧がありません",
    "rel_reason_mismatch": "関係データの件数と一致しません",
    "rel_reason_scope": "関係データを確認できないため",
    "rel_unverified": "未確認の経路",
    "rel_confidence": "確度: {confidence}",
    "rel_linked": "この先で見つかった根拠・予定: {count}件（下に表示）",
    "rel_linked_none": "この先の新しい根拠は登録されていません",
    "rel_linked_unknown": "この先の根拠の件数は確認できません",
    "rel_more": "ほかのつながり {count}件（うち未確認 {unverified}件）",
    "rel_beyond": "つながりの先で見つかった根拠（{count}件）",
    "hyp_title": "投資仮説と、崩れる条件",
    "hyp_unavailable_title": "確認できません",
    "hyp_unavailable": "仮説を確認できませんでした（{reason}）。仮説があるかどうかも分かりません。",
    "hyp_reason_missing": "根拠データに仮説の項目がありません",
    "hyp_reason_status": "情報源の状態: {status}",
    "hyp_empty": "この銘柄の投資仮説はまだ登録されていません（リスクがないという意味ではありません）。",
    "hyp_past_only": "現在の仮説は登録されていません。下は過去の仮説です。",
    "hyp_past_title": "過去の仮説（無効化・監視終了）",
    "hyp_with_no_evidence_title": "根拠は0件、投資仮説は{count}件",
    "hyp_with_no_evidence": "直接・間接の根拠は見つかっていませんが、この銘柄には投資仮説が登録されています。下の「投資仮説と、崩れる条件」を確認してください。",
    "hyp_not_set": "未設定",
    "hyp_invalidation": "崩れる条件",
    "hyp_must_happen": "成り立つ条件",
    "hyp_status_unknown": "状態不明（{status}）",
    "hyp_not_judged": "条件が崩れたかどうかは判定していません。",
    "hyp_not_judged_past": "この画面では、条件が崩れたかどうかを判定していません。",
    "hyp_no_observation": "まだ観測が登録されていません。",
    "hyp_observation_unknown": "観測の状況を確認できませんでした（{reason}）。",
    "hyp_observation_reason": "観測の件数がありません",
    "hyp_observations_mismatch": "観測の中身を確認できませんでした（件数と一致しません）。",
    "hyp_observations_more": "ほかの観測 {count}件",
    "hyp_observations_more_contradicting": "（反証 {count}件を含む）",
    "hyp_observations_more_invalidating": "（反証 {count}件、うち崩れる条件に当たるもの {invalidating}件を含む）",
    "hyp_observation_invalidating": "反証（崩れる条件に当たると分類）",
    "hyp_next_check_none": "日付の決まった確認点なし",
    "hyp_observation_date_unknown": "日付不明",
    "hyp_next_check": "次の確認日: {date}",
    "priced_in": "市場がこの根拠をどこまで株価に織り込んだかは、観測根拠がまだないため評価していません（UNKNOWN）。",
    # #1395 S-DR: 発掘台帳。最終文言は⭐️ミナの Design Gate で決める（PR では案）。
    "disc_only_title": "発掘研究あり・購入前の根拠は未収録",
    "disc_only": "この銘柄は研究対象として発掘されていますが、購入前リスクチェックの根拠（直接・間接・予定・仮説）はまだ収録されていません。下の件数が 0 件なのは未収録のためで、リスクがないという意味ではありません。原研究へは下の「発掘の記録（原研究）」から進めます。",
    # #1793: 30秒欄の上の注意に、台帳の先頭の行の補足（note）をそのまま1行出す。文言は案（⭐️ミナの Design Gate で決める）。
    "disc_only_reason": "発掘の理由: {note}",
    "no_direct_discovered": "発掘研究はありますが、この銘柄を直接名指しした根拠はまだ収録されていません（リスクがないという意味ではありません）。",
    "disc_title": "発掘の記録（原研究）",
    "disc_title_count": "発掘の記録（原研究）（{count}件）",
    "disc_unavailable_title": "確認できません",
    "disc_unavailable": "発掘台帳を確認できませんでした（{reason}）。研究済みの銘柄かどうかも分かりません。",
    "disc_reason_status": "台帳の状態: {status}",
    "disc_reason_mismatch": "根拠データの発掘の記録が調査範囲と一致しません",
    "disc_discovered": "発掘日: {date}",
    "disc_origin": "原研究: ",
    # #1690: 原研究リンクの文字（リンク先の href は変えない）。
    "disc_link_comment": "#{number} のコメント（原研究）",
    "disc_link_issue": "#{number}（原研究）",
    "disc_link_host": "{host}（原研究）",
    "disc_link_fallback": "原研究のリンク",
    "disc_state_unknown": "状態不明（{state}）",
    "known_discovered_only": "（根拠未収録）",
    # #1722（⭐️ミナ D-P3-1）: 一覧は「根拠あり」を先、「発掘研究のみ」を後の入れ子の折りたたみに分ける。
    "known_title": "調べられる銘柄",
    "known_evidence_title": "根拠あり（{count}件）",
    "known_discovered_title": "発掘研究のみ・根拠未収録（{count}件）",
    # #1724（⭐️ミナ D-P3-2）: 見出しの末尾のこの部分は折り返さない（320px で「根拠未収 / 録」と語の途中で折れないように）。
    "known_discovered_nowrap": "根拠未収録（{count}件）",
    # #1877: 研究速報だけがある銘柄。結果の先頭の1行・見出し・一覧。最終文言は⭐️ミナの Design Gate で決める。
    "rf_only_title": "研究速報が {count}件あります。ほかの情報源の材料はまだ集めていません ↓",
    "rf_only_heading": "銘柄コード {code}（名前は未登録）",
    "known_feed_only": "（研究速報のみ）",
    "known_feed_title": "研究速報のみ・根拠未収録（{count}件）",
    # #1995: 会社 IR の決算予定の確認結果（security_check）。最終文言は⭐️ミナの Design Gate で決める。
    "sc_date_not_posted": "決算の次の日付は、会社 IR にまだ載っていません（{at} に確認・{source}）。",
    "sc_unreachable": "決算の次の日付は、会社 IR を開けず確かめられていません（{at} に試行・{source}）。",
    "sc_date_posted": "会社 IR には日付が載っています（{at} に確認・{source}）が、この画面の予定にはまだ届いていません。",
    # #1997（⭐️ミナ D-P2-1）: 決算以外の予定の情報源（events:*）の確認結果。{label} は情報源の名前。
    "sc_other_date_not_posted": "{label}: この銘柄の次の日付は、確認先にまだ載っていません（{at} に確認・{source}）。",
    "sc_other_unreachable": "{label}: この銘柄の次の日付は、確認先を開けず確かめられていません（{at} に試行・{source}）。",
    "sc_other_date_posted": "{label}: 確認先には日付が載っています（{at} に確認・{source}）が、この画面の予定にはまだ届いていません。",
    "sc_source": "出典",
    "sc_source_tried": "開こうとしたページ",
    "sc_source_none": "出典不明",
    "sc_time_unknown": "時刻不明",
    "sc_note": "補足: {note}",
    "sc_only_title": "決算予定を確かめた記録だけがあります。ほかの情報源の材料はまだ集めていません ↓",
    # ❤️レイ P2-1: 決算以外の予定の情報源（events:*）の確認だけがある銘柄。
    "sc_only_title_other": "予定の情報源の確認の記録だけがあります。ほかの情報源の材料はまだ集めていません ↓",
    "known_check_only": "（決算予定の確認のみ）",
    "known_check_only_other": "（予定の確認のみ）",
    "known_check_title": "予定の確認のみ・根拠未収録（{count}件）",
    # #1860（#1647 S4）: 研究速報（レビュー前）。根拠の件数には数えない。最終文言は⭐️ミナの Design Gate で決める。
    "rf_title": "研究速報（レビュー前）",
    "rf_title_count": "研究速報（レビュー前）（{count}件）",
    "rf_caution": "研究員の速報で、正式なレビュー前の情報です。根拠の件数には含めていません。",
    "rf_empty": "この銘柄の研究速報はありません（リスクがないという意味ではありません）。",
    "rf_unavailable_title": "読み込めません",
    # #1862: /research-feed/ の読めないときの文（build_research_feed.TEXT["unavailable_body"]）とそろえる。
    "rf_unavailable": "研究速報を読み込めませんでした（{reason}）。速報が無いという意味ではありません。",
    "rf_reason_missing": "研究速報のデータが作られていません",
    "rf_reason_format": "研究速報のデータの形式を確認できません",
    "rf_reason_unknown": "理由を確認できません",
    "rf_reason_mismatch": "根拠データの研究速報の項目が読み込みの状態と一致しません",
    "rf_status_unknown": "不明（{status}）",
    "rf_event_as_of": "原発表: {date}",
    "rf_published": "速報に登録: {time}",
    "rf_unknown_time": "不明",
    "rf_source": "元の記録: ",
    "rf_source_none": "元の記録: リンクなし",
    "rf_source_link": "研究員の記録を開く",
    # #1862: 同じ文字のリンクを読み上げで区別する（見た目の文字は変えない）。日付が無いときは状態だけ。
    "rf_source_link_label": "研究員の記録を開く（{status}・{date}）",
    "rf_source_link_label_nodate": "研究員の記録を開く（{status}）",
    "rf_feed_link": "研究速報の一覧を開く",
    # #1865: 長い要約の続きを入れる開閉の見出し。
    "rf_summary_more": "要約の続きを読む",
    "rf_summary_ellipsis": "…",
}


class RiskCheckBuildError(RuntimeError):
    """Raised when the read model cannot be published safely."""


def load_index(path: Path = INDEX_FILE) -> dict[str, Any]:
    if not path.is_file():
        raise RiskCheckBuildError(
            f"{path} がない。先に python3 -m scripts.risk_check.build_security_risk_index --output {path} を実行する"
        )
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RiskCheckBuildError(f"{path} を読み込めない（{type(exc).__name__}）") from exc
    validate_index(index)
    return index


def validate_index(index: Any) -> None:
    if not isinstance(index, dict):
        raise RiskCheckBuildError("security-risk-index は object でなければならない")
    missing = [key for key in REQUIRED_INDEX_KEYS if key not in index]
    if missing:
        raise RiskCheckBuildError(f"security-risk-index に必須キーがない: {', '.join(missing)}")
    if index["schema_version"] != SUPPORTED_SCHEMA_VERSION:
        raise RiskCheckBuildError(f"未対応の schema_version: {index['schema_version']!r}")
    if not isinstance(index["securities"], dict) or not isinstance(index["source_coverage"], dict):
        raise RiskCheckBuildError("securities / source_coverage は object でなければならない")


def _config_json() -> str:
    config = {
        "dataFile": DATA_FILE_NAME,
        "repoBlobBase": REPO_BLOB_BASE,
        "sourceLabels": SOURCE_LABELS,
        "kindLabels": KIND_LABELS,
        "relationLabels": RELATION_LABELS,
        "coverageStates": COVERAGE_STATES,
        "freshnessStates": FRESHNESS_STATES,
        "confidenceLabels": CONFIDENCE_LABELS,
        "evidenceReviewLabel": EVIDENCE_REVIEW_LABEL,
        "evidenceReviewLabels": EVIDENCE_REVIEW_LABELS,
        "evidenceReviewUnknown": EVIDENCE_REVIEW_UNKNOWN,
        "evidenceReviewNotes": EVIDENCE_REVIEW_NOTES,
        "eventStatusLabels": EVENT_STATUS_LABELS,
        "eventStatusUnknown": EVENT_STATUS_UNKNOWN,
        "coverageSummaryOrder": [list(pair) for pair in COVERAGE_SUMMARY_ORDER],
        "coverageGapLines": [list(pair) for pair in COVERAGE_GAP_LINES],
        "scopeRelationStates": SCOPE_RELATION_STATES,
        "viaFreshnessUnknown": VIA_FRESHNESS_UNKNOWN,
        "originTypeLabels": ORIGIN_TYPE_LABELS,
        "hypothesisStatuses": HYPOTHESIS_STATUSES,
        "hypothesisPastStatuses": list(HYPOTHESIS_PAST_STATUSES),
        "hypothesisEvidenceStates": HYPOTHESIS_EVIDENCE_STATES,
        "observationStances": OBSERVATION_STANCES,
        "observationsShown": OBSERVATIONS_SHOWN,
        "relationConfidenceStates": RELATION_CONFIDENCE_STATES,
        "relationsShown": RELATIONS_SHOWN,
        "discoveryResearchStates": DISCOVERY_RESEARCH_STATES,
        "researchFeedStatuses": RESEARCH_FEED_STATUSES,
        "researchFeedPage": RESEARCH_FEED_PAGE,
        "researchFeedReasons": RESEARCH_FEED_REASONS,
        "researchFeedSummaryLimit": RESEARCH_FEED_SUMMARY_LIMIT,
        "text": TEXT,
    }
    # "</" を含めない（<script> を途中で閉じさせない）。
    return json.dumps(config, ensure_ascii=False, sort_keys=True).replace("</", "<\\/")


# The pure part (riskCheckCore) has no DOM / network access so that it can be
# tested with node. The DOM part only builds nodes with textContent (never
# innerHTML with data) and only links http(s) URLs.
SCRIPT = r"""
function riskCheckCore(config) {
  'use strict';
  var CODE_RE = /^[0-9][0-9A-Z]{3}$/;

  function normalizeCode(raw) {
    var text = String(raw == null ? '' : raw);
    if (text.normalize) { text = text.normalize('NFKC'); }
    return text.replace(/\s+/g, '').toUpperCase();
  }

  // #1555: URL のフラグメント（例 "#code=6622"）から銘柄コードを読む。正規化して CODE_RE に
  // 合うときだけ返し、それ以外（無い・空・不正）は null。
  function codeFromHash(hash) {
    var text = String(hash == null ? '' : hash).replace(/^#/, '');
    var raw = null;
    text.split('&').forEach(function (part) {
      var eq = part.indexOf('=');
      if (raw === null && eq > 0 && part.slice(0, eq) === 'code') { raw = part.slice(eq + 1); }
    });
    if (raw === null) { return null; }
    try { raw = decodeURIComponent(raw); } catch (e) { return null; }
    var code = normalizeCode(raw);
    return CODE_RE.test(code) ? code : null;
  }

  function label(map, key) {
    return Object.prototype.hasOwnProperty.call(map, key) ? map[key] : String(key);
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }

  // 時刻を JST で出す（#1051 slice E）。日付だけの値は日付のまま。タイムゾーンの
  // 無い時刻・読めない値は推測で変換せず、そのまま返す。
  var DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
  var DATETIME_RE = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})$/i;
  function formatJst(value) {
    if (value == null || value === '') { return null; }
    var text = String(value).trim();
    if (DATE_RE.test(text)) { return text; }
    var m = DATETIME_RE.exec(text);
    if (!m || +m[4] > 23 || +m[5] > 59 || (m[6] && +m[6] > 59)) { return text; }
    var offsetMinutes = 0;
    if (m[7].toUpperCase() !== 'Z') {
      var tz = m[7].replace(':', '');
      var sign = tz.charAt(0) === '-' ? -1 : 1;
      var tzHours = parseInt(tz.slice(1, 3), 10);
      var tzMinutes = parseInt(tz.slice(3, 5), 10);
      // 実在する時差は ±14:00 まで。外れたら推測せずそのまま。
      if (tzHours > 14 || tzMinutes > 59 || (tzHours === 14 && tzMinutes > 0)) { return text; }
      offsetMinutes = sign * (tzHours * 60 + tzMinutes);
    }
    // 2/30 などの繰り上がりを防ぐため、年月日が往復で一致するか確かめる。
    var local = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], m[6] ? +m[6] : 0));
    if (isNaN(local.getTime()) || local.getUTCFullYear() !== +m[1] || local.getUTCMonth() !== +m[2] - 1 ||
        local.getUTCDate() !== +m[3]) { return text; }
    var utc = local.getTime() - offsetMinutes * 60000;
    var jst = new Date(utc + 9 * 3600000);
    return jst.getUTCFullYear() + '-' + pad2(jst.getUTCMonth() + 1) + '-' + pad2(jst.getUTCDate()) +
      ' ' + pad2(jst.getUTCHours()) + ':' + pad2(jst.getUTCMinutes()) + ' JST';
  }

  // #1447: 読めてはいるが、確認できていない銘柄が残る情報源。
  function unconfirmed(row) {
    return !!row && row.coverage_confirmed === false && (row.status === 'OK' || row.status === 'STALE');
  }

  // 予定の情報源だけが「日程」と言える（S2）。
  function unconfirmedText(key) {
    return key.indexOf('events:') === 0 ? config.text.coverage_unconfirmed : config.text.coverage_unconfirmed_other;
  }

  // #1639: この銘柄を確かめたか（securities[code].coverage[source].security_confirmed、#1636）。
  // true / false のときだけ返し、キーが無い・それ以外の値は null（不明。false 扱いにしない）。
  function securityConfirmed(row) {
    return !!row && (row.security_confirmed === true || row.security_confirmed === false) ? row.security_confirmed : null;
  }

  // #1639: 今 unconfirmedText() を出している箇所の文。情報源の取得状態（unconfirmed）とは分けて、
  // この銘柄を確かめたかどうかを主語にする。不明なら今の文のまま。
  // sourceRow: 情報源の明細の行。true でも「情報源全体に未確認の銘柄が残る」ことはその行の文に残す。
  function unconfirmedNote(row, key, sourceRow) {
    var t = config.text;
    var confirmed = securityConfirmed(row);
    if (confirmed === true) {
      // #1642 仕様5: 予定の情報源は「この銘柄の日程は」を主語にする。
      if (key.indexOf('events:') === 0) {
        return sourceRow ? t.coverage_security_confirmed_event_source : t.coverage_security_confirmed_event;
      }
      return sourceRow ? t.coverage_security_confirmed_source : t.coverage_security_confirmed;
    }
    if (confirmed === false) {
      return key.indexOf('events:') === 0 ? t.coverage_security_unconfirmed : t.coverage_security_unconfirmed_other;
    }
    return unconfirmedText(key);
  }

  function coverageRows(coverage) {
    var rows = [];
    var gap = false;
    var names = {};
    function addName(reason, text) { (names[reason] = names[reason] || []).push(text); }
    var counts = {};
    Object.keys(coverage || {}).sort().forEach(function (key) {
      var row = coverage[key] || {};
      var status = typeof row.status === 'string' ? row.status : 'UNKNOWN';
      var known = Object.prototype.hasOwnProperty.call(config.coverageStates, status) ? config.coverageStates[status] : null;
      // #1639: この銘柄を一次資料で確かめた情報源（security_confirmed: true）だけは、未確認を理由に
      // 欠けている側へ入れない。false・不明は今のまま欠けている側。
      var partial = unconfirmed(row) && securityConfirmed(row) !== true;
      if (status === 'STALE' || status === 'MISSING' || !known || partial) { gap = true; }
      var bucket = known ? status : 'UNKNOWN';
      counts[bucket] = (counts[bucket] || 0) + 1;
      // 名前の後のかっこ書き（担当名など）は、行を短くするために省く。
      var name = label(config.sourceLabels, key).replace(/（[^（）]*）$/, '');
      var updated = formatJst(row.last_updated);
      if (bucket === 'STALE') { addName(bucket, name + '（' + (updated || config.text.coverage_date_unknown) + '）'); }
      if (bucket === 'MISSING' || bucket === 'UNKNOWN') { addName(bucket, name); }
      if (partial) { addName('UNCONFIRMED', name); }
      rows.push({
        key: key,
        label: label(config.sourceLabels, key),
        status: status,
        statusLabel: known ? known.label : '状態不明（' + status + '）',
        state: known ? known.state : 'unknown',
        lastUpdated: updated,
        note: row.note || null,
        unconfirmed: unconfirmed(row) ? unconfirmedNote(row, key, true) : null
      });
    });
    if (!rows.length) { gap = true; }
    var parts = [];
    config.coverageSummaryOrder.forEach(function (pair) {
      if (counts[pair[0]]) { parts.push(pair[1] + ' ' + counts[pair[0]]); }
    });
    var title = gap ? config.text.coverage_gap_title : config.text.coverage_ok_title;
    var summary = title + '（' + (parts.length ? parts.join(' / ') : '情報源 0') + '）';
    var gaps = [];
    config.coverageGapLines.forEach(function (pair) {
      if (names[pair[0]]) { gaps.push(pair[1] + ': ' + names[pair[0]].join('、')); }
    });
    var onlyUnconfirmed = !!names.UNCONFIRMED && !names.MISSING && !names.STALE && !names.UNKNOWN;
    return {
      rows: rows, gap: gap, summary: summary, gaps: gaps,
      gapMessage: onlyUnconfirmed ? config.text.coverage_gap_unconfirmed : config.text.coverage_gap
    };
  }

  // #1822（⭐️ミナ P2-2）: 「次に決まること」が0件のときに、同じカードへ出す日程の情報源の行。
  // 対象は events:* の情報源（銘柄の coverage にあればそれ、無ければ全体の source_coverage）のうち、
  // 状態が OK でないもの、または OK でも coverage_confirmed: false のもの。NOT_APPLICABLE（銘柄に
  // 結び付く予定を持たない情報源）は 0 件の理由にならないので出さない。行が無いときは推測せず状態不明。
  // checkedKeys: 同じ枠に確認の1行（#1995・#1997）がある情報源の key の並び。その情報源の行だけ「未確認」の代わりに
  // 何が無いのかを言う（D-P3-2）。確認の1行が無い情報源の行は「未確認」のまま（⭐️ミナ D-P2-1 6589367622）。
  function upcomingSourceNotes(secCoverage, globalCoverage, checkedKeys) {
    var t = config.text;
    function eventKeys(coverage) {
      return Object.keys(coverage || {}).filter(function (key) { return key.indexOf('events:') === 0; }).sort();
    }
    var coverage = secCoverage;
    var keys = eventKeys(secCoverage);
    if (!keys.length) {
      coverage = globalCoverage;
      keys = eventKeys(globalCoverage);
    } else if (keys.indexOf('events:earnings') < 0) {
      // #1828（❤️レイ P3-2）: 銘柄の行に events:* があるのに決算だけ無いときは、黙らず状態不明として出す
      // （下の forEach で行が無い = UNKNOWN になる）。全体へ切り替える条件は変えない。
      keys = keys.concat(['events:earnings']).sort();
    }
    if (!keys.length) { return [t.upcoming_source_none]; }
    var notes = [];
    keys.forEach(function (key) {
      var row = coverage[key];
      if (!row || typeof row !== 'object') { row = {}; }
      var status = typeof row.status === 'string' ? row.status : 'UNKNOWN';
      if (status === 'NOT_APPLICABLE') { return; }
      if (status === 'OK' && row.coverage_confirmed !== false) { return; }
      var updated = formatJst(row.last_updated);
      var text = fill(t.upcoming_source, {
        source: label(config.sourceLabels, key),
        status: statusText(status).label,
        updated: updated ? fill(t.upcoming_source_updated, { date: updated }) : t.coverage_date_unknown
      });
      text += '。';
      var confirmed = securityConfirmed(row);
      if (confirmed === false) {
        // #1919（🌙ルナ #1247 8220702578）: この銘柄が未確認なら、情報源全体の状態（「確認済み」など）より
        // 先に書く。先頭の「確認済み」を見て、この銘柄も確かめ済みと読み違えないため。行の末尾は「。」1つ。
        var checked = (checkedKeys || []).indexOf(key) >= 0;
        text = (checked ? t.upcoming_source_security_missing : t.upcoming_source_security_unconfirmed) + text;
      } else if (unconfirmed(row)) {
        // #1828（⭐️ミナ P3-1・P3-2）: 枠の1行目と同じ注意をくり返さない。行の末尾は「。」。
        var note = unconfirmedNote(row, key, false).replace(/（[^（）]*）$/, '');
        text += /。$/.test(note) ? note : note + '。';
      }
      notes.push(text);
    });
    return notes;
  }

  function fill(template, values) {
    return String(template).replace(/\{(\w+)\}/g, function (all, key) {
      return Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : all;
    });
  }

  function statusText(status) {
    var known = typeof status === 'string' && Object.prototype.hasOwnProperty.call(config.coverageStates, status);
    return {
      label: known ? config.coverageStates[status].label : '状態不明（' + String(status) + '）',
      state: known ? config.coverageStates[status].state : 'unknown',
      gap: !known || status === 'STALE' || status === 'MISSING'
    };
  }

  // #1411: この銘柄の調査範囲。read model に無い・読めないときは推測せず UNKNOWN。
  // 根拠データに無い銘柄（not_found）は、全体の情報源の状態から 0 件として組み立てる。
  function scopeView(scope, coverage, notFound) {
    var t = config.text;
    var rel = scope && scope.relations;
    var status;
    var count = null;
    var reason = null;
    var sourceStatus = null;
    if (notFound) {
      var relSource = (coverage || {}).relations;
      // read model と同じ境界: 読めた情報源（OK / STALE）だけが「0 件」と言える。
      if (!relSource || (relSource.status !== 'OK' && relSource.status !== 'STALE')) {
        status = 'UNKNOWN';
        reason = (relSource && relSource.note) || t.scope_unknown_reason;
      } else {
        status = 'NOT_CURATED';
        count = 0;
        sourceStatus = relSource.status;
      }
    } else if (rel && (rel.status === 'CURATED' || rel.status === 'NOT_CURATED') && typeof rel.count === 'number') {
      status = rel.status;
      count = rel.count;
      sourceStatus = rel.source_status || null;
    } else {
      status = 'UNKNOWN';
      reason = (rel && rel.reason) || t.scope_unknown_reason;
    }
    var relState = config.scopeRelationStates[status];
    var message = status === 'CURATED' ? fill(t.scope_curated, { count: count }) :
      status === 'NOT_CURATED' ? t.scope_not_curated : fill(t.scope_unknown, { reason: reason });
    var srcGap = false;
    if (sourceStatus && sourceStatus !== 'OK') {
      var st = statusText(sourceStatus);
      srcGap = st.gap;
      message += ' ' + fill(t.scope_relations_source, { status: st.label }) + '。';
    }
    var bySource = notFound ? null : ((scope && scope.direct_by_source) || null);
    var sources = [];
    var keys = Object.keys(bySource || coverage || {}).filter(function (key) { return key !== 'relations'; }).sort();
    keys.forEach(function (key) {
      // 0 件と言えるのは、根拠データに無い銘柄（not_found）だけ。found で read model に
      // direct_by_source が無い（古い index）ときは推測せず件数不明（❤️レイ 6261196423 P2-1）。
      var row = bySource ? (bySource[key] || {}) :
        { count: notFound ? 0 : null, source_status: ((coverage || {})[key] || {}).status };
      var srcStatus = typeof row.source_status === 'string' ? row.source_status : 'UNKNOWN';
      var st = statusText(srcStatus);
      var n = typeof row.count === 'number' ? row.count : null;
      var text;
      var statusNote = '';
      if (srcStatus === 'NOT_APPLICABLE') {
        text = t.scope_not_applicable;
      } else if (n === null) {
        text = t.scope_unknown_reason;
      } else if (n === 0) {
        // イベント系は「今後の予定」だけを数えている（❤️レイ 6261196423 P3）。
        text = key.indexOf('events:') === 0 ? t.scope_zero_event : t.scope_zero;
        if (unconfirmed((coverage || {})[key])) { text += '。' + unconfirmedNote((coverage || {})[key], key, false); }
      } else {
        text = fill(t.scope_found, { count: n });
      }
      // 0 件・件数不明で情報源が OK でないときは、その状態を併記する。ただし状態チップを
      // 出す行では同じ状態の二重表示になるので、併記はチップの無い表示経路だけで使う
      // （#1413、⭐️ミナ Design Gate P3-1）。scopeRowText を参照。
      if ((n === null || n === 0) && st.gap) { statusNote = '（' + fill(t.scope_source_status, { status: st.label }) + '）'; }
      sources.push({ key: key, label: label(config.sourceLabels, key), count: n, status: srcStatus,
        statusLabel: st.label, state: st.state, text: text, statusNote: statusNote });
    });
    var zeroSources = sources.filter(function (row) { return row.count === 0 && row.status !== 'NOT_APPLICABLE'; }).length;
    return {
      relationStatus: status,
      relationCount: count,
      relationTitle: fill(relState.title, { count: count }),
      relationState: srcGap && status !== 'UNKNOWN' ? 'stale' : relState.state,
      relationMessage: message,
      sources: sources,
      zeroSources: zeroSources,
      zeroSummary: fill(t.scope_zero_summary, { count: zeroSources })
    };
  }

  // #1413: 調査範囲の1行の本文。状態チップを出す行では「（情報源の状態: …）」を省き、
  // チップの無い表示経路だけ従来どおり併記する（状態を落とさない）。いまの画面は全行に
  // チップを出すので hasChip が偽になる経路は無く、チップを外すときのための防御用の分岐。
  function scopeRowText(row, hasChip) {
    return row.text + (hasChip ? '' : (row.statusNote || ''));
  }

  function emptyIndirectText(scope, rel) {
    if (scope.relationStatus === 'NOT_CURATED') { return config.text.no_indirect_not_curated; }
    if (scope.relationStatus === 'UNKNOWN') { return config.text.no_indirect_unknown; }
    if (rel && rel.upcomingOnly) { return config.text.no_indirect_upcoming_only; }
    return config.text.no_indirect;
  }

  // #1834 P3-3: 出典 URL の表示文だけをホスト名（先頭の www. を除く）にし、パスが .pdf で終わるときは「（PDF）」を付ける。
  // href は元の URL のまま（呼び出し側）。ホスト名が取れない壊れた URL は今どおり URL をそのまま出す。
  // #1836 仕様2: 元の URL 文字列のホスト部分（scheme:// の後から最初の / ? # まで。user@ とポートは除く）。
  // ASCII 以外の文字を含むときだけ返す（日本語ドメインを punycode の xn-- でなく読める形で出す）。それ以外は null。
  function rawUnicodeHost(url) {
    var m = /^[A-Za-z][A-Za-z0-9+.\-]*:\/\/([^\/?#]*)/.exec(url);
    if (!m) { return null; }
    var host = m[1];
    var at = host.lastIndexOf('@');
    if (at !== -1) { host = host.slice(at + 1); }
    host = host.replace(/:[0-9]*$/, '');
    if (!host || !/[^\x00-\x7F]/.test(host)) { return null; }
    return host;
  }

  // 出典 URL の表示に使う部分（ホスト名と PDF かどうか）。ホスト名が取れない壊れた URL は null。
  function urlParts(url) {
    var host = null;
    var pathname = '';
    try {
      var parsed = new URL(url);
      host = parsed.hostname;
      pathname = parsed.pathname || '';
    } catch (e) {
      host = null;
    }
    if (!host) { return null; }
    host = (rawUnicodeHost(url) || host).replace(/^www\./i, '');
    if (!host) { return null; }
    return { host: host, pdf: /\.pdf$/i.test(pathname) };
  }

  function urlText(url, number) {
    var parts = urlParts(url);
    if (!parts) { return url; }
    var suffix = [];
    if (parts.pdf) { suffix.push('PDF'); }
    if (number) { suffix.push(String(number)); }
    return parts.host + (suffix.length ? '（' + suffix.join('・') + '）' : '');
  }

  // #1834 P3-1: 「根拠は N 日、情報源は M 日を超えると「古い」」の1行。基準が無い・数値でないときは null（推測の値を書かない）。
  function freshnessRuleText(index) {
    var rules = index && index.freshness_rules;
    if (!rules || typeof rules !== 'object') { return null; }
    var item = rules.item_stale_after_days;
    var source = rules.source_stale_after_days;
    var ok = function (n) { return typeof n === 'number' && isFinite(n) && n >= 0; };
    if (!ok(item) || !ok(source)) { return null; }
    return fill(config.text.freshness_rule, { item: item, source: source });
  }

  // #1834 P3-2: 直接の根拠を occurred_at（JST の日付）の新しい順に並べる。読めない項目は最後（その中は元の順）。
  // 同じ日付は元の順を保つ（安定な並び）。latestDirect の「同じ日付なら先に出るもの」と一覧の先頭が一致する。
  function newestFirst(items) {
    return items.map(function (item, i) { return { item: item, i: i, key: jstDateKey(item.occurred_at) }; })
      .sort(function (a, b) {
        if (a.key === b.key) { return a.i - b.i; }
        if (a.key === null) { return 1; }
        if (b.key === null) { return -1; }
        return a.key > b.key ? -1 : 1;
      })
      .map(function (entry) { return entry.item; });
  }

  // #1836 仕様1: 1枚のカードの中で、ホスト名から作った同じ表示文が2つ以上あれば、そのすべてに出てくる順で
  // 通し番号を付ける（prtimes.jp（1）・mod.go.jp（PDF・2））。番号はカードごとに 1 から。リポジトリ内のパス・
  // URL でない参照・URL をそのまま出す壊れた URL には付けない。
  function linkList(item) {
    var links = [];
    function pushUrl(url) {
      var numberable = !!urlParts(url);
      links.push({ href: url, text: urlText(url), numberable: numberable });
    }
    (item.source_urls || []).forEach(function (url) {
      if (typeof url === 'string' && /^https?:\/\//.test(url)) { pushUrl(url); }
    });
    (item.source_ref || []).forEach(function (ref) {
      if (typeof ref !== 'string' || !ref) { return; }
      if (/^https?:\/\//.test(ref)) { pushUrl(ref); return; }
      if (/^[A-Za-z0-9_][A-Za-z0-9_\-./ ]*$/.test(ref) && ref.indexOf('..') === -1) {
        links.push({ href: config.repoBlobBase + ref.split('/').map(encodeURIComponent).join('/'), text: ref });
      } else {
        links.push({ href: null, text: ref });
      }
    });
    var total = {};
    links.forEach(function (link) {
      if (link.numberable) { total[link.text] = (total[link.text] || 0) + 1; }
    });
    var seen = {};
    return links.map(function (link) {
      if (!link.numberable) { return { href: link.href, text: link.text }; }
      if (total[link.text] < 2) { return { href: link.href, text: link.text }; }
      seen[link.text] = (seen[link.text] || 0) + 1;
      return { href: link.href, text: urlText(link.href, seen[link.text]) };
    });
  }

  function viaText(via) {
    if (!via || !via.to) { return null; }
    var rel = label(config.relationLabels, via.relation);
    return via.from + ' → ' + rel + ' → ' + (via.to.name || via.to.id) +
      (via.path_note ? '（' + via.path_note + '）' : '');
  }

  // 関係そのものの鮮度。read model に無い・読めないときは推測せず UNKNOWN。
  function viaFreshness(via) {
    if (!via) { return null; }
    var known = typeof via.freshness === 'string' && via.freshness !== 'UNKNOWN' &&
      Object.prototype.hasOwnProperty.call(config.freshnessStates, via.freshness);
    if (!known) { return { label: config.viaFreshnessUnknown, state: 'unknown', ageDays: null }; }
    var fresh = config.freshnessStates[via.freshness];
    return { label: fresh.label, state: fresh.state, ageDays: typeof via.age_days === 'number' ? via.age_days : null };
  }

  function relationItem(row) {
    var t = config.text;
    var confidence = typeof row.confidence === 'string' ? row.confidence : 'UNKNOWN';
    var fresh = viaFreshness(row);
    var unverified = confidence === 'UNVERIFIED';
    var n = row.linked_items;
    return {
      unverified: unverified,
      confidence: unverified ? t.rel_unverified : fill(t.rel_confidence, { confidence: label(config.confidenceLabels, confidence) }),
      state: own(config.relationConfidenceStates, confidence) ? config.relationConfidenceStates[confidence] : 'unknown',
      path: viaText(row),
      observedAt: formatJst(row.observed_at) || '不明',
      freshness: fresh.label + (fresh.ageDays != null ? '・' + fresh.ageDays + '日前' : ''),
      freshnessState: fresh.state,
      link: typeof row.source_url === 'string' && /^https?:\/\//.test(row.source_url) ? row.source_url : null,
      linked: typeof n !== 'number' ? t.rel_linked_unknown : n > 0 ? fill(t.rel_linked, { count: n }) : t.rel_linked_none
    };
  }

  // #1441: 登録されているつながり。関係データが未整備の銘柄は null（今までの表示のまま）。
  // 一覧がない・調査範囲の件数と合わないときは「確認できません」とし、0 件と書かない。
  function relationsView(sec, scope) {
    var t = config.text;
    var rows = sec.relations;
    var listed = Array.isArray(rows);
    var reason = null;
    if (scope.relationStatus === 'NOT_CURATED' && (!listed || !rows.length)) { return null; }
    if (!listed) {
      reason = t.rel_reason_missing;
    } else if (scope.relationStatus === 'UNKNOWN') {
      reason = t.rel_reason_scope;
    } else if (rows.length !== scope.relationCount ||
        !rows.every(function (row) { return row && typeof row === 'object' && viaText(row); })) {
      reason = t.rel_reason_mismatch;
    }
    if (reason) {
      return { title: t.rel_unavailable_heading, alertTitle: t.rel_unavailable_title,
        message: fill(t.rel_unavailable, { reason: reason }), shown: [], folded: [], foldTitle: null, upcomingOnly: false };
    }
    var items = rows.map(relationItem);
    var folded = items.slice(config.relationsShown);
    return {
      title: fill(t.rel_title, { count: items.length }),
      alertTitle: null,
      message: null,
      shown: items.slice(0, config.relationsShown),
      folded: folded,
      foldTitle: folded.length ? fill(t.rel_more, { count: folded.length,
        unverified: folded.filter(function (item) { return item.unverified; }).length }) : null,
      // #1649: 間接の根拠の欄と同じく object の要素だけ数える
      upcomingOnly: !objectItems(sec.indirect).length && rows.some(function (row) { return row.linked_items > 0; })
    };
  }

  // 根拠の発生元。FROM_AFFECTS_TO（経路の向きと影響の向きが逆）の行と、
  // 発生元が経路の終点でない行では、どちらが発生元かを文面で示す。
  function originText(item, securities) {
    var via = item.via;
    var origin = item.origin;
    if (!via || !origin || !origin.id) { return null; }
    var reversed = via.direction === 'FROM_AFFECTS_TO' || !(via.to && origin.id === via.to.id && origin.type === via.to.type);
    if (!reversed) { return null; }
    var name = null;
    if (origin.type === 'SECURITY' && securities && Object.prototype.hasOwnProperty.call(securities, origin.id)) {
      name = (securities[origin.id] || {}).name || null;
    } else if (via.to && origin.id === via.to.id) {
      name = via.to.name || null;
    }
    return String(origin.id) + (name ? ' ' + name : '') + '（' + label(config.originTypeLabels, origin.type) + '）';
  }

  // #1504: 予定日の状態を日本語で。予定日も状態も無い根拠（予定以外）は null。
  // 前後の空白と大文字・小文字だけ揃える（scripts/event_proximity_context.py と同じ）。
  function eventStatusText(item) {
    var raw = item.event_status;
    if (!item.event_date && (raw === undefined || raw === null)) { return null; }
    var key = typeof raw === 'string' ? raw.trim().toUpperCase() : '';
    return own(config.eventStatusLabels, key) ? config.eventStatusLabels[key] : config.eventStatusUnknown;
  }

  // #1504: 根拠の中身の評価。値は read model のまま（UNKNOWN を別の状態に上げない）。
  function evidenceReviewKey(item) {
    return typeof item.confidence === 'string' ? item.confidence : 'UNKNOWN';
  }

  function evidenceReviewText(item) {
    var key = evidenceReviewKey(item);
    return config.evidenceReviewLabel + ': ' +
      (own(config.evidenceReviewLabels, key) ? config.evidenceReviewLabels[key] : config.evidenceReviewUnknown);
  }

  function evidenceReviewNote(item) {
    var key = evidenceReviewKey(item);
    return own(config.evidenceReviewNotes, key) ? config.evidenceReviewNotes[key] : null;
  }

  // #1642 仕様2: 種類の表示。キーが欠けている・null・文字列でない・未知（継承キーを含む）は「種類不明」。
  function kindLabel(key) {
    return typeof key === 'string' && own(config.kindLabels, key) ? config.kindLabels[key] : config.text.kind_unknown;
  }

  // #1642 仕様3: 鮮度ラベル。継承キー（constructor など）・欠落・未知は UNKNOWN。
  function freshnessOf(key) {
    return typeof key === 'string' && own(config.freshnessStates, key) ? config.freshnessStates[key]
      : config.freshnessStates.UNKNOWN;
  }

  // #1642 仕様3: 根拠の並びのうち object の要素だけ（null・文字列・数値は飛ばす。latestDirect と同じ扱い）。
  function objectItems(list) {
    return (Array.isArray(list) ? list : []).filter(function (item) { return !!item && typeof item === 'object'; });
  }

  function itemView(item, securities) {
    var fresh = freshnessOf(item.freshness);
    var via = item.via || null;
    var viaFresh = viaFreshness(via);
    return {
      summary: String(item.summary || ''),
      kind: kindLabel(item.kind),
      occurredAt: formatJst(item.occurred_at),
      fetchedAt: formatJst(item.fetched_at),
      eventDate: formatJst(item.event_date),
      eventStatus: item.event_status || null,
      eventStatusText: eventStatusText(item),
      evidenceReview: evidenceReviewText(item),
      evidenceReviewNote: evidenceReviewNote(item),
      freshness: fresh.label,
      freshnessState: fresh.state,
      ageDays: typeof item.age_days === 'number' ? item.age_days : null,
      confidence: label(config.confidenceLabels, item.confidence || 'UNKNOWN'),
      links: linkList(item),
      path: viaText(via),
      origin: originText(item, securities),
      viaLink: via && typeof via.source_url === 'string' && /^https?:\/\//.test(via.source_url) ? via.source_url : null,
      viaConfidence: via ? label(config.confidenceLabels, via.confidence || 'UNKNOWN') : null,
      viaObservedAt: via ? formatJst(via.observed_at) : null,
      viaFreshness: viaFresh ? viaFresh.label : null,
      viaFreshnessState: viaFresh ? viaFresh.state : null,
      viaAgeDays: viaFresh ? viaFresh.ageDays : null
    };
  }

  function own(map, key) { return Object.prototype.hasOwnProperty.call(map, key); }

  function hypothesisEvidence(row, past) {
    var t = config.text;
    // 過去の仮説は「無効化の記録あり」と並ぶので、判定していない主体を書く。
    var notJudged = past ? t.hyp_not_judged_past : t.hyp_not_judged;
    var ev = row.evidence;
    var counted = ev && typeof ev === 'object' && typeof ev.supporting === 'number' && typeof ev.contradicting === 'number';
    if (!counted || ev.evidence_state === 'UNKNOWN') {
      return { text: fill(t.hyp_observation_unknown, { reason: row.evidence_reason || t.hyp_observation_reason }) + notJudged,
        latest: null };
    }
    if (ev.supporting + ev.contradicting === 0) {
      return { text: t.hyp_no_observation + notJudged, latest: null };
    }
    var state = typeof ev.evidence_state === 'string' && own(config.hypothesisEvidenceStates, ev.evidence_state) ?
      config.hypothesisEvidenceStates[ev.evidence_state] : fill(t.hyp_status_unknown, { status: ev.evidence_state });
    return { text: '支持 ' + ev.supporting + '件 / 反証 ' + ev.contradicting + '件（' + state + '）。' + notJudged,
      latest: formatJst(ev.latest_observation_date) };
  }

  // #1431: 観測の中身。observations の無い古い JSON・件数を確認できないときは null（今までの表示のまま）。
  function observationsView(row) {
    var t = config.text;
    var ev = row.evidence;
    if (!ev || typeof ev !== 'object' || !Array.isArray(ev.observations) || ev.evidence_state === 'UNKNOWN' ||
      typeof ev.supporting !== 'number' || typeof ev.contradicting !== 'number') { return null; }
    var counts = { supporting: 0, contradicting: 0 };
    var known = ev.observations.every(function (o) {
      if (!o || typeof o.stance !== 'string' || !own(counts, o.stance)) { return false; }
      counts[o.stance] += 1;
      return true;
    });
    var result = { shown: [], folded: [], foldTitle: null, message: null,
      nextCheck: fill(t.hyp_next_check, { date: formatJst(ev.next_check_date) || t.hyp_next_check_none }) };
    if (!known || counts.supporting !== ev.supporting || counts.contradicting !== ev.contradicting) {
      result.message = t.hyp_observations_mismatch;
      return result;
    }
    // #1436: 分類（relations）をそのまま呼び分けるだけ。無い・知らない値だけなら「反証」のまま。
    function invalidates(o) {
      return o.stance === 'contradicting' && Array.isArray(o.relations) && o.relations.indexOf('INVALIDATES') !== -1;
    }
    var firstAgainst = ev.observations.map(function (o) { return o.stance; }).indexOf('contradicting');
    var firstInvalidating = ev.observations.map(invalidates).indexOf(true);
    var foldedAgainst = 0;
    var foldedInvalidating = 0;
    ev.observations.forEach(function (o, i) {
      var folded = i >= config.observationsShown && i !== firstAgainst && i !== firstInvalidating;
      var against = o.stance === 'contradicting';
      if (folded && against) { foldedAgainst += 1; }
      if (folded && invalidates(o)) { foldedInvalidating += 1; }
      (folded ? result.folded : result.shown).push({
        label: invalidates(o) ? t.hyp_observation_invalidating : config.observationStances[o.stance].label,
        state: config.observationStances[o.stance].state,
        date: formatJst(o.published_date) || t.hyp_observation_date_unknown,
        publisher: o.publisher || t.hyp_not_set,
        link: typeof o.url === 'string' && /^https?:\/\//.test(o.url) ? o.url : null,
        note: typeof o.note === 'string' && o.note.trim() ? o.note : null
      });
    });
    if (result.folded.length) {
      result.foldTitle = fill(t.hyp_observations_more, { count: result.folded.length }) +
        (foldedInvalidating ? fill(t.hyp_observations_more_invalidating,
          { count: foldedAgainst, invalidating: foldedInvalidating }) :
          foldedAgainst ? fill(t.hyp_observations_more_contradicting, { count: foldedAgainst }) : '');
    }
    return result;
  }

  function textList(values) {
    var list = (Array.isArray(values) ? values : []).filter(function (v) { return typeof v === 'string' && v.trim(); });
    return list.length ? list : [config.text.hyp_not_set];
  }

  function hypothesisItem(row) {
    var t = config.text;
    var known = typeof row.status === 'string' && own(config.hypothesisStatuses, row.status);
    var st = known ? config.hypothesisStatuses[row.status] :
      { label: fill(t.hyp_status_unknown, { status: row.status == null ? t.hyp_not_set : row.status }), state: 'unknown' };
    var past = config.hypothesisPastStatuses.indexOf(row.status) !== -1;
    var sources = hypothesisSources(row.source_refs);
    return {
      id: row.hypothesis_id || null,
      statement: row.statement || t.hyp_not_set,
      statusLabel: st.label,
      state: st.state,
      past: past,
      invalidation: textList(row.invalidation_conditions),
      mustHappen: textList(row.must_happen),
      horizon: row.time_horizon || t.hyp_not_set,
      version: row.version != null ? '第' + row.version + '版' : t.hyp_not_set,
      revisedAt: formatJst(row.revised_at) || t.hyp_not_set,
      evidence: hypothesisEvidence(row, past),
      observations: observationsView(row),
      sources: sources,
      links: sources.reduce(function (all, src) {
        return all.concat(src.parts.filter(function (p) { return p.href; }).map(function (p) { return p.href; }));
      }, [])
    };
  }

  // #1911: 出典（source_refs）の各行を文として出し、行の中の https:// の URL だけをリンクにする。
  // 仮説のデータは「一次: <資料名・ページ・数値> https://…」の形が多く、URL だけの行に限ると
  // 出典があるのに「未設定」と出ていた。文中の URL をリンクにする一般的な linkify（例: linkify-it）と
  // 同じ考え方で、外部ライブラリは使わず SAFE_HTTPS_RE と同じ基準で判定する。
  // URL は ASCII の連なりだけを拾う（全角の括弧・読点で止まる）。末尾の . , ; : ! ? と、
  // 対応の取れない ) は URL に含めず文に戻す。http:// やその他の書き方はリンクにせず文のまま出す。
  var URL_IN_TEXT_RE = /https:\/\/[^\s"'<>`\\\u0000-\u001f\u007f-\uffff]+/g;
  function trimUrlTail(url) {
    var opened = (url.match(/\(/g) || []).length;
    var closed = (url.match(/\)/g) || []).length;
    while (url.length) {
      var last = url.charAt(url.length - 1);
      if ('.,;:!?'.indexOf(last) !== -1) { url = url.slice(0, -1); continue; }
      if (last === ')' && closed > opened) { url = url.slice(0, -1); closed -= 1; continue; }
      break;
    }
    return url;
  }
  function sourceParts(text) {
    var parts = [];
    var rest = 0;
    function pushText(chunk) {
      if (!chunk) { return; }
      var prev = parts[parts.length - 1];
      if (prev && prev.text != null) { prev.text += chunk; } else { parts.push({ text: chunk }); }
    }
    var re = new RegExp(URL_IN_TEXT_RE.source, 'g');
    var m;
    while ((m = re.exec(text)) !== null) {
      var url = trimUrlTail(m[0]);
      if (url.length <= 'https://'.length || !SAFE_HTTPS_RE.test(url)) { continue; }
      pushText(text.slice(rest, m.index));
      parts.push({ href: url });
      rest = m.index + url.length;
      re.lastIndex = rest;
    }
    pushText(text.slice(rest));
    return parts;
  }
  function hypothesisSources(refs) {
    return (Array.isArray(refs) ? refs : []).filter(function (ref) {
      return typeof ref === 'string' && ref.trim() !== '';
    }).map(function (ref) { return { parts: sourceParts(ref.trim()) }; });
  }

  // #1424: 先に情報源の状態を見る。OK でない・項目が無いときは「確認できません」とし、
  // 登録が無いこと（OK で 0 件）と混ぜない。sec が null なら根拠データに無い銘柄。
  function hypothesesView(index, sec) {
    var t = config.text;
    var source = index && index.hypotheses_source;
    var reason = null;
    var rows = sec ? sec.hypotheses : [];
    if (!source || typeof source.status !== 'string') {
      reason = t.hyp_reason_missing;
    } else if (source.status !== 'OK') {
      reason = source.reason || fill(t.hyp_reason_status, { status: source.status });
    } else if (!Array.isArray(rows) || !rows.every(function (r) { return r && typeof r === 'object'; })) {
      reason = t.hyp_reason_missing;
    }
    if (reason) {
      return { status: 'unavailable', title: t.hyp_title, alertTitle: t.hyp_unavailable_title,
        message: fill(t.hyp_unavailable, { reason: reason }), current: [], past: [] };
    }
    var items = rows.map(hypothesisItem);
    var current = items.filter(function (item) { return !item.past; });
    var past = items.filter(function (item) { return item.past; });
    return {
      status: items.length ? 'listed' : 'empty',
      title: t.hyp_title + '（' + current.length + '件）',
      alertTitle: current.length ? null : '0件',
      message: !items.length ? t.hyp_empty : (current.length ? null : t.hyp_past_only),
      current: current,
      past: past
    };
  }

  // 根拠が 0 件でも仮説はある銘柄。画面の上で「0 件」だけに見えないようにする。
  function hypothesisNotice(hyp, sec) {
    var count = hyp.current.length + hyp.past.length;
    // #1649: 直接・間接とも、各欄に出すものと同じ object の要素だけ数える
    if (!count || objectItems(sec.direct).length || objectItems(sec.indirect).length) { return null; }
    return { title: fill(config.text.hyp_with_no_evidence_title, { count: count }), message: config.text.hyp_with_no_evidence };
  }

  // #1488: 先頭の要約に「この銘柄そのものの根拠」と「登録されたつながり」の件数を並べる。
  // 件数は各欄と同じもの（直接の根拠の件数、つながりの一覧とその中の未確認）を使い、
  // つながりを確認できない・0 件のときは出さない。
  function relationSummary(sec, relations) {
    if (!relations || relations.alertTitle) { return null; }
    var items = relations.shown.concat(relations.folded);
    if (!items.length) { return null; }
    return fill(config.text.summary_relations, {
      direct: objectItems(sec.direct).length,  // #1642: 直接の根拠の欄と同じく object の要素だけ数える
      relations: items.length,
      unverified: items.filter(function (item) { return item.unverified; }).length
    });
  }

  // #1631: 先頭の要約に「この銘柄そのものの根拠」の内訳を1行出す。件数・情報源名は
  // scopeView() の scope.sources（折りたたみの明細）をそのまま使い、新しい数え方を作らない。
  // 業績の変化は 0 件・件数不明でも必ず書く（0 件を「変化がない」と読ませない言い方を併記）。
  // direct_by_source が無い古い index と not_found では出さない（推測で内訳を作らない）。
  function directBreakdown(sec, scope) {
    var bySource = sec && sec.research_scope && sec.research_scope.direct_by_source;
    if (!bySource || typeof bySource !== 'object' || Array.isArray(bySource)) { return null; }
    var t = config.text;
    var earnings = null;
    var items = [];
    scope.sources.forEach(function (row) {
      if (row.status === 'NOT_APPLICABLE' || row.key.indexOf('events:') === 0) { return; }
      if (row.key === 'earnings_change') { earnings = row; }
      if (typeof row.count === 'number' && row.count >= 1) {
        // #1633: 1件以上でも情報源の状態が OK でなければ、0件・件数不明と同じ書式で状態を添える
        // （先頭だけ読んで古い根拠を新しいものと取り違えないように。状態の文言は明細のチップと同じ）。
        var note = row.status !== 'OK' ? '（' + fill(t.scope_source_status, { status: row.statusLabel }) + '）' : '';
        items.push({ text: fill(t.summary_breakdown_item, { label: row.label, count: row.count }), note: note });
      }
    });
    // 画面では「情報源名＋件数」と「状態」をそれぞれ折れない単位（既存の .risk-check-date）にし、
    // 折れるのはその間・区切り・説明文だけ（1つの単位にすると 320px の幅を超えるため）。
    var parts = [];
    // ❤️レイ P3-3: 文言に {items} が無くても undefined を出さない（項目は文言の後ろに置き、落とさない）。
    var template = String(t.summary_breakdown);
    var at = template.indexOf('{items}');
    parts.push({ text: at < 0 ? template : template.slice(0, at), unit: false });
    if (items.length) {
      items.forEach(function (item, i) {
        if (i) { parts.push({ text: '・', unit: false }); }
        parts.push({ text: item.text, unit: true });
        if (item.note) { parts.push({ text: item.note, unit: true }); }
      });
    } else {
      parts.push({ text: t.summary_breakdown_none, unit: false });
    }
    parts.push({ text: at < 0 ? '' : template.slice(at + '{items}'.length), unit: false });
    var hasEarnings = earnings && typeof earnings.count === 'number' && earnings.count >= 1;
    var earningsApplicable = !(bySource.earnings_change && bySource.earnings_change.source_status === 'NOT_APPLICABLE');
    if (!hasEarnings && earningsApplicable) {
      var n = earnings ? earnings.count : null;
      parts.push({ text: fill(t.summary_breakdown_earnings, {
        label: label(config.sourceLabels, 'earnings_change'),
        count: n === null ? t.summary_breakdown_count_unknown : fill(t.scope_found, { count: n })
      }), unit: true });
      // 0 件・件数不明で情報源が OK でないときは状態を、確認できていない銘柄があるときはその注意を添える。
      var note = (earnings && earnings.statusNote) || '';
      if (n === 0 && unconfirmed((sec.coverage || {}).earnings_change)) {
        note += '。' + unconfirmedNote((sec.coverage || {}).earnings_change, 'earnings_change', false);
      }
      parts.push({ text: note + '。', unit: false });
    }
    parts = parts.filter(function (part) { return part.text !== ''; });
    return { text: parts.map(function (part) { return part.text; }).join(''), parts: parts };
  }

  // #1635: occurred_at を JST の日付（YYYY-MM-DD）にする。読めない値は null（推測しない）。
  // 日付だけの値は実在する日付か確かめ、時刻つきの値は画面と同じ formatJst の変換結果を使う。
  function jstDateKey(value) {
    if (typeof value !== 'string') { return null; }
    var text = value.trim();
    if (DATE_RE.test(text)) {
      var d = new Date(Date.UTC(+text.slice(0, 4), +text.slice(5, 7) - 1, +text.slice(8, 10)));
      var ok = d.getUTCFullYear() === +text.slice(0, 4) && d.getUTCMonth() === +text.slice(5, 7) - 1 &&
        d.getUTCDate() === +text.slice(8, 10);
      return ok ? text : null;
    }
    var shown = formatJst(text);
    return shown && shown !== text && / JST$/.test(shown) ? shown.slice(0, 10) : null;
  }

  // #1635: 先頭の要約に「この銘柄そのものの根拠」のうち日付がいちばん新しい1件を1行出す。
  // 同じ日付が複数あるときは、直接の根拠の欄（sec.direct の並び）で先に出るもの。
  // occurred_at が読める項目が無いときは出さない（「材料がない」とは書かない。件数の文に任せる）。
  // 種類・日付・鮮度はそれぞれ折れない単位（既存の .risk-check-date）にする（「テーマ・ニュース」も語の途中で折らない）。
  function latestDirect(sec) {
    var latest = null;
    var latestKey = null;
    (sec.direct || []).forEach(function (item) {
      if (!item || typeof item !== 'object') { return; }
      var key = jstDateKey(item.occurred_at);
      if (key === null) { return; }
      if (latestKey === null || key > latestKey) { latest = item; latestKey = key; }
    });
    if (!latest) { return null; }
    var fresh = freshnessOf(latest.freshness);
    var values = {
      kind: { text: kindLabel(latest.kind), unit: true },
      date: { text: formatJst(latest.occurred_at.trim()), unit: true },
      freshness: { text: fill(config.text.summary_latest_direct_freshness, { label: fresh.label }), unit: true }
    };
    // 文言に無い差し込み口は文字のまま残し、undefined を出さない（fill() と同じ扱い）。
    var parts = [];
    var template = String(config.text.summary_latest_direct);
    var re = /\{(\w+)\}/g;
    var last = 0;
    var m;
    while ((m = re.exec(template)) !== null) {
      if (!own(values, m[1])) { continue; }
      parts.push({ text: template.slice(last, m.index), unit: false });
      parts.push(values[m[1]]);
      last = m.index + m[0].length;
    }
    parts.push({ text: template.slice(last), unit: false });
    parts = parts.filter(function (part) { return part.text !== ''; });
    return { text: parts.map(function (part) { return part.text; }).join(''), parts: parts };
  }

  // #1395 S-DR: 台帳にだけある銘柄か。index の状態に加えて、各欄が本当に空のときだけ真にする。
  function discoveredOnly(index, sec) {
    var source = index && index.discovery_registry;
    var scope = sec && sec.research_scope && sec.research_scope.discovery_status;
    if (!source || source.status !== 'OK' || !scope || scope.status !== 'DISCOVERED_ONLY') { return false; }
    return !objectItems(sec.direct).length && !objectItems(sec.indirect).length &&
      !objectItems(sec.upcoming).length && !objectItems(sec.hypotheses).length;
  }

  // #1877: 研究速報だけがある銘柄か。index の印（feed_only）に加えて、速報が読めて1件以上あり、
  // 根拠・仮説・発掘の記録の各欄が本当に空のときだけ真にする（古い index・食い違いでは偽＝今までどおり）。
  function feedOnly(index, sec) {
    var source = index && index.research_feed_source;
    var scope = sec && sec.research_scope;
    if (!source || source.status !== 'OK' || !scope || scope.feed_only !== true) { return false; }
    return objectItems(sec.research_feed).length > 0 && !objectItems(sec.direct).length &&
      !objectItems(sec.indirect).length && !objectItems(sec.upcoming).length &&
      !objectItems(sec.hypotheses).length && !objectItems(sec.discovery_records).length;
  }

  // #1995: 決算の予定の情報源にある、この銘柄の会社 IR の確認結果（security_check、#1967）の1行。
  // 結果が3つのどれでもない・キーが無いときは null（行を出さない＝今までどおり）。出典は https:// だけをリンクにする。
  // parts は文字（text）とリンク（href）の並び。text は parts をつないだ文（テスト・読み上げと同じ文字）。
  var SECURITY_CHECK_TEXT = { DATE_NOT_POSTED: 'sc_date_not_posted', UNREACHABLE: 'sc_unreachable',
    DATE_POSTED: 'sc_date_posted' };
  // #1997: 決算以外の events:* の確認結果の文言（先頭に情報源の名前）。
  var SECURITY_CHECK_OTHER_TEXT = { DATE_NOT_POSTED: 'sc_other_date_not_posted', UNREACHABLE: 'sc_other_unreachable',
    DATE_POSTED: 'sc_other_date_posted' };
  function securityCheckLine(sec) {
    return securityCheckLineFor(sec, 'events:earnings');
  }
  // #1997（⭐️ミナ D-P2-1）: 「次に決まること」0件の枠に出す確認の1行の並び。決算が先、その後に決算以外の
  // events:* を名前順（結果が3つのどれでもない行は出さない）。無ければ空の並び（今までどおり）。
  function securityCheckLines(sec) {
    var keys = Object.keys((sec && sec.coverage) || {}).filter(function (key) {
      return key.indexOf('events:') === 0 && key !== 'events:earnings';
    }).sort();
    return ['events:earnings'].concat(keys).map(function (key) {
      var line = securityCheckLineFor(sec, key);
      if (line) { line.key = key; }
      return line;
    })
      .filter(function (line) { return !!line; });
  }
  function securityCheckLineFor(sec, key) {
    var row = sec && sec.coverage ? sec.coverage[key] : null;
    var check = row && typeof row === 'object' ? row.security_check : null;
    var texts = key === 'events:earnings' ? SECURITY_CHECK_TEXT : SECURITY_CHECK_OTHER_TEXT;
    if (!check || typeof check !== 'object' ||
        !Object.prototype.hasOwnProperty.call(texts, check.result)) { return null; }
    var t = config.text;
    var template = fill(t[texts[check.result]], { at: formatJst(check.checked_at) || t.sc_time_unknown,
      label: label(config.sourceLabels, key) });
    var url = typeof check.source_url === 'string' && SAFE_HTTPS_RE.test(check.source_url) ? check.source_url : null;
    var at = template.indexOf('{source}');
    var parts;
    if (at < 0) {
      // 文言に {source} が無い（差し替えた文言など）: 確認の事実は隠さず、文言をそのまま文字で出す（リンクなし）。
      parts = [{ text: template }];
    } else {
      parts = [{ text: template.slice(0, at) }];
      if (url) {
        parts.push({ text: check.result === 'UNREACHABLE' ? t.sc_source_tried : t.sc_source, href: url });
      } else {
        parts.push({ text: t.sc_source_none });
      }
      parts.push({ text: template.slice(at + '{source}'.length) });
    }
    if (typeof check.note === 'string' && check.note.trim()) {
      parts.push({ text: fill(t.sc_note, { note: check.note.trim() }) });
    }
    parts = parts.filter(function (part) { return part.text !== ''; });
    return { text: parts.map(function (part) { return part.text; }).join(''), parts: parts };
  }

  // #1995: 予定の情報源（events:*）の確認の記録だけがある銘柄か。index の印（check_only）に加えて、
  // 根拠・仮説・発掘の記録・研究速報の各欄が本当に空のときだけ真にする（古い index・食い違いでは偽＝今までどおり）。
  // 決算（events:earnings）以外の情報源の確認だけのときも真（❤️レイ P2-1: 「根拠あり」に混ぜない）。
  // 文言を決算用にするかは checkIsEarnings で分ける。
  function checkOnly(index, sec) {
    var scope = sec && sec.research_scope;
    if (!scope || scope.check_only !== true) { return false; }
    return !objectItems(sec.direct).length && !objectItems(sec.indirect).length &&
      !objectItems(sec.upcoming).length && !objectItems(sec.hypotheses).length &&
      !objectItems(sec.discovery_records).length && !objectItems(sec.research_feed).length;
  }

  // #1793: 30秒欄の「発掘研究あり・購入前の根拠は未収録」に足す1行。台帳の先頭の行の note を要約せずに出す。
  // note が無い・空・文字列でないときは null（行を出さない。「理由なし」等の文も出さない）。
  function discoveryReason(sec) {
    var first = objectItems(sec && sec.discovery_records)[0];
    var note = first ? first.note : null;
    return typeof note === 'string' && note.trim() ? fill(config.text.disc_only_reason, { note: note.trim() }) : null;
  }

  // #1690: 原研究リンクの表示文字。Lab の Issue のコメントは「#n のコメント（原研究）」、Issue・PR は「#n（原研究）」、
  // それ以外はホスト名＋「（原研究）」、ホスト名を取れなければ「原研究のリンク」。href は呼び出し側で元の URL のまま使う。
  var LAB_ITEM_RE = /^https?:\/\/github\.com\/sadouninc\/Sado-Investment-Lab\/(issues|pull)\/(\d+)(?:#issuecomment-(\d+))?$/i;
  var HOST_RE = /^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$/;
  function originLinkText(url) {
    var t = config.text;
    var m = LAB_ITEM_RE.exec(url);
    if (m && m[3] && m[1].toLowerCase() === 'issues') { return fill(t.disc_link_comment, { number: m[2] }); }
    if (m && !m[3]) { return fill(t.disc_link_issue, { number: m[2] }); }
    var auth = /^https?:\/\/([^\/?#]*)/i.exec(url);
    var host = auth ? auth[1].replace(/^.*@/, '').replace(/:\d*$/, '').toLowerCase() : '';
    return HOST_RE.test(host) ? fill(t.disc_link_host, { host: host }) : t.disc_link_fallback;
  }

  function discoveryItem(row) {
    var t = config.text;
    var state = typeof row.research_state === 'string' ? row.research_state : String(row.research_state);
    var known = own(config.discoveryResearchStates, state) ? config.discoveryResearchStates[state] : null;
    var ref = typeof row.origin_url === 'string' ? row.origin_url.trim() : '';
    return {
      label: known ? known.label : fill(t.disc_state_unknown, { state: state }),
      state: known ? known.state : 'unknown',
      date: fill(t.disc_discovered, { date: formatJst(row.discovered_at) || '不明' }),
      link: /^https?:\/\//.test(ref) ? ref : null,
      linkText: /^https?:\/\//.test(ref) ? originLinkText(ref) : null,
      note: typeof row.note === 'string' && row.note.trim() ? row.note.trim() : null
    };
  }

  // #1395 S-DR: 10分欄の「発掘の記録（原研究）」。discovery_registry の無い古い index では null（何も足さない）。
  // 台帳を読めないときは「確認できません」。台帳に行の無い銘柄は null（行が無いことは調査範囲の欄が言う）。
  function discoveryView(index, sec) {
    var t = config.text;
    var source = index && index.discovery_registry;
    if (!source || typeof source !== 'object') { return null; }
    var reason = null;
    if (source.status !== 'OK') {
      reason = (typeof source.reason === 'string' && source.reason) || fill(t.disc_reason_status, { status: String(source.status) });
    }
    var rows = sec ? objectItems(sec.discovery_records) : [];
    var scope = sec && sec.research_scope && sec.research_scope.discovery_status;
    var listed = !!scope && (scope.status === 'DISCOVERED_ONLY' || scope.status === 'LISTED');
    if (!reason && sec && (listed !== (rows.length > 0) || (listed && typeof scope.count === 'number' && scope.count !== rows.length))) {
      reason = t.disc_reason_mismatch;
    }
    if (reason) {
      return { status: 'unavailable', title: t.disc_title, alertTitle: t.disc_unavailable_title,
        message: fill(t.disc_unavailable, { reason: reason }), items: [] };
    }
    if (!rows.length) { return null; }
    return { status: 'listed', title: fill(t.disc_title_count, { count: rows.length }), alertTitle: null,
      message: null, items: rows.map(discoveryItem) };
  }

  // #1860（#1647 S4）: 研究速報（レビュー前）。根拠の件数・鮮度には入れない。
  // NOT_PROVIDED・状態の項目なし（古い index）→ null（欄を出さない）。UNAVAILABLE・食い違い → 読み込めません。
  // OK で 0件 → 「ありません」。読めなかったことを 0件に見せない。
  var SAFE_HTTPS_RE = /^https:\/\/[^\s"'<>`\\\u0000-\u001f\u007f]+$/;
  // #1865: 長い要約を冒頭と続きに分ける。limit 以下なら rest は null（開閉なし）。
  // 先頭 limit 文字に「。」があれば最後の「。」まで、無ければ limit 文字で切って冒頭に「…」を付ける。
  // 冒頭（「…」を除く）＋続き＝元の要約（文字の重複・欠落なし）。文字はコードポイントで数える。
  function splitSummary(text, limit) {
    var chars = Array.from(String(text == null ? '' : text));
    if (!(limit > 0) || chars.length <= limit) { return { head: chars.join(''), rest: null, cut: false }; }
    var cut = chars.slice(0, limit).lastIndexOf('。');
    if (cut >= 0) {
      return { head: chars.slice(0, cut + 1).join(''), rest: chars.slice(cut + 1).join(''), cut: false };
    }
    return { head: chars.slice(0, limit).join('') + config.text.rf_summary_ellipsis,
      rest: chars.slice(limit).join(''), cut: true };
  }
  function researchFeedItem(item) {
    var t = config.text;
    var known = Object.prototype.hasOwnProperty.call(config.researchFeedStatuses, item.status);
    var entry = known ? config.researchFeedStatuses[item.status] : null;
    var eventText = formatJst(item.event_as_of);
    var published = formatJst(item.feed_published_at);
    // 原発表は日付だけ（JST に直した日付。読めなければ元の文字列）。
    var eventDate = eventText ? (/ JST$/.test(eventText) ? eventText.slice(0, 10) : eventText) : null;
    var label = entry ? entry.label : fill(t.rf_status_unknown, { status: String(item.status) });
    var summary = typeof item.summary === 'string' ? item.summary : '';
    var parts = splitSummary(summary, config.researchFeedSummaryLimit);
    return {
      state: entry ? entry.state : 'unknown',
      label: label,
      summary: summary,
      summaryHead: parts.head,
      summaryRest: parts.rest,
      eventAsOf: fill(t.rf_event_as_of, { date: eventDate || t.rf_unknown_time }),
      published: fill(t.rf_published, { time: published || t.rf_unknown_time }),
      sourceUrl: typeof item.source_url === 'string' && SAFE_HTTPS_RE.test(item.source_url) ? item.source_url : null,
      // #1862: 読み上げ用。状態と原発表の日付を足す（日付が無いときは状態だけ）。
      sourceLabel: eventDate ? fill(t.rf_source_link_label, { status: label, date: eventDate })
        : fill(t.rf_source_link_label_nodate, { status: label })
    };
  }

  function researchFeedView(index, sec) {
    var t = config.text;
    var source = index && index.research_feed_source;
    if (!source || typeof source !== 'object' || source.status === 'NOT_PROVIDED') { return null; }
    var unavailable = function (reason) {
      return { status: 'unavailable', title: t.rf_title, alertTitle: t.rf_unavailable_title,
        message: fill(t.rf_unavailable, { reason: reason }), items: [] };
    };
    if (source.status !== 'OK') {
      // #1862: 内部の理由はそのまま出さず、利用者向けの文に置き換える。知らない理由・理由なしは「確認できません」。
      var kind = typeof source.reason === 'string' &&
        Object.prototype.hasOwnProperty.call(config.researchFeedReasons, source.reason)
        ? config.researchFeedReasons[source.reason] : null;
      return unavailable(kind === 'missing' ? t.rf_reason_missing : kind === 'format' ? t.rf_reason_format : t.rf_reason_unknown);
    }
    var rows = sec && sec.research_feed;
    if (!Array.isArray(rows)) { return unavailable(t.rf_reason_mismatch); }
    var items = objectItems(rows).map(researchFeedItem);
    return { status: items.length ? 'listed' : 'empty',
      title: fill(t.rf_title_count, { count: items.length }), caution: t.rf_caution,
      message: items.length ? null : t.rf_empty, items: items, feedPage: config.researchFeedPage, feedLink: t.rf_feed_link };
  }

  function view(index, raw) {
    var code = normalizeCode(raw);
    if (!CODE_RE.test(code)) {
      return { status: 'invalid', code: code, message: config.text.invalid_code };
    }
    var securities = (index && index.securities) || {};
    var asOf = index && index.as_of ? formatJst(index.as_of) : null;
    if (!Object.prototype.hasOwnProperty.call(securities, code)) {
      var global = coverageRows(index && index.source_coverage);
      return {
        status: 'not_found', code: code, asOf: asOf, message: config.text.not_found,
        coverage: global.rows, coverageGap: true, coverageGaps: global.gaps,
        // #1488: 「根拠なし」の枠で銘柄が無いことは言っているので、欠けが無ければ
        // ここでは繰り返さず、情報源の範囲の説明だけにする（欠けがあれば欠けの注意を優先）。
        coverageMessage: global.gap ? global.gapMessage : config.text.coverage_note,
        scope: scopeView(null, index && index.source_coverage, true),
        hypotheses: hypothesesView(index, null),
        discovery: discoveryView(index, null),
        coverageSummary: global.summary.replace(config.text.coverage_ok_title, config.text.source_status_title),
        freshnessRule: freshnessRuleText(index)
      };
    }
    var sec = securities[code] || {};
    var cov = coverageRows(sec.coverage);
    var scope = scopeView(sec.research_scope, sec.coverage, false);
    var relations = relationsView(sec, scope);
    var hypotheses = hypothesesView(index, sec);
    var breakdown = directBreakdown(sec, scope);
    var newest = latestDirect(sec);
    var toView = function (item) { return itemView(item, securities); };
    var onlyDiscovered = discoveredOnly(index, sec);
    var onlyFeed = feedOnly(index, sec);
    var onlyCheck = !onlyFeed && checkOnly(index, sec);
    var checkLines = objectItems(sec.upcoming).length ? [] : securityCheckLines(sec);
    var checkText = securityCheckLine(sec) ? config.text.sc_only_title : config.text.sc_only_title_other;
    return {
      status: 'found',
      // #1995: 決算予定の確認の記録だけがある銘柄。先頭の1行と、名前が無いときの見出し（無ければ null＝今までどおり）。
      checkOnlyNotice: onlyCheck ? checkText : null,
      checkOnlyHeading: onlyCheck && !sec.name ? fill(config.text.rf_only_heading, { code: code }) : null,
      // #1995・#1997: 「次に決まること」0件の枠で、情報源の行より先に出す確認の1行の並び（決算が先、その後に
      // 決算以外の events:*。1行ずつ text・parts・key。無ければ空）。
      emptyUpcomingChecks: checkLines,
      // #1877: 研究速報だけがある銘柄。先頭の1行と、名前が無いときの見出し（名前があれば null＝今までどおり）。
      feedOnlyNotice: onlyFeed ? fill(config.text.rf_only_title, { count: objectItems(sec.research_feed).length }) : null,
      feedOnlyHeading: onlyFeed && !sec.name ? fill(config.text.rf_only_heading, { code: code }) : null,
      discoveryNotice: onlyDiscovered ? { title: config.text.disc_only_title, message: config.text.disc_only } : null,
      discoveryReason: onlyDiscovered ? discoveryReason(sec) : null,
      discovery: discoveryView(index, sec),
      relationSummary: relationSummary(sec, relations),
      directBreakdown: breakdown ? breakdown.text : null,
      directBreakdownParts: breakdown ? breakdown.parts : null,
      latestDirect: newest ? newest.text : null,
      latestDirectParts: newest ? newest.parts : null,
      code: code,
      name: sec.name || null,
      asOf: asOf,
      coverage: cov.rows,
      coverageGap: cov.gap,
      coverageMessage: cov.gap ? cov.gapMessage : config.text.coverage_note,
      coverageGaps: cov.gaps,
      coverageSummary: cov.summary,
      freshnessRule: freshnessRuleText(index),
      scope: scope,
      hypotheses: hypotheses,
      hypothesisNotice: hypothesisNotice(hypotheses, sec),
      direct: newestFirst(objectItems(sec.direct)).map(toView),
      relations: relations,
      indirect: objectItems(sec.indirect).map(toView),  // #1649: null・文字列・数値の要素は飛ばす（direct と同じ）
      upcoming: objectItems(sec.upcoming).map(toView),
      // #1822: 0件のときだけ。1件以上なら空（今と同じ表示）。
      emptyUpcomingSources: objectItems(sec.upcoming).length ? [] :
        upcomingSourceNotes(sec.coverage, index && index.source_coverage,
          checkLines.map(function (line) { return line.key; })),
      emptyDirect: onlyDiscovered ? config.text.no_direct_discovered : config.text.no_direct,
      emptyIndirect: emptyIndirectText(scope, relations),
      emptyUpcoming: config.text.no_upcoming,
      researchFeed: researchFeedView(index, sec),
      pricedIn: config.text.priced_in
    };
  }

  function knownSecurities(index) {
    var securities = (index && index.securities) || {};
    return Object.keys(securities).sort().map(function (code) {
      var sec = securities[code] || {};
      var onlyFeed = feedOnly(index, sec);
      return { code: code, name: sec.name || null, discoveredOnly: discoveredOnly(index, sec),
        feedOnly: onlyFeed, checkOnly: !onlyFeed && checkOnly(index, sec), checkEarnings: !!securityCheckLine(sec) };
    });
  }

  // #1722: 一覧を「根拠あり」と「発掘研究のみ（根拠未収録）」に分ける。各まとまりの中は knownSecurities の順のまま。
  // 0 件のまとまりは見出しを null にする（画面に出さない）。
  // #1724: discoveredTitleTail は見出しの末尾の折り返さない部分（見出しがその文字で終わるときだけ）。
  function knownGroups(index) {
    var rows = knownSecurities(index);
    var evidence = rows.filter(function (row) { return !row.discoveredOnly && !row.feedOnly && !row.checkOnly; });
    var discovered = rows.filter(function (row) { return row.discoveredOnly; });
    // #1877: 研究速報だけがある銘柄は「根拠あり」に混ぜず、別の閉じた入れ子にする。
    var feed = rows.filter(function (row) { return row.feedOnly && !row.discoveredOnly; });
    var discoveredTitle = discovered.length ? fill(config.text.known_discovered_title, { count: discovered.length }) : null;
    var tail = discoveredTitle ? fill(config.text.known_discovered_nowrap, { count: discovered.length }) : null;
    var feedTitle = feed.length ? fill(config.text.known_feed_title, { count: feed.length }) : null;
    var feedTail = feedTitle ? fill(config.text.known_discovered_nowrap, { count: feed.length }) : null;
    // #1995: 決算予定の確認だけがある銘柄も「根拠あり」に混ぜず、別の閉じた入れ子にする。
    var checked = rows.filter(function (row) { return row.checkOnly && !row.discoveredOnly; });
    var checkTitle = checked.length ? fill(config.text.known_check_title, { count: checked.length }) : null;
    var checkTail = checkTitle ? fill(config.text.known_discovered_nowrap, { count: checked.length }) : null;
    return {
      evidence: evidence,
      discovered: discovered,
      feed: feed,
      evidenceTitle: evidence.length ? fill(config.text.known_evidence_title, { count: evidence.length }) : null,
      discoveredTitle: discoveredTitle,
      discoveredTitleTail: tail && tail.length < discoveredTitle.length &&
        discoveredTitle.slice(-tail.length) === tail ? tail : null,
      feedTitle: feedTitle,
      feedTitleTail: feedTail && feedTail.length < feedTitle.length &&
        feedTitle.slice(-feedTail.length) === feedTail ? feedTail : null,
      checked: checked,
      checkTitle: checkTitle,
      checkTitleTail: checkTail && checkTail.length < checkTitle.length &&
        checkTitle.slice(-checkTail.length) === checkTail ? checkTail : null
    };
  }

  return { normalizeCode: normalizeCode, codeFromHash: codeFromHash, formatJst: formatJst, view: view,
    knownSecurities: knownSecurities, knownGroups: knownGroups, scopeRowText: scopeRowText };
}

if (typeof document !== 'undefined') {
  (function () {
    'use strict';
    var configNode = document.getElementById('risk-check-config');
    var root = document.getElementById('risk-check');
    if (!configNode || !root) { return; }
    var config = JSON.parse(configNode.textContent);
    var core = riskCheckCore(config);
    var form = document.getElementById('risk-check-form');
    var input = document.getElementById('risk-check-code');
    var result = document.getElementById('risk-check-result');
    var known = document.getElementById('risk-check-known');
    var knownEvidenceTitle = document.getElementById('risk-check-known-evidence-title');
    var knownDiscoveredGroup = document.getElementById('risk-check-known-discovered-group');
    var knownDiscoveredTitle = document.getElementById('risk-check-known-discovered-title');
    var knownDiscovered = document.getElementById('risk-check-known-discovered');
    var knownFeedGroup = document.getElementById('risk-check-known-feed-group');
    var knownFeedTitle = document.getElementById('risk-check-known-feed-title');
    var knownFeed = document.getElementById('risk-check-known-feed');
    var knownCheckGroup = document.getElementById('risk-check-known-check-group');
    var knownCheckTitle = document.getElementById('risk-check-known-check-title');
    var knownCheck = document.getElementById('risk-check-known-check');
    var index = null;
    var loadError = false;
    // #1559: 読み込み完了前に「根拠を表示」が押されたか（完了時にその時点の入力欄の値で出す）。
    var pendingRequest = false;
    // #1559（❤️レイ 6331553238 P3-1）: 読み込みが終わったか（成功・失敗とも）。index の値では判定しない
    // （データが JSON の null などでも「読み込み中」のまま終わらないようにする）。
    var loaded = false;

    function el(tag, attrs, text) {
      var node = document.createElement(tag);
      Object.keys(attrs || {}).forEach(function (key) { node.setAttribute(key, attrs[key]); });
      if (text != null) { node.textContent = String(text); }
      return node;
    }

    function chip(state, text) {
      return el('span', { 'class': 'codex-status-chip', 'data-state': state }, text);
    }

    function alertBox(state, title, body) {
      var box = el('div', { 'class': 'codex-alert', 'data-state': state, 'role': 'status' });
      box.appendChild(el('strong', null, title));
      if (body) { box.appendChild(el('p', null, body)); }
      return box;
    }

    function link(href, text) {
      var a = el('a', { href: href, rel: 'noopener noreferrer', target: '_blank' }, text);
      return a;
    }

    function itemNode(item) {
      var card = el('li', { 'class': 'codex-evidence' });
      card.appendChild(el('p', { 'class': 'risk-check-summary' }, item.summary));
      if (item.path) {
        var path = el('p', { 'class': 'codex-evidence__meta' }, '経路: ' + item.path);
        card.appendChild(path);
        if (item.origin) { card.appendChild(el('p', { 'class': 'codex-evidence__meta' }, '発生元: ' + item.origin)); }
        var viaMeta = [];
        if (item.viaConfidence) { viaMeta.push('関係の確度: ' + item.viaConfidence); }
        if (item.viaObservedAt) { viaMeta.push('関係の観測日: ' + item.viaObservedAt); }
        viaMeta.push('関係の鮮度: ');
        var vm = el('p', { 'class': 'codex-evidence__meta' }, viaMeta.join(' · '));
        vm.appendChild(chip(item.viaFreshnessState || 'unknown', item.viaFreshness + (item.viaAgeDays != null ? '・' + item.viaAgeDays + '日前' : '')));
        if (item.viaLink) { vm.appendChild(document.createTextNode(' · 関係の根拠: ')); vm.appendChild(link(item.viaLink, item.viaLink)); }
        card.appendChild(vm);
      }
      var meta = [item.kind];
      // #1504: 予定日の確定と内容の評価は別の軸。どちらも「見出し: 値」の同じ形で並べる。
      if (item.eventDate) { meta.push('予定日: ' + item.eventDate); }
      if (item.eventStatusText) { meta.push(item.eventStatusText); }
      if (item.occurredAt) { meta.push(config.text.evidence_date + item.occurredAt); }
      if (item.fetchedAt) { meta.push('取得日時: ' + item.fetchedAt); }
      if (!item.occurredAt && !item.fetchedAt && !item.eventDate) { meta.push('日付: 不明'); }
      meta.push(item.evidenceReview);
      // ⭐️ミナ B1: 項目ごとに折れない単位（.risk-check-date）にし、折れるのは区切りの「 · 」だけ。
      // 「内容の評価」の補足は長いので単位の外（折れてよい）。鮮度のチップの前に区切りは付けない（N1）。
      var metaNode = el('p', { 'class': 'codex-evidence__meta' });
      meta.forEach(function (part, i) {
        if (i) { metaNode.appendChild(document.createTextNode(' · ')); }
        metaNode.appendChild(el('span', { 'class': 'risk-check-date' }, part));
      });
      if (item.evidenceReviewNote) { metaNode.appendChild(document.createTextNode(item.evidenceReviewNote)); }
      metaNode.appendChild(document.createTextNode(' '));
      metaNode.appendChild(chip(item.freshnessState, item.freshness + (item.ageDays != null ? '・' + item.ageDays + '日前' : '')));
      card.appendChild(metaNode);
      var links = el('p', { 'class': 'codex-evidence__meta' }, '根拠: ');
      if (!item.links.length) { links.appendChild(document.createTextNode('なし')); }
      item.links.forEach(function (entry, i) {
        if (i) { links.appendChild(document.createTextNode(' / ')); }
        links.appendChild(entry.href ? link(entry.href, entry.text) : document.createTextNode(entry.text));
      });
      card.appendChild(links);
      return card;
    }

    function relationList(items) {
      var list = el('ul', { 'class': 'risk-check-list' });
      items.forEach(function (item) {
        var card = el('li', { 'class': 'codex-evidence' });
        // 確度が先。未確認の経路は太字にせず、確認済みと同じ重さに読ませない。
        var head = el('p', { 'class': 'codex-evidence__meta' });
        head.appendChild(chip(item.state, item.confidence));
        card.appendChild(head);
        card.appendChild(el('p', { 'class': item.unverified ? 'risk-check-note' : 'risk-check-summary' }, item.path));
        var meta = el('p', { 'class': 'codex-evidence__meta' });
        meta.appendChild(el('span', { 'class': 'risk-check-date' }, '観測日: ' + item.observedAt));
        meta.appendChild(document.createTextNode(' · '));
        meta.appendChild(chip(item.freshnessState, item.freshness));
        card.appendChild(meta);
        var source = el('p', { 'class': 'codex-evidence__meta' }, '出典: ' + (item.link ? '' : config.text.hyp_not_set));
        if (item.link) { source.appendChild(link(item.link, item.link)); }
        card.appendChild(source);
        card.appendChild(el('p', { 'class': 'codex-evidence__meta' }, item.linked));
        list.appendChild(card);
      });
      return list;
    }

    // #1441: 登録されているつながり。残りは折りたたむが、未確認の件数は見出しで分かる。
    function relationsNode(sec, rel, count) {
      sec.appendChild(el('h4', null, rel.title));
      if (rel.message) { sec.appendChild(alertBox('unavailable', rel.alertTitle, rel.message)); }
      if (rel.shown.length) { sec.appendChild(relationList(rel.shown)); }
      if (rel.folded.length) {
        var details = el('details', { 'class': 'codex-disclosure risk-check-coverage-details' });
        details.appendChild(el('summary', null, rel.foldTitle));
        var body = el('div', { 'class': 'codex-disclosure__body' });
        body.appendChild(relationList(rel.folded));
        details.appendChild(body);
        sec.appendChild(details);
      }
      sec.appendChild(el('h4', null, config.text.rel_beyond.replace('{count}', count)));
    }

    // emptyNotes: 0件のとき、同じ枠の中に足す行（#1822、「次に決まること」の日程の情報源）。
    // emptyLead: 0件のとき、枠の「0件」の直下（ほかの行より先）に出す行の並び（#1995・#1997、予定の情報源の確認結果。
    // 1行ずつ parts の並び）。
    function section(title, items, emptyText, rel, emptyNotes, emptyLead) {
      emptyLead = (emptyLead || []).filter(function (line) { return line && line.parts; });
      var sec = el('section', { 'class': 'risk-check-section' });
      sec.appendChild(el('h3', null, title + '（' + items.length + '件）'));
      if (rel) { relationsNode(sec, rel, items.length); }
      if (!items.length) {
        var box = alertBox('unknown', '0件', emptyLead.length ? null : emptyText);
        if (emptyLead.length) {
          emptyLead.forEach(function (line) {
            var lead = el('p', { 'class': 'risk-check-security-check' });
            line.parts.forEach(function (part) {
              lead.appendChild(part.href ? link(part.href, part.text) : document.createTextNode(part.text));
            });
            box.appendChild(lead);
          });
          if (emptyText) { box.appendChild(el('p', null, emptyText)); }
        }
        (emptyNotes || []).forEach(function (text) { box.appendChild(el('p', { 'class': 'risk-check-note' }, text)); });
        sec.appendChild(box);
        return sec;
      }
      var list = el('ul', { 'class': 'risk-check-list' });
      items.forEach(function (item) { list.appendChild(itemNode(item)); });
      sec.appendChild(list);
      return sec;
    }

    // #1860（#1647 S4）: 研究速報（レビュー前）。要約は文字として出す（textContent）。太字にしない。
    function researchFeedNode(view) {
      var sec = el('section', { 'class': 'risk-check-section risk-check-research-feed' });
      sec.appendChild(el('h3', null, view.title));
      if (view.status === 'unavailable') {
        sec.appendChild(alertBox('unavailable', view.alertTitle, view.message));
        return sec;
      }
      sec.appendChild(el('p', { 'class': 'codex-card-question' }, view.caution));
      if (!view.items.length) {
        sec.appendChild(alertBox('unknown', '0件', view.message));
      } else {
        var list = el('ul', { 'class': 'risk-check-list' });
        view.items.forEach(function (item) {
          var card = el('li', { 'class': 'codex-evidence' });
          var head = el('p', { 'class': 'codex-evidence__meta' });
          head.appendChild(chip(item.state, item.label));
          card.appendChild(head);
          // #1865: 長い要約は冒頭だけを見せ、続きを閉じた開閉（既存の codex-disclosure）に入れる。
          card.appendChild(el('p', { 'class': 'risk-check-note' }, item.summaryHead));
          if (item.summaryRest != null) {
            var more = el('details', { 'class': 'codex-disclosure risk-check-coverage-details' });
            more.appendChild(el('summary', null, config.text.rf_summary_more));
            var moreBody = el('div', { 'class': 'codex-disclosure__body' });
            moreBody.appendChild(el('p', { 'class': 'risk-check-note' }, item.summaryRest));
            more.appendChild(moreBody);
            card.appendChild(more);
          }
          var meta = el('p', { 'class': 'codex-evidence__meta' });
          meta.appendChild(el('span', { 'class': 'risk-check-date' }, item.eventAsOf));
          meta.appendChild(document.createTextNode(' · '));
          meta.appendChild(el('span', { 'class': 'risk-check-date' }, item.published));
          card.appendChild(meta);
          if (item.sourceUrl) {
            var src = el('p', { 'class': 'codex-evidence__meta' }, config.text.rf_source);
            var a = src.appendChild(link(item.sourceUrl, config.text.rf_source_link));
            a.setAttribute('aria-label', item.sourceLabel);
            card.appendChild(src);
          } else {
            card.appendChild(el('p', { 'class': 'codex-evidence__meta' }, config.text.rf_source_none));
          }
          list.appendChild(card);
        });
        sec.appendChild(list);
      }
      // #1862: 一覧へのリンクもカード内のリンクと同じ見た目（.codex-evidence a と同じ規則、既存トークン）。
      var feed = el('p', { 'class': 'codex-evidence__meta risk-check-feed-link' });
      feed.appendChild(el('a', { href: view.feedPage }, view.feedLink));
      sec.appendChild(feed);
      return sec;
    }

    function conditionNode(card, title, items) {
      card.appendChild(el('p', { 'class': 'risk-check-label' }, title));
      var list = el('ul', { 'class': 'risk-check-conditions' });
      items.forEach(function (text) { list.appendChild(el('li', null, text)); });
      card.appendChild(list);
    }

    function observationList(items) {
      var list = el('ul', { 'class': 'risk-check-list risk-check-observations' });
      items.forEach(function (o) {
        var li = el('li');
        var head = el('p', { 'class': 'codex-evidence__meta' });
        head.appendChild(chip(o.state, o.label));
        head.appendChild(document.createTextNode(' '));
        head.appendChild(el('span', { 'class': 'risk-check-date' }, o.date));
        head.appendChild(document.createTextNode(' · 発行元: ' + o.publisher));
        li.appendChild(head);
        var source = el('p', { 'class': 'codex-evidence__meta' }, '出典: ' + (o.link ? '' : config.text.hyp_not_set));
        if (o.link) { source.appendChild(link(o.link, o.link)); }
        li.appendChild(source);
        if (o.note) { li.appendChild(el('p', { 'class': 'risk-check-note' }, o.note)); }
        list.appendChild(li);
      });
      return list;
    }

    // #1431: 観測の中身。残りは折りたたむが、反証があることは折りたたみの外で分かる。
    function observationsNode(card, view) {
      if (!view) { return; }
      if (view.message) { card.appendChild(el('p', { 'class': 'codex-evidence__meta' }, view.message)); }
      if (view.shown.length) { card.appendChild(observationList(view.shown)); }
      if (view.folded.length) {
        var details = el('details', { 'class': 'codex-disclosure risk-check-coverage-details' });
        details.appendChild(el('summary', null, view.foldTitle));
        var body = el('div', { 'class': 'codex-disclosure__body' });
        body.appendChild(observationList(view.folded));
        details.appendChild(body);
        card.appendChild(details);
      }
      card.appendChild(el('p', { 'class': 'codex-evidence__meta' }, view.nextCheck));
    }

    function hypothesisNode(item) {
      var card = el('li', { 'class': 'codex-evidence' });
      card.appendChild(chip(item.state, item.statusLabel));
      card.appendChild(el('p', { 'class': 'risk-check-summary' }, item.statement));
      conditionNode(card, config.text.hyp_invalidation, item.invalidation);
      conditionNode(card, config.text.hyp_must_happen, item.mustHappen);
      card.appendChild(el('p', { 'class': 'codex-evidence__meta' }, '観測の状況: ' + item.evidence.text +
        (item.evidence.latest ? ' 最新の観測日: ' + item.evidence.latest : '')));
      observationsNode(card, item.observations);
      var meta = el('p', { 'class': 'codex-evidence__meta' }, '期間: ' + item.horizon + ' · 版: ' + item.version + ' · ');
      meta.appendChild(el('span', { 'class': 'risk-check-date' }, '改訂日: ' + item.revisedAt));
      card.appendChild(meta);
      sourcesNode(card, item.sources);
      return card;
    }

    // #1911: 仮説の出典。本当に空のときだけ「未設定」。URL だけの行ばかりなら従来どおり1行に「 / 」で並べ、
    // 説明のある行があれば、各行を文として並べて行の中の URL をリンクにする（長い URL は折り返す）。
    function sourcesNode(card, sources) {
      if (!sources.length) {
        card.appendChild(el('p', { 'class': 'codex-evidence__meta' }, '出典: ' + config.text.hyp_not_set));
        return;
      }
      var bare = sources.every(function (src) { return src.parts.length === 1 && src.parts[0].href; });
      if (bare) {
        var line = el('p', { 'class': 'codex-evidence__meta' }, '出典: ');
        sources.forEach(function (src, i) {
          if (i) { line.appendChild(document.createTextNode(' / ')); }
          line.appendChild(link(src.parts[0].href, src.parts[0].href));
        });
        card.appendChild(line);
        return;
      }
      card.appendChild(el('p', { 'class': 'codex-evidence__meta' }, '出典:'));
      var list = el('ul', { 'class': 'codex-evidence__meta risk-check-conditions risk-check-sources' });
      sources.forEach(function (src) {
        var li = el('li');
        src.parts.forEach(function (part) {
          li.appendChild(part.href ? link(part.href, part.href) : document.createTextNode(part.text));
        });
        list.appendChild(li);
      });
      card.appendChild(list);
    }

    // #1424: 投資仮説と、崩れる条件（現在の仮説 → 過去の仮説）。
    function hypothesesNode(hyp) {
      var sec = el('section', { 'class': 'risk-check-section' });
      sec.appendChild(el('h3', null, hyp.title));
      if (hyp.message) {
        sec.appendChild(alertBox(hyp.status === 'unavailable' ? 'unavailable' : 'unknown', hyp.alertTitle, hyp.message));
      }
      function group(items) {
        if (!items.length) { return; }
        var list = el('ul', { 'class': 'risk-check-list' });
        items.forEach(function (item) { list.appendChild(hypothesisNode(item)); });
        sec.appendChild(list);
      }
      group(hyp.current);
      if (hyp.past.length) { sec.appendChild(el('h4', null, config.text.hyp_past_title + '（' + hyp.past.length + '件）')); }
      group(hyp.past);
      return sec;
    }

    // #1395 S-DR: 発掘の記録（原研究）。研究の状態は文字でも出す（色だけに頼らない）。
    function discoveryNode(d) {
      var sec = el('section', { 'class': 'risk-check-section' });
      sec.appendChild(el('h3', null, d.title));
      if (d.message) { sec.appendChild(alertBox('unavailable', d.alertTitle, d.message)); }
      if (d.items.length) {
        var list = el('ul', { 'class': 'risk-check-list' });
        d.items.forEach(function (item) {
          var card = el('li', { 'class': 'codex-evidence' });
          card.appendChild(chip(item.state, item.label));
          var meta = el('p', { 'class': 'codex-evidence__meta' });
          meta.appendChild(el('span', { 'class': 'risk-check-date' }, item.date));
          card.appendChild(meta);
          var origin = el('p', { 'class': 'codex-evidence__meta' }, config.text.disc_origin + (item.link ? '' : config.text.hyp_not_set));
          if (item.link) { origin.appendChild(link(item.link, item.linkText)); }
          card.appendChild(origin);
          if (item.note) { card.appendChild(el('p', { 'class': 'risk-check-note' }, item.note)); }
          list.appendChild(card);
        });
        sec.appendChild(list);
      }
      return sec;
    }

    function coverageNode(v) {
      var sec = el('section', { 'class': 'risk-check-section' });
      sec.appendChild(el('h3', null, '情報の充足状況'));
      // #1834 P3-1: 鮮度の基準はこの枠に1回だけ（カードごとには繰り返さない）。基準が読めないときは出さない。
      // 見出しのすぐ後に置き、情報源の状態の要約・欠けの一覧・折りたたみの並びは変えない。
      if (v.freshnessRule) { sec.appendChild(el('p', null, v.freshnessRule)); }
      sec.appendChild(el('h4', null, config.text.source_status_title));
      // 1 行要約と警告文は折りたたみの外に常に出す（欠けを隠さない）。
      sec.appendChild(alertBox(v.coverageGap ? 'stale' : 'normal', v.coverageSummary, v.coverageMessage));
      // #1447 S2: 何が欠けているかは、開かなくても読めるようにする。
      if (v.coverageGaps.length) {
        var gaps = el('ul', { 'class': 'risk-check-list risk-check-gaps' });
        v.coverageGaps.forEach(function (line) {
          var li = el('li', { 'class': 'risk-check-coverage' });
          // #1447 S3: 日付（時刻つきを含む）は途中で折り返さない。奇数番目が日付。
          line.split(/(\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2} JST)?)/).forEach(function (part, i) {
            if (part) { li.appendChild(i % 2 ? el('span', { 'class': 'risk-check-date' }, part) : document.createTextNode(part)); }
          });
          gaps.appendChild(li);
        });
        sec.appendChild(gaps);
      }
      var details = el('details', { 'class': 'codex-disclosure risk-check-coverage-details' });
      details.appendChild(el('summary', null, config.text.coverage_details + '（' + v.coverage.length + '件）'));
      var body = el('div', { 'class': 'codex-disclosure__body' });
      var list = el('ul', { 'class': 'risk-check-list' });
      v.coverage.forEach(function (row) {
        var li = el('li', { 'class': 'risk-check-coverage' });
        li.appendChild(chip(row.state, row.statusLabel));
        // #1642 仕様6: 最終更新の日付は折れない単位（既存の .risk-check-date）にする（320px で日付の途中で折れない）。
        li.appendChild(document.createTextNode(' ' + row.label + ' — 最終更新: '));
        li.appendChild(row.lastUpdated ? el('span', { 'class': 'risk-check-date' }, row.lastUpdated) : document.createTextNode('不明'));
        li.appendChild(document.createTextNode((row.note ? '（' + row.note + '）' : '') +
          (row.unconfirmed ? '。' + row.unconfirmed : '')));
        list.appendChild(li);
      });
      body.appendChild(list);
      details.appendChild(body);
      sec.appendChild(details);
      sec.appendChild(scopeNode(v.scope));
      return sec;
    }

    // #1411: この銘柄の調査範囲。関係データの整備状況は折りたたみの外に常に出す。
    function scopeNode(scope) {
      var wrap = el('div', { 'class': 'risk-check-scope' });
      wrap.appendChild(el('h4', null, config.text.scope_title));
      wrap.appendChild(alertBox(scope.relationState, scope.relationTitle, scope.relationMessage));
      var details = el('details', { 'class': 'codex-disclosure risk-check-coverage-details' });
      details.appendChild(el('summary', null, config.text.scope_details + scope.zeroSummary));
      var body = el('div', { 'class': 'codex-disclosure__body' });
      var list = el('ul', { 'class': 'risk-check-list' });
      scope.sources.forEach(function (row) {
        var li = el('li', { 'class': 'risk-check-coverage' });
        var hasChip = !!row.statusLabel;
        if (hasChip) { li.appendChild(chip(row.state, row.statusLabel)); }
        li.appendChild(document.createTextNode((hasChip ? ' ' : '') + row.label + ' — ' + core.scopeRowText(row, hasChip)));
        list.appendChild(li);
      });
      body.appendChild(list);
      details.appendChild(body);
      wrap.appendChild(details);
      return wrap;
    }

    // #1447: フォーカスを移し、結果の先頭から読めるようにする（focus だけだと、縦に長い
    // 結果の途中が画面に出る）。
    function showResult() {
      result.focus({ preventScroll: true });
      result.scrollIntoView({ block: 'start' });
    }

    // #1557（❤️レイ P3-3）: フラグメントからの表示で render() が例外を出したときの、既存と同じ失敗表示。
    function showLoadFailed() {
      result.textContent = '';
      result.appendChild(alertBox('unavailable', '読み込めません', config.text.load_failed));
      showResult();
    }

    // #1559（❤️レイ P3-1 / ⭐️ミナ）: 読み込み中は失敗と分けて「読み込み中」と出す（状態色は既存の normal）。
    function showLoading() {
      result.textContent = '';
      result.appendChild(alertBox('normal', config.text.loading_title, config.text.loading));
      showResult();
    }

    // #1559（❤️レイ P3-2）: render() の例外の受け止めをここ 1 か所にまとめる。どの経路でも
    // 途中まで描いた結果を残さず、既存の「読み込めません」にする。
    function safeRender(raw) {
      try { render(raw); } catch (e) { showLoadFailed(); }
    }

    // #1559: 利用者の表示要求（フォーム送信・既知銘柄ボタン）。読み込み完了前なら読み込み中と出して、
    // 完了時に出す。
    function requestRender(raw) {
      if (!loaded) {
        pendingRequest = true;
        showLoading();
        return;
      }
      safeRender(raw);
    }

    // #1557（⭐️ミナ D-P3-1）: 結果へ移った後でも、入力欄へ戻って別の銘柄を入れられるようにする。
    // ページ内リンクの既定動作（URL のフラグメントの書き換え）は止め、入力欄へ移るだけにする。
    function searchAgainLink() {
      // #1561（⭐️ミナ D-P3-3）: 文字の見た目は変えず、当たり判定だけ入力欄と同じ高さ（2.75rem）にする。
      var a = el('a', { href: '#' + input.id, 'class': 'risk-check-again' }, '別の銘柄を調べる');
      a.addEventListener('click', function (event) {
        event.preventDefault();
        input.focus();
        input.scrollIntoView({ block: 'center' });
        if (input.select) { input.select(); }
      });
      var p = el('p', { 'class': 'codex-card-question risk-check-again-row' });
      p.appendChild(a);
      return p;
    }

    function render(raw) {
      result.textContent = '';
      if (loadError || !index) {
        result.appendChild(alertBox('unavailable', '読み込めません', config.text.load_failed));
        showResult();
        return;
      }
      var v = core.view(index, raw);
      if (v.status === 'invalid') {
        result.appendChild(alertBox('unknown', '入力を確認してください', v.message));
        showResult();
        return;
      }
      var head = el('div', { 'class': 'codex-summary-card' });
      head.appendChild(el('h2', null, v.feedOnlyHeading || v.checkOnlyHeading ||
        (v.code + ' ' + (v.name || '（銘柄名は根拠データにありません）'))));
      head.appendChild(el('p', { 'class': 'codex-card-question' }, '根拠データの基準日: ' + (v.asOf || '不明')));
      if (v.relationSummary) { head.appendChild(el('p', { 'class': 'codex-card-question' }, v.relationSummary)); }
      // #1877（⭐️ミナ Design Gate 6537987602）: 研究速報だけがある銘柄は、根拠の内訳の段落の代わりに
      // 見出し・基準日の直下（「別の銘柄を調べる」の上）へ状態の1行を普通の段落（太字）で置く。
      if (v.feedOnlyNotice || v.checkOnlyNotice) {
        // #1995: 決算予定の確認だけがある銘柄も同じ形（太字の普通の段落）。
        var feedLine = el('p', null);
        feedLine.appendChild(el('strong', null, v.feedOnlyNotice || v.checkOnlyNotice));
        head.appendChild(feedLine);
      } else if (v.directBreakdownParts) {
        var breakdownNode = el('p', { 'class': 'codex-card-question' });
        v.directBreakdownParts.forEach(function (part) {
          breakdownNode.appendChild(part.unit ? el('span', { 'class': 'risk-check-date' }, part.text)
            : document.createTextNode(part.text));
        });
        head.appendChild(breakdownNode);
      }
      if (v.latestDirectParts) {
        var latestNode = el('p', { 'class': 'codex-card-question' });
        v.latestDirectParts.forEach(function (part) {
          latestNode.appendChild(part.unit ? el('span', { 'class': 'risk-check-date' }, part.text)
            : document.createTextNode(part.text));
        });
        head.appendChild(latestNode);
      }
      head.appendChild(searchAgainLink());
      result.appendChild(head);
      if (v.status === 'not_found') {
        result.appendChild(alertBox('unknown', '根拠なし', v.message));
        result.appendChild(coverageNode(v));
        result.appendChild(hypothesesNode(v.hypotheses));
        if (v.discovery) { result.appendChild(discoveryNode(v.discovery)); }
        // 根拠なしでも結果へフォーカスを移す（根拠ありと同じ読み上げにする）。
        showResult();
        return;
      }
      // #1877: 研究速報だけがある銘柄は、見出しのカードの1行のすぐ下に研究速報の欄を出す。
      if (v.feedOnlyNotice && v.researchFeed) { result.appendChild(researchFeedNode(v.researchFeed)); }
      // #1995: 決算予定の確認だけがある銘柄は、見出しのカードのすぐ下に「次に決まること」の欄を出す（下では出さない）。
      if (v.checkOnlyNotice) { result.appendChild(checkOnlyUpcoming(v)); }
      // #1395 S-DR: 台帳にだけある銘柄は、0 件の欄より先に「未収録」と言う（「根拠0件」の枠と見た目を分ける）。
      if (v.discoveryNotice) {
        // #1793: 発掘の理由は見出しの直後に1行（文として出す。色だけに頼らない）。理由が無ければ従来と同じ枠。
        var discNotice = alertBox('stale', v.discoveryNotice.title, v.discoveryReason);
        discNotice.appendChild(el('p', null, v.discoveryNotice.message));
        result.appendChild(discNotice);
      }
      if (v.hypothesisNotice) { result.appendChild(alertBox('unknown', v.hypothesisNotice.title, v.hypothesisNotice.message)); }
      result.appendChild(coverageNode(v));
      result.appendChild(section('直接の根拠', v.direct, v.emptyDirect));
      result.appendChild(section('間接の根拠（関係を1段たどる）', v.indirect, v.emptyIndirect, v.relations));
      result.appendChild(hypothesesNode(v.hypotheses));
      if (v.discovery) { result.appendChild(discoveryNode(v.discovery)); }
      if (!v.checkOnlyNotice) {
        result.appendChild(section('次に決まること', v.upcoming, v.emptyUpcoming, null, v.emptyUpcomingSources,
          v.emptyUpcomingChecks));
      }
      if (v.researchFeed && !v.feedOnlyNotice) { result.appendChild(researchFeedNode(v.researchFeed)); }
      var priced = el('section', { 'class': 'risk-check-section' });
      priced.appendChild(el('h3', null, '織り込み'));
      priced.appendChild(alertBox('unknown', '未評価', v.pricedIn));
      result.appendChild(priced);
      showResult();
    }

    function knownButtons(container, rows) {
      container.textContent = '';
      rows.forEach(function (row) {
        var b = el('button', { type: 'button', 'class': 'codex-action codex-action--secondary' }, row.code + (row.name ? ' ' + row.name : '') +
          (row.discoveredOnly ? config.text.known_discovered_only : row.feedOnly ? config.text.known_feed_only :
            row.checkOnly ? (row.checkEarnings ? config.text.known_check_only : config.text.known_check_only_other) : ''));
        b.addEventListener('click', function () { input.value = row.code; requestRender(row.code); });
        container.appendChild(b);
      });
    }

    // #1724（❤️レイ P3-1・⭐️ミナ D-P3-1）: ボタン列を role="group" にして見出しを名前として指す。
    // 0 件（見出しなし）のまとまりは属性を外す（空の見出しを名前に指さない）。
    function labelGroup(node, titleId, present) {
      if (present) {
        node.setAttribute('role', 'group');
        node.setAttribute('aria-labelledby', titleId);
      } else {
        node.removeAttribute('role');
        node.removeAttribute('aria-labelledby');
      }
    }

    // #1722: 「根拠あり」を先に開いたまま出し、「発掘研究のみ」は既定で閉じた入れ子の折りたたみにする。
    function renderKnown() {
      var groups = core.knownGroups(index);
      knownButtons(known, groups.evidence);
      knownButtons(knownDiscovered, groups.discovered);
      knownEvidenceTitle.textContent = groups.evidenceTitle || '';
      knownEvidenceTitle.hidden = !groups.evidenceTitle;
      known.hidden = !groups.evidenceTitle;
      labelGroup(known, 'risk-check-known-evidence-title', !!groups.evidenceTitle);
      var title = groups.discoveredTitle || '';
      var tail = groups.discoveredTitleTail;
      knownDiscoveredTitle.textContent = tail ? title.slice(0, title.length - tail.length) : title;
      if (tail) { knownDiscoveredTitle.appendChild(el('span', { 'class': 'risk-check-nowrap' }, tail)); }
      knownDiscoveredGroup.hidden = !groups.discoveredTitle;
      labelGroup(knownDiscovered, 'risk-check-known-discovered-title', !!groups.discoveredTitle);
      // #1877: 研究速報のみの入れ子（発掘研究のみと同じ作り）。
      knownButtons(knownFeed, groups.feed);
      var feedTitle = groups.feedTitle || '';
      var feedTail = groups.feedTitleTail;
      knownFeedTitle.textContent = feedTail ? feedTitle.slice(0, feedTitle.length - feedTail.length) : feedTitle;
      if (feedTail) { knownFeedTitle.appendChild(el('span', { 'class': 'risk-check-nowrap' }, feedTail)); }
      knownFeedGroup.hidden = !groups.feedTitle;
      labelGroup(knownFeed, 'risk-check-known-feed-title', !!groups.feedTitle);
      // #1995: 決算予定の確認のみの入れ子（研究速報のみと同じ作り）。
      knownButtons(knownCheck, groups.checked);
      var checkTitle = groups.checkTitle || '';
      var checkTail = groups.checkTitleTail;
      knownCheckTitle.textContent = checkTail ? checkTitle.slice(0, checkTitle.length - checkTail.length) : checkTitle;
      if (checkTail) { knownCheckTitle.appendChild(el('span', { 'class': 'risk-check-nowrap' }, checkTail)); }
      knownCheckGroup.hidden = !groups.checkTitle;
      labelGroup(knownCheck, 'risk-check-known-check-title', !!groups.checkTitle);
    }

    // #1995: 決算予定の確認だけがある銘柄の「次に決まること」（ふつうの銘柄と同じ欄を、見出しのカードの直下に置く）。
    function checkOnlyUpcoming(v) {
      return section('次に決まること', v.upcoming, v.emptyUpcoming, null, v.emptyUpcomingSources, v.emptyUpcomingChecks);
    }

    form.addEventListener('submit', function (event) {
      event.preventDefault();
      requestRender(input.value);
    });

    // #1555: URL のフラグメント #code=XXXX で開かれたら、読み込みの後にその銘柄を出す
    // （URL は読むだけで書き換えない。不正・空なら何もしない）。
    var hashCode = core.codeFromHash(new URL(window.location.href).hash);
    function showHashCode() {
      if (!hashCode) { return; }
      // #1557（❤️レイ P3-2 / ⭐️ミナ D-P3-2）: 読み込み中に利用者が別のコードを入れていたら、
      // その入力を優先して何もしない（空か、正規化して同じ値のときだけ入れて結果を出す）。
      var typed = core.normalizeCode(input.value);
      if (typed && typed !== hashCode) { return; }
      input.value = hashCode;
      // #1557（❤️レイ P3-3）/ #1559: render() の例外は未処理にせず、既存の失敗表示にする。
      safeRender(hashCode);
    }

    // #1559: 読み込みの完了（成功・失敗）時に 1 回だけ呼ぶ。読み込み中に表示要求があれば、
    // その時点の入力欄の値で出す（利用者の入力を優先する #1557 の規則と同じ。入力欄が空か、
    // フラグメントと同じ値なら showHashCode() と同じ表示）。要求がなければ従来の showHashCode()。
    function afterLoad() {
      loaded = true;
      if (!pendingRequest) { showHashCode(); return; }
      pendingRequest = false;
      var typed = core.normalizeCode(input.value);
      if (hashCode && (!typed || typed === hashCode)) { showHashCode(); return; }
      safeRender(input.value);
    }

    // 同じフォルダの静的 JSON だけを読む（入力値は送らない）。
    var dataUrl = new URL(config.dataFile, window.location.href);
    if (dataUrl.origin !== window.location.origin) { loadError = true; root.setAttribute('data-ready', 'error'); afterLoad(); return; }
    fetch(dataUrl.href, { credentials: 'same-origin', cache: 'no-cache' })
      .then(function (res) { if (!res.ok) { throw new Error(String(res.status)); } return res.json(); })
      .then(function (data) { index = data; renderKnown(); root.setAttribute('data-ready', 'true'); })
      .catch(function () { loadError = true; root.setAttribute('data-ready', 'error'); })
      .then(afterLoad);
  })();
}
"""

STYLE = """
.risk-check-form { display: flex; flex-wrap: wrap; gap: var(--codex-space-2); align-items: center; }
.risk-check-form input { min-height: 2.75rem; padding: .4rem .7rem; font-size: 1rem; width: 9rem; max-width: 100%; border: 1px solid var(--codex-border-emphasis); border-radius: var(--codex-radius-sm); background: var(--codex-surface-panel); color: var(--codex-text-primary); }
.risk-check-list { list-style: none; padding: 0; margin: 0; display: grid; gap: var(--codex-space-2); }
.risk-check-gaps { margin: var(--codex-space-2) 0 0 0; gap: var(--codex-space-1); }
.risk-check-section { margin: var(--codex-space-4) 0; }
.risk-check-summary { margin: 0 0 .3rem 0; font-weight: 700; color: var(--codex-text-primary); overflow-wrap: anywhere; }
.codex-status-chip + .risk-check-summary { margin-top: var(--codex-space-1); }
.risk-check-date { white-space: nowrap; }
.risk-check-nowrap { white-space: nowrap; }
.risk-check-label { margin: var(--codex-space-2) 0 0 0; font-weight: 700; }
.risk-check-conditions { margin: .15rem 0 0 0; padding-left: 1.25rem; overflow-wrap: anywhere; }
.risk-check-coverage { overflow-wrap: anywhere; }
.risk-check-observations { margin: var(--codex-space-1) 0; }
.risk-check-observations > li { min-width: 0; padding-left: var(--codex-space-2); border-left: 2px solid var(--codex-border-emphasis); }
.risk-check-note { margin: .15rem 0 0 0; color: var(--codex-text-primary); white-space: pre-line; overflow-wrap: anywhere; }
/* Issue 1997（⭐️ミナ D-P3-1）: 「0件」の枠の確認の1行は、枠の定型文（.codex-alert p の淡い色）より濃い既存の本文色。 */
.codex-alert .risk-check-security-check { margin: .15rem 0 0 0; color: var(--codex-text-primary); overflow-wrap: anywhere; }
#risk-check .codex-evidence__meta { margin: .15rem 0; overflow-wrap: anywhere; }
#risk-check-known .codex-action, #risk-check-known-discovered .codex-action, #risk-check-known-feed .codex-action,
#risk-check-known-check .codex-action { min-height: 2.4rem; font-size: .85rem; }
.risk-check-known-discovered { margin: var(--codex-space-3) 0 0 0; }
.risk-check-again-row { margin: 0; }
.risk-check-again { display: inline-flex; align-items: center; min-height: 2.75rem; padding: 0 var(--codex-space-1); margin-left: calc(-1 * var(--codex-space-1)); }
#risk-check-result { padding: var(--codex-space-1); border-radius: var(--codex-radius-sm); scroll-margin-top: 6rem; }
#risk-check-result:focus { outline: 3px solid var(--codex-accent-brass); outline-offset: 3px; }
.risk-check-coverage-details { margin: var(--codex-space-2) 0 0 0; }
.risk-check-section h4 { margin: var(--codex-space-3) 0 var(--codex-space-1) 0; }
.risk-check-feed-link a { font-weight: 700; color: var(--codex-accent-primary); }
.risk-check-feed-link a:focus-visible { outline: 3px solid var(--codex-accent-brass); outline-offset: 3px; }
"""


def page_content(as_of: str) -> str:
    return f"""---
layout: site
title: 購入前リスクチェック
description: 買う前に、その銘柄の直接・間接の根拠と次の予定を根拠付きで確認する（売買推奨ではありません）
permalink: /risk-check/
---

<p class="breadcrumb"><a href="{{{{ '/' | relative_url }}}}">Home</a> / 購入前リスクチェック</p>

<style>{STYLE}</style>

<div id="risk-check" data-ready="false">
<div class="codex-page-header">
  <h1>🔎 購入前リスクチェック</h1>
  <p>買う前に、知らなかった重大なリスクに気づくための画面です。銘柄コードを入れると、その銘柄を直接名指しした根拠、関係をたどった間接の根拠、投資仮説が崩れる条件、次に決まる予定を、根拠付きで並べます。</p>
  <div class="codex-page-header__meta"><span>根拠データの基準日: {as_of}</span><span>関係は1段だけたどります</span></div>
</div>

<div class="codex-alert" data-state="normal">
  <strong>売買の推奨・判定・点数は出しません</strong>
  <p>項目がないこと、情報源が古い・見られていないことは「リスクなし」を意味しません。最終判断はオーナーが行います。</p>
</div>

<form id="risk-check-form" class="risk-check-form" autocomplete="off" role="search" aria-label="銘柄コードで根拠を表示">
  <label for="risk-check-code">銘柄コード</label>
  <input id="risk-check-code" type="text" inputmode="text" autocomplete="off" autocapitalize="characters" spellcheck="false" maxlength="8" placeholder="例: 6622" aria-describedby="risk-check-privacy">
  <button type="submit" class="codex-action codex-action--primary">根拠を表示</button>
</form>
<p id="risk-check-privacy" class="codex-card-question">入力した銘柄コードは保存も送信もしません。この画面はサイト内の根拠データを読み込み、ブラウザの中だけで表示します。</p>

<div id="risk-check-result" tabindex="-1" aria-live="polite"></div>

<details class="codex-disclosure">
  <summary>{html.escape(TEXT["known_title"])}</summary>
  <div class="codex-disclosure__body">
    <p id="risk-check-known-evidence-title" class="risk-check-label" hidden></p>
    <div id="risk-check-known" class="codex-action-row"></div>
    <details id="risk-check-known-discovered-group" class="codex-disclosure risk-check-known-discovered" hidden>
      <summary id="risk-check-known-discovered-title"></summary>
      <div class="codex-disclosure__body"><div id="risk-check-known-discovered" class="codex-action-row"></div></div>
    </details>
    <details id="risk-check-known-feed-group" class="codex-disclosure risk-check-known-discovered" hidden>
      <summary id="risk-check-known-feed-title"></summary>
      <div class="codex-disclosure__body"><div id="risk-check-known-feed" class="codex-action-row"></div></div>
    </details>
    <details id="risk-check-known-check-group" class="codex-disclosure risk-check-known-discovered" hidden>
      <summary id="risk-check-known-check-title"></summary>
      <div class="codex-disclosure__body"><div id="risk-check-known-check" class="codex-action-row"></div></div>
    </details>
  </div>
</details>

<p>ポートフォリオ全体への影響（集中度・現金余力）は <a href="{{{{ '/risk-preflight/' | relative_url }}}}">売買前のポートフォリオ確認</a> で確認できます。</p>
</div>

<script type="application/json" id="risk-check-config">{_config_json()}</script>
<script>{SCRIPT}</script>
"""


def build(index_file: Path = INDEX_FILE, site_dir: Path = SITE_DIR) -> Path:
    index = load_index(index_file)
    site_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(index_file, site_dir / DATA_FILE_NAME)
    page = site_dir / "index.md"
    page.write_text(page_content(html.escape(str(index["as_of"]))), encoding="utf-8")
    if "permalink: /risk-check/" not in page.read_text(encoding="utf-8"):
        raise RiskCheckBuildError("#1399 publish contract: permalink is missing")
    print(f"Risk check page: {len(index['securities'])} securities -> {page}")
    return page


if __name__ == "__main__":
    try:
        build()
    except RiskCheckBuildError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        raise SystemExit(1)
