# -*- coding: utf-8 -*-
"""
NewsAgent v0.1 — сборщик новостного дайджеста.

Что делает:
  1. Читает настройки из config.yaml (источники, рубрики, стоп-слова).
  2. Забирает новости из RSS-лент за последние N часов.
  3. Убирает дубли и отбрасывает новости со стоп-словами.
  4. Раскладывает новости по рубрикам по ключевым словам.
  5. Пишет дайджест в Markdown и архив в CSV.

Запуск:  python3 news_agent.py
Место для AI: функция ai_summary() — подключим нейросеть позже.
"""

import csv
import html
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import feedparser
import requests
import yaml

# Все файлы проекта лежим рядом со скриптом
BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.yaml"
ARCHIVE_PATH = BASE / "архив.csv"


def load_config():
    """Читает панель настроек config.yaml."""
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def fetch_feed(url, timeout=15):
    """Скачивает одну RSS-ленту и возвращает список записей."""
    # Представляемся браузером: часть сайтов режет незнакомые программы
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                             "AppleWebKit/537.36 (KHTML, like Gecko) Safari/537.36"}
    resp = requests.get(url, timeout=timeout, headers=headers)
    resp.raise_for_status()
    parsed = feedparser.parse(resp.content)
    return parsed.entries


def clean_text(text):
    """Убирает HTML-теги и лишние пробелы из текста новости."""
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def collect_items(config):
    """Собирает свежие новости со всех включённых источников."""
    hours = int(config.get("settings", {}).get("hours_back", 24))
    border = datetime.now(timezone.utc) - timedelta(hours=hours)
    items = []

    for src in config.get("sources", []):
        if not src.get("enabled", True):
            continue  # источник выключен в настройках
        name, url, rubric = src["name"], src["url"], src.get("rubric", "Прочее")
        try:
            entries = fetch_feed(url)
        except Exception as e:
            print(f"  ! Источник недоступен: {name} ({e.__class__.__name__})")
            items.append({"error": True, "source": name, "message": str(e)})
            continue

        fresh = 0
        for entry in entries:
            # Дата публикации: из ленты или "только что"
            published = None
            for key in ("published_parsed", "updated_parsed"):
                if entry.get(key):
                    published = datetime.fromtimestamp(
                        __import__("calendar").timegm(entry[key]), tz=timezone.utc
                    )
                    break
            if published and published < border:
                continue

            title = clean_text(entry.get("title", ""))
            summary = clean_text(entry.get("summary", ""))
            if not title:
                continue
            items.append({
                "error": False,
                "source": name,
                "rubric_hint": rubric,
                "title": title,
                "summary": summary[:500],
                "link": entry.get("link", ""),
                "published": published or datetime.now(timezone.utc),
            })
            fresh += 1
        print(f"  + {name}: {fresh} свежих новостей")
    return items


def dedup_items(items):
    """Убирает дубли: одна новость часто приходит в несколько лент."""
    seen_links, seen_titles, result = set(), set(), []
    for item in items:
        if item.get("error"):
            result.append(item)
            continue
        link_key = re.sub(r"[?#].*$", "", item["link"]).rstrip("/")
        # Заголовок сравниваем по 60 первым знакам без знаков препинания:
        # одна новость в разных лентах отличается ссылкой и хвостом заголовка
        title_key = re.sub(r"\W+", "", item["title"].lower())[:60]
        if link_key in seen_links or title_key in seen_titles:
            continue
        seen_links.add(link_key)
        seen_titles.add(title_key)
        result.append(item)
    return result


def apply_stop_words(items, stop_words):
    """Отбрасывает новости со стоп-словами в заголовке."""
    kept, dropped = [], 0
    for item in items:
        if item.get("error"):
            kept.append(item)
            continue
        title_low = item["title"].lower()
        if any(word.lower() in title_low for word in stop_words):
            dropped += 1
            continue
        kept.append(item)
    if dropped:
        print(f"  фильтр стоп-слов: отброшено {dropped}")
    return kept


def assign_rubric(item, rubrics):
    """Определяет рубрику по ключевым словам из настроек."""
    if item.get("error"):
        return "—"
    text = (item["title"] + " " + item["summary"]).lower()
    for rubric, keywords in (rubrics or {}).items():
        if any(word.lower() in text for word in keywords):
            return rubric
    return item.get("rubric_hint", "Прочее")  # рубрика источника как запасной вариант


AI_STATE = {"enabled": False, "model": "", "prompt": ""}


def init_ai(config):
    """Включает нейросеть, если она настроена в config.yaml и доступна."""
    ai_cfg = config.get("ai") or {}
    if not ai_cfg.get("enabled"):
        print("AI: выключен в настройках (ai.enabled: false)")
        return
    model = ai_cfg.get("model", "")
    try:
        r = requests.get("http://localhost:11434/api/tags", timeout=5)
        models = [m["name"] for m in r.json().get("models", [])]
    except Exception:
        print("AI: Ollama не запущен — работаю без пересказа")
        return
    if not any(m == model or m.startswith(model + ":") for m in models):
        print(f"AI: модель {model} не найдена в Ollama — работаю без пересказа")
        return
    AI_STATE.update({"enabled": True, "model": model,
                     "prompt": (ai_cfg.get("prompt") or "").strip()})
    print(f"AI: включён, модель {model}")


def call_ollama(item):
    """Отправляет новость в нейросеть и получает краткий пересказ."""
    payload = {
        "model": AI_STATE["model"],
        "messages": [
            {"role": "system", "content": AI_STATE["prompt"]},
            {"role": "user", "content": f"Заголовок: {item['title']}\n\n"
                                        f"Текст: {item['summary'] or '(нет текста)'}"},
        ],
        "stream": False,
    }
    r = requests.post("http://localhost:11434/api/chat", json=payload, timeout=180)
    r.raise_for_status()
    return r.json()["message"]["content"].strip()


def fallback_summary(item):
    """Запасной пересказ без AI: первые 1–2 предложения описания."""
    sentences = re.split(r"(?<=[.!?])\s+", item["summary"])
    return " ".join(sentences[:2]) if sentences else item["summary"]


def ai_summary(item):
    """Краткий пересказ новости: нейросеть, а при сбое — запасной вариант."""
    if not AI_STATE["enabled"]:
        return fallback_summary(item)
    try:
        summary = call_ollama(item)
        return summary or fallback_summary(item)
    except Exception as e:
        print(f"  ! AI не ответил для «{item['title'][:40]}…» ({e.__class__.__name__})")
        return fallback_summary(item)


def write_digest(items, config):
    """Пишет дайджест в Markdown-файл."""
    today = datetime.now().strftime("%d.%m.%Y")
    date_slug = datetime.now().strftime("%Y-%m-%d")
    max_items = int(config.get("settings", {}).get("max_items", 15))

    real = [i for i in items if not i.get("error")]
    errors = [i for i in items if i.get("error")]
    real = real[:max_items]

    lines = [f"# Дайджест новостей за {today}", ""]
    lines.append(f"Просмотрено материалов: {len(real)} · Источников со сбоями: {len(errors)}")
    lines.append("")

    # Группируем по рубрикам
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

    if errors:
        lines.append("## Сбои источников")
        lines.append("")
        for err in errors:
            lines.append(f"- **{err['source']}** — не отвечает ({err['message'][:80]})")
        lines.append("")

    if not real:
        lines.append("Значимых материалов за сутки не найдено.")
        lines.append("")

    path = BASE / f"дайджест-{date_slug}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_archive(items):
    """Дописывает все отобранные новости в таблицу-архив (CSV для Excel)."""
    is_new = not ARCHIVE_PATH.exists()
    with open(ARCHIVE_PATH, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        if is_new:
            writer.writerow(["Дата попадания", "Дата публикации", "Рубрика",
                             "Заголовок", "Краткое описание", "Источник", "Ссылка"])
        for item in items:
            if item.get("error"):
                continue
            writer.writerow([
                datetime.now().strftime("%d.%m.%Y %H:%M"),
                item["published"].strftime("%d.%m.%Y"),
                item["rubric"],
                item["title"],
                item.get("short", ""),
                item["source"],
                item["link"],
            ])


def balance_by_source(items, max_items):
    """Берёт в дайджест новости по очереди с каждого источника,
    чтобы в обзоре были все источники, а не только самый плодовитый."""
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


def main():
    print("NewsAgent v0.1 — старт")
    config = load_config()
    print("Читаю настройки: ок")
    init_ai(config)

    print("Собираю новости:")
    items = collect_items(config)
    news = [i for i in items if not i.get("error")]
    print(f"Собрано: {len(news)} новостей")

    items = dedup_items(items)
    news = [i for i in items if not i.get("error")]
    print(f"После дедупликации: {len(news)}")

    items = apply_stop_words(items, config.get("stop_words", []))
    news = [i for i in items if not i.get("error")]

    max_items = int(config.get("settings", {}).get("max_items", 15))
    for item in news:
        item["rubric"] = assign_rubric(item, config.get("rubrics"))

    # Кого берём в дайджест: понемногу с каждого источника
    digest_items = balance_by_source(news, max_items)
    digest_set = {id(item) for item in digest_items}

    # AI-пересказ делаем только для новостей, которые войдут в дайджест:
    # так работа занимает минуты, а не часы
    for i, item in enumerate(digest_items):
        print(f"  пересказ {i + 1}/{len(digest_items)}")
        item["short"] = ai_summary(item)
    for item in news:
        if id(item) not in digest_set:
            item["short"] = fallback_summary(item)

    digest_path = write_digest(digest_items + [e for e in items if e.get("error")], config)
    write_archive(items)
    print(f"Готово. Дайджест: {digest_path.name}")
    print(f"Архив: {ARCHIVE_PATH.name}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Остановлено вручную")
        sys.exit(1)