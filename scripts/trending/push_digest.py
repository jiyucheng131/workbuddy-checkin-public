#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read a GitHub Trending snapshot and push a concise Chinese recommendation digest via Server酱.

Secrets are read only from the environment; nothing sensitive is printed.
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime


def build_report(payload):
    projects = payload.get("projects") or []
    meta = payload.get("meta") or {}
    date_str = meta.get("date") or datetime.now().strftime("%Y-%m-%d")
    if not projects:
        return date_str, "今日 GitHub Trending 未抓取到项目，请检查数据源。"

    ranked = sorted(projects, key=lambda p: int(p.get("period_stars") or 0), reverse=True)
    top = ranked[:5]
    new_items = [p for p in ranked if p.get("is_new")]
    langs = Counter(p.get("language") or "Unknown" for p in projects)
    lang_top = "、".join(f"{k} {v} 个" for k, v in langs.most_common(3))

    lines = [
        f"### GitHub 热门推荐日报 · {date_str}",
        "",
        f"共抓取 **{len(projects)}** 个项目，新上榜 **{len(new_items)}** 个；语言分布：{lang_top}。",
        "",
        "#### 今日 Top 5 推荐（按当日新增星标排序）",
        "",
    ]
    for idx, p in enumerate(top, 1):
        desc = (p.get("description") or "（无描述）").replace("\n", " ").strip()
        if len(desc) > 110:
            desc = desc[:107] + "..."
        gain = int(p.get("period_stars") or 0)
        stars = int(p.get("stars") or 0)
        lang = p.get("language") or "Unknown"
        tag = "新上榜，建议优先关注" if p.get("is_new") else ("热度持续走高" if gain >= 300 else "值得留意")
        lines += [
            f"**{idx}. [{p['full_name']}]({p['url']})** · {lang} · 今日 +{gain}★ / 总 {stars}★",
            f"- 简介：{desc}",
            f"- 推荐理由：{tag}",
            "",
        ]
    if new_items:
        names = "、".join(f"[{p['full_name']}]({p['url']})" for p in new_items[:6])
        lines += ["#### 新上榜", "", names, ""]
    lines += ["---", "*数据来源：GitHub Trending 日榜，由 GitHub Actions 自动生成并推送。*"]
    return date_str, "\n".join(lines)


def send_serverchan(sendkey, title, content):
    data = urllib.parse.urlencode({"title": title, "desp": content}).encode("utf-8")
    req = urllib.request.Request(
        f"https://sctapi.ftqq.com/{sendkey}.send",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "WorkBuddy-Trending-Digest/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", required=True, help="Path to latest.json produced by fetch_trending.py")
    ap.add_argument("--dry-run", action="store_true", help="Print report only, do not send")
    args = ap.parse_args()

    with open(args.snapshot, "r", encoding="utf-8") as f:
        payload = json.load(f)
    date_str, content = build_report(payload)
    title = f"GitHub 热门推荐日报 · {date_str}"

    if args.dry_run:
        print(content)
        return 0

    sendkey = (os.environ.get("SERVERCHAN_SENDKEY") or "").strip()
    if not sendkey:
        print("::error::未配置 SERVERCHAN_SENDKEY，无法推送微信日报")
        return 1
    try:
        reply = send_serverchan(sendkey, title, content)
    except Exception as e:
        print("::error::推送失败：%s" % type(e).__name__)
        return 1
    if reply.get("code") != 0:
        print("::error::推送被拒绝（code=%s）" % reply.get("code"))
        return 1
    print("digest_sent: serverchan ok, projects=%d" % len(payload.get("projects") or []))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
