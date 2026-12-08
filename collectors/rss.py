# -*- coding: utf-8 -*-
"""Сборщики NewsAgent: RSS-ленты, чистка текста, фильтры, рубрики."""

import calendar
import html
import re
import time
from datetime import datetime, timedelta, timezone

import feedparser
import requests

# Представляемся браузером: часть сайтов режет незнакомые программы
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Safari/537.36")


def fetch_feed(url, timeout=15):
    """Скачивает одну RSS-ленту: одна повторная попытка при сетевом сбое.

    Раньше секундный сбой помечал источник «не отвечает» на целый
    день — повтор появляется только на следующем прогоне.
    """
    headers = {"User-Agent": USER_AGENT}
    try:
        response = requests.get(url, timeout=timeout, headers=headers)
        response.raise_for_status()
    except requests.RequestException:
        time.sleep(5)
        response = requests.get(url, timeout=timeout, headers=headers)
        response.raise_for_status()
    parsed = feedparser.parse(response.content)
    return parsed.entries


def clean_text(raw_text):
    """Убирает HTML-теги и лишние пробелы из текста новости."""
    text = html.unescape(raw_text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def entry_published(entry):
    """Дата публикации записи из ленты (или None, если её не дали)."""
    for date_key in ("published_parsed", "updated_parsed"):
        if entry.get(date_key):
            parsed_time = entry[date_key]  # время в UTC без пояса
            return datetime.fromtimestamp(
                calendar.timegm(parsed_time), tz=timezone.utc)
    return None


def split_news_and_errors(items):
    """Делит общий список на сами новости и записи о сбоях."""
    news = [item for item in items if not item.get("error")]
    errors = [item for item in items if item.get("error")]
    return news, errors


def collect_items(config):
    """Собирает свежие новости со всех включённых источников."""
    settings = config.get("settings") or {}
    hours = int(settings.get("hours_back", 24))
    border = datetime.now(timezone.utc) - timedelta(hours=hours)
    items = []

    for source in config.get("sources", []):
        if not source.get("enabled", True):
            continue  # источник выключен в настройках
        source_name = source["name"]
        rubric = source.get("rubric", "Прочее")
        try:
            entries = fetch_feed(source["url"])
        except Exception as error:
            print(f"  ! Источник недоступен: {source_name} "
                  f"({error.__class__.__name__})")
            items.append({"error": True, "source": source_name,
                          "message": str(error)})
            continue

        fresh_count = 0
        for entry in entries:
            published = entry_published(entry)
            if published and published < border:
                continue  # новость старше горизонта сбора
            title = clean_text(entry.get("title", ""))
            summary = clean_text(entry.get("summary", ""))
            if not title:
                continue
            items.append({
                "error": False,
                "source": source_name,
                "rubric_hint": rubric,
                "title": title,
                "summary": summary[:500],
                "link": entry.get("link", ""),
                "published": published or datetime.now(timezone.utc),
            })
            fresh_count += 1
        print(f"  + {source_name}: {fresh_count} свежих новостей")
    return items


def apply_stop_words(items, stop_words):
    """Отбрасывает новости со стоп-словами в заголовке.

    Возвращает (оставшиеся, сколько отброшено) — счётчик нужен
    логу прогона.
    """
    kept, dropped_count = [], 0
    for item in items:
        title_lower = (item.get("title") or "").lower()
        is_error_record = item.get("error")
        if not is_error_record and any(
                word.lower() in title_lower for word in stop_words):
            dropped_count += 1
            continue
        kept.append(item)
    return kept, dropped_count


def assign_rubric(item, rubrics):
    """Определяет рубрику по ключевым словам из настроек."""
    text = (item["title"] + " " + item.get("summary", "")).lower()
    for rubric, keywords in (rubrics or {}).items():
        if any(word.lower() in text for word in keywords):
            return rubric
    # рубрика источника как запасной вариант
    return item.get("rubric_hint", "Прочее")
