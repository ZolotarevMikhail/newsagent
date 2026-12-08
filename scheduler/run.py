# -*- coding: utf-8 -*-
"""Автозапуск сборщика NewsAgent по расписанию (APScheduler)."""

from apscheduler.schedulers.blocking import BlockingScheduler


def start_schedule(pipeline, config):
    """Крутит полный прогон по cron-настройкам из config.yaml.

    pipeline передаётся снаружи (без импорта main — так циклы
    не заводятся); конфиг pipeline перечитывает в каждом прогоне,
    правки настроек подхватываются без перезапуска процесса.
    """
    schedule = (config.get("settings") or {}).get("schedule") or {}
    hour = int(schedule.get("hour", 8))
    minute = int(schedule.get("minute", 0))
    zone = schedule.get("timezone", "Europe/Moscow")
    scheduler = BlockingScheduler(timezone=zone)
    scheduler.add_job(pipeline, "cron", hour=hour, minute=minute)
    print(f"Расписание: ежедневно {hour:02d}:{minute:02d} ({zone}), "
          "Ctrl+C — остановить")
    scheduler.start()
