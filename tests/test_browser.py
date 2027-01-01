"""No connection to chess.com. Firefox receives only pages built in memory."""

import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

import chess

from openassistant.browser import (
    BOT_URL,
    Browser,
    BrowserError,
    accept_reply,
    choose_move,
    decode_board,
    public_host,
    validate_command,
    validate_url,
)


def classes(board):
    return [
        f"piece {'w' if p.color else 'b'}{p.symbol().lower()} square-{chess.square_file(sq) + 1}{chess.square_rank(sq) + 1}"
        for sq, p in board.piece_map().items()
    ]


def command(action, **kwargs):
    return {"oa": "browser", "action": action, **kwargs}


class BrowserTests(unittest.IsolatedAsyncioTestCase):
    def test_board_and_legal_moves(self):
        original = chess.Board()
        self.assertEqual(decode_board(classes(original)), original.board_fen())
        self.assertIsNone(decode_board(["piece wk square-11"] * 2))
        self.assertIsNone(decode_board(["piece wk square-90"]))
        move = choose_move(original)
        self.assertIn(move, original.legal_moves)
        self.assertEqual(original.ply(), 0)
        original.push(move)
        after = original.copy()
        after.push_uci("e7e5")
        self.assertFalse(accept_reply(original, chess.Board().board_fen()))
        self.assertEqual(original.ply(), 1)
        self.assertTrue(accept_reply(original, after.board_fen()))
        self.assertEqual(original.fen(), after.fen())
        self.assertFalse(accept_reply(original, after.board_fen()))

    def test_blocks_unsafe_destinations_and_code(self):
        for url in (
            BOT_URL,
            "https://chess.com/play",
            "https://www.chess.com/game/live/1",
            "https://api.chess.com/",
            "http://example.org",
            "file:///etc/hosts",
            "https://127.0.0.1/",
            "https://example.org:80/",
            "https://a:b@example.org",
            "https://example.org/?token=secret",
        ):
            with self.subTest(url=url), self.assertRaises(BrowserError):
                validate_url(url)
        for obj in (
            command("eval", text="alert()"),
            command("bot", url=BOT_URL),
            command("click", index=True),
            command("inspect", selector="*"),
            command("fill", index=0, text="password: test"),
            command("verify", text="\n"),
        ):
            with self.assertRaises(BrowserError):
                validate_command(obj)

    async def test_dns_rejects_private_answers(self):
        with patch.object(
            asyncio.get_running_loop(),
            "getaddrinfo",
            return_value=[(0, 0, 0, "", ("8.8.8.8", 443)), (0, 0, 0, "", ("::1", 443))],
        ):
            self.assertFalse(await public_host("example.org"))

    async def test_rejection_never_launches_firefox(self):
        browser = Browser(AsyncMock(return_value=False), Mock())
        with patch.object(browser, "_open") as start:
            with self.assertRaises(asyncio.CancelledError):
                await browser.run(command("bot"))
            start.assert_not_called()


class FixtureBrowser(Browser):
    async def _route(self, route):
        if route.request.url in (BOT_URL, "https://example.org/"):
            await route.fulfill(content_type="text/html", body=self.html)
        else:
            await route.abort()


def bot_fixture():
    # Scholar's mate. The fixture only responds to the expected pair of square clicks.
    board = chess.Board()
    positions = [classes(board)]
    expected = []
    for move in ("e2e4", "e7e5", "d1h5", "b8c6", "f1c4", "g8f6", "h5f7"):
        if board.turn:
            expected.extend([chess.parse_square(move[:2]), chess.parse_square(move[2:])])
        board.push_uci(move)
        positions.append(classes(board))
    assert board.is_checkmate()
    return """
    <button id="start" onclick="this.hidden=true; play.hidden=false">Start</button>
    <div class="selected-bot-introduction-component">Bot</div>
    <div class="player-row-component"><span>Guest</span></div>
    <div class="bot-speech-avatar-and-wrapper-bot">Bot</div>
    <button id="play" hidden class="bot-selection-cta-button-button"
      onclick="this.hidden=true; active=true"><span>Play</span></button>
    <div class="game-controls-controller-component"></div>
    <wc-chess-board style="display:block;width:320px;height:320px"></wc-chess-board>
    <script>
    const positions = %s, expected = %s, board = document.querySelector("wc-chess-board");
    let active = false, clicks = 0;
    function show(n) {
      board.innerHTML = positions[n].map(c=>`<span class="${c}"></span>`).join("");
    }
    show(0);
    board.onclick = e => {
      const sq = Math.floor(e.offsetX/40) + (7-Math.floor(e.offsetY/40))*8;
      if (!active || sq !== expected[clicks++]) throw Error("Invalid move");
      if (clicks %% 2 === 0) {
        show(clicks-1);
        if (clicks < expected.length) setTimeout(()=>show(clicks), 25);
      }
    };
    </script>""" % (json.dumps(positions), json.dumps(expected))


@unittest.skipUnless(os.getenv("OA_FIREFOX_TEST"), "Run with OA_FIREFOX_TEST=1 and Playwright Firefox")
class FirefoxTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.consent = AsyncMock(return_value=True)
        self.progress = Mock()
        self.b = FixtureBrowser(
            self.consent, self.progress, headless=os.getenv("OA_FIREFOX_TEST") != "visible"
        )
        self.addAsyncCleanup(self.b.close)

    async def test_guest_only_game_verifies_checkmate_and_closes(self):
        self.b.html = bot_fixture()
        moves = map(chess.Move.from_uci, ("e2e4", "d1h5", "f1c4", "h5f7"))
        with patch("openassistant.browser.choose_move", side_effect=moves):
            result = await self.b.run(command("bot"))
        self.assertIn("1-0 (7", result)
        self.assertEqual(self.progress.call_count, 8)
        self.assertEqual(self.consent.await_count, 5)
        self.assertEqual(len({call.args[2] for call in self.consent.await_args_list}), 1)
        page = self.b.page
        await self.b.close()
        self.assertTrue(page.is_closed())

    async def test_missing_bot_stops_before_move(self):
        self.b.html = bot_fixture().replace("bot-speech-avatar-and-wrapper-bot", "player")
        with self.assertRaisesRegex(BrowserError, "bot como rival"):
            await self.b.run(command("bot"))
        self.progress.assert_not_called()

    async def test_dom_actions_and_stale_control(self):
        self.b.html = """<input type=password><input id=box type=text>
        <button onclick="this.innerText=box.value">Enviar</button>"""
        page = await self.b.run(command("open", url="https://example.org"))
        self.assertEqual(len(page["controles"]), 2)
        await self.b.run(command("fill", index=0, text="Final"))
        await self.b.run(command("inspect"))
        await self.b.run(command("click", index=1))
        for action in ("wait", "verify"):
            self.assertIn("Final", await self.b.run(command(action, text="Final")))
        self.assertEqual(
            [c.args[2] is None for c in self.consent.await_args_list],
            [False, True, False, True, False, False],
        )
        await self.b.run(command("inspect"))
        await self.b.page.locator("button").evaluate("e=>e.innerText='Otro'")
        with self.assertRaisesRegex(BrowserError, "destino cambió"):
            await self.b.run(command("click", index=1))
