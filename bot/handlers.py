from __future__ import annotations

import html
import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from bot.config import Config
from bot.hetzner import HetznerAPIError, HetznerClient, ServerTypeInfo
from bot.storage import WatchStorage

logger = logging.getLogger(__name__)

HELP_TEXT = """<b>🤖 Hetzner VPS Monitor Bot</b>

Monitora a disponibilidade de servidores VPS na API oficial da Hetzner Cloud e avisa quando houver estoque.

<b>Comandos disponíveis:</b>
• /watch <code>&lt;tipo&gt; [local]</code> — Monitora um servidor (ex: <code>/watch cax11 fsn1</code> ou <code>/watch cpx21</code> para qualquer local)
• /unwatch <code>&lt;tipo|id&gt; [local]</code> — Remove um monitoramento (ex: <code>/unwatch cax11 fsn1</code> ou <code>/unwatch 1</code>)
• /list — Lista seus monitoramentos ativos
• /status <code>&lt;tipo&gt; [local]</code> — Consulta a disponibilidade em tempo real
• /types <code>[filtro]</code> — Lista tipos de VPS da Hetzner (ex: <code>/types cax</code>)
• /locations — Lista as localizações/datacenters disponíveis
• /help — Mostra esta mensagem"""


class BotHandlers:
    def __init__(
        self,
        config: Config,
        hetzner: HetznerClient,
        storage: WatchStorage,
    ) -> None:
        self._config = config
        self._hetzner = hetzner
        self._storage = storage

    async def _is_authorized(self, update: Update) -> bool:
        chat = update.effective_chat
        if chat is None:
            return False
        if not self._config.allowed_chat_ids:
            return True
        if chat.id in self._config.allowed_chat_ids:
            return True
        if update.effective_message:
            await update.effective_message.reply_text(
                "⛔ Acesso não autorizado para este chat."
            )
        logger.warning("Tentativa de acesso bloqueada do chat_id=%d", chat.id)
        return False

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._is_authorized(update) or not update.effective_message:
            return
        await update.effective_message.reply_text(HELP_TEXT, parse_mode=ParseMode.HTML)

    async def cmd_locations(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._is_authorized(update) or not update.effective_message:
            return
        try:
            locations = await self._hetzner.list_locations()
        except HetznerAPIError as exc:
            await update.effective_message.reply_text(f"❌ {exc}")
            return

        if not locations:
            await update.effective_message.reply_text("Nenhuma localização encontrada.")
            return

        lines = ["<b>🌍 Localizações Hetzner Cloud:</b>\n"]
        for loc in sorted(locations.values(), key=lambda x: x.name):
            lines.append(
                f"• <code>{html.escape(loc.name)}</code> — "
                f"{html.escape(loc.city)}, {html.escape(loc.country)} "
                f"<i>({html.escape(loc.network_zone)})</i>"
            )
        await update.effective_message.reply_text(
            "\n".join(lines),
            parse_mode=ParseMode.HTML,
        )

    async def cmd_types(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._is_authorized(update) or not update.effective_message:
            return
        query = context.args[0].strip().lower() if context.args else ""

        try:
            server_types = await self._hetzner.list_server_types()
        except HetznerAPIError as exc:
            await update.effective_message.reply_text(f"❌ {exc}")
            return

        filtered = [
            st
            for st in sorted(server_types.values(), key=lambda x: (x.architecture, x.cores, x.memory_gb, x.name))
            if not query or query in st.name or query in st.architecture.lower()
        ]

        if not filtered:
            await update.effective_message.reply_text(
                f"Nenhum tipo encontrado para o filtro <code>{html.escape(query)}</code>.",
                parse_mode=ParseMode.HTML,
            )
            return

        header = (
            f"<b>🖥️ Tipos de VPS Hetzner (filtro: {html.escape(query)}):</b>\n"
            if query
            else "<b>🖥️ Tipos de VPS Hetzner:</b>\n"
        )
        lines = [header]
        for st in filtered:
            avail = st.available_locations
            icon = "🟢" if avail else "🔴"
            avail_text = ", ".join(avail) if avail else "sem estoque"
            lines.append(
                f"{icon} <code>{html.escape(st.name)}</code> — "
                f"{html.escape(st.format_specs())}\n"
                f"    <i>Locais: {html.escape(avail_text)}</i>"
            )

        # Telegram limit is 4096 chars per message
        message = ""
        for line in lines:
            candidate = f"{message}\n{line}" if message else line
            if len(candidate) > 3900:
                await update.effective_message.reply_text(message, parse_mode=ParseMode.HTML)
                message = line
            else:
                message = candidate
        if message:
            await update.effective_message.reply_text(message, parse_mode=ParseMode.HTML)

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._is_authorized(update) or not update.effective_message:
            return
        if not context.args:
            await update.effective_message.reply_text(
                "Uso: /status <code>&lt;tipo&gt; [local]</code>\nExemplo: <code>/status cax11 fsn1</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        st_name = context.args[0].strip().lower()
        loc_filter = context.args[1].strip().lower() if len(context.args) > 1 else None

        try:
            server_types = await self._hetzner.list_server_types()
        except HetznerAPIError as exc:
            await update.effective_message.reply_text(f"❌ {exc}")
            return

        st = server_types.get(st_name)
        if st is None:
            await update.effective_message.reply_text(
                f"❌ Tipo <code>{html.escape(st_name)}</code> não encontrado. Use /types para ver a lista.",
                parse_mode=ParseMode.HTML,
            )
            return

        await update.effective_message.reply_text(
            self._format_status_block(st, loc_filter),
            parse_mode=ParseMode.HTML,
        )

    @staticmethod
    def _format_status_block(st: ServerTypeInfo, loc_filter: str | None = None) -> str:
        lines = [
            f"<b>📊 Status de <code>{html.escape(st.name.upper())}</code></b>",
            f"<i>{html.escape(st.format_specs())}</i>\n",
        ]

        locations_to_show = (
            [st.locations[loc_filter]]
            if loc_filter and loc_filter in st.locations
            else [st.locations[k] for k in sorted(st.locations)]
        )

        if loc_filter and loc_filter not in st.locations:
            lines.append(
                f"⚠️ Localização <code>{html.escape(loc_filter)}</code> não oferece este plano."
            )
            return "\n".join(lines)

        for loc in locations_to_show:
            if loc.available:
                status = "🟢 Disponível"
            elif loc.deprecated:
                status = "⚠️ Descontinuado / Indisponível"
            else:
                status = "🔴 Sem estoque"

            price = f" · €{html.escape(loc.price_monthly_gross)}/mês" if loc.price_monthly_gross else ""
            lines.append(f"• <code>{html.escape(loc.location)}</code>: {status}{price}")

        return "\n".join(lines)

    async def cmd_watch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._is_authorized(update) or not update.effective_message or not update.effective_chat:
            return
        if not context.args:
            await update.effective_message.reply_text(
                "Uso: /watch <code>&lt;tipo&gt; [local]</code>\n"
                "Exemplos:\n"
                "• <code>/watch cax11 fsn1</code>\n"
                "• <code>/watch cpx21</code> (qualquer localização)",
                parse_mode=ParseMode.HTML,
            )
            return

        st_name = context.args[0].strip().lower()
        location = context.args[1].strip().lower() if len(context.args) > 1 else "any"

        try:
            server_types = await self._hetzner.list_server_types()
            valid_locations = await self._hetzner.list_locations() if location != "any" else {}
        except HetznerAPIError as exc:
            await update.effective_message.reply_text(f"❌ {exc}")
            return

        st = server_types.get(st_name)
        if st is None:
            await update.effective_message.reply_text(
                f"❌ Tipo <code>{html.escape(st_name)}</code> não encontrado. Use /types para ver opções.",
                parse_mode=ParseMode.HTML,
            )
            return

        if location != "any" and location not in valid_locations and location not in st.locations:
            await update.effective_message.reply_text(
                f"❌ Localização <code>{html.escape(location)}</code> inválida. Use /locations para ver opções.",
                parse_mode=ParseMode.HTML,
            )
            return

        current_available = (
            st.available_locations
            if location == "any"
            else ([location] if st.is_available_in(location) else [])
        )

        watch, created = self._storage.add_watch(
            chat_id=update.effective_chat.id,
            server_type=st_name,
            location=location,
            initial_available_locations=current_available,
        )

        loc_label = "qualquer localização" if location == "any" else f"<code>{html.escape(location)}</code>"
        if not created:
            await update.effective_message.reply_text(
                f"ℹ️ Você já está monitorando <code>{html.escape(st_name.upper())}</code> em {loc_label} (ID #{watch.id}).",
                parse_mode=ParseMode.HTML,
            )
            return

        if current_available:
            avail_text = ", ".join(f"<code>{html.escape(l)}</code>" for l in current_available)
            await update.effective_message.reply_text(
                f"✅ Monitoramento <b>#{watch.id}</b> criado para <code>{html.escape(st_name.upper())}</code> ({loc_label}).\n\n"
                f"⚡ <b>Atenção:</b> ele já está disponível agora em: {avail_text}!\n"
                f'👉 <a href="https://console.hetzner.cloud/">Abrir Hetzner Cloud Console</a>',
                parse_mode=ParseMode.HTML,
            )
        else:
            await update.effective_message.reply_text(
                f"✅ Monitoramento <b>#{watch.id}</b> criado!\n"
                f"• <b>Servidor:</b> <code>{html.escape(st_name.upper())}</code> ({html.escape(st.format_specs())})\n"
                f"• <b>Local:</b> {loc_label}\n"
                f"• <b>Status atual:</b> 🔴 Sem estoque\n\n"
                f"Vou verificar a cada {self._config.check_interval_seconds}s e te aviso assim que ficar disponível.",
                parse_mode=ParseMode.HTML,
            )

    async def cmd_unwatch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._is_authorized(update) or not update.effective_message or not update.effective_chat:
            return
        if not context.args:
            await update.effective_message.reply_text(
                "Uso: /unwatch <code>&lt;id&gt;</code> ou /unwatch <code>&lt;tipo&gt; [local]</code>",
                parse_mode=ParseMode.HTML,
            )
            return

        chat_id = update.effective_chat.id
        first = context.args[0].strip().lower()

        if first.isdigit() and len(context.args) == 1:
            removed = self._storage.remove_watch_by_id(chat_id, int(first))
            if removed:
                await update.effective_message.reply_text(f"🗑️ Monitoramento #{first} removido.")
            else:
                await update.effective_message.reply_text(f"❌ Monitoramento #{first} não encontrado.")
            return

        location = context.args[1].strip().lower() if len(context.args) > 1 else "any"
        removed = self._storage.remove_watch(chat_id, first, location)
        if removed:
            loc_label = "qualquer localização" if location == "any" else location
            await update.effective_message.reply_text(
                f"🗑️ Monitoramento de <code>{html.escape(first.upper())}</code> ({html.escape(loc_label)}) removido.",
                parse_mode=ParseMode.HTML,
            )
        else:
            await update.effective_message.reply_text(
                "❌ Monitoramento não encontrado. Use /list para ver os IDs ativos."
            )

    async def cmd_list(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._is_authorized(update) or not update.effective_message or not update.effective_chat:
            return
        watches = self._storage.list_watches(chat_id=update.effective_chat.id)
        if not watches:
            await update.effective_message.reply_text(
                "Você não tem monitoramentos ativos.\nUse <code>/watch cax11 fsn1</code> para começar.",
                parse_mode=ParseMode.HTML,
            )
            return

        lines = ["<b>📋 Seus monitoramentos ativos:</b>\n"]
        for watch in watches:
            loc_label = "qualquer local" if watch.location == "any" else watch.location
            if watch.last_available_locations is None:
                status = "⏳ aguardando verificação"
            elif watch.last_available_locations:
                locs = ", ".join(watch.last_available_locations)
                status = f"🟢 disponível ({locs})"
            else:
                status = "🔴 sem estoque"

            lines.append(
                f"• <b>#{watch.id}</b> — <code>{html.escape(watch.server_type.upper())}</code> "
                f"({html.escape(loc_label)}) → {html.escape(status)}"
            )

        lines.append("\nUse <code>/unwatch &lt;id&gt;</code> para remover.")
        await update.effective_message.reply_text(
            "\n".join(lines),
            parse_mode=ParseMode.HTML,
        )
