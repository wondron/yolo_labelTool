"""日志用中文写，占位符和参数一样多。

别的测试里日志是关着的（tests.support）：消息和参数对不上，要到真写日志时才会出错。所以这里直接看源代码。"""

from __future__ import annotations

import ast
import re
import unittest
from collections.abc import Iterator
from pathlib import Path

from app.services.whack import hud

APP = Path(__file__).resolve().parent.parent / "app"
LEVELS = {"debug", "info", "warning", "error", "exception", "critical"}
PLACEHOLDER = re.compile(r"%[-+ #0]*\d*(?:\.\d+)?[a-zA-Z]")


def log_calls() -> Iterator[tuple[str, ast.Call]]:
    """每一处写日志的调用：在哪里（文件:行号），和它的语法树。"""
    for path in sorted(APP.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            by_name = isinstance(func, ast.Name) and func.id == "log"  # log = logger.info if … else logger.warning
            if by_name or (isinstance(func, ast.Attribute) and func.attr in LEVELS
                           and isinstance(func.value, ast.Name) and func.value.id == "logger"):
                yield f"{path.relative_to(APP).as_posix()}:{node.lineno}", node


class LogMessagesCase(unittest.TestCase):
    def test_messages_are_chinese_and_fit_their_arguments(self) -> None:
        calls = list(log_calls())
        self.assertGreater(len(calls), 100)
        for where, call in calls:
            with self.subTest(where):
                message = call.args[0]
                self.assertIsInstance(message, ast.Constant, "消息要写成一个字符串，值用占位符带进去")
                words = PLACEHOLDER.sub("", message.value)
                # 只有占位符和标点的也行：内容全在参数里
                self.assertTrue(re.search(r"[一-鿿]", words) or not re.search(r"[A-Za-z]", words),
                                f"日志消息要用中文写：{message.value}")
                if not any(isinstance(arg, ast.Starred) for arg in call.args):
                    self.assertEqual(len(PLACEHOLDER.findall(message.value)), len(call.args) - 1, message.value)

    def test_every_reason_of_a_stake_has_its_words(self) -> None:
        # 漏了的那一种，日志里会写成英文的代号
        self.assertEqual(set(hud.REASON_TEXT), set(hud.REASONS))


if __name__ == "__main__":
    unittest.main()
