#!/usr/bin/env python3
"""Fetch GitHub Trending projects and generate Markdown/CSV/HTML/JSON reports."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

try:
    import requests
    from lxml import html as lxml_html
except ImportError as exc:  # pragma: no cover
    print(
        "MISSING_DEPENDENCY: install with `python3 -m pip install requests lxml`",
        file=sys.stderr,
    )
    raise SystemExit(2) from exc

BASE_URL = "https://github.com/trending"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
PERIOD_LABELS = {
    "daily": "stars today",
    "weekly": "stars this week",
    "monthly": "stars this month",
}


def parse_count(text: str) -> int:
    cleaned = re.sub(r"[^\d,\.]", "", text or "").replace(",", "")
    if not cleaned:
        return 0
    try:
        value = float(cleaned)
    except ValueError:
        return 0
    return int(value)


def clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def first_text(nodes: list[str]) -> str:
    for node in nodes:
        text = clean_text(node)
        if text:
            return text
    return ""


def parse_trending(page_html: str, period: str) -> list[dict[str, Any]]:
    doc = lxml_html.fromstring(page_html)
    articles = doc.xpath('//article[contains(concat(" ", normalize-space(@class), " "), " Box-row ")]')
    projects: list[dict[str, Any]] = []

    for index, article in enumerate(articles, start=1):
        hrefs = article.xpath(".//h2//a/@href")
        if not hrefs:
            continue
        href = hrefs[0].strip()
        if not href.startswith("/") or href.count("/") != 2:
            continue
        full_name = href.strip("/")
        owner, repo = full_name.split("/", 1)

        description = first_text(article.xpath("./p/text()"))
        language = first_text(article.xpath('.//span[@itemprop="programmingLanguage"]/text()'))
        total_stars = parse_count(
            first_text(article.xpath('.//a[contains(@href, "/stargazers")]//text()'))
        )
        forks = parse_count(first_text(article.xpath('.//a[contains(@href, "/forks")]//text()')))

        period_text = " ".join(
            clean_text(t)
            for t in article.xpath('.//span[contains(@class, "float-sm-right")]//text()')
        )
        match = re.search(r"([\d,]+)\s+stars?\s+(?:today|this week|this month)", period_text, re.I)
        period_stars = int(match.group(1).replace(",", "")) if match else 0

        projects.append(
            {
                "rank": index,
                "full_name": full_name,
                "owner": owner,
                "repo": repo,
                "url": f"https://github.com{href}",
                "description": description or "（无描述）",
                "language": language or "Unknown",
                "stars": total_stars,
                "forks": forks,
                "period_stars": period_stars,
            }
        )
    return projects


def build_url(period: str, language: str | None) -> str:
    suffix = f"/{language.strip().lstrip('/')}" if language else ""
    return f"{BASE_URL}{suffix}?since={period}"


def fetch(url: str, timeout: int) -> str:
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    if response.status_code == 429:
        raise RuntimeError("GitHub 触发限流（HTTP 429），请稍后重试或降低频率")
    response.raise_for_status()
    return response.text


def latest_snapshot(history_dir: Path, today: str, period: str, language: str | None) -> Path | None:
    token = language or "all"
    candidates = sorted(
        p
        for p in history_dir.glob(f"snapshot_*_{period}_{token}.json")
        if today not in p.name
    )
    return candidates[-1] if candidates else None


def merge_snapshot(projects: list[dict[str, Any]], previous: Path | None) -> list[dict[str, Any]]:
    previous_map: dict[str, dict[str, Any]] = {}
    if previous:
        try:
            payload = json.loads(previous.read_text(encoding="utf-8"))
            for item in payload.get("projects", []):
                previous_map[item["full_name"]] = item
        except (json.JSONDecodeError, KeyError, OSError):
            previous_map = {}

    for item in projects:
        old = previous_map.get(item["full_name"])
        item["is_new"] = previous is not None and old is None
        item["star_delta"] = item["stars"] - old["stars"] if old else None
        item["previous_rank"] = old.get("rank") if old else None
    if previous is None:
        for item in projects:
            item["is_new"] = False
    return projects


def md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(projects: list[dict[str, Any]], meta: dict[str, Any]) -> str:
    languages = Counter(p["language"] for p in projects)
    lang_line = "、".join(f"{name} {count}" for name, count in languages.most_common(8))
    new_count = sum(1 for p in projects if p["is_new"])
    lines = [
        f"# GitHub Trending 日报 · {meta['date']} · {meta['period']}",
        "",
        f"- 抓取时间：{meta['generated_at']}",
        f"- 榜单来源：{meta['url']}",
        f"- 项目数：{len(projects)}，新上榜：{new_count}",
        f"- 语言分布：{lang_line}",
        "",
        "## 完整榜单",
        "",
        "| # | 项目 | 语言 | 总星 | 周期新增 | 较上次 | 简介 |",
        "|---:|---|---|---:|---:|---:|---|",
    ]
    for item in projects:
        delta = "新上榜" if item["is_new"] else (
            f"{item['star_delta']:+d}" if item["star_delta"] is not None else "-"
        )
        lines.append(
            "| {rank} | [{full_name}]({url}) | {language} | {stars:,} | {period_stars:,} | {delta} | {description} |".format(
                rank=item["rank"],
                full_name=md_cell(item["full_name"]),
                url=item["url"],
                language=md_cell(item["language"]),
                stars=item["stars"],
                period_stars=item["period_stars"],
                delta=delta,
                description=md_cell(item["description"]),
            )
        )
    lines.extend(["", "## 说明", "", "- 数据来自 GitHub Trending 公开页面，GitHub 未对该页提供官方 API。", "- “周期新增”对应 daily/weekly/monthly 页面展示的 stars 增量。", "- “较上次”对比最近一次同周期快照，仅表示快照间隔内的总星变化。"])
    return "\n".join(lines) + "\n"


def render_csv(projects: list[dict[str, Any]]) -> str:
    import io

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["rank", "full_name", "url", "language", "description", "stars", "forks", "period_stars", "is_new", "star_delta"])
    for item in projects:
        writer.writerow(
            [
                item["rank"],
                item["full_name"],
                item["url"],
                item["language"],
                item["description"],
                item["stars"],
                item["forks"],
                item["period_stars"],
                int(item["is_new"]),
                "" if item["star_delta"] is None else item["star_delta"],
            ]
        )
    return buffer.getvalue()


HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{color-scheme:light dark;--bg:#f6f7f9;--fg:#1d1f23;--card:#fff;--border:#e2e5e9;--muted:#6b7280;--accent:#2563eb;--new:#b91c1c}
@media(prefers-color-scheme:dark){:root{--bg:#121417;--fg:#e8eaed;--card:#1c1f24;--border:#343943;--muted:#9aa0a6;--accent:#60a5fa;--new:#f87171}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif}
.wrap{max-width:1120px;margin:0 auto;padding:28px 20px 60px}h1{font-size:22px;font-weight:600;margin:0 0 6px}.meta{color:var(--muted);font-size:13px;margin-bottom:18px}
.toolbar{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:16px}input,select{background:var(--card);color:var(--fg);border:1px solid var(--border);border-radius:8px;padding:8px 10px;font-size:13px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--border);border-radius:10px;overflow:hidden}th,td{padding:9px 10px;text-align:left;border-bottom:1px solid var(--border);vertical-align:top}th{font-size:12px;color:var(--muted);cursor:pointer;white-space:nowrap}tr:last-child td{border-bottom:none}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}.desc{color:var(--muted);max-width:460px}.num{text-align:right;white-space:nowrap}.badge{display:inline-block;border:1px solid var(--new);color:var(--new);border-radius:6px;padding:0 5px;font-size:11px;margin-left:6px}
</style></head><body><div class="wrap"><h1>__HEADING__</h1><div class="meta">__META__</div>
<div class="toolbar"><input id="q" placeholder="搜索项目、语言或描述" style="flex:1;min-width:220px"><select id="lang"><option value="">全部语言</option>__LANG_OPTIONS__</select></div>
<table id="tbl"><thead><tr><th data-k="rank">#</th><th data-k="full_name">项目</th><th data-k="language">语言</th><th data-k="stars">总星</th><th data-k="period_stars">周期新增</th><th data-k="star_delta">较上次</th><th>简介</th></tr></thead><tbody></tbody></table></div>
<script>const DATA=__DATA__;const tbody=document.querySelector('#tbl tbody');const q=document.getElementById('q');const lang=document.getElementById('lang');let sortKey='rank',asc=true;
function fmt(n){return n==null?'-':n.toLocaleString('en-US')}
function render(){const term=q.value.trim().toLowerCase(),l=lang.value;const rows=DATA.filter(d=>(!l||d.language===l)&&(!term||(d.full_name+' '+d.language+' '+d.description).toLowerCase().includes(term))).sort((a,b)=>{const x=a[sortKey]??-1,y=b[sortKey]??-1;return (x>y?1:x<y?-1:0)*(asc?1:-1)});tbody.innerHTML=rows.map(d=>`<tr><td class="num">${d.rank}</td><td><a href="${d.url}" target="_blank" rel="noopener">${d.full_name}</a>${d.is_new?'<span class="badge">新上榜</span>':''}</td><td>${d.language}</td><td class="num">${fmt(d.stars)}</td><td class="num">${fmt(d.period_stars)}</td><td class="num">${d.star_delta==null?'-':(d.star_delta>0?'+':'')+fmt(d.star_delta)}</td><td class="desc">${d.description.replace(/</g,'&lt;')}</td></tr>`).join('')||'<tr><td colspan="7">没有匹配项目</td></tr>'}
document.querySelectorAll('th[data-k]').forEach(th=>th.onclick=()=>{const k=th.dataset.k;asc=sortKey===k?!asc:true;sortKey=k;render()});q.oninput=render;lang.onchange=render;render();</script></body></html>"""


def render_html(projects: list[dict[str, Any]], meta: dict[str, Any]) -> str:
    languages = sorted({p["language"] for p in projects})
    options = "".join(f'<option value="{l}">{l}</option>' for l in languages)
    payload = json.dumps(projects, ensure_ascii=False).replace("</", "<\\/")
    return (
        HTML_TEMPLATE.replace("__TITLE__", f"GitHub Trending {meta['date']}")
        .replace("__HEADING__", f"GitHub Trending · {meta['date']} · {meta['period']}")
        .replace("__META__", f"来源：{meta['url']} · 生成时间：{meta['generated_at']} · 共 {len(projects)} 个项目")
        .replace("__LANG_OPTIONS__", options)
        .replace("__DATA__", payload)
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch GitHub Trending and generate reports")
    parser.add_argument("--period", choices=["daily", "weekly", "monthly"], default="daily")
    parser.add_argument("--language", default=None, help="语言 slug，如 python、javascript、typescript")
    parser.add_argument("--limit", type=int, default=0, help="只保留前 N 个项目，0 表示全部")
    parser.add_argument("--output-dir", default="output/github-trending")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--formats", default="md,csv,html,json", help="逗号分隔：md,csv,html,json")
    args = parser.parse_args()

    url = build_url(args.period, args.language)
    projects = parse_trending(fetch(url, args.timeout), args.period)
    if not projects:
        raise RuntimeError("未解析到 Trending 项目，页面结构可能已变化")

    if args.limit > 0:
        projects = projects[: args.limit]

    now = datetime.now(timezone(timedelta(hours=8)))
    date_str = now.strftime("%Y-%m-%d")
    token = args.language or "all"
    output_dir = Path(args.output_dir).expanduser().resolve()
    history_dir = output_dir / "history"
    output_dir.mkdir(parents=True, exist_ok=True)
    history_dir.mkdir(parents=True, exist_ok=True)

    projects = merge_snapshot(projects, latest_snapshot(history_dir, date_str, args.period, args.language))
    meta = {
        "date": date_str,
        "period": args.period,
        "language": args.language,
        "generated_at": now.isoformat(timespec="seconds"),
        "url": url,
        "count": len(projects),
    }
    payload = {"meta": meta, "projects": projects}
    stem = f"trending_{date_str}_{args.period}_{token}"

    snapshot_path = history_dir / f"snapshot_{date_str}_{args.period}_{token}.json"
    snapshot_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    formats = {f.strip().lower() for f in args.formats.split(",") if f.strip()}
    written: dict[str, str] = {"json": str(snapshot_path)}
    if "md" in formats:
        path = output_dir / f"{stem}.md"
        path.write_text(render_markdown(projects, meta), encoding="utf-8")
        written["md"] = str(path)
    if "csv" in formats:
        path = output_dir / f"{stem}.csv"
        path.write_text("\ufeff" + render_csv(projects), encoding="utf-8")
        written["csv"] = str(path)
    if "html" in formats:
        path = output_dir / f"{stem}.html"
        path.write_text(render_html(projects, meta), encoding="utf-8")
        written["html"] = str(path)

    (output_dir / "latest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if "md" in written:
        (output_dir / "latest.md").write_text(render_markdown(projects, meta), encoding="utf-8")

    summary = {
        "ok": True,
        "date": date_str,
        "period": args.period,
        "language": args.language,
        "count": len(projects),
        "new_count": sum(1 for p in projects if p["is_new"]),
        "top5": [p["full_name"] for p in projects[:5]],
        "outputs": written,
    }
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)
