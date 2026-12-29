from __future__ import annotations

import base64
import html
import json
import re
import shutil
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PAGES = ROOT / ".github" / "pages"
SITE = ROOT / "site-src"
PUBLIC_TRADE_DATA = ROOT / "data" / "generated" / "public" / "trade-analysis-summary.json"
TRADE_DATA_FIXTURE = PAGES / "fixtures" / "trade-analysis-summary.json"
TRADE_IMPROVEMENT_NOTES = ROOT / "08_Trade_Analysis" / "Improvement_Notes.md"
MARKET_CHART_IMAGE = ROOT / "assets" / "images" / "market-analysis" / "2026" / "nikkei-daily-decline-factors-2026-08-05.jpg"
MARKET_CHART_PLACEHOLDER = "{{ MARKET_CHART_DATA_URI }}"
# #1189 I6: Market Analysis の本文で Pages の生成日（JST）に置き換えるプレースホルダ（Liquid と紛れない形）。
MARKET_GENERATED_ON_PLACEHOLDER = "__PAGES_GENERATED_ON__"
MARKET_PHASE_DATA = (
    ROOT / "data" / "generated" / "public" / "market-phase" / "ai-semiconductor.json"
)
KEY_PERSON_SOURCE_DIRS = (
    ROOT / "06_Research" / "News" / "AI_Key_Person_Watch",
    ROOT / "06_Research" / "News" / "AI_Key_Person",
)

FRAMEWORK_CHAPTERS = [
    ("philosophy", ROOT / "00_Framework" / "01_Investment_Philosophy.md"),
    ("psychology", ROOT / "00_Framework" / "02_Market_Psychology.md"),
    ("thinking", ROOT / "00_Framework" / "03_Thinking_Process.md"),
    ("rules", ROOT / "00_Framework" / "04_Investment_Rules.md"),
    ("evaluation", ROOT / "00_Framework" / "05_Evaluation_Framework.md"),
    ("allocation", ROOT / "00_Framework" / "06_Capital_Allocation.md"),
    ("lessons", ROOT / "00_Framework" / "07_Lessons_Learned.md"),
    ("metrics", ROOT / "00_Framework" / "08_Original_Metrics.md"),
]

JOURNAL_FILENAME = re.compile(r"^\d{4}-\d{2}-\d{2}\.md$")
JOURNAL_HEADING = re.compile(r"^## (\d{4}-\d{2}-\d{2})\s*$", re.MULTILINE)
MONTH_NAMES = {
    1: "January", 2: "February", 3: "March", 4: "April",
    5: "May", 6: "June", 7: "July", 8: "August",
    9: "September", 10: "October", 11: "November", 12: "December",
}


@dataclass(frozen=True)
class JournalEntry:
    day: date
    content: str
    source: Path


@dataclass(frozen=True)
class KeyPersonNews:
    timestamp: str
    person: str
    topic: str
    related: str
    change: str
    investment_meaning: str
    source_label: str
    source_url: str | None
    source: Path
    # 必須3項目（何が変わったか／投資上の意味／Source）が揃わない記録は捨てずに、
    # 見出し・本文冒頭・最初の一次資料リンクで表示する（#1199）。
    structured: bool = True
    title: str = ""
    excerpt: str = ""

    @property
    def month(self) -> str:
        return self.timestamp[:7]

    @property
    def day(self) -> str:
        return self.timestamp[:10]


def front_matter(title: str, description: str, permalink: str) -> str:
    return (
        "---\n"
        "layout: site\n"
        f"title: {title}\n"
        f"description: {description}\n"
        f"permalink: {permalink}\n"
        "---\n\n"
    )


def title_from_markdown(path: Path) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return path.stem.replace("_", " ")


def slug(value: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", value.lower())).strip("-")


def normalize_math(text: str) -> str:
    return re.sub(
        r"```math\s*\n(.*?)\n```",
        lambda match: "\n$\n" + match.group(1).strip() + "\n$\n",
        text,
        flags=re.DOTALL,
    )


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(normalize_math(content).rstrip() + "\n", encoding="utf-8")


def build_framework() -> None:
    output = (PAGES / "book-header.md").read_text(encoding="utf-8").rstrip()
    for anchor, source in FRAMEWORK_CHAPTERS:
        output += (
            f'\n\n<section class="book-chapter" id="{anchor}" markdown="1">\n\n'
            + source.read_text(encoding="utf-8").strip()
            + "\n\n</section>"
        )
    output += '\n\n<p class="book-end">Sado Investment Lab — Framework</p>\n'
    write(SITE / "framework" / "index.md", output)


def theme_is_not_researched(text: str) -> bool:
    """見出し行（``#`` で始まる行）と空行しか無いテーマを「調査前」とみなす（#1754）。

    ファイル名では決め打ちしない。本文が1行でも書き足されれば「分析あり」になる。
    """
    return all(not line.strip() or line.lstrip().startswith("#") for line in text.splitlines())


def build_themes() -> None:
    sources = sorted((ROOT / "02_Themes").glob("*.md"))
    cards: list[str] = []
    for source in sources:
        page_slug = slug(source.stem)
        title = title_from_markdown(source)
        url = f"/themes/{page_slug}/"
        text = source.read_text(encoding="utf-8")
        not_researched = theme_is_not_researched(text)
        # カードの下段はファイル名ではなく調査の状態を出す（#1754、文言は⭐️ミナ確定）。
        status = "調査前（見出しのみ）" if not_researched else "分析あり"
        cards.append(
            f'<a class="content-card" href="{{{{ \'{url}\' | relative_url }}}}">'
            f"<strong>{title}</strong><span>{status}</span></a>"
        )
        page = front_matter(title, f"{title}のテーマ分析", url)
        page += '<p class="breadcrumb"><a href="{{ \'/themes/\' | relative_url }}">投資テーマ</a> / '
        page += f"{title}</p>\n\n"
        if not_researched:
            page += (
                '<p class="codex-alert" data-state="unknown">'
                "このテーマは調査前です（見出しだけで、本文はまだありません）。</p>\n\n"
            )
        page += text
        write(SITE / "themes" / page_slug / "index.md", page)

    index = front_matter("投資テーマ", "社会変化と需要の波及から投資テーマを考える", "/themes/")
    index += "# 投資テーマ\n\n社会変化から需要の流れ、ボトルネック、関連企業を整理します。\n\n"
    index += '<div class="content-grid">\n' + "\n".join(cards) + "\n</div>\n"
    write(SITE / "themes" / "index.md", index)


def build_companies() -> None:
    sources = sorted(
        path
        for path in (ROOT / "03_Companies").glob("*/*.md")
        if path.name.lower() != "readme.md"
    )
    groups: dict[str, list[str]] = {}
    for source in sources:
        category = source.parent.name
        category_slug = slug(category)
        page_slug = slug(source.stem)
        title = title_from_markdown(source)
        url = f"/companies/{category_slug}/{page_slug}/"
        groups.setdefault(category, []).append(
            f'<a class="content-card" href="{{{{ \'{url}\' | relative_url }}}}">'
            f"<strong>{title}</strong><span>{source.name}</span></a>"
        )
        page = front_matter(title, f"{title}の企業分析", url)
        page += '<p class="breadcrumb"><a href="{{ \'/companies/\' | relative_url }}">Companies</a>'
        page += f" / {category} / {title}</p>\n\n"
        page += source.read_text(encoding="utf-8")
        write(SITE / "companies" / category_slug / page_slug / "index.md", page)

    index = front_matter("Companies", "企業品質と投資機会を複数時間軸で分析する", "/companies/")
    index += "# Companies\n\n企業の長期的な強さと、現在の投資タイミングを分けて分析します。\n"
    for category, cards in groups.items():
        index += f"\n## {category}\n\n"
        index += '<div class="content-grid">\n' + "\n".join(cards) + "\n</div>\n"
    if not groups:
        index += "\n公開中の企業分析はありません。\n"
    write(SITE / "companies" / "index.md", index)


def build_market_analysis(generated_on: date | None = None) -> None:
    """Market Analysis を生成する。``generated_on`` は ``main()`` で1回だけ決めた Pages の生成日（JST、#1189 I6）。

    本文に ``MARKET_GENERATED_ON_PLACEHOLDER`` があれば ``YYYY-MM-DD`` に置き換える（無いページは不変）。
    ``None`` のときは置き換えない（ページ側は生成日を読めず「不明」と出す。今日の日付で補わない）。
    """
    sources = sorted(
        (ROOT / "04_Market" / "Analysis").glob("*/*.md"),
        reverse=True,
    )
    cards: list[str] = []
    for source in sources:
        year = source.parent.name
        page_slug = slug(source.stem)
        title = title_from_markdown(source)
        url = f"/market-analysis/{year}/{page_slug}/"
        cards.append(
            f'<a class="content-card" href="{{{{ \'{url}\' | relative_url }}}}">'
            f"<strong>{title}</strong>"
            "<span>日経平均 日足チャート：上昇相場中の主な下げ要因分析</span></a>"
        )
        page = front_matter(title, "市場変動の背景と投資判断を記録する", url)
        page += (
            '<p class="breadcrumb"><a href="{{ \'/market-analysis/\' | relative_url }}">'
            f"Market Analysis</a> / {year} / {title}</p>\n\n"
        )
        content = source.read_text(encoding="utf-8")
        if MARKET_CHART_PLACEHOLDER in content:
            encoded_chart = base64.b64encode(MARKET_CHART_IMAGE.read_bytes()).decode("ascii")
            content = content.replace(
                MARKET_CHART_PLACEHOLDER,
                f"data:image/jpeg;base64,{encoded_chart}",
            )
        if generated_on is not None and MARKET_GENERATED_ON_PLACEHOLDER in content:
            content = content.replace(MARKET_GENERATED_ON_PLACEHOLDER, generated_on.isoformat())
        page += content
        write(SITE / "market-analysis" / year / page_slug / "index.md", page)

    index = front_matter(
        "Market Analysis",
        "チャートと公開情報から市場変動の背景を整理する",
        "/market-analysis/",
    )
    index += (
        "# Market Analysis\n\n"
        "市場の値動きと背景を記録し、一時的な需給調整と構造的な変化を分けて考えます。\n\n"
    )
    if cards:
        index += '<div class="content-grid">\n' + "\n".join(cards) + "\n</div>\n"
    else:
        index += "公開中の市場分析はありません。\n"
    write(SITE / "market-analysis" / "index.md", index)


KEY_PERSON_HEADING = re.compile(
    r"^## (?P<day>\d{4}-\d{2}-\d{2})(?:[ \t]+(?P<time>\d{2}:\d{2})(?:[ \t]*JST)?)?(?P<rest>[^\n]*)$",
    re.MULTILINE,
)
KEY_PERSON_FIELD = re.compile(r"^- ([^:：]+)[:：]\s*(.+)$", re.MULTILINE)
KEY_PERSON_RECORD_FILENAME = re.compile(r"^(\d{4}-\d{2}-\d{2})-.+\.md$")
KEY_PERSON_URL = re.compile(r"https?://[^\s<>\"'）」』]+")
KEY_PERSON_SOURCE_LINE = re.compile(r"Source|Sources|一次資料|一次ソース|出典|Primary", re.IGNORECASE)
KEY_PERSON_META_LINE = re.compile(
    r"^(担当|種別|確認日|公表日|発表日|Date|Company|Status|Broadcast checked through)\s*[:：]"
)
KEY_PERSON_EXCERPT_LIMIT = 120


def _key_person_source_files() -> list[Path]:
    """全保存場所の記録ファイルを、決定的な順序で返す（README を除く）。

    順序は ``KEY_PERSON_SOURCE_DIRS`` の並び → 各ディレクトリ内の相対パス順。
    重複記録はこの順で先に読んだ方を残す。
    """
    files: list[Path] = []
    seen: set[Path] = set()
    for directory in KEY_PERSON_SOURCE_DIRS:
        if not directory.is_dir():
            continue
        candidates = [*directory.glob("*.md"), *directory.glob("*/*.md")]
        for source in sorted(candidates, key=lambda path: path.relative_to(directory).as_posix()):
            if source.name.lower() == "readme.md":
                continue
            resolved = source.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            files.append(source)
    return files


def _key_person_clean_url(url: str) -> str:
    return url.rstrip(".,;:)]、。")


def _key_person_first_source_url(block: str) -> str | None:
    """本文中の最初の一次資料リンク。出典行のリンクを優先し、無ければ本文の最初のリンク。"""
    for line in block.splitlines():
        if KEY_PERSON_SOURCE_LINE.search(line):
            match = KEY_PERSON_URL.search(line)
            if match:
                return _key_person_clean_url(match.group(0))
    match = KEY_PERSON_URL.search(block)
    return _key_person_clean_url(match.group(0)) if match else None


def _key_person_excerpt(block: str) -> str:
    """本文冒頭を短く切った平文。見出し・メタ行・区切り線・コードフェンスは除く。"""
    parts: list[str] = []
    in_fence = False
    for raw in block.splitlines():
        line = raw.strip()
        if line.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or not line or line.startswith("#") or set(line) <= {"-", "*", "_"}:
            continue
        line = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", line)
        line = line.replace("**", "").replace("`", "")
        line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
        if KEY_PERSON_META_LINE.match(line):
            continue
        parts.append(line)
        if sum(len(part) for part in parts) >= KEY_PERSON_EXCERPT_LIMIT:
            break
    text = re.sub(r"\s+", " ", " ".join(parts)).strip()
    if len(text) > KEY_PERSON_EXCERPT_LIMIT:
        text = text[:KEY_PERSON_EXCERPT_LIMIT].rstrip() + "…"
    return text


def _key_person_title(rest: str, block: str) -> str:
    """見出しの後続テキスト（「 — 」以降を優先）→ 本文最初の ### → 後続テキストそのもの。"""
    rest = rest.strip()
    for separator in (" — ", "—", " - "):
        if separator in rest:
            title = rest.split(separator, 1)[1].strip()
            if title:
                return title
    subject = re.search(r"^### (.+?)\s*$", block, re.MULTILINE)
    if subject:
        return subject.group(1).strip()
    return rest.strip("（）() ") or "見出しなし"


def _key_person_entry(
    source: Path,
    timestamp: str,
    rest: str,
    block: str,
    title: str | None = None,
) -> KeyPersonNews | None:
    if "追加情報なし" in block:
        return None
    subject = re.search(r"^### (.+?)\s*$", block, re.MULTILINE)
    values = {key.strip(): value.strip() for key, value in KEY_PERSON_FIELD.findall(block)}
    if subject and all(values.get(key) for key in ("何が変わったか", "投資上の意味", "Source")):
        # 必須3項目が揃った記録は、従来どおりの表示（2026-08 の7件の表示を変えない）。
        person, separator, topic = subject.group(1).partition(" / ")
        source_value = values["Source"]
        source_link = re.search(r"https?://\S+", source_value)
        source_url = source_link.group(0).rstrip(".,)") if source_link else None
        source_label = source_value.replace(source_link.group(0), "").rstrip(" —-") if source_link else source_value
        return KeyPersonNews(
            timestamp=timestamp,
            person=person.strip(),
            topic=topic.strip() if separator else "",
            related=values.get("関連企業・テーマ", "未記録"),
            change=values["何が変わったか"],
            investment_meaning=values["投資上の意味"],
            source_label=source_label or "Source",
            source_url=source_url,
            source=source,
        )
    excerpt = _key_person_excerpt(block)
    source_url = _key_person_first_source_url(block)
    if not excerpt and not source_url:
        return None
    return KeyPersonNews(
        timestamp=timestamp,
        person="",
        topic="",
        related="",
        change="",
        investment_meaning="",
        source_label="",
        source_url=source_url,
        source=source,
        structured=False,
        title=title or _key_person_title(rest, block),
        excerpt=excerpt,
    )


def _key_person_dedupe_key(entry: KeyPersonNews) -> tuple[str, str]:
    heading = entry.title if not entry.structured else f"{entry.person} / {entry.topic}"
    return entry.day, re.sub(r"\s+", " ", heading).strip()


def discover_key_person_news() -> list[KeyPersonNews]:
    """AI Key Person Watch の全記録を読む（#1199）。

    - 読み込み: ``KEY_PERSON_SOURCE_DIRS`` の各ディレクトリの ``*.md`` と ``*/*.md``（README 除く）。
    - 区切り: ``## YYYY-MM-DD`` で始まる見出し（時刻・JST・後続テキストは任意。時刻は補わない）。
    - 個別記録 ``YYYY-MM-DD-*.md`` は、最初の日付見出しより前の本文を、ファイル名の日付と
      ``# `` 見出しで1件の記録にする。
    - 必須3項目が揃わない記録も捨てず、見出し・本文冒頭・最初の一次資料リンクで表示する。
    - 同じ日付・同じ見出しの記録は、読み込み順で先の1件だけを残す。
    """
    entries: list[KeyPersonNews] = []
    seen_keys: set[tuple[str, str]] = set()
    for source in _key_person_source_files():
        text = source.read_text(encoding="utf-8")
        matches = list(KEY_PERSON_HEADING.finditer(text))
        candidates: list[KeyPersonNews | None] = []
        record_name = KEY_PERSON_RECORD_FILENAME.match(source.name)
        if record_name:
            preamble = text[: matches[0].start()] if matches else text
            h1 = re.search(r"^# (.+?)\s*$", preamble, re.MULTILINE)
            body = preamble[h1.end():] if h1 else preamble
            candidates.append(
                _key_person_entry(
                    source,
                    record_name.group(1),
                    "",
                    body,
                    title=h1.group(1).strip() if h1 else None,
                )
            )
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            block = text[match.end():end].strip()
            timestamp = match.group("day")
            if match.group("time"):
                timestamp = f"{timestamp} {match.group('time')} JST"
            candidates.append(_key_person_entry(source, timestamp, match.group("rest"), block))
        for entry in candidates:
            if entry is None:
                continue
            key = _key_person_dedupe_key(entry)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            entries.append(entry)
    return sorted(entries, key=lambda entry: entry.timestamp, reverse=True)


def person_anchor(person: str) -> str:
    anchors = {
        "ジェンスン・フアン": "jensen-huang",
        "孫正義": "masayoshi-son",
        "サム・アルトマン": "sam-altman",
        "イーロン・マスク": "elon-musk",
        "リサ・スー": "lisa-su",
        "デミス・ハサビス": "demis-hassabis",
        "ダリオ・アモデイ": "dario-amodei",
    }
    return anchors.get(person, "other")


def _key_person_text(value: str) -> str:
    """HTML エスケープに加え、Liquid の区切り（{{ / {%）として解釈されないよう波括弧も実体参照にする。"""
    return html.escape(value).replace("{", "&#123;").replace("}", "&#125;")


KEY_PERSON_EXCERPT_NOTE = (
    '<p class="watch-topic" data-note="excerpt">'
    "「一次資料」だけが付いたカードは、記録の本文冒頭を短く切った抜粋です"
    "（関連企業・何が変わったか・投資上の意味の項目別の要約はありません）。</p>\n\n"
)


def _key_person_card_attr(card_id: str | None) -> str:
    return f' id="{card_id}"' if card_id else ""


def key_person_card_ids(entries: list[KeyPersonNews]) -> list[str]:
    """月別ページのカード id（#1199 slice C）。

    記録の日付と時刻から決定的に作る（``kp-YYYY-MM-DD`` / ``kp-YYYY-MM-DD-HHMM``）。
    同じ日付・時刻が複数あるときは、並び順で2件目以降に ``-n2`` ``-n3`` … を付ける。
    同じ入力（同じ記録と並び）なら同じ id になる。
    """
    ids: list[str] = []
    counts: dict[str, int] = {}
    for entry in entries:
        base = "kp-" + entry.day
        clock = re.search(r"\b(\d{2}):(\d{2})\b", entry.timestamp[10:])
        if clock:
            base += f"-{clock.group(1)}{clock.group(2)}"
        base = re.sub(r"[^0-9A-Za-z-]", "", base)
        counts[base] = counts.get(base, 0) + 1
        ids.append(base if counts[base] == 1 else f"{base}-n{counts[base]}")
    return ids


def _key_person_heading_text(entry: KeyPersonNews) -> str:
    if not entry.structured:
        return entry.title
    return f"{entry.person} / {entry.topic}" if entry.topic else entry.person


def render_key_person_toc(entries: list[KeyPersonNews], ids: list[str]) -> str:
    """月別ページ冒頭の「日付ごとの見出しの一覧」。順序は記録の並びのまま、選別・要約しない。"""
    days: dict[str, list[str]] = {}
    for entry, card_id in zip(entries, ids):
        clock = entry.timestamp[11:16] if len(entry.timestamp) >= 16 else ""
        prefix = f"{html.escape(clock)} " if clock else ""
        days.setdefault(entry.day, []).append(
            f'<li><a href="#{card_id}">{prefix}{_key_person_text(_key_person_heading_text(entry))}</a></li>'
        )
    # 183件の月で一覧だけで画面数十枚分にならないよう、日付ごとに折りたたむ（標準の details）。
    groups = "".join(
        f'<details><summary><time datetime="{html.escape(day)}">{html.escape(day)}</time>'
        f"（{len(items)}件）</summary><ul>{''.join(items)}</ul></details>"
        for day, items in days.items()
    )
    return (
        '<nav class="watch-toc" aria-label="日付ごとの見出しの一覧">'
        f"{groups}</nav>\n"
    )


def _render_key_person_excerpt(entry: KeyPersonNews, card_id: str | None = None) -> str:
    if entry.source_url:
        label = re.sub(r"^https?://", "", entry.source_url).split("/", 1)[0] or "一次資料"
        source = (
            f'<a href="{_key_person_text(entry.source_url)}" rel="noopener noreferrer">'
            f"{_key_person_text(label)}</a>"
        )
    else:
        source = "本文にリンクなし"
    excerpt = (
        f'<p class="watch-excerpt">{_key_person_text(entry.excerpt)}</p>' if entry.excerpt else ""
    )
    return (
        f'<article{_key_person_card_attr(card_id)} class="watch-card watch-card--excerpt" data-record-format="excerpt">'
        f'<time datetime="{entry.timestamp[:16].replace(" ", "T")}">{html.escape(entry.timestamp)}</time>'
        f"<h3>{_key_person_text(entry.title)}</h3>"
        f"{excerpt}"
        f"<dl><dt>一次資料</dt><dd>{source}</dd></dl></article>"
    )


def render_key_person_entries(entries: list[KeyPersonNews], ids: list[str] | None = None) -> str:
    """カード一覧。``ids`` を渡したときだけ各カードに id を付ける（月別ページ用）。"""
    cards: list[str] = []
    for index, entry in enumerate(entries):
        card_id = ids[index] if ids else None
        if not entry.structured:
            cards.append(_render_key_person_excerpt(entry, card_id))
            continue
        source = html.escape(entry.source_label)
        if entry.source_url:
            source = f'<a href="{html.escape(entry.source_url, quote=True)}" rel="noopener noreferrer">{source}</a>'
        topic = f'<p class="watch-topic">{html.escape(entry.topic)}</p>' if entry.topic else ""
        cards.append(
            f'<article{_key_person_card_attr(card_id)} class="watch-card">'
            f'<time datetime="{entry.timestamp[:16].replace(" ", "T")}">{html.escape(entry.timestamp)}</time>'
            f'<h3>{html.escape(entry.person)}</h3>{topic}'
            '<dl>'
            f'<dt>関連企業・テーマ</dt><dd>{html.escape(entry.related)}</dd>'
            f'<dt>何が変わったか</dt><dd>{html.escape(entry.change)}</dd>'
            f'<dt>投資上の意味</dt><dd>{html.escape(entry.investment_meaning)}</dd>'
            f'<dt>Source</dt><dd>{source}</dd>'
            '</dl></article>'
        )
    return '<div class="watch-grid">\n' + "\n".join(cards) + "\n</div>\n"


def _key_person_today() -> date:
    """ページ生成日（JST）。"""
    from datetime import datetime, timedelta, timezone

    return datetime.now(timezone(timedelta(hours=9))).date()


def render_key_person_freshness(entries: list[KeyPersonNews], today: date) -> str:
    """最新記録の日付と、ページ生成時点での経過日数を共通部品で出す（#1189 I3。閾値・判定は持たない）。

    最新記録の日付は発見順に依存しない最大日付。0件・読めない日付だけなら部品の「不明」パターン。
    生成日より後の日付は部品の「生成日より N日後（要確認）」に任せる。
    """
    from data_date import render_data_date

    latest: date | None = None
    for entry in entries:
        try:
            day = date.fromisoformat(entry.day)
        except ValueError:
            continue
        if latest is None or day > latest:
            latest = day
    return render_data_date(latest.isoformat() if latest else None, today, label="最新記録の日付") + "\n\n"


def build_key_person_watch(today: date | None = None) -> None:
    entries = discover_key_person_news()
    today = today or _key_person_today()
    url = "/research/ai-key-person-watch/"
    page = front_matter(
        "AI Key Person Watch",
        "AI主要人物の重要ニュース差分と日本企業への波及を追う",
        url,
    )
    page += (
        '<p class="breadcrumb"><a href="{{ \'/\' | relative_url }}">Home</a>'
        " / Research / AI Key Person Watch</p>\n\n"
        "# AI Key Person Watch\n\n"
        "AI分野の主要人物による発言・戦略・企業方針のうち、"
        "日本企業と投資判断に関係する重要な差分だけを記録します。\n\n"
    )
    page += render_key_person_freshness(entries, today)
    if any(not entry.structured for entry in entries[:12]):
        page += KEY_PERSON_EXCERPT_NOTE
    if not entries:
        page += '<div class="notice-card">重要な追加情報はまだ記録されていません。</div>\n'
        write(SITE / "research" / "ai-key-person-watch" / "index.md", page)
        return

    page += "## 最新ニュース\n\n" + render_key_person_entries(entries[:12])
    people: dict[str, list[KeyPersonNews]] = {}
    for entry in entries:
        if entry.person:
            people.setdefault(entry.person, []).append(entry)
    page += "\n## 人物別\n\n<nav class=\"watch-person-nav\" aria-label=\"人物別ニュース\">"
    page += "".join(
        f'<a href="#{person_anchor(person)}">{html.escape(person)}</a>'
        for person in people
    ) + "</nav>\n"
    for person, person_entries in people.items():
        page += f'\n<section id="{person_anchor(person)}" class="watch-person" markdown="1">\n\n### {person}\n\n'
        page += render_key_person_entries(person_entries) + "\n</section>\n"

    topics = sorted({entry.topic for entry in entries if entry.topic})
    if topics:
        page += "\n## 主なテーマ\n\n<div class=\"watch-person-nav\">"
        page += "".join(f"<span>{html.escape(topic)}</span>" for topic in topics)
        page += "</div>\n"

    months: dict[str, list[KeyPersonNews]] = {}
    for entry in entries:
        months.setdefault(entry.month, []).append(entry)
    page += "\n## 月別アーカイブ\n\n<div class=\"content-grid\">\n"
    for month, month_entries in sorted(months.items(), reverse=True):
        year = month[:4]
        archive_url = f"/research/ai-key-person-watch/{year}/{month}/"
        page += (
            f'<a class="content-card" href="{{{{ \'{archive_url}\' | relative_url }}}}">'
            f"<strong>{month}</strong><span>{len(month_entries)}件の重要ニュース</span></a>\n"
        )
        archive = front_matter(
            f"AI Key Person Watch — {month}",
            f"{month}のAIキーパーソン重要ニュース差分",
            archive_url,
        )
        card_ids = key_person_card_ids(month_entries)
        archive += (
            '<p class="breadcrumb"><a href="{{ \'/research/ai-key-person-watch/\' | relative_url }}">'
            f"AI Key Person Watch</a> / {month}</p>\n\n# AI Key Person Watch — {month}\n\n"
        )
        if any(not entry.structured for entry in month_entries):
            archive += KEY_PERSON_EXCERPT_NOTE
        archive += (
            f"## 見出しの一覧（{len(month_entries)}件）\n\n"
            + render_key_person_toc(month_entries, card_ids)
            + "\n## 記録\n\n"
            + render_key_person_entries(month_entries, card_ids)
        )
        write(SITE / "research" / "ai-key-person-watch" / year / month / "index.md", archive)
    page += "</div>\n"
    write(SITE / "research" / "ai-key-person-watch" / "index.md", page)


def market_phase_step_notice(quality: dict) -> tuple[str, str]:
    """価格の段差（#1423）の注意と、データ品質欄の1行。項目が無い古い JSON は未確認とする。"""
    steps = quality.get("price_steps")
    if not isinstance(steps, list):
        return "", "未確認"
    if not steps:
        return "", "なし"
    newest = sorted(steps, key=lambda row: row["date"], reverse=True)
    labels = [  # 銘柄と日付の途中で折り返さない
        f'<span style="white-space:nowrap">{html.escape(row["code"])} {html.escape(row["date"])}</span>'
        for row in newest
    ]
    shown = "、".join(labels[:3])
    if len(steps) > 3:
        shown += f" ほか{len(steps) - 3}件"
    codes = len({row["code"] for row in steps})
    return (
        '<div class="codex-alert" data-state="challenging">'
        f"<strong>{codes}銘柄の価格に、大きな段差があります</strong>"
        "<p>1日で 0.6倍未満、または約1.67倍を超える変化です"
        f"（{shown}）。"
        "株式分割の調整漏れか、本物の値動きかは判定していません。"
        "段差の日を含む期間のチャート・相関・クラスタなどの値は、"
        "段差の影響を受けている可能性があります。</p></div>\n\n"
    ), f"{len(steps)}件（{'、'.join(labels)}）"


def market_phase_price_dates(quality: dict) -> tuple[str | None, str, str]:
    """価格の最新日と、それより遅れている銘柄（#1423 S4）。

    返り値は（価格の最新日、注意、データ品質欄の1行）。日付が分からない銘柄があるときは
    「なし」と言わず、未確認とする。休場日や、最新日そのものの古さは判定しない。
    """
    from data_date import parse_data_date

    symbols = quality.get("symbols")
    if not isinstance(symbols, dict) or not symbols:
        return None, "", "未確認"
    ends = {
        code: parse_data_date(row.get("end")) if isinstance(row, dict) else None
        for code, row in symbols.items()
    }
    known = {code: end for code, end in ends.items() if end is not None}
    if not known:
        return None, "", "未確認"
    latest = max(known.values())
    late = sorted((end, code) for code, end in known.items() if end < latest)
    unknown = len(ends) - len(known)
    unknown_text = f"{unknown}銘柄は最新日を確認できません" if unknown else ""
    if not late:
        return latest.isoformat(), "", f"未確認（{unknown_text}）" if unknown else "なし"
    labels = [  # 銘柄と日付の途中で折り返さない
        f'<span style="white-space:nowrap">{html.escape(code)} {end.isoformat()}</span>'
        for end, code in late
    ]
    shown = "、".join(labels[:3])
    if len(late) > 3:
        shown += f" ほか{len(late) - 3}件"
    notice = (
        '<div class="codex-alert" data-state="stale">'
        f"<strong>{len(late)}銘柄の価格の最新日が、ほかの銘柄より遅れています</strong>"
        f"<p>遅れている銘柄と最新日：{shown}。"
        "この銘柄を含むチャート・相関の値は、ほかの銘柄と期間がそろっていません。</p></div>\n\n"
    )
    status = f"{len(late)}件（{'、'.join(labels)}）"
    if unknown:
        status += f"。ほかに{unknown_text}"
    return latest.isoformat(), notice, status


def build_market_phase(generated_on: date | None = None) -> None:
    # 生成日は main() で1回だけ決めて渡す。省略は単独で呼ぶとき（テスト）だけ。
    from data_date import render_data_date

    if generated_on is None:
        generated_on = _key_person_today()
    url = "/research/market-phase/ai-semiconductor/"
    page = front_matter(
        "SMPA — AI半導体40銘柄",
        "AI半導体40銘柄の相関・クラスタ・先行遅行分析",
        url,
    )
    page += (
        '<p class="breadcrumb"><a href="{{ \'/\' | relative_url }}">Home</a>'
        " / Research / Market Phase / AI Semiconductor</p>\n\n"
        "# Sado Market Phase Analyzer\n\n"
        "AI半導体エコシステム40銘柄について、実際の日次リターンから"
        "相関・自動クラスタ・統計上の先行遅行候補を調べます。\n\n"
    )
    if not MARKET_PHASE_DATA.exists():
        page += (
            '<div class="notice-card"><strong>分析データを生成中です。</strong>'
            "<p>価格更新ワークフローの完了後に表示されます。</p></div>\n"
        )
        write(SITE / "research" / "market-phase" / "ai-semiconductor" / "index.md", page)
        return

    report = json.loads(MARKET_PHASE_DATA.read_text(encoding="utf-8"))
    quality = report["data_quality"]
    step_notice, step_status = market_phase_step_notice(quality)
    price_latest, late_notice, late_status = market_phase_price_dates(quality)
    page += (
        # 見出しを語の途中で折り返さない（狭い幅では見出しごと次の行に送る）。
        "<style>.metric-grid span { display: inline-block; }</style>\n\n"
        '<div class="metric-grid">'
        f'<div><strong>{quality["included"]}</strong><span>分析対象</span></div>'
        f'<div><strong>{report["universe"]["requested"]}</strong><span>候補銘柄</span></div>'
        f'<div><strong>{len(set(report["clusters"].values()))}</strong><span>自動クラスタ</span></div>'
        f'<div><strong>{price_latest or "不明"}</strong><span>価格の最新日</span></div>'
        "</div>\n\n"
        f'{render_data_date(price_latest, generated_on, label="価格の最新日")}\n\n'
        f"{late_notice}{step_notice}"
        "## 正規化比較チャート\n\n"
        '<div class="phase-controls">'
        '<label>期間 <select id="phase-period">'
        '<option value="22">1か月</option><option value="66">3か月</option>'
        '<option value="132">6か月</option><option value="252" selected>1年</option>'
        "</select></label>"
        '<label>表示 <select id="phase-group"><option value="all">全銘柄</option>'
    )
    groups = sorted({row["group"] for row in report["symbols"]})
    for group in groups:
        page += f'<option value="{group}">{group}</option>'
    page += (
        "</select></label></div>\n"
        '<div class="phase-chart-wrap"><svg id="phase-chart" viewBox="0 0 1000 460" '
        'role="img" aria-label="開始日を100とした株価比較チャート"></svg></div>\n'
        # #1458: 見たい銘柄だけに絞る操作。対象は、いまの「表示」の分類に含まれる銘柄。
        '<div class="codex-action-row">'
        '<button type="button" class="codex-action codex-action--secondary" id="phase-select-none">すべて外す</button>'
        '<button type="button" class="codex-action codex-action--secondary" id="phase-select-all">すべて選ぶ</button>'
        "</div>\n"
        '<p id="phase-selection-count" role="status"></p>\n'
        '<div id="phase-legend" class="phase-legend"></div>\n\n'
        "## 相関ヒートマップ\n\n"
        "<p>日次対数リターンのPearson相関です。セルを選ぶと銘柄ペアを確認できます。</p>\n"
        '<div id="phase-heatmap" class="phase-heatmap" tabindex="0"></div>\n\n'
        "## 自動クラスタ\n\n"
        '<div id="phase-clusters" class="cluster-grid"></div>\n\n'
        "### 期間別クラスタ比較\n\n"
        '<div id="phase-cluster-periods"></div>\n\n'
        "## 相関上位・下位ペア\n\n"
        '<div class="two-column"><div><h3>相関上位</h3>'
        '<div id="phase-positive"></div></div><div><h3>相関下位</h3>'
        '<div id="phase-negative"></div></div></div>\n\n'
        "## 先行・遅行候補\n\n"
        "<p>±10営業日のラグ相関を比較した統計上の候補です。因果関係や売買シグナルではありません。</p>\n"
        '<div id="phase-lead-lag"></div>\n\n'
        "## データ品質・注意事項\n\n"
        f"- 収録銘柄：{quality['included']} / {report['universe']['requested']}\n"
        f"- 除外銘柄：{len(quality['excluded'])}\n"
        f"- 価格の段差：{step_status}\n"
        f"- 最新日が遅れている銘柄：{late_status}\n"
        "- 欠損日は前方補完せず、共通する取引日のみで比較します。\n"
        "- 相関やラグ相関は期間によって変化し、因果関係を示しません。\n"
        "- yfinanceはMVP用プロバイダーであり、将来J-Quantsへ交換可能な構成です。\n\n"
        '<script type="application/json" id="phase-data">'
        + json.dumps(report, ensure_ascii=False).replace("</", "<\\/")
        + "</script>\n"
        '<script src="{{ \'/assets/market-phase.js\' | relative_url }}" defer></script>\n'
    )
    write(SITE / "research" / "market-phase" / "ai-semiconductor" / "index.md", page)


def metric(value: float | None, *, percent: bool = False) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%" if percent else f"{value:.2f}"


def analysis_table(title: str, rows: list[dict]) -> str:
    output = [
        f"## {title}", "",
        "| 区分 | 取引数 | 勝率 | PF | 平均保有日数 |",
        "|---|---:|---:|---:|---:|",
    ]
    output.extend(
        f"| {row['label']} | {row['trade_count']} | "
        f"{metric(row['win_rate'], percent=True)} | "
        f"{metric(row['profit_factor'])} | {row['average_holding_days']:.1f} |"
        for row in rows
    )
    return "\n".join(output) + "\n\n"


def indexed(value: float | None) -> str:
    return "—" if value is None else f"{value:,.1f}"


def period_table(title: str, rows: list[dict], label: str) -> str:
    output = [
        f"## {title}", "",
        f"| {label} | 取引数 | 結果指数 | 勝率 | PF | 平均保有日数 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    output.extend(
        f"| {row['label']} | {row['trade_count']} | "
        f"{indexed(row['indexed_net_result'])} | "
        f"{metric(row['win_rate'], percent=True)} | "
        f"{metric(row['profit_factor'])} | {row['average_holding_days']:.1f} |"
        for row in rows
    )
    return "\n".join(output) + "\n\n"


def bar_chart(title: str, rows: list[dict], key: str, *, percent: bool = False) -> str:
    values = [abs(float(row.get(key) or 0)) for row in rows]
    maximum = max(values, default=0) or 1
    chart = [f'<div class="analysis-chart" aria-label="{title}">', f"<h3>{title}</h3>"]
    for row in rows:
        value = float(row.get(key) or 0)
        width = abs(value) / maximum * 100
        display = f"{value * 100:.1f}%" if percent else f"{value:,.1f}"
        direction = "negative" if value < 0 else "positive"
        chart.append(
            f'<div class="chart-row"><span>{row["label"]}</span>'
            f'<i class="{direction}" style="width:{width:.2f}%"></i>'
            f"<strong>{display}</strong></div>"
        )
    chart.append("</div>")
    return "\n".join(chart) + "\n\n"


def line_chart(title: str, points: list[dict], keys: tuple[str, str]) -> str:
    if not points:
        return ""
    values = [float(point[key] or 0) for point in points for key in keys]
    low, high = min(values), max(values)
    span = high - low or 1
    width, height, padding = 720, 240, 18

    def coordinates(key: str) -> str:
        result = []
        denominator = max(len(points) - 1, 1)
        for index, point in enumerate(points):
            x = padding + index / denominator * (width - padding * 2)
            y = padding + (high - float(point[key] or 0)) / span * (
                height - padding * 2
            )
            result.append(f"{x:.1f},{y:.1f}")
        return " ".join(result)

    labels = f"{points[0]['month']} 〜 {points[-1]['month']}"
    return (
        f'<figure class="line-chart"><figcaption>{title}</figcaption>'
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{title}">'
        f'<polyline class="line-primary" points="{coordinates(keys[0])}" />'
        f'<polyline class="line-secondary" points="{coordinates(keys[1])}" />'
        "</svg>"
        f"<small>{labels}　<span>累積結果指数</span> / <span>ドローダウン指数</span></small>"
        "</figure>\n\n"
    )


def build_trade_analysis_landing() -> None:
    source = PUBLIC_TRADE_DATA if PUBLIC_TRADE_DATA.is_file() else TRADE_DATA_FIXTURE
    payload = json.loads(source.read_text(encoding="utf-8"))
    if payload.get("schema_version", 1) >= 2:
        payload = json.loads(TRADE_DATA_FIXTURE.read_text(encoding="utf-8"))
    summary = payload["summary"]
    period = payload["period"]
    years = payload.get("years", [])
    months = payload.get("months", [])
    curve = payload.get("monthly_equity_curve", {"points": []})
    quality = payload.get("data_quality", {})
    notes = (
        TRADE_IMPROVEMENT_NOTES.read_text(encoding="utf-8")
        if TRADE_IMPROVEMENT_NOTES.is_file() else ""
    )
    lesson = section_content(notes, "Today's Lesson", level=2)
    teacher_comment = section_content(notes, "AI先生コメント", level=2)
    next_action = section_content(notes, "Next Action", level=2)
    framework_candidate = section_content(notes, "Framework Candidate", level=2)
    today_score = section_content(notes, "Today's Score", level=2)
    page = front_matter(
        "Trade Analysis",
        "匿名化した集計指標で売買の再現性と改善点を検証する",
        "/trade-analysis/",
    )
    page += (
        "# Trade Analysis\n\n"
        "過去の成績を見るだけでなく、分析から学び、次のトレードとFrameworkを改善するためのページです。\n\n"
        "個別の銘柄、価格、数量、損益額を公開せず、集計指標だけで売買を振り返ります。\n\n"
        '<div class="improvement-flow" aria-label="投資改善サイクル">'
        "<span>分析</span><b>→</b><span>学び</span><b>→</b><span>改善</span>"
        "<b>→</b><span>ルール更新</span><b>→</b><span>次回トレード</span></div>\n\n"
        + (f'<section class="insight-panel lesson-panel" markdown="1">\n\n'
           f"## Today's Lesson\n\n{lesson}\n\n</section>\n\n" if lesson else "")
        + f'<p class="dashboard-period">対象期間: {period["start"] or "—"} 〜 '
        f'{period["end"] or "—"} / 更新: {payload["updated_date"]}</p>\n\n'
        '<div class="metric-grid">\n'
        f'<div class="metric-card"><span>取引数</span><strong>{summary["trade_count"]}</strong></div>\n'
        f'<div class="metric-card"><span>勝率</span><strong>{metric(summary["win_rate"], percent=True)}</strong></div>\n'
        f'<div class="metric-card"><span>PF</span><strong>{metric(summary["profit_factor"])}</strong></div>\n'
        f'<div class="metric-card"><span>ペイオフレシオ</span><strong>{metric(summary["payoff_ratio"])}</strong></div>\n'
        f'<div class="metric-card"><span>期待値指数</span><strong>{summary["indexed_expectancy"]:.1f}</strong></div>\n'
        f'<div class="metric-card"><span>平均保有日数</span><strong>{summary["average_holding_days"]:.1f}</strong></div>\n'
        f'<div class="metric-card"><span>最大連勝</span><strong>{summary["max_win_streak"]}</strong></div>\n'
        f'<div class="metric-card"><span>最大連敗</span><strong>{summary["max_loss_streak"]}</strong></div>\n'
        f'<div class="metric-card"><span>利益取引</span><strong>{summary.get("win_count", "—")}</strong></div>\n'
        f'<div class="metric-card"><span>損失取引</span><strong>{summary.get("loss_count", "—")}</strong></div>\n'
        f'<div class="metric-card"><span>総結果指数</span><strong>{indexed(summary.get("indexed_net_result"))}</strong></div>\n'
        f'<div class="metric-card"><span>最大DD指数</span><strong>{indexed(curve.get("indexed_max_drawdown"))}</strong></div>\n'
        "</div>\n\n"
        "> 金額に関する指標は、実損益を公開しないため相対指数で表示します。"
        "100は全期間の1取引あたり絶対損益平均です。\n\n"
        "### 集計単位\n\n"
        "一つの取引は、同一銘柄・口座区分・売買方向の建玉がゼロから始まり、"
        "再びゼロへ戻るまでの **Trade Episode** です。分割買いと部分決済を"
        "一つの判断として扱い、未決済Episodeは損益統計から除外します。"
        "保有日数は営業日ではなく暦日です。\n\n"
    )
    if years:
        page += period_table("年別パフォーマンス", years, "年")
        page += bar_chart("年別結果指数", years, "indexed_net_result")
        page += bar_chart("年別勝率", years, "win_rate", percent=True)
        page += bar_chart("年別プロフィットファクター", years, "profit_factor")
    if months:
        options = "".join(
            f'<option value="{row["label"]}">{row["label"]}</option>' for row in months
        )
        page += (
            "## 月別パフォーマンス\n\n"
            '<label class="period-selector">表示月 '
            f'<select id="month-selector"><option value="all">全期間</option>{options}'
            "</select></label>\n\n"
            '<div class="month-table"><table><thead><tr><th>年月</th><th>取引数</th>'
            "<th>結果指数</th><th>勝率</th><th>PF</th><th>平均保有日数</th>"
            "</tr></thead><tbody>\n"
        )
        for row in months:
            page += (
                f'<tr data-month="{row["label"]}"><td>{row["label"]}</td>'
                f'<td>{row["trade_count"]}</td>'
                f'<td>{indexed(row["indexed_net_result"])}</td>'
                f'<td>{metric(row["win_rate"], percent=True)}</td>'
                f'<td>{metric(row["profit_factor"])}</td>'
                f'<td>{row["average_holding_days"]:.1f}</td></tr>\n'
            )
        page += (
            "</tbody></table></div>\n\n"
            "<script>document.addEventListener('DOMContentLoaded',()=>{"
            "const s=document.getElementById('month-selector');if(!s)return;"
            "s.addEventListener('change',()=>document.querySelectorAll('[data-month]')"
            ".forEach(r=>r.hidden=s.value!=='all'&&r.dataset.month!==s.value));});"
            "</script>\n\n"
        )
        page += bar_chart("月別結果指数", months, "indexed_net_result")
        page += bar_chart("月別勝率推移", months, "win_rate", percent=True)
        page += bar_chart("月別取引件数", months, "trade_count")
    if curve.get("points"):
        page += "## 累積結果・ドローダウン\n\n"
        page += (
            "この曲線は、入出金や含み損益を含む証券口座の総資産推移ではなく、"
            "記録された決済済みTrade Episodeの実現結果を月単位で累積した指数です。\n\n"
        )
        page += line_chart(
            "累積結果指数とドローダウン指数",
            curve["points"],
            ("indexed_cumulative_result", "indexed_drawdown"),
        )
    page += analysis_table("保有期間別", payload["holding_periods"])
    page += analysis_table("エントリー曜日別", payload["entry_weekdays"])
    if payload["exit_weekdays"]:
        page += analysis_table("決済曜日別", payload["exit_weekdays"])
    page += analysis_table("売買方向別", payload["position_sides"])
    page += analysis_table("現物・信用別", payload["account_types"])
    concentration = payload["concentration"]
    page += (
        "## 集中度\n\n| 指標 | 値 |\n|---|---:|\n"
        f"| 上位1銘柄の利益寄与率 | {metric(concentration['top_1_security_contribution'], percent=True)} |\n"
        f"| 上位3銘柄の利益寄与率 | {metric(concentration['top_3_security_contribution'], percent=True)} |\n"
        f"| 上位5銘柄の利益寄与率 | {metric(concentration['top_5_security_contribution'], percent=True)} |\n"
        f"| 上位1取引除外後PF | {metric(concentration['profit_factor_excluding_top_1_trades'])} |\n"
        f"| 上位3取引除外後PF | {metric(concentration['profit_factor_excluding_top_3_trades'])} |\n"
        f"| 上位5取引除外後PF | {metric(concentration['profit_factor_excluding_top_5_trades'])} |\n\n"
        "> 期待値指数は金額を公開しないための相対指標です。100を中立基準とします。\n"
    )
    if teacher_comment:
        page += (
            '\n<section class="insight-panel teacher-panel" markdown="1">\n\n'
            f"## AI先生コメント\n\n{teacher_comment}\n\n</section>\n"
        )
    if next_action:
        page += f"\n## Next Action\n\n{next_action}\n"
    if framework_candidate:
        page += (
            '\n<section class="framework-candidate" markdown="1">\n\n'
            f"## Framework Candidate\n\n{framework_candidate}\n\n"
            '<p class="candidate-note">「未反映」を確認し、内容を検証してから'
            'Frameworkへ昇格します。</p>\n\n</section>\n'
        )
    if today_score:
        page += f"\n## Today's Score\n\n{today_score}\n"
    page += "\n## データ品質\n\n"
    page += (
        f"- 集計対象期間: {period.get('start') or '—'} 〜 {period.get('end') or '—'}\n"
        f"- 最終更新日: {payload.get('updated_date') or '—'}\n"
        f"- 読み込んだCSV数: {quality.get('source_csv_count') if quality.get('source_csv_count') is not None else '記録なし'}\n"
        f"- 有効約定レコード数: {quality.get('valid_record_count') if quality.get('valid_record_count') is not None else '記録なし'}\n"
        f"- 決済済みEpisode数: {quality.get('closed_episode_count') if quality.get('closed_episode_count') is not None else '記録なし'}\n"
        f"- 未決済Episode数: {quality.get('open_episode_count') if quality.get('open_episode_count') is not None else '記録なし'}\n"
        f"- 対応不能約定数: {quality.get('unmatched_execution_count') if quality.get('unmatched_execution_count') is not None else '記録なし'}\n"
        f"- 銘柄名未解決件数: {quality.get('unresolved_security_count') if quality.get('unresolved_security_count') is not None else '記録なし'}\n"
        f"- 重複除外件数: {quality.get('duplicate_excluded_count') if quality.get('duplicate_excluded_count') is not None else '既存DBには監査値なし'}\n"
        f"- 対応付け: {quality.get('matching_method') or 'FIFO / Trade Episode'}\n\n"
        "元CSVの同一約定はfingerprintで重複登録を防止します。既存DBは取り込み時の"
        "重複スキップ件数を保持していないため、重複除外件数は次回インポート監査の"
        "改善項目です。株式分割等の調整は元約定を書き換えず、将来の注記マスタで扱います。\n"
    )
    write(SITE / "trade-analysis" / "index.md", page)


def section_content(text: str, heading: str, level: int = 3) -> str:
    marker = "#" * level
    pattern = re.compile(
        rf"^{marker} {re.escape(heading)}\s*$\n(.*?)(?=^{'#' * level} |\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(text)
    return match.group(1).strip() if match else ""


def subsection_content(text: str, heading: str) -> str:
    pattern = re.compile(
        rf"^#### {re.escape(heading)}\s*$\n(.*?)(?=^#### |^### |\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(text)
    return match.group(1).strip() if match else ""


def journal_sections(text: str) -> list[tuple[str, str]]:
    matches = list(re.finditer(r"^### (.+?)\s*$", text, re.MULTILINE))
    sections: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections.append((match.group(1).strip(), text[match.end():end].strip()))
    return sections


def first_section(text: str, *headings: str) -> str:
    """Return the first matching level-three section in priority order."""
    sections = dict(journal_sections(text))
    for heading in headings:
        content = sections.get(heading)
        if content:
            return content
    return ""


def nested_sections(text: str, *headings: str) -> list[str]:
    """Collect content only from matching level-four headings."""
    results: list[str] = []
    for heading in headings:
        pattern = re.compile(
            rf"^#### {re.escape(heading)}\s*$\n(.*?)(?=^#### |^### |\Z)",
            re.MULTILINE | re.DOTALL,
        )
        results.extend(match.group(1).strip() for match in pattern.finditer(text))
    return [result for result in results if result]


def nested_sections_with_parent(text: str, heading: str) -> list[str]:
    """Preserve the parent topic when reading a legacy nested section."""
    results: list[str] = []
    for parent, content in journal_sections(text):
        nested = nested_sections(content, heading)
        if nested:
            results.append(f"### {parent}\n\n" + "\n\n".join(nested))
    return results


def promote_headings(text: str) -> str:
    """Move nested source headings up one level for the published section."""
    return re.sub(r"^####(#?) ", lambda match: "###" + match.group(1) + " ", text, flags=re.MULTILINE)


def render_journal_section(title: str, content: str, *, required: bool = False) -> str:
    if not content and not required:
        return ""
    body = content or "未記録"
    return f"---\n\n## {title}\n\n{body}\n\n"


def discover_journal_entries() -> list[JournalEntry]:
    entries: list[JournalEntry] = []
    transactions_dir = ROOT / "01_Portfolio" / "Transactions"
    if not transactions_dir.is_dir():
        return entries
    for source in sorted(transactions_dir.glob("*.md")):
        if not JOURNAL_FILENAME.match(source.name):
            continue
        text = source.read_text(encoding="utf-8")
        matches = list(JOURNAL_HEADING.finditer(text))
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            entries.append(
                JournalEntry(
                    day=date.fromisoformat(match.group(1)),
                    content=text[match.end():end].strip(),
                    source=source,
                )
            )
    return sorted(entries, key=lambda entry: entry.day, reverse=True)


def trade_rows_for_day(entry: JournalEntry) -> dict[str, list[str]]:
    grouped = {"Buy": [], "Sell": []}
    if not entry.source.exists():
        return grouped
    source = entry.source.read_text(encoding="utf-8")
    rows = [
        line for line in source.splitlines()
        if line.startswith(f"| {entry.day.isoformat()} |")
    ]
    for row in rows:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        if len(cells) < 7:
            continue
        item = f"- **{cells[1]}** — {cells[2]}、{cells[3]}、{cells[4]}（{cells[5]}）"
        if "買い" in cells[2] and "返済買い" not in cells[2]:
            grouped["Buy"].append(item)
        else:
            grouped["Sell"].append(item)
    return grouped


def build_journal_page(entry: JournalEntry) -> str:
    market = first_section(entry.content, "Market", "市場環境")
    recognition = first_section(entry.content, "Market Recognition", "市場認識")
    if not recognition:
        recognition = subsection_content(market, "解釈")
    market_facts = subsection_content(market, "事実")
    if market_facts:
        market = market_facts

    trades = first_section(entry.content, "Today's Trades", "本日の取引", "売買履歴")
    if trades:
        trades = promote_headings(trades)
    else:
        grouped = trade_rows_for_day(entry)
        trade_parts: list[str] = []
        if grouped["Buy"]:
            trade_parts.append("### Buy\n\n" + "\n".join(grouped["Buy"]))
        if grouped["Sell"]:
            trade_parts.append("### Sell\n\n" + "\n".join(grouped["Sell"]))
        trades = "\n\n".join(trade_parts)

    ideas = first_section(entry.content, "Investment Ideas", "投資アイデア")
    if not ideas:
        ideas = "\n\n".join(nested_sections_with_parent(entry.content, "仮説"))
    reflection = first_section(entry.content, "Reflection", "振り返り", "総括")
    lessons = first_section(entry.content, "Lessons Learned", "改善点")
    if not lessons:
        lessons = "\n\n".join(nested_sections_with_parent(entry.content, "改善"))
    next_scenario = first_section(entry.content, "Next Scenario", "翌日のシナリオ")

    url = f"/trade-journal/{entry.day:%Y/%m}/{entry.day.isoformat()}/"
    page = front_matter(
        f"Trade Journal — {entry.day.isoformat()}",
        f"{entry.day.isoformat()}の市場認識、売買、反省、改善",
        url,
    )
    page += (
        '<p class="breadcrumb"><a href="{{ \'/trade-journal/\' | relative_url }}">'
        f"Trade Journal</a> / {entry.day:%Y / %m} / {entry.day.isoformat()}</p>\n\n"
        f"# Trade Journal — {entry.day.isoformat()}\n\n"
        + render_journal_section("Market", market, required=True)
        + render_journal_section("Market Recognition", recognition, required=True)
        + render_journal_section("Today's Trades", trades, required=True)
        + render_journal_section("Investment Ideas", promote_headings(ideas))
        + render_journal_section("Reflection", reflection, required=True)
        + render_journal_section("Lessons Learned", lessons)
        + render_journal_section("Next Scenario", next_scenario)
        + '<details class="source-journal" markdown="1">\n'
        "<summary>元の投資日誌を表示</summary>\n\n"
        f"{entry.content}\n\n"
        "</details>\n"
    )
    return page


# #1600: 最新の記録が生成日よりこの日数を超えて古いとき、空白を「未反映」と明示する
# （週次の取引データ受け渡し＝Weekly Utility Loop の1周より長い空白）。
TRADE_JOURNAL_STALE_DAYS = 7


def render_trade_journal_gap_notice(latest: date | None, generated_on: date) -> str:
    """記録の空白を「売買が無かった」と読まれないよう注意書きを返す。条件外・0件は空文字（#1600）。"""
    if latest is None or (generated_on - latest).days <= TRADE_JOURNAL_STALE_DAYS:
        return ""
    since = (latest + timedelta(days=1)).isoformat()
    # #1603: 見出しは 320px でも1行に収まる長さにし、語の途中で折れないようにする。
    return (
        '<div class="codex-alert" data-state="stale">'
        f"<strong>{since} 以降の売買は未反映</strong>"
        "<p>記録が無いことは、売買が無かったことを意味しません。</p></div>\n"
    )


def build_trade_journal(generated_on: date) -> None:
    """Trade Journal を生成する。``generated_on`` は ``main()`` で1回だけ決めた Pages の生成日（JST、#1189 I2）。"""
    from data_date import render_data_date

    entries = discover_journal_entries()
    groups: dict[int, dict[int, list[JournalEntry]]] = {}
    for entry in entries:
        groups.setdefault(entry.day.year, {}).setdefault(entry.day.month, []).append(entry)
        output = SITE / "trade-journal" / f"{entry.day:%Y}" / f"{entry.day:%m}"
        write(output / entry.day.isoformat() / "index.md", build_journal_page(entry))

    index = front_matter(
        "Trade Journal",
        "市場認識、投資判断、売買、反省、改善を時系列で振り返る",
        "/trade-journal/",
    )
    index += (
        "# Trade Journal\n\n"
        "思考から改善までを一続きの研究記録として公開します。"
        "日誌は `01_Portfolio/Transactions/` の日付見出しから自動生成されます。\n"
    )
    # #1189 I2: 最新の日誌の日付と「何日前か」を出す（判定はしない）。0件なら部品の「不明」パターン。
    latest = max((entry.day for entry in entries), default=None)
    index += "\n" + render_data_date(
        latest.isoformat() if latest else None, generated_on, label="最新の記録の日付"
    ) + "\n"
    # #1600: 空白が長いときだけ、data-date の直後に「未反映」を1つ出す（0件は出さない）。
    gap_notice = render_trade_journal_gap_notice(latest, generated_on)
    if gap_notice:
        index += "\n" + gap_notice
    for year, months in sorted(groups.items(), reverse=True):
        index += f"\n## {year}\n"
        for month, month_entries in sorted(months.items(), reverse=True):
            index += f"\n### {MONTH_NAMES[month]}\n\n<div class=\"content-grid\">\n"
            for entry in month_entries:
                url = f"/trade-journal/{entry.day:%Y/%m}/{entry.day.isoformat()}/"
                index += (
                    f'<a class="content-card" href="{{{{ \'{url}\' | relative_url }}}}">'
                    f"<strong>{entry.day.isoformat()}</strong>"
                    f"<span>{entry.source.name}</span></a>\n"
                )
            index += "</div>\n"
    if not entries:
        index += "\n公開中の投資日誌はありません。\n"
    write(SITE / "trade-journal" / "index.md", index)


def build_trade_analysis_v2(generated_on: date) -> None:
    """Build the interactive, raw-data Trade Analysis page.

    ``generated_on`` は ``main()`` で1回だけ決めた Pages の生成日（JST、#1189 I5）。
    """
    from data_date import render_data_date

    source = PUBLIC_TRADE_DATA if PUBLIC_TRADE_DATA.is_file() else TRADE_DATA_FIXTURE
    payload = json.loads(source.read_text(encoding="utf-8"))
    if payload.get("schema_version", 1) < 2:
        # The checked-in fixture is only a CI fallback. Production uses the
        # generated version-2 payload committed from the local SQLite source.
        build_trade_analysis_landing()
        return
    embedded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    page = front_matter(
        "Trade Analysis",
        "全期間の実取引データから投資行動を検証する",
        "/trade-analysis/",
    )
    page += """# 📈 Trade Analysis

銘柄、数量、価格、実現損益を含む実取引データから、投資判断の再現性を検証します。
口座番号、認証情報、住所など、投資分析に不要な個人情報は公開しません。

""" + render_data_date(payload.get("updated_date"), generated_on, label="取引データの日付") + """

<p class="breadcrumb"><a href="{{ '/' | relative_url }}">Home</a> ＞ Trade Analysis</p>

<section class="trade-filters" aria-label="取引フィルター">
  <label>年<select id="ta-year"><option value="">全期間</option></select></label>
  <label>月<select id="ta-month"><option value="">すべて</option></select></label>
  <label>銘柄<select id="ta-symbol"><option value="">すべて</option></select></label>
  <label>テーマ<select id="ta-theme"><option value="">すべて</option></select></label>
  <label>現物・信用<select id="ta-account"><option value="">すべて</option></select></label>
  <label>方向<select id="ta-side"><option value="">すべて</option></select></label>
  <label>損益<select id="ta-result"><option value="">すべて</option><option value="win">利益</option><option value="loss">損失</option><option value="flat">同値</option></select></label>
  <label>保有期間<select id="ta-holding"><option value="">すべて</option><option value="0">当日</option><option value="1-5">1～5日</option><option value="6-20">6～20日</option><option value="21-60">21～60日</option><option value="61+">61日以上</option></select></label>
  <button type="button" id="ta-reset">条件をリセット</button>
</section>

<p id="ta-filter-summary" class="dashboard-period" aria-live="polite"></p>
<div id="ta-summary" class="metric-grid"></div>

## 累積実現損益

> 証券口座の総資産推移ではなく、記録された決済済みTrade Episodeの実現損益累積です。

<div id="ta-equity" class="trade-chart" role="img" aria-label="累積実現損益"></div>

## 集計

<div class="trade-tabs" role="tablist" aria-label="集計切替">
  <button type="button" data-group="month" class="active">月別</button>
  <button type="button" data-group="security">銘柄別</button>
  <button type="button" data-group="account">現物・信用</button>
  <button type="button" data-group="side">売買方向</button>
  <button type="button" data-group="holding">保有期間</button>
  <button type="button" data-group="weekday">曜日</button>
  <button type="button" data-group="theme">主テーマ</button>
</div>
<div id="ta-group-table" class="table-scroll"></div>

## 個別取引

列見出しを選択すると並べ替えできます。「1取引」は、同一銘柄・口座区分・売買方向の建玉がゼロから始まり、再びゼロになるまでのTrade Episodeです。

<div id="ta-trades" class="table-scroll"></div>

## データ品質

<div id="ta-quality"></div>

<script id="trade-analysis-data" type="application/json">""" + embedded + """</script>
<script src="{{ '/assets/trade-analysis.js' | relative_url }}" defer></script>
"""
    write(SITE / "trade-analysis" / "index.md", page)


def build_market_compass_page(generated_on: date) -> None:
    from build_market_compass import build as build_market_compass

    build_market_compass(generated_on)


def build_progress_dashboard() -> None:
    """Copy the optional read-only progress page without affecting other pages."""
    progress_source = PAGES / "progress-dashboard.md"
    if not progress_source.is_file():
        return
    output = SITE / "ops" / "progress" / "index.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(progress_source, output)


def build_pilot_pages(generated_on: date) -> None:
    """#1867 実証: Markdown で直接書いた2ページと、差し込む数字（全ページへは広げない）。"""
    from build_pilot import build_pilot

    build_pilot(generated_on, site=SITE)


def main() -> None:
    # #1189: Pages の生成日（JST）はここで1回だけ決め、データの日付を出すページに渡す。
    from datetime import datetime, timedelta, timezone

    generated_on = datetime.now(timezone(timedelta(hours=9))).date()

    if SITE.exists():
        shutil.rmtree(SITE)
    (SITE / "_layouts").mkdir(parents=True)
    (SITE / "assets" / "images").mkdir(parents=True)

    shutil.copy2(PAGES / "site.html", SITE / "_layouts" / "site.html")
    shutil.copy2(PAGES / "book.css", SITE / "assets" / "book.css")
    shutil.copy2(PAGES / "market-phase.js", SITE / "assets" / "market-phase.js")
    shutil.copy2(PAGES / "trade-analysis.js", SITE / "assets" / "trade-analysis.js")
    shutil.copytree(
        ROOT / "assets" / "images",
        SITE / "assets" / "images",
        dirs_exist_ok=True,
    )
    shutil.copy2(PAGES / "home.md", SITE / "index.md")

    build_framework()
    build_themes()
    build_companies()
    build_market_analysis(generated_on)
    build_market_phase(generated_on)
    build_key_person_watch(today=generated_on)
    build_trade_journal(generated_on)
    build_trade_analysis_v2(generated_on)
    build_market_compass_page(generated_on)
    build_progress_dashboard()
    build_pilot_pages(generated_on)



if __name__ == "__main__":
    main()

