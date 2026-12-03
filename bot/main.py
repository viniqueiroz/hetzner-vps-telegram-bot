from __future__ import annotations

import logging
import sys

from telegram import BotCommand
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes

from bot.config import Config
from bot.handlers import BotHandlers
from bot.hetzner import HetznerClient
from bot.monitor import check_all_watches
from bot.storage import WatchStorage

logger = logging.getLogger(__name__)


def _setup_logging(level_name: str) -> None:
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        level=level,
        stream=sys.stdout,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def build_application(config: Config) -> Application:
    storage = WatchStorage(config.db_path)
    hetzner = HetznerClient(
        api_token=config.hetzner_api_token,
        base_url=config.hetzner_api_base_url,
    )
    handlers = BotHandlers(config=config, hetzner=hetzner, storage=storage)

    async def post_init(app: Application) -> None:
        await app.bot.set_my_commands(
            [
                BotCommand("watch", "Monitorar disponibilidade de uma VPS"),
                BotCommand("unwatch", "Remover monitoramento"),
                BotCommand("list", "Listar monitoramentos ativos"),
                BotCommand("status", "Consultar disponibilidade agora"),
                BotCommand("types", "Listar tipos de servidores"),
                BotCommand("locations", "Listar localizações Hetzner"),
                BotCommand("help", "Ajuda e instruções"),
            ]
        )
        logger.info(
            "Bot inicializado. Intervalo de verificação: %ds.",
            config.check_interval_seconds,
        )

    async def post_shutdown(app: Application) -> None:
        await hetzner.aclose()
        logger.info("Cliente Hetzner encerrado.")

    async def monitor_job(context: ContextTypes.DEFAULT_TYPE) -> None:
        async def send_alert(chat_id: int, text: str) -> None:
            await context.bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )

        sent = await check_all_watches(
            hetzner=hetzner,
            storage=storage,
            send_message=send_alert,
            notify_on_unavailable=config.notify_on_unavailable,
        )
        if sent:
            logger.info("Ciclo de monitoramento concluído: %d alerta(s) enviado(s).", sent)

    app = (
        Application.builder()
        .token(config.telegram_bot_token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(CommandHandler(["start", "help"], handlers.cmd_start))
    app.add_handler(CommandHandler("locations", handlers.cmd_locations))
    app.add_handler(CommandHandler("types", handlers.cmd_types))
    app.add_handler(CommandHandler("status", handlers.cmd_status))
    app.add_handler(CommandHandler("watch", handlers.cmd_watch))
    app.add_handler(CommandHandler("unwatch", handlers.cmd_unwatch))
    app.add_handler(CommandHandler("list", handlers.cmd_list))

    assert app.job_queue is not None, "JobQueue requer python-telegram-bot[job-queue]"
    app.job_queue.run_repeating(
        monitor_job,
        interval=config.check_interval_seconds,
        first=5,
        name="hetzner_availability_monitor",
    )

    return app


def main() -> None:
    config = Config.from_env()
    _setup_logging(config.log_level)
    app = build_application(config)
    logger.info("Iniciando polling do Telegram...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
