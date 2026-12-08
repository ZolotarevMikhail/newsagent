# -*- coding: utf-8 -*-
"""Сборка дайджеста: отбор по источникам и запись в Markdown."""

from datetime import datetime
from pathlib import Path

from collectors.rss import split_news_and_errors

BASE = Path(__file__).resolve().parent.parent


def balance_by_source(items, max_items):
    """Берёт в дайджест новости по очереди с каждого источника.

    Так в обзоре видны все источники, а не только самый плодовитый.
    """
    by_source = {}
    for item in items:
        by_source.setdefault(item["source"], []).append(item)
    result = []
    while len(result) < max_items:
        added = False
        for source_items in by_source.values():
            if source_items:
                result.append(source_items.pop(0))
                added = True
            if len(result) >= max_items:
                break
        if not added:
            break
    return result


def build_digest_header(real, errors):
    """Шапка дайджеста: заголовок и счётчики."""
    today = datetime.now().strftime("%d.%m.%Y")
    lines = [f"# Дайджест новостей за {today}", ""]
    stats_line = ("Просмотрено материалов: {} · "
                  "Источников со сбоями: {}").format(len(real), len(errors))
    lines.append(stats_line)
    lines.append("")
    return lines


def build_digest_rubric_section(lines, real):
    """Пишет по рубрикам: заголовок рубрики и новости в ней."""
    by_rubric = {}
    for item in real:
        by_rubric.setdefault(item["rubric"], []).append(item)

    for rubric, rubric_items in by_rubric.items():
        lines.append(f"## {rubric} — {len(rubric_items)}")
        lines.append("")
        for item in rubric_items:
            date_str = item["published"].strftime("%d.%m.%Y")
            lines.append(f"### {item['title']}")
            summary = item.get("short", "")
            if summary:
                lines.append(summary)
            lines.append(f"Источник: {item['source']} · Дата: {date_str}")
            lines.append(f"[Читать]({item['link']})")
            lines.append("")


def write_digest(items, max_items):
    """Записывает дайджест в Markdown-файл; возвращает (путь, текст)."""
    date_slug = datetime.now().strftime("%Y-%m-%d")
    real, errors = split_news_and_errors(items)
    real = real[:max_items]

    lines = build_digest_header(real, errors)
    build_digest_rubric_section(lines, real)

    if errors:
        lines.append("## Сбои источников")
        lines.append("")
        for err in errors:
            message_preview = err["message"][:80]
            lines.append(f"- **{err['source']}** "
                         f"— не отвечает ({message_preview})")
        lines.append("")

    if not real:
        lines.append("Значимых материалов за сутки не найдено.")
        lines.append("")

    text = "\n".join(lines)
    path = BASE / f"дайджест-{date_slug}.md"
    path.write_text(text, encoding="utf-8")
    return path, text
