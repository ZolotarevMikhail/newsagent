# -*- coding: utf-8 -*-
"""Пересказ новостей: локальный Ollama и запасной пересказ без него."""

import re
import time

import requests

OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"
OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"

# Хранилище состояния AI: включён ли, модель, промпт
AI_STATE = {"enabled": False, "model": "", "prompt": ""}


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
        for name in available_models)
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
    # 90 с на пересказ одного текста: раньше 180 с по 15 новостям
    # могли держать прогон до 45 минут при подвисшей модели,
    # а расписание делает прогоны по времени.
    response = requests.post(OLLAMA_CHAT_URL, json=payload, timeout=90)
    response.raise_for_status()
    return response.json()["message"]["content"].strip()


def fallback_summary(item):
    """Запасной пересказ без AI: первые 1–2 предложения описания."""
    sentences = re.split(r"(?<=[.!?])\s+", item["summary"])
    return " ".join(sentences[:2]) if sentences else item["summary"]


def ai_summary(item):
    """Краткий пересказ новости: нейросеть, а при сбое — запасной."""
    if not AI_STATE["enabled"]:
        return fallback_summary(item)
    started = time.monotonic()
    try:
        summary = call_ollama(item)
        AI_STATE["ai_seconds"] = AI_STATE.get("ai_seconds", 0) + \
            (time.monotonic() - started)
        AI_STATE["ai_calls"] = AI_STATE.get("ai_calls", 0) + 1
        return summary or fallback_summary(item)
    except Exception as error:
        print(f"  ! AI не ответил для «{item['title'][:40]}…» "
              f"({error.__class__.__name__})")
        return fallback_summary(item)


def summarize_selected(digest_items, all_news):
    """Пересказывает нейросетью только то, что войдёт в дайджест.

    Так работа занимает минуты, а не часы; остальным новостям —
    запасной пересказ без нейросети (для CSV-архива).
    """
    for number, item in enumerate(digest_items):
        print(f"  пересказ {number + 1}/{len(digest_items)}")
        item["short"] = ai_summary(item)
    selected_ids = {id(item) for item in digest_items}
    for item in all_news:
        if id(item) not in selected_ids:
            item["short"] = fallback_summary(item)
