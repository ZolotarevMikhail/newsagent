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

import calendar
import csv
import html
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import feedparser
import requests
import yaml

# Все файлы проекта лежат рядом со скриптом
BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.yaml"
ARCHIVE_PATH = BASE / "архив.csv"

# Представляемся браузером: часть сайтов режет незнакомые программы
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Safari/537.36")

# Локальный Ollama (пересказ новостей нейросетью)
OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"
OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"

# Хранилище состояния AI: включён ли, модель, промпт
AI_STATE = {"enabled": False, "model": "", "prompt": ""}


def load_config():
    """Читает панель настроек config.yaml."""
    with open(CONFIG_PATH, encoding="utf-8") as config_file:
        return yaml.safe_load(config_file)


def fetch_feed(url, timeout=15):
    """Скачивает одну RSS-ленту и возвращает список записей."""
    headers = {"User-Agent": USER_AGENT}
    resp = requests.get(url, timeout=timeout, headers=headers)
    resp.raise_for_status()
    parsed = feedparser.parse(resp.content)
    return parsed.entries


def clean_text(raw_text):
    """Убирает HTML-теги и лишние пробелы из текста новости."""
    text = html.unescape(raw_text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def entry_published(entry):
    """Дата публикации записи из ленты (или None, если лента её не дала)."""
    for date_key in ("published_parsed", "updated_parsed"):
        if entry.get(date_key):
            parsed_time = entry[date_key]  # время в UTC без пояса
            return datetime.fromtimestamp(
                calendar.timegm(parsed_time), tz=timezone.utc
            )
    return None


def split_news_and_errors(items):
    """Делит общий список на две части: сами новости и записи о сбоях."""
    news = [item for item in items if not item.get("error")]
    errors = [item for item in items if item.get("error")]
    return news, errors


def settings_value(config, key, default):
    """Достаёт число из раздела settings (например, hours_back)."""
    return int(config.get("settings", {}).get(key, default))


def collect_items(config):
    """Собирает свежие новости со всех включённых источников."""
    hours = settings_value(config, "hours_back", 24)
    border = datetime.now(timezone.utc) - timedelta(hours=hours)
    items = []

    for src in config.get("sources", []):
        if not src.get("enabled", True):
            continue  # источник выключен в настройках
        source_name = src["name"]
        url = src["url"]
        rubric = src.get("rubric", "Прочее")
        try:
            entries = fetch_feed(url)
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
                continue  # новость старше заданного горизонта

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
    kept, dropped_count = [], 0
    for item in items:
        if item.get("error"):
            kept.append(item)
            continue
        title_lower = item["title"].lower()
        if any(word.lower() in title_lower for word in stop_words):
            dropped_count += 1
            continue
        kept.append(item)
    if dropped_count:
        print(f"  фильтр стоп-слов: отброшено {dropped_count}")
    return kept


def assign_rubric(item, rubrics):
    """Определяет рубрику по ключевым словам из настроек."""
    if item.get("error"):
        return "—"
    text = (item["title"] + " " + item["summary"]).lower()
    for rubric, keywords in (rubrics or {}).items():
        if any(word.lower() in text for word in keywords):
            return rubric
    # рубрика источника как запасной вариант
    return item.get("rubric_hint", "Прочее")


def init_ai(config):
    """Включает нейросеть, если она настроена в config.yaml и доступна."""
    ai_cfg = config.get("ai") or {}
    if not ai_cfg.get("enabled"):
        print("AI: выключен в настройках (ai.enabled: false)")
        return
    model = ai_cfg.get("model", "")
    try:
        response = requests.get(OLLAMA_TAGS_URL, timeout=5)
        available_models = [
            model_info["name"]
            for model_info in response.json().get("models", [])
        ]
    except Exception:
        print("AI: Ollama не запущен — работаю без пересказа")
        return
    model_found = any(
        name == model or name.startswith(model + ":")
        for name in available_models
    )
    if not model_found:
        print(f"AI: модель {model} не найдена в Ollama "
              "— работаю без пересказа")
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
            {"role": "user",
             "content": f"Заголовок: {item['title']}\n\n"
                        f"Текст: {item['summary'] or '(нет текста)'}"},
        ],
        "stream": False,
    }
    response = requests.post(OLLAMA_CHAT_URL, json=payload, timeout=180)
    response.raise_for_status()
    return response.json()["message"]["content"].strip()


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
    except Exception as error:
        title_preview = item["title"][:40]
        print(f"  ! AI не ответил для «{title_preview}…» "
              f"({error.__class__.__name__})")
        return fallback_summary(item)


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
    """Прописывает по рубрикам: заголовок рубрики и новости в ней."""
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


def write_digest(items, config):
    """Пишет дайджест в Markdown-файл."""
    date_slug = datetime.now().strftime("%Y-%m-%d")
    max_items = settings_value(config, "max_items", 15)

    real, errors = split_news_and_errors(items)
    real = real[:max_items]

    lines = build_digest_header(real, errors)
    build_digest_rubric_section(lines, real)

    if errors:
        lines.append("## Сбои источников")
        lines.append("")
        for err in errors:
            message_preview = err["message"][:80]
            lines.append(
                f"- **{err['source']}** "
                f"— не отвечает ({message_preview})"
            )
        lines.append("")

    if not real:
        lines.append("Значимых материалов за сутки не найдено.")
        lines.append("")

    path = BASE / f"дайджест-{date_slug}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_archive(items):
    """Дописывает все отобранные новости в таблицу-архив (CSV для Excel)."""
    archive_is_new = not ARCHIVE_PATH.exists()
    with open(ARCHIVE_PATH, "a", newline="",
              encoding="utf-8-sig") as archive_file:
        writer = csv.writer(archive_file, delimiter=";")
        if archive_is_new:
            writer.writerow(["Дата попадания", "Дата публикации",
                             "Рубрика", "Заголовок", "Краткое описание",
                             "Источник", "Ссылка"])
        for item in items:
            if item.get("error"):
                continue
            received_at = datetime.now().strftime("%d.%m.%Y %H:%M")
            writer.writerow([
                received_at,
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


def summarize_selected(digest_items, all_news):
    """Пересказывает дайджест нейросетью (кроме новостей-запасок).

    AI вызывается только для новостей, которые войдут в дайджест:
    так работа занимает минуты, а не часы. Остальным — запасной
    пересказ без нейросети.
    """
    selected_ids = {id(item) for item in digest_items}
    for number, item in enumerate(digest_items):
        print(f"  пересказ {number + 1}/{len(digest_items)}")
        item["short"] = ai_summary(item)
    for item in all_news:
        if id(item) not in selected_ids:
            item["short"] = fallback_summary(item)


def report_paths(digest_path):
    """Финальная сводка: куда записаны дайджест и архив."""
    print(f"Готово. Дайджест: {digest_path.name}")
    print(f"Архив: {ARCHIVE_PATH.name}")


def main():
    print("NewsAgent v0.1 — старт")
    config = load_config()
    print("Читаю настройки: ок")
    init_ai(config)

    print("Собираю новости:")
    collected = collect_items(config)
    news, _ = split_news_and_errors(collected)
    print(f"Собрано: {len(news)} новостей")

    filtered = dedup_items(collected)
    news, _ = split_news_and_errors(filtered)
    print(f"После дедупликации: {len(news)}")

    filtered = apply_stop_words(filtered, config.get("stop_words", []))
    news, _ = split_news_and_errors(filtered)

    max_items = settings_value(config, "max_items", 15)
    for item in news:
        item["rubric"] = assign_rubric(item, config.get("rubrics"))

    digest_items = balance_by_source(news, max_items)
    summarize_selected(digest_items, news)

    _, errors = split_news_and_errors(filtered)
    digest_path = write_digest(digest_items + errors, config)
    write_archive(filtered)
    report_paths(digest_path)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Остановлено вручную")
        sys.exit(1)
