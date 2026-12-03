from __future__ import annotations

import html
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable, Literal

from bot.hetzner import HetznerAPIError, HetznerClient, ServerTypeInfo
from bot.storage import Watch, WatchStorage

logger = logging.getLogger(__name__)

SendMessageFn = Callable[[int, str], Awaitable[None]]


@dataclass(frozen=True)
class WatchTransition:
    kind: Literal["available", "unavailable"]
    locations: tuple[str, ...]


def get_matching_available_locations(
    watch: Watch,
    server_type_info: ServerTypeInfo,
) -> list[str]:
    if watch.location == "any":
        return server_type_info.available_locations
    if server_type_info.is_available_in(watch.location):
        return [watch.location]
    return []


def evaluate_watch_transition(
    watch: Watch,
    current_available: list[str],
    notify_on_unavailable: bool = False,
) -> WatchTransition | None:
    prev = set(watch.last_available_locations or ())
    curr = set(current_available)

    newly_available = sorted(curr - prev)
    if newly_available:
        return WatchTransition(kind="available", locations=tuple(newly_available))

    if notify_on_unavailable and prev and not curr:
        return WatchTransition(kind="unavailable", locations=tuple(sorted(prev)))

    return None


def format_notification_message(
    watch: Watch,
    server_type: ServerTypeInfo,
    transition: WatchTransition,
) -> str:
    st_name = html.escape(server_type.name.upper())
    specs = html.escape(server_type.format_specs())

    if transition.kind == "available":
        loc_lines: list[str] = []
        for loc_code in transition.locations:
            loc_info = server_type.locations.get(loc_code)
            price = ""
            if loc_info and loc_info.price_monthly_gross:
                price = f" (€{html.escape(loc_info.price_monthly_gross)}/mês)"
            loc_lines.append(f"• <code>{html.escape(loc_code)}</code>{price}")

        locs_block = "\n".join(loc_lines)
        return (
            f"🟢 <b>VPS Hetzner disponível!</b>\n\n"
            f"<b>Servidor:</b> <code>{st_name}</code>\n"
            f"<b>Specs:</b> {specs}\n"
            f"<b>Localizações disponíveis:</b>\n{locs_block}\n\n"
            f'👉 <a href="https://console.hetzner.cloud/">Abrir Hetzner Cloud Console</a>'
        )

    locs_text = ", ".join(f"<code>{html.escape(loc)}</code>" for loc in transition.locations)
    return (
        f"🔴 <b>VPS Hetzner indisponível novamente</b>\n\n"
        f"<b>Servidor:</b> <code>{st_name}</code>\n"
        f"<b>Localizações:</b> {locs_text}\n"
        f"Continuo monitorando e aviso assim que voltar ao estoque."
    )


async def check_all_watches(
    hetzner: HetznerClient,
    storage: WatchStorage,
    send_message: SendMessageFn,
    notify_on_unavailable: bool = False,
) -> int:
    """Check all active watches once and send notifications on transitions.

    Returns the number of notifications sent.
    """
    watches = storage.list_watches()
    if not watches:
        logger.debug("Nenhum monitoramento ativo; pulando consulta à API Hetzner.")
        return 0

    try:
        server_types = await hetzner.list_server_types()
    except HetznerAPIError as exc:
        logger.warning("Falha ao consultar API da Hetzner: %s", exc)
        return 0

    notifications_sent = 0

    for watch in watches:
        st_info = server_types.get(watch.server_type)
        if st_info is None:
            logger.warning(
                "Tipo de servidor '%s' (watch #%d) não encontrado na API Hetzner.",
                watch.server_type,
                watch.id,
            )
            continue

        current_available = get_matching_available_locations(watch, st_info)
        transition = evaluate_watch_transition(
            watch=watch,
            current_available=current_available,
            notify_on_unavailable=notify_on_unavailable,
        )

        notified = False
        if transition is not None:
            text = format_notification_message(watch, st_info, transition)
            try:
                await send_message(watch.chat_id, text)
                notified = True
                notifications_sent += 1
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Erro ao enviar alerta para chat %d (watch #%d): %s",
                    watch.chat_id,
                    watch.id,
                    exc,
                )

        storage.update_check_state(
            watch_id=watch.id,
            available_locations=current_available,
            notified=notified,
        )

    return notifications_sent
