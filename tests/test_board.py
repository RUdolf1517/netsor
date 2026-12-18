import struct
import unittest

from bot.records import board, board_position


def game(segment, moves, seq=0):
    return (
        f'[Shachofen "2"]\n[Segment "{segment}"]\n[Seq "{seq}"]\n'
        f'[Result "*"]\n\n{moves} *\n\n'
    ).encode()


class BoardPreview(unittest.TestCase):
    def test_skip_all_header_games(self):
        prefix = game(0, "1. e4 e5") + game(0, "1. b4 b5", 1)
        first = prefix + game(1, "1. d4 d5")
        second = prefix + game(1, "1. c4 c5")
        self.assertEqual(board_position(first).peek().uci(), "d7d5")
        self.assertEqual(board_position(second).peek().uci(), "c7c5")
        png = board(first, "01" * 12)
        self.assertEqual(struct.unpack(">II", png[16:24]), (320, 320))
        self.assertEqual(png, board(first, "01" * 12))
        self.assertNotEqual(png, board(second, "01" * 12))

    def test_header_alone_is_not_a_preview(self):
        with self.assertRaises(ValueError):
            board(game(0, "1. e4 e5"))

    def test_record_selects_data_game_reproducibly(self):
        pgn = game(0, "1. e4") + game(1, "1. c4") + game(1, "1. d4", 1)
        pgn = pgn.replace(b"\n", b"\r\n")
        moves = {board_position(pgn, f"{i:024x}").peek().uci() for i in range(32)}
        self.assertEqual(moves, {"c2c4", "d2d4"})
