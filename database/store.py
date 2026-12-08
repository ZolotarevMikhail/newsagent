# -*- coding: utf-8 -*-
"""SQLite-слой NewsAgent: таблица items, дедупликация, архив CSV."""

import csv
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DB_PATH = BASE / "data" / "newsagent.db"
ARCHIVE_PATH = BASE / "архив.csv"

CREATE_ITEMS_SQL = """
    CREATE TABLE IF NOT EXISTS items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        url TEXT,
        source TEXT NOT NULL,
        description TEXT,
        created_at TEXT NOT NULL
    )
"""

ARCHIVE_HEADER = ["Дата попадания", "Дата публикации", "Рубрика",
                  "Заголовок", "Краткое описание", "Источник", "Ссылка"]


def get_connection():
    """Открывает базу; папка data создаётся при первом запуске."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(DB_PATH)


def url_key(url):
    """Нормализует ссылку: без ?#, фрагментов и хвостового слэша."""
    return re.sub(r"[?#].*$", "", url or "").rstrip("/")


def title_key(title):
    """Приводит заголовок к сравнимому виду: без знаков п-а, 60 знаков."""
    return re.sub(r"\W+", "", (title or "").lower())[:60]


def load_dedup_keys(connection):
    """Читает из базы ключи для проверки дублей: ссылки и title+source."""
    url_seen, title_seen = set(), set()
    rows = connection.execute("SELECT url, title, source FROM items")
    for url, title, source in rows:
        normalized = url_key(url)
        if normalized:
            url_seen.add(normalized)
        title_seen.add((title_key(title), source))
    return url_seen, title_seen


def save_items(items):
    """Пишет новости в таблицу items, отбрасывая дубли.

    Дублем считается: та же ссылка; та же пара title+source, что в базе;
    тот же заголовок внутри прогона — одна новость приходит в две ленты.
    Возвращает (сохранившиеся, число дублей).
    """
    saved, duplicate_count = [], 0
    fresh_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    connection = get_connection()
    try:
        connection.execute(CREATE_ITEMS_SQL)
        url_seen, title_seen = load_dedup_keys(connection)
        run_titles = set()
        for item in items:
            normalized_url = url_key(item.get("link", ""))
            normalized_title = title_key(item["title"])
            title_pair = (normalized_title, item["source"])
            if normalized_url and normalized_url in url_seen:
                duplicate_count += 1
                continue
            if title_pair in title_seen:
                duplicate_count += 1
                continue
            if normalized_title in run_titles:
                duplicate_count += 1
                continue
            connection.execute(
                "INSERT INTO items (title, url, source, description,"
                " created_at) VALUES (?, ?, ?, ?, ?)",
                (item["title"], item.get("link", ""), item["source"],
                 item.get("summary", ""), fresh_at),
            )
            url_seen.add(normalized_url)
            title_seen.add(title_pair)
            run_titles.add(normalized_title)
            saved.append(item)
        connection.commit()
    finally:
        connection.close()
    return saved, duplicate_count


def import_csv_if_empty(archive_path=ARCHIVE_PATH):
    """Переносит исторический CSV-архив в базу при первой инициализации.

    Без переноса дедуп «забывал» старые новости: повторный прогон
    складывал бы в базу то, что давно лежит в архиве.
    """
    archive = Path(archive_path)
    imported = 0
    connection = get_connection()
    try:
        connection.execute(CREATE_ITEMS_SQL)
        has_items = connection.execute(
            "SELECT COUNT(*) FROM items").fetchone()[0]
        if has_items or not archive.exists():
            connection.commit()
            return 0
        seen_urls, seen_titles = set(), set()
        with open(archive, encoding="utf-8-sig", newline="") as csv_file:
            for row in csv.reader(csv_file, delimiter=";"):
                if len(row) != 7 or row[6] == "Ссылка":
                    continue  # шапка или битая строка
                received, _, _, title, description, source, link = row
                normalized_url = url_key(link)
                title_pair = (title_key(title), source)
                if normalized_url and normalized_url in seen_urls:
                    continue
                if title_pair in seen_titles:
                    continue
                if normalized_url:
                    seen_urls.add(normalized_url)
                seen_titles.add(title_pair)
                connection.execute(
                    "INSERT INTO items (title, url, source, description,"
                    " created_at) VALUES (?, ?, ?, ?, ?)",
                    (title, normalized_url, source, description,
                     received or datetime.now(timezone.utc).isoformat(
                         timespec="seconds")))
                imported += 1
        connection.commit()
    finally:
        connection.close()
    return imported


def write_archive(items):
    """Дописывает в CSV-архив только новости, которых там ещё нет.

    Архив пополняется, а не переписывается (история за все месяцы);
    повторный прогон в один день не пухнет двойными строками.
    """
    existing = set()
    if ARCHIVE_PATH.exists():
        with open(ARCHIVE_PATH, encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f, delimiter=";"):
                if row and row[-1]:
                    existing.add(row[-1].strip())
    archive_is_new = not ARCHIVE_PATH.exists()
    with open(ARCHIVE_PATH, "a", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file, delimiter=";")
        if archive_is_new:
            writer.writerow(ARCHIVE_HEADER)
        for item in items:
            link_key = (item.get("link") or "").rstrip("/")
            if not link_key or link_key in existing:
                continue  # без ссылки и дубли не пишем
            existing.add(link_key)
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
