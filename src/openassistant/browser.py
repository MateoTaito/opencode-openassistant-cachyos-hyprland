"""One disposable Firefox per turn. The model never provides JavaScript or selectors."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import secrets
import socket
from contextlib import suppress
from urllib.parse import urlsplit

import chess
from playwright.async_api import Error, async_playwright

from .memory import SECRET

BOT_URL = "https://www.chess.com/play/computer"
BOARD = "wc-chess-board"
FIELDS = {
    "open": {"url"},
    "inspect": set(),
    "click": {"index"},
    "fill": {"index", "text"},
    "wait": {"text"},
    "verify": {"text"},
    "bot": set(),
}


class BrowserError(Exception):
    """Safe to display and to return to the model."""


def validate_url(url):
    if (
        not isinstance(url, str)
        or len(url) > 500
        or re.search(r"[\s\\\x00-\x1f]", url)
        or SECRET.search(url)
    ):
        raise BrowserError("Dirección no permitida")
    try:
        u = urlsplit(url)
    except ValueError:
        raise BrowserError("Dirección inválida") from None
    if (
        u.scheme != "https"
        or u.hostname != u.netloc
        or not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,}", u.netloc)
        or u.netloc.endswith((".local", ".internal", ".localhost", ".chess.com"))
        or u.netloc == "chess.com"
    ):
        raise BrowserError("Usa una página HTTPS pública. Chess.com solo admite la operación bot.")
    return u.netloc


async def public_host(host):
    try:
        rows = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return bool(rows) and all(ipaddress.ip_address(row[4][0]).is_global for row in rows)


def validate_command(obj):
    action = obj.get("action")
    if (
        obj.get("oa") != "browser"
        or not isinstance(action, str)
        or action not in FIELDS
        or set(obj) != {"oa", "action"} | FIELDS[action]
    ):
        raise BrowserError("Operación o parámetros de navegador inválidos")
    if "url" in obj:
        validate_url(obj["url"])
    if "index" in obj and (type(obj["index"]) is not int or not 0 <= obj["index"] < 40):
        raise BrowserError("Índice inválido")
    if "text" in obj:
        text = obj["text"]
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > 300
            or SECRET.search(text)
            or not text.isprintable()
        ):
            raise BrowserError("Texto sensible o inválido")
    return action


class Browser:
    def __init__(self, confirm, progress, *, headless=False):
        self.confirm = confirm
        self.progress = progress
        self.headless = headless
        self.driver = self.browser = self.page = None
        self.host = ""
        self.controls = []
        self.game = None
        self.game_scope = ""

    async def close(self):
        try:
            if self.browser:
                with suppress(Error, TimeoutError):
                    await asyncio.wait_for(self.browser.close(), 4)
        finally:
            if self.driver:
                with suppress(Error, TimeoutError):
                    await asyncio.wait_for(self.driver.stop(), 3)
            self.browser = self.page = self.driver = self.game = None
            self.host = self.game_scope = ""
            self.controls.clear()

    async def _route(self, route):
        req = route.request
        u = urlsplit(req.url)
        if (
            u.scheme != "https"
            or u.hostname != u.netloc
            or not u.hostname
            or not await public_host(u.hostname)
        ):
            return await route.abort()
        if req.is_navigation_request() and (
            req.frame != self.page.main_frame
            or u.netloc != self.host
            or (self.host == "www.chess.com" and req.url != BOT_URL)
        ):
            return await route.abort()
        await route.continue_()

    async def _open(self, url, host):
        await self.close()
        self.host = host
        self.driver = await async_playwright().start()
        self.browser = await self.driver.firefox.launch(headless=self.headless, timeout=20000)
        context = await self.browser.new_context(
            accept_downloads=False, service_workers="block", locale="en-US"
        )
        self.page = await context.new_page()
        self.page.set_default_timeout(6000)
        await context.route("**/*", self._route)
        context.on("page", lambda page: asyncio.create_task(page.close()))
        await self.page.goto(url, wait_until="domcontentloaded", timeout=25000)
        self._check()

    def _check(self):
        if not self.page or self.page.is_closed():
            raise BrowserError("No hay una página abierta")
        u = urlsplit(self.page.url)
        if u.scheme != "https" or u.netloc != self.host:
            raise BrowserError("La página cambió de origen")
        if self.host == "www.chess.com" and self.page.url != BOT_URL:
            raise BrowserError("Se abandonó la página de bots")

    async def _allow(self, question, detail, capability=None):
        if not await self.confirm(question, detail, capability):
            raise asyncio.CancelledError

    async def run(self, obj):
        action = validate_command(obj)
        try:
            if action == "bot":
                return await self._bot()
            if action == "open":
                url = obj["url"]
                if not urlsplit(url).path:
                    url = urlsplit(url)._replace(path="/").geturl()
                host = validate_url(url)
                await self._allow("Abrir e inspeccionar en Firefox temporal", url, "inspect:" + url)
                await self._open(url, host)
                if self.page.url != url:
                    raise BrowserError("La página redirigió a otra dirección; solicita inspección")
                return await self._inspect()
            self._check()
            url = self.page.url
            if self.host == "www.chess.com":
                raise BrowserError("Usa exclusivamente la operación bot en Chess.com")
            validate_url(url)
            if action in ("inspect", "wait", "verify"):
                await self._allow("Consultar esta página en Firefox temporal", url, "inspect:" + url)
                if self.page.url != url:
                    raise BrowserError("La página cambió durante la autorización")
                if action == "inspect":
                    return await self._inspect()
                match = self.page.get_by_text(obj["text"], exact=True).first
                if action == "wait":
                    await match.wait_for(state="visible", timeout=10000)
                if not await match.is_visible() or self.page.url != url:
                    raise BrowserError("El texto solicitado no está visible")
                return "Texto visible verificado: " + obj["text"]
            index = obj["index"]
            if index >= len(self.controls):
                raise BrowserError("Inspecciona de nuevo los controles de la página")
            original, handle, label = self.controls[index]
            if original != url:
                raise BrowserError("La página cambió; vuelve a inspeccionarla")
            detail = f"{url}\n{label}"
            if action == "fill":
                detail += "\nTexto: " + obj["text"]
            await self._allow("Pulsar el control" if action == "click" else "Rellenar el campo", detail)
            self.controls.clear()
            if await self._label(handle) != label or self.page.url != url:
                raise BrowserError("El destino cambió durante la autorización")
            if action == "click":
                await handle.click()
            else:
                await handle.fill(obj["text"])
                if await handle.input_value() != obj["text"]:
                    raise BrowserError("No se pudo verificar el texto")
            self._check()
            return "Acción enviada. Inspecciona o verifica el efecto."
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                raise BrowserError("Falta Firefox de Playwright") from None
            raise BrowserError("Firefox no pudo verificar la operación o el elemento a tiempo") from None

    async def _label(self, handle):
        label = await handle.evaluate("""e => {
          if (!e.isConnected || e.matches('input:not([type=text],[type=search],[type=url],[type=email],:not([type]))')) return '';
          if (e.autocomplete && /password|one-time-code|cc-|webauthn/.test(e.autocomplete)) return '';
          return [e.tagName, e.type, e.getAttribute('aria-label'), e.placeholder,
            e.innerText, e.href, e.name, e.getAttribute('formaction'), e.form?.action].filter(Boolean).join(' ');
        }""")
        if not label or len(label) > 400 or SECRET.search(label):
            return ""
        return " ".join(label.split())

    async def _inspect(self):
        url = self.page.url
        self.controls.clear()
        handles = await self.page.locator(
            "a[href],button,input,textarea,[role=button]"
        ).element_handles()
        for handle in handles[:120]:
            if len(self.controls) >= 40:
                break
            if await handle.is_visible() and (label := await self._label(handle)):
                self.controls.append((url, handle, label))
        text = await self.page.locator("body").inner_text()
        if self.page.url != url:
            raise BrowserError("La página cambió durante la inspección")
        return {
            "página": self.host,
            "texto": "[privado]" if SECRET.search(text) else text[:1400],
            "controles": [f"{i}: {row[2][:130]}" for i, row in enumerate(self.controls)],
        }

    async def _guest_board(self):
        self._check()
        if (
            self.page.url != BOT_URL
            or not await self.page.locator(".player-row-component:not(.player-row-top)")
            .get_by_text("Guest", exact=True)
            .is_visible()
        ):
            raise BrowserError("No se pudo confirmar el jugador invitado en la página de bots")
        if not await self.page.locator(".bot-speech-avatar-and-wrapper-bot").count():
            raise BrowserError("No se pudo confirmar al bot como rival")
        if await self.page.locator(f"{BOARD}.flipped").count():
            raise BrowserError("Se requiere el tablero con blancas abajo")

    async def _bot(self):
        if self.game is None:
            scope = "bot:" + secrets.token_hex(16)
            await self._allow(
                "Abrir Firefox temporal e iniciar una partida contra el bot predeterminado",
                BOT_URL
                + "\nInvitado, blancas. Durante esta tarea permite todas las jugadas de esta partida.",
                scope,
            )
            await self._open(BOT_URL, "www.chess.com")
            await self.page.get_by_role("button", name="Start", exact=True).first.click(timeout=15000)
            play = self.page.locator("button.bot-selection-cta-button-button:visible").get_by_text(
                "Play", exact=True
            )
            await self.page.locator(".selected-bot-introduction-component").wait_for()
            await self._guest_board()
            await play.click()
            await play.wait_for(state="hidden")
            await self.page.locator(".game-controls-controller-component").wait_for(state="attached")
            self.game_scope = scope
            self.game = chess.Board()
        board = self.game
        # Bounded by the turn's action/time limits, including pauses for permissions.
        for _ in range(160):
            self._check()
            if board.is_game_over() or board.is_repetition(3) or board.is_fifty_moves():
                await self._sync_board(board, opponent=False)
                return f"Partida contra el bot finalizada: {board.result(claim_draw=True)} ({board.ply()} medias jugadas)."
            if board.turn == chess.BLACK:
                await self._sync_board(board, opponent=True)
                continue
            await self._guest_board()
            await self._sync_board(board, opponent=False)
            move = choose_move(board)
            await self._allow(
                "Jugar contra el bot en Firefox temporal",
                f"{BOT_URL}\nJugada: {board.san(move)}. Permiso temporal: solo esta partida.",
                self.game_scope,
            )
            self.progress("bot_move", "Jugada " + board.san(move))
            await self._sync_board(board, opponent=False)
            for square in [move.from_square, move.to_square]:
                await self._guest_board()
                rect = await self.page.locator(BOARD).bounding_box()
                if not rect:
                    raise BrowserError("Tablero no visible")
                x = (chess.square_file(square) + 0.5) / 8
                y = (7.5 - chess.square_rank(square)) / 8
                await self.page.locator(BOARD).click(
                    position={"x": x * rect["width"], "y": y * rect["height"]}
                )
            if move.promotion:
                queen = self.page.locator(f"{BOARD} .promotion-piece.wq")
                with suppress(Error):
                    await queen.wait_for(timeout=1000)
                if await queen.is_visible():
                    await self._guest_board()
                    await queen.click()
            board.push(move)
            await self._sync_board(board, opponent=False, allow_reply=True)
            self.progress("bot_verified", "Tablero verificado · " + str(board.ply()) + " medias jugadas")
        raise BrowserError("Límite de jugadas de esta etapa")

    async def _sync_board(self, board, opponent, allow_reply=False):
        for _ in range(100):
            self._check()
            classes = await self.page.locator(BOARD).evaluate("""e => {
              if (e.classList.contains('flipped')) throw Error('orientation');
              return Array.from(e.querySelectorAll('.piece'), p => p.className)
            }""")
            placement = decode_board(classes)
            if placement == board.board_fen() and not opponent:
                return
            if placement and (opponent or allow_reply) and accept_reply(board, placement):
                return
            await asyncio.sleep(0.15)
        raise BrowserError("El tablero no confirmó la posición o la jugada del bot")


def decode_board(classes):
    position = chess.Board.empty()
    for cls in classes:
        sq = re.search(r"\bsquare-([1-8])([1-8])\b", cls)
        piece = re.search(r"\b([wb])([pnbrqk])\b", cls)
        if not sq or not piece:
            return None
        square = chess.square(int(sq[1]) - 1, int(sq[2]) - 1)
        if position.piece_at(square):
            return None
        symbol = piece[2].upper() if piece[1] == "w" else piece[2]
        position.set_piece_at(square, chess.Piece.from_symbol(symbol))
    return position.board_fen()


def accept_reply(board, placement):
    if board.turn != chess.BLACK:
        return False
    for move in list(board.legal_moves):
        board.push(move)
        if board.board_fen() == placement:
            return True
        board.pop()
    return False


def choose_move(board):
    """Small deterministic player for the isolated guest vs computer board."""
    values = (0, 100, 320, 330, 500, 900, 0)

    def score(move):
        board.push(move)
        try:
            if board.is_checkmate():
                return 100000
            material = sum(
                values[p.piece_type] * (1 if p.color else -1) for p in board.piece_map().values()
            )
            threat = max(
                (values[board.piece_type_at(m.to_square) or 0] for m in board.legal_moves), default=0
            )
            return (
                material
                - threat
                + 15 * board.is_check()
                - 50 * board.is_repetition(2)
                - chess.square_distance(move.to_square, chess.E4)
            )
        finally:
            board.pop()

    return max((m for m in board.legal_moves if m.promotion in (None, chess.QUEEN)), key=score)
