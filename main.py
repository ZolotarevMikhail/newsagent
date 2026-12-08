# -*- coding: utf-8 -*-
"""NewsAgent v1.0 — точка входа.

python main.py             — один полный прогон
python main.py --schedule  — крутиться по расписанию (settings.schedule)
"""

import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

from ai.summarize import AI_STATE, init_ai, summarize_selected
from bot.digest import balance_by_source, write_digest
from bot.telegram import send_digest
from collectors.rss import (apply_stop_words, assign_rubric, collect_items,
                            split_news_and_errors)
from database.store import (ARCHIVE_PATH, import_csv_if_empty, save_items,
                            write_archive)
from scheduler.run import start_schedule

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.yaml"


def load_config():
    """Читает панель настроек config.yaml."""
    with open(CONFIG_PATH, encoding="utf-8") as config_file:
        return yaml.safe_load(config_file)


def settings_value(config, key, default):
    """Достаёт число из раздела settings (например, hours_back)."""
    return int(config.get("settings", {}).get(key, default))


def run_pipeline():
    """Один полный прогон: сбор → база → пересказ → дайджест → Telegram.

    Используется и вручную, и планировщиком — конфиг перечитывается
    в каждом прогоне, правки настроек подхватываются без рестарта.
    """
    config = load_config()
    print("Читаю настройки: ок")

    imported = import_csv_if_empty()
    if imported:
        print(f"Исторический CSV перенесён в базу: {imported} записей")

    init_ai(config)
    collected = collect_items(config)
    filtered, dropped_by_words = apply_stop_words(
        collected, config.get("stop_words", []))
    if dropped_by_words:
        print(f"  фильтр стоп-слов: отброшено {dropped_by_words}")
    news, errors = split_news_and_errors(filtered)
    print(f"Свежих новостей после фильтров: {len(news)}")

    max_items = settings_value(config, "max_items", 15)
    for item in news:
        item["rubric"] = assign_rubric(item, config.get("rubrics"))
    digest_items = balance_by_source(news, max_items)
    summarize_selected(digest_items, news)
    if AI_STATE.get("ai_calls"):
        per_call = AI_STATE["ai_seconds"] / AI_STATE["ai_calls"]
        print(f"AI: {AI_STATE['ai_calls']} пересказов, "
              f"посредине {per_call:.1f} с на один")

    saved, duplicate_count = save_items(news)
    print(f"В базу: {len(saved)}, дублей отброшено: {duplicate_count}")
    write_archive(saved)

    digest_path, digest_text = write_digest(digest_items + errors, max_items)
    sent, telegram_message = send_digest(digest_text)
    print(f"Telegram: {sent} — {telegram_message}")

    print(f"Готово. Дайджест: {digest_path.name}")
    print(f"Архив: {ARCHIVE_PATH.name}")


def main(arguments):
    """Разбирает режим запуска: один прогон или расписание."""
    load_dotenv()
    print("NewsAgent v1.0 — старт")
    if "--schedule" in arguments:
        config = load_config()
        start_schedule(run_pipeline, config)
        return 0
    run_pipeline()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print("Остановлено вручную")
        sys.exit(1)
