"""A field for a pattern that grows with its text, and a window to write a long one."""

from __future__ import annotations

import re
from dataclasses import replace

from PySide6.QtCore import QMimeData, QPoint, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextOption
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from . import icons
from .buildsetup import Dropdown, small_button
from .components import Switch, mono
from .entries import problem_label
from .rules import EXPRESSION, KINDS, TONES, Rule, tried
from .theme import C

# what an expression is made of: an escaped sign, a class, a group, and how often something comes
PARTS = re.compile(
    r"(?P<escape>\\.)|(?P<set>\[\^?\]?(?:\\.|[^\]\\])*\])|(?P<group>\((?:\?(?:[:=!>#]|<[=!]|P?<\w+>|[a-z]+[:)]))?|\)|\|)"
    r"|(?P<often>[*+?]\??|\{\d*,?\d*\}\??)|(?P<edge>[\^$.])"
)
COLORS = {
    "escape": "AMBER",
    "set": "ADDED",
    "group": "SIGNAL",
    "often": "VIOLET",
    "edge": "VIOLET",
}
BLOCKS = (
    ("Any sign", "."),
    ("Spaces", r"\s+"),
    ("Name or number", r"\w+"),
    ("Digits", r"\d+"),
    ("Edge of a word", r"\b"),
    ("Begin of the line", "^"),
    ("End of the line", "$"),
    (None, ""),
    ("One of these", "(?:a|b)"),
    ("One of these signs", "[abc]"),
    ("None of these signs", "[^abc]"),
    (None, ""),
    ("May be missing", "?"),
    ("As often as you like", "*"),
    ("Not followed by", "(?!a)"),
    ("Not after", "(?<!a)"),
)


class PatternColors(QSyntaxHighlighter):
    def __init__(self, document):
        super().__init__(document)
        self.expression = True

    def use(self, expression: bool):
        if expression != self.expression:
            self.expression = expression
            self.rehighlight()

    def highlightBlock(self, text: str):
        if not self.expression:
            return
        for match in PARTS.finditer(text):
            look = QTextCharFormat()
            look.setForeground(QColor(getattr(C, COLORS[match.lastgroup])))
            self.setFormat(match.start(), match.end() - match.start(), look)


class PatternEdit(QPlainTextEdit):
    """One line of text that is wrapped, so all of a long pattern can be seen. It has the names of
    a QLineEdit, so it takes its place."""

    textEdited = Signal(str)  # noqa: N815
    LINES = 6

    def __init__(self, lines: int = 1, most: int = LINES):
        super().__init__()
        self.lines, self.most = lines, most
        self.setObjectName("pattern")
        self.setFont(mono(9))
        self.setTabChangesFocus(True)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(3)
        self.colors = PatternColors(self.document())
        self.textChanged.connect(self._changed)
        self._fit()

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str):  # noqa: N802
        """From the program, so nobody is told."""
        with QSignalBlocker(self):
            self.setPlainText(text.replace("\n", ""))
        self._fit()

    def setCursorPosition(self, at: int):  # noqa: N802
        cursor = self.textCursor()
        cursor.setPosition(at)
        self.setTextCursor(cursor)

    def insert(self, text: str):
        """A building block. What is chosen in it is replaced with the next keys."""
        cursor = self.textCursor()
        cursor.insertText(text)
        if (found := re.search(r"abc|a", text)) and len(text) > 1:
            begin = cursor.position() - len(text) + found.start()
            cursor.setPosition(begin)
            keep = QTextCursor.MoveMode.KeepAnchor
            cursor.setPosition(begin + len(found[0]), keep)
            self.setTextCursor(cursor)
        self.setFocus()

    def _changed(self):
        self._fit()
        self.textEdited.emit(self.text())

    def _fit(self):
        """As high as its text, between the two limits."""
        rows = 1
        layout = self.document().firstBlock().layout()
        if layout is not None:
            rows = max(1, layout.lineCount())
        shown = min(self.most, max(self.lines, rows))
        tall = shown * self.fontMetrics().lineSpacing() + 2 * 3 + 2
        policy = Qt.ScrollBarPolicy
        self.setVerticalScrollBarPolicy(
            policy.ScrollBarAsNeeded if rows > self.most else policy.ScrollBarAlwaysOff
        )
        if self.height() != tall or self.minimumHeight() != tall:
            self.setFixedHeight(tall)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._fit()

    def showEvent(self, event):
        super().showEvent(event)
        # the lines are only known once the field has its width
        QTimer.singleShot(0, self, self._fit)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # a pattern is one line, so the key is for the window
            event.ignore()
            return
        super().keyPressEvent(event)

    def insertFromMimeData(self, source: QMimeData):  # noqa: N802
        self.insertPlainText("".join(source.text().splitlines()))


def found_in(rule: Rule, text: str) -> list[tuple[int, int, int]]:
    """(line, begin, length) of what a rule finds in an example. A line alone is in no function,
    so a rule that looks into functions gets one around it."""
    inside = rule.where == "locals"
    body = f"void f() {{\n{text}\n}}" if inside else text
    found = [(f.line - inside, f.start, f.length) for f in tried(rule, body)]
    return [place for place in found if 0 < place[0] <= text.count("\n") + 1]


class PatternDialog(QDialog):
    """The pattern and its exception with all the room they need, and an example that shows at
    once what they find."""

    def __init__(self, parent, rule: Rule, sample: str = ""):
        super().__init__(parent)
        self.before = rule
        self.setWindowTitle(rule.name)
        self.resize(680, 540)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 16, 20, 16)
        column.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self._section("Pattern"))
        row.addStretch()
        self.blocks_button = small_button(
            "braces", "Building blocks", lambda _=False: self._blocks_menu()
        )
        row.addWidget(self.blocks_button)
        self.kind = Dropdown()
        self.kind.setAccessibleName("Kind of pattern")
        for key, text in KINDS:
            self.kind.addItem(text, key)
        self.kind.setCurrentIndex(self.kind.findData(rule.kind))
        row.addWidget(self.kind)
        column.addLayout(row)
        self.pattern, self.unless = PatternEdit(5, 9), PatternEdit(2, 5)
        self.pattern.setAccessibleName("Pattern")
        self.pattern.setText(rule.pattern)
        column.addWidget(self.pattern)
        column.addSpacing(6)
        column.addWidget(self._section("Except"))
        self.unless.setAccessibleName("Except")
        self.unless.setPlaceholderText("Regular expression for lines that are fine")
        self.unless.setText(rule.unless)
        column.addWidget(self.unless)
        self.case = Switch("Match case")
        self.case.setChecked(rule.case)
        # its name begins where the other names do
        row = QHBoxLayout()
        row.setContentsMargins(-8, 0, -8, 0)
        row.addWidget(self.case)
        column.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(self._section("Example"))
        row.addStretch()
        self.count = QLabel()
        self.count.setObjectName("dim")
        row.addWidget(self.count)
        column.addLayout(row)
        self.sample = QPlainTextEdit(sample)
        self.sample.setObjectName("words")
        self.sample.setFont(mono(9))
        self.sample.setAccessibleName("Example")
        self.sample.setPlaceholderText("Paste some lines of code")
        self.sample.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        column.addWidget(self.sample, 1)
        self.problem = problem_label()
        column.addWidget(self.problem)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        self.ok = QPushButton("Apply")
        self.ok.setObjectName("primary")
        self.ok.setDefault(True)
        self.ok.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(self.ok)
        row.addWidget(cancel)
        column.addLayout(row)
        # a slow pattern is not tried with every letter
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(120)
        self._soon.timeout.connect(self._try)
        for field in (self.pattern, self.unless):
            field.textEdited.connect(self._soon.start)
        self.sample.textChanged.connect(self._soon.start)
        self.kind.activated.connect(self._try)
        self.case.toggled.connect(self._try)
        self._try()
        self.pattern.setFocus()

    @staticmethod
    def _section(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("section")
        return label

    def rule(self) -> Rule:
        return replace(
            self.before,
            pattern=self.pattern.text(),
            unless=self.unless.text(),
            kind=self.kind.currentData(),
            case=self.case.isChecked(),
        )

    def _blocks_menu(self):
        menu = QMenu(self)
        field = self.unless if self.unless.hasFocus() else self.pattern
        for name, text in BLOCKS:
            if name is None:
                menu.addSeparator()
            else:
                menu.addAction(f"{name}\t{text}", lambda t=text, f=field: f.insert(t))
        menu.exec(self.blocks_button.mapToGlobal(QPoint(0, self.blocks_button.height())))

    def _try(self, *_):
        rule, text = self.rule(), self.sample.toPlainText()
        expression = rule.kind == EXPRESSION
        self.pattern.colors.use(expression)
        self.blocks_button.setEnabled(expression or self.unless.hasFocus())
        problem = rule.problem() if rule.pattern or rule.unless else ""
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        found = [] if rule.problem() or not text else found_in(rule, text)
        marks = []
        fill = QColor(icons.tone_color(TONES[rule.level]))
        fill.setAlpha(70)
        for line, begin, length in found:
            mark = QTextEdit.ExtraSelection()
            mark.format.setBackground(fill)
            block = self.sample.document().findBlockByNumber(line - 1)
            mark.cursor = QTextCursor(block)
            mark.cursor.setPosition(block.position() + begin)
            keep = QTextCursor.MoveMode.KeepAnchor
            mark.cursor.setPosition(block.position() + begin + length, keep)
            marks.append(mark)
        self.sample.setExtraSelections(marks)
        lines = len(found)
        self.count.setText("" if not text else "1 line" if lines == 1 else f"{lines:,} lines")
