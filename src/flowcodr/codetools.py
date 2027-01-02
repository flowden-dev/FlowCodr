"""The code tools of one patch tab: declarations, references and annotations."""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from . import icons
from .diff import MAX_LINES, character_index, colors_of, display_text
from .feedback import (
    AGENT,
    FORMATS,
    Remark,
    Subject,
    dump_remarks,
    load_remarks,
    moved,
    remarks_message,
)
from .hover import Hover
from .inspector import Inspectors, add_lookups
from .jobs import Job
from .keys import in_menu
from .lines import Lines
from .lookup import Found, Place, Workspace, source_text
from .popups import RemarkPopup, RemarksPopup
from .symbols import chain, family

_SPECIAL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\xa0\xad\u200b-\u200f\u2028-\u202e\ufeff]")


class CodeTools(QObject):
    remarks_changed = Signal()

    def __init__(self, tab, view):
        super().__init__(tab)
        self.tab, self.view = tab, view
        self.remarks: list[Remark] = []
        self._workspace: Workspace | None = None
        self._source = None
        self._texts: dict[tuple[str, bool], Lines | None] = {}
        self._jobs: dict[str, Job] = {}
        self._replaced: set[Job] = set()
        # counts up when the patch or its files are different from before
        self.age = 0
        self.hover = Hover(self)
        self.inspectors = Inspectors(self, tab.tabs)
        view.pointed.connect(self._pointed)
        view.asked.connect(self.look_up)
        view.menu_wanted.connect(self._menu)
        view.remark_wanted.connect(self.write_remark)

    # background work

    def run(self, slot: str, work, done, failed=None):
        """Run a question off the UI thread. A newer one for the same slot replaces it."""
        self.drop(slot)
        job = Job(work, self.tab)
        self._jobs[slot] = job
        self.tab._render_jobs.add(job)

        def finished():
            replaced = job in self._replaced
            if job.abandoned and not replaced:
                return
            self._replaced.discard(job)
            self.tab._render_jobs.discard(job)
            job.deleteLater()
            if replaced:
                return
            if self._jobs.get(slot) is job:
                del self._jobs[slot]
            if job.error is not None:
                logging.getLogger("flowcodr").warning("Code tools: %s\n%s", job.error, job.trace)
                if failed:
                    failed(str(job.error).splitlines()[0])
            else:
                done(job.value)
            self.tab.host.job_finished(self.tab)

        job.finished.connect(finished)
        job.start()

    def drop(self, slot: str):
        job = self._jobs.pop(slot, None)
        if job is not None:
            self._replaced.add(job)
            job.token.cancel()

    def stop(self):
        """End all questions, because files are about to be written."""
        running = list(self._jobs.values())
        for slot in list(self._jobs):
            self.drop(slot)
        for job in running:
            job.wait(250)
        self.hover.hide()
        self.inspectors.interrupted()

    def forget(self):
        """Read the repository again, because other programs may have changed it."""
        self._workspace = None
        self._texts.clear()

    def writing(self) -> bool:
        """Files of this repository change right now."""
        return self.tab.host.changes_files(self.tab.target())

    def on_code(self) -> bool:
        """Whether the comparison is in front. Shortcuts from another page only go there."""
        if self.tab._editing is not None:
            return False
        if self.tab.tabs.currentIndex() != 0:
            self.tab.tabs.setCurrentIndex(0)
            return False
        return True

    def source(self):
        """The files on both sides: a review, or the preview of a patch that is only shown."""
        return self.tab.view

    def workspace(self) -> Workspace | None:
        source, engine = self.source(), self.tab.engine
        if source is None:
            return None
        if self._source is not source:
            self._workspace = None
            self.age += 1
        if self._workspace is None:
            self._workspace = Workspace(engine.git if engine else None, source)
            self._source = source
            self._texts.clear()
        return self._workspace

    def file(self) -> str:
        change = self.tab.current_change()
        return change.path if change else ""

    def _path(self, after: bool) -> str:
        change = self.tab.current_change()
        if change is None:
            return ""
        return (change.new if after else change.old) or change.path

    def reads_code(self) -> bool:
        return bool(self.source() and family(self.file()) and not self.view.other_form)

    def refresh(self):
        """Fit the editors to the file on screen."""
        code = self.reads_code() and not self.view.rendered.limited
        for editor in self.view.editors():
            editor.has_names = code
        self.show_marks()

    # names

    def _pointed(self, after: bool, row: int, column: int):
        editor = self.view.right if after else self.view.left
        self.hover.moved(editor, row, column, partial(self._place, after))

    def _place(self, after: bool, row: int, column: int) -> Place | None:
        found = self.view.source_place(after, row, column)
        if found is None:
            return None
        side, line, index = found
        return Place(self._path(side), line, index, side)

    # declarations and references

    def ready(self) -> bool:
        """Whether names can be looked up now. Says why not."""
        if self.workspace() is None:
            self.tab._status("Check required", "warn")
        elif self.writing():
            self.tab._status("Not available while files are written", "warn")
        else:
            return True
        return False

    def ask(self, what: str, other: bool = False):
        """A hotkey or the palette: use the name under the mouse or at the cursor."""
        page = self.inspectors.current()
        if page is not None:
            page.ask(what, other=other)
            return
        if not self.source():
            self.tab._status("Check required", "warn")
            return
        if not self.on_code():
            return
        if self.view.other_form:
            self.tab._status("Name lookup needs the raw text view", "info")
            return
        if not self.reads_code():
            self.tab._status("Name lookup works in code files only", "info")
            return
        editor = self.view.focused_editor()
        beside = self.view.left if editor is self.view.right else self.view.right
        if beside.viewport().underMouse():
            editor = beside
        row, column = editor.current_place()
        if not editor.word(row, column):
            self.tab._status("No name selected", "info")
            return
        self.look_up(what, editor is self.view.right, row, column, other)

    def look_up(self, what: str, after: bool, row: int, column: int, other: bool = False):
        """Search for a name of the comparison on a new page, or with `other` on the page that
        was used last."""
        self.hover.hide()
        place = self._place(after, row, column)
        if place is not None and self.ready():
            (self.inspectors.reuse if other else self.inspectors.open)(what, place)

    # what the inspector pages need

    def repository_name(self) -> str:
        source = self.source()
        return source.root.name if source and source.root else "this patch"

    def search(self, page, place: Place, done, failed):
        workspace = self.workspace()
        if workspace is None:
            failed("The patch is being checked again.")
            return

        def answered(found: Found):
            if found.problem == "keyword":
                failed(f"{found.name} is part of the language.")
            elif found.problem:
                failed("There is no name here.")
            else:
                done(found)

        self.run(f"find {id(page)}", lambda: workspace.find(place), answered, failed)

    def load(self, page, path: str, after: bool, done):
        """The lines of any file, with colors."""
        key, workspace = (path, after), self.workspace()
        if key in self._texts or workspace is None:
            done(self._texts.get(key))
            return

        def work():
            text = source_text(workspace.content(path, after))
            if text is None or text.count("\n") > MAX_LINES:
                return None
            if _SPECIAL.search(text):
                text = display_text(text)
            added = workspace.added(path) if after else frozenset()
            rows = text.removesuffix("\n").split("\n")
            return Lines.colored(rows, colors_of(text, path), added, cut=2000)

        def loaded(lines):
            self._texts[key] = lines
            done(lines)

        self.run(f"lines {id(page)}", work, loaded, lambda _: done(None))

    def end(self, page):
        """A page closes."""
        self.drop(f"find {id(page)}")
        self.drop(f"lines {id(page)}")

    def can_show(self, path: str, after: bool = True) -> bool:
        return self.tab.index_of(path, after) >= 0

    def show_place(self, path: str, line: int, after: bool, column: int = -1, name: str = ""):
        self.tab.show_line(path, line, after, column, len(name))

    def show_compare(self):
        self.tab.tabs.setCurrentIndex(0)
        self.view.focused_editor().setFocus()

    def open_editor(self, path: str, line: int):
        root = self.tab.target()
        if root:
            self.tab.open_file(Path(root).joinpath(*path.split("/")), line)

    def dress(self, editor):
        """The font of the comparison, for the other places with code."""
        font, family = self.view.right.font(), self.view.right.code_family
        if editor.font() != font:
            editor.set_code_font(font.pointSizeF(), family)

    def list_width(self, usual: int) -> int:
        return (self.tab.host.place("inspector", 1) or (usual,))[0]

    def keep_list_width(self, width: int):
        self.tab.host.keep_place("inspector", [width])

    # menu

    def _menu(self, after: bool, row: int, column: int, point: QPoint):
        editor = self.view.right if after else self.view.left
        menu = QMenu(self.tab)
        named = bool(editor.has_names and column >= 0 and editor.word(row, column))
        last = self.inspectors.last
        add_lookups(
            menu,
            named,
            lambda mode, other: self.look_up(mode, after, row, column, other),
            "in last inspector" if last is not None else "",
        )
        menu.addSeparator()
        real = 0 <= row < len(editor.lines) and bool(editor.lines.numbers[row])
        exists = row in editor.remarks
        action = menu.addAction(
            icons.icon("comment" if exists else "comment-plus", "amber" if exists else "signal"),
            in_menu("Edit annotation" if exists else "Annotate", "remark"),
        )
        action.setEnabled(real and editor.takes_remarks)
        action.triggered.connect(partial(self.write_remark, after, row))
        other = self.tab.study.other_place(after, editor.lines.numbers[row]) if real else None
        if other is not None:
            action = menu.addAction(icons.icon("moved"), "Go to the other place")
            action.triggered.connect(lambda: self.tab.show_line(*other, not after))
        menu.addSeparator()
        action = menu.addAction(icons.icon("copy"), "Copy\tCtrl+C")
        action.setEnabled(editor.textCursor().hasSelection())
        action.triggered.connect(editor.copy)
        action = menu.addAction(icons.icon("code"), in_menu("Open in editor", "editor"))
        action.setEnabled(self.tab.editor_button.isEnabled())
        action.triggered.connect(self.tab._open_in_editor)
        menu.exec(point)
        menu.deleteLater()

    # annotations

    def remark_at(self, path: str, after: bool, line: int) -> int:
        return next(
            (
                i
                for i, r in enumerate(self.remarks)
                if r.path == path and r.after == after and r.line <= line <= r.last
            ),
            -1,
        )

    def ask_remark(self):
        """The hotkey: annotate the marked code, or the line of the cursor."""
        if not self.source() or not self.on_code():
            return
        if self.view.other_form:
            self.tab._status("Annotations need the raw text", "info")
            return
        editor = self.view.focused_editor()
        after = editor is self.view.right
        row = self.view.focus_row()
        if not (0 <= row < len(editor.lines) and editor.lines.numbers[row]):
            # a gap on this side has its line on the other one
            after = not after
        self.write_remark(after, row)

    def write_remark(self, after: bool, row: int):
        self.hover.hide()
        editor = self.view.right if after else self.view.left
        if not (0 <= row < len(editor.lines) and editor.lines.numbers[row]):
            return
        if not editor.takes_remarks or not self.source():
            return
        path, line = self._path(after), editor.lines.numbers[row]
        index = self.remark_at(path, after, line)
        if index >= 0:
            remark = self.remarks[index]
        else:
            first, last, start, end = self._selected_rows(editor, row)
            shown = [item for item in editor.lines[first : last + 1] if item.number is not None]
            scopes = chain(self.view.rendered.outlines[1 if after else 0], shown[0].number)
            functions = [s.name for s in scopes if s.kind == "function"]
            remark = Remark(
                path,
                shown[0].number,
                shown[-1].number,
                "",
                after,
                "\n".join(item.text for item in shown),
                functions[-1] if functions else "",
                start,
                end,
            )
        self.point_out(remark)
        # a line that breaks a rule already says what to change
        text = remark.text or self.tab.study.advice_at(after, line)
        popup = RemarkPopup(self.tab, f"{Path(path).name}, {remark.where}", remark.text, text)
        popup.destroyed.connect(self._unmark)
        popup.saved.connect(partial(self._keep, remark))
        popup.deleted.connect(partial(self._remove, remark))
        self._remark_popup = popup
        popup.open_at(self._row_area(editor, row))

    def point_out(self, remark: Remark):
        """Highlight the annotated code in the comparison."""
        self.view.point_out(remark.line, remark.last, remark.after, remark.start, remark.end)

    def _unmark(self):
        try:
            for editor in self.view.editors():
                editor.show_words([])
        except RuntimeError:
            # the window went away with the popup
            pass

    @staticmethod
    def _selected_rows(editor, row: int) -> tuple[int, int, int, int]:
        """The rows that are meant, and the characters where a marked part starts and ends."""
        cursor = editor.textCursor()
        if cursor.hasSelection():
            document = editor.document()
            first = document.findBlock(cursor.selectionStart()).blockNumber()
            final = document.findBlock(cursor.selectionEnd())
            last, end = final.blockNumber(), cursor.selectionEnd() - final.position()
            if end == 0 and last > first:
                last -= 1
                end = document.findBlockByNumber(last).length() - 1
            if first <= row <= last and last - first < 200:
                top, bottom = editor.lines.text_of(first), editor.lines.text_of(last)
                start = (
                    cursor.selectionStart() - document.findBlock(cursor.selectionStart()).position()
                )
                start, end = character_index(top, start), character_index(bottom, end)
                gaps = not editor.lines.numbers[first] or not editor.lines.numbers[last]
                blank = first == last and not top[start:end].strip()
                if gaps or blank or (not top[:start].strip() and not bottom[end:].strip()):
                    return first, last, -1, -1
                return first, last, start, end
        return row, row, -1, -1

    @staticmethod
    def _row_area(editor, row: int) -> QRect:
        area = editor.word_area(row, 0)
        left = editor.gutter.mapToGlobal(QPoint(4, 0)).x()
        return QRect(left, area.top(), 40, area.height())

    def _keep(self, remark: Remark, text: str):
        kept = replace(remark, text=text)
        if remark in self.remarks:
            self.remarks[self.remarks.index(remark)] = kept
        else:
            self.remarks.append(kept)
            self._sort()
        self._changed()

    def add_remarks(self, remarks: list[Remark]):
        """Several at once, such as everything that breaks a rule."""
        if remarks:
            self.remarks += remarks
            self._sort()
            self._changed()

    def _sort(self):
        order = {c.path: i for i, c in enumerate(self.tab.patch.files)}
        self.remarks.sort(key=lambda r: (order.get(r.path, 0), r.line, not r.after))

    def _remove(self, remark: Remark):
        if remark in self.remarks:
            self.remarks.remove(remark)
            self._changed()

    def _changed(self):
        self.show_marks()
        digest, rows = self.tab.patch.digest, dump_remarks(self.remarks)
        self.tab.host.save_later(lambda: self.tab.store.save_remarks(digest, rows))
        self.remarks_changed.emit()

    def show_marks(self):
        for after, editor in ((False, self.view.left), (True, self.view.right)):
            path = self._path(after)
            marks = {}
            for remark in self.remarks:
                if remark.path == path and remark.after == after:
                    for row, number in enumerate(editor.lines.numbers):
                        if number and remark.line <= number <= remark.last:
                            marks[row] = remark.text
            editor.set_remarks(marks)

    def patch_loaded(self, patch, edited: bool):
        """Annotations come back when the patch is opened again, and move along with edits."""
        if edited and self.remarks:
            digest, rows = patch.digest, dump_remarks(self.remarks)
            self.tab.host.save_later(lambda: self.tab.store.save_remarks(digest, rows))
        else:
            paths = {p for change in patch.files for p in change.paths}
            if self.tab.host.writer.busy:
                self.tab.host.writer.settle()
            try:
                saved = load_remarks(self.tab.store.remarks(patch.digest))
            except Exception as exc:
                logging.getLogger("flowcodr").warning("Annotations: %s", exc)
                self.tab.diagnostics.appendPlainText(f"Annotations could not be read: {exc}")
                saved = []
            self.remarks = [r for r in saved if r.path in paths]
        self.remarks_changed.emit()

    def follow_edit(self, review):
        """Find the annotated lines again after the patch was edited."""
        texts = {s.path: source_text(s.content) for s in review.after}
        self.remarks = [
            moved(r, texts[r.path].split("\n")) if r.after and texts.get(r.path) else r
            for r in self.remarks
        ]
        self._changed()

    def show_remarks(self, button):
        if not self.remarks:
            self.ask_remark()
            return
        popup = RemarksPopup(self.tab, self.remarks, self.form())
        # the list may be another one by the time of a late click
        listed = tuple(self.remarks)
        popup.picked.connect(lambda i: self._go_to_remark(listed[i]))
        popup.deleted.connect(lambda i: listed[i] in self.remarks and self._remove(listed[i]))
        popup.copy_requested.connect(self.copy_remarks)
        popup.form_chosen.connect(self.tab.host.set_annotation_format)
        # the question waits until the click is over and the popup is gone
        popup.clear_requested.connect(lambda: QTimer.singleShot(0, self.tab, self._clear))
        self._list_popup = popup
        popup.open_at(QRect(button.mapToGlobal(QPoint(0, 0)), button.size()))

    def _go_to_remark(self, remark: Remark):
        self.tab.show_line(
            remark.path, remark.line, remark.after, then=partial(self.point_out, remark)
        )

    def _clear(self):
        several = len(self.remarks) > 1
        count = f"all {len(self.remarks)} annotations" if several else "the annotation"
        answer = QMessageBox.question(
            self.tab,
            "Delete annotations?",
            f"Delete {count} on {self.tab.title()}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.remarks.clear()
            self._changed()

    def form(self) -> str:
        chosen = self.tab.host.annotation_format
        return chosen if chosen in dict(FORMATS) else AGENT

    def copy_remarks(self):
        """Copy all annotations in the chosen format."""
        if not self.remarks:
            self.tab._status("No annotations", "info")
            return
        workspace = self.workspace()

        def content(path: str, after: bool) -> str | None:
            sides = (workspace.after if after else workspace.before) if workspace else {}
            return source_text(sides.get(path))

        source = self.source()
        root = source.root if source else None
        subject = Subject(self.tab.source.name, root.name if root else "")
        message = remarks_message(self.remarks, content, self.form(), subject)
        QApplication.clipboard().setText(message)
        count = "1 annotation" if len(self.remarks) == 1 else f"{len(self.remarks)} annotations"
        self.tab._status(f"Copied {count}", "ok")
