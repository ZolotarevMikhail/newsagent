# -*- coding: utf-8 -*-
"""Отправка дайджеста в Telegram."""

import os

import requests

API_TEMPLATE = "https://api.telegram.org/bot{token}/sendMessage"
CHUNK_LIMIT = 3900  # лимит Telegram 4096 с запасом


def send_digest(text):
    """Шлёт дайджест в Telegram частями по 3900 знаков.

    Возвращает (отправлено ли, пояснение): без настроенного .env
    прогон не падает, а честно сообщает, что Telegram выключен.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        return False, "нет TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID в .env"
    chunks = [text[start:start + CHUNK_LIMIT]
              for start in range(0, len(text), CHUNK_LIMIT)]
    for part in chunks:
        response = requests.post(
            API_TEMPLATE.format(token=token),
            json={"chat_id": chat_id, "text": part},
            timeout=15)
        response.raise_for_status()
    return True, f"отправлено {len(chunks)} сообщ."
