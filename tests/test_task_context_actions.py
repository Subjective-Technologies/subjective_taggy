import ast
import importlib.util
import os
import pathlib
import tempfile
import unittest

from PyQt5.QtCore import QPoint, QEvent, Qt, QTimer
from PyQt5.QtGui import QContextMenuEvent, QFocusEvent
from PyQt5.QtWidgets import QApplication, QMenu, QFileDialog, QLineEdit


TODO_PATH = pathlib.Path(__file__).resolve().parents[1] / "todo.py"


def load_taggy():
    spec = importlib.util.spec_from_file_location("taggy_under_test", TODO_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TaskContextActionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = TODO_PATH.read_text()
        cls.tree = ast.parse(cls.source)
        cls.taggy = load_taggy()
        cls.app = QApplication.instance() or QApplication([])

    def test_task_context_menu_contains_actions_in_order_and_not_tag_menu(self):
        task_menus = [
            node for node in ast.walk(self.tree)
            if isinstance(node, ast.FunctionDef) and node.name == "contextMenuEvent"
        ]
        self.assertGreaterEqual(len(task_menus), 2)
        task_menu = next(
            node for node in task_menus
            if "Best Assignee" in (ast.get_source_segment(self.source, node) or "")
        )
        menu_source = ast.get_source_segment(self.source, task_menu)
        labels = ["Edit", "Delete", "Branch", "Best Assignee", "Copy Task Text"]
        positions = []
        for label in labels:
            candidates = [menu_source.find('"' + label + '"'), menu_source.find("'" + label + "'")]
            candidates = [position for position in candidates if position >= 0]
            self.assertTrue(candidates, f"missing menu label: {label}")
            positions.append(min(candidates))
        self.assertEqual(positions, sorted(positions))
        self.assertIn("startEditing", menu_source)
        self.assertIn("deleteTask", menu_source)
        self.assertIn("branchTask", menu_source)
        self.assertIn("showBestAssignees", menu_source)

    def test_affinity_ranking_is_deterministic_and_capped_at_ten(self):
        people = [
            {
                "name": f"P{i}",
                "kind": "human" if i % 2 == 0 else "agent",
                "skills": "python qt" if i < 3 else "cooking",
            }
            for i in range(12)
        ]
        ranked = self.taggy.best_assignees("python qt desktop", [], people)
        self.assertEqual(len(ranked), 10)
        self.assertGreaterEqual(ranked[0]["affinity"], ranked[-1]["affinity"])
        self.assertIn(ranked[0]["name"], {"P0", "P1", "P2"})
        self.assertEqual(self.taggy.computational_affinity("", "", ""), 0)

    def test_branch_persists_parent_and_does_not_copy_assignee(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db = self.taggy.DatabaseManager(path)
            parent = self.taggy.Task("parent task", timestamp="t0")
            parent.assignee = "Human User"
            parent.save(db)
            child = self.taggy.branch_task_record(parent, [])
            child.save(db)

            children = [task for task in db.getTasks() if task.parent_id == parent.id]
            self.assertEqual(len(children), 1)
            self.assertEqual(children[0].text, "parent task")
            self.assertIn(children[0].assignee, (None, ""))

            children[0].assignee = "Architect Agent"
            children[0].save(db)
            saved = next(task for task in db.getTasks() if task.id == children[0].id)
            self.assertEqual(saved.assignee, "Architect Agent")
            self.assertEqual(saved.parent_id, parent.id)
            db.disconnect()
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_fresh_database_already_has_a_doing_tag(self):
        """
        A freshly created database must already have a "Doing" tag, so
        Branch always has one to copy onto a child task, including right
        after File -> Open Database on a brand-new .db file.
        """
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db = self.taggy.DatabaseManager(path)
            names = [t.name for t in db.getTags()]
            self.assertIn("Doing", names, names)
            db.disconnect()
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_people_seed_contains_humans_and_agents(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db = self.taggy.DatabaseManager(path)
            people = db.getPeople()
            kinds = {row["kind"] for row in people}
            self.assertIn("human", kinds)
            self.assertIn("agent", kinds)
            self.assertGreaterEqual(len(people), 5)
            db.disconnect()
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_right_click_on_task_text_viewport_opens_task_menu_not_default_edit_menu(self):
        """
        A right-click landing on the read-only task QTextEdit must reach the
        task's own context menu (Edit/Delete/Branch/Best Assignee/Copy Task
        Text), not QTextEdit's built-in Copy/Select All menu. The AST checks
        can't catch this because they don't exercise a real click.
        """
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db = self.taggy.DatabaseManager(path)
            task = self.taggy.Task("branch me", timestamp="t0")
            task.save(db)

            bubble = self.taggy.TaskBubble(task, db_manager=db)
            self.assertTrue(bubble.textEdit.isReadOnly())

            seen = {}
            original_exec = QMenu.exec_

            def fake_exec(self_menu, *args, **kwargs):
                seen["labels"] = [action.text() for action in self_menu.actions()]
                return None

            QMenu.exec_ = fake_exec
            try:
                # If routing regresses to QTextEdit's native menu, Qt enters
                # a nested native event loop. Schedule a fallback dismissal
                # before dispatch so that the test fails its task-menu
                # assertion instead of hanging forever.
                QTimer.singleShot(
                    0,
                    lambda: (
                        QApplication.activePopupWidget().close()
                        if QApplication.activePopupWidget() is not None
                        else None
                    ),
                )
                pos = QPoint(5, 5)
                event = QContextMenuEvent(
                    QContextMenuEvent.Mouse, pos, bubble.textEdit.mapToGlobal(pos)
                )
                # This dispatches through Qt's real event system onto the
                # QTextEdit's viewport -- the actual widget that receives a
                # right-click in the live app -- exactly like a real click.
                QApplication.sendEvent(bubble.textEdit.viewport(), event)
                self.app.processEvents()
            finally:
                QMenu.exec_ = original_exec

            self.assertIn("labels", seen, "the task menu's QMenu.exec_ was never reached")
            self.assertEqual(
                seen["labels"],
                ["Edit", "Delete", "Branch", "Best Assignee", "Copy Task Text"],
            )
            db.disconnect()
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_edit_saves_when_focus_leaves_the_task_text_field(self):
        """
        The Edit action must save even when the user leaves the field by
        clicking elsewhere / tabbing away / closing the window, not only by
        pressing Enter. TaskTextViewer.focusOutEvent must call finishEditing
        while editing is active.
        """
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db = self.taggy.DatabaseManager(path)
            task = self.taggy.Task("original text", timestamp="t0")
            task.save(db)

            bubble = self.taggy.TaskBubble(task, db_manager=db)
            bubble.startEditing()
            self.assertFalse(bubble.textEdit.isReadOnly())
            bubble.textEdit.setPlainText("edited via focus loss")

            # Simulate focus leaving the field by dispatching a real
            # QFocusEvent (not Enter -- Enter is already covered by
            # keyPressEvent/finishEditing).
            focus_event = QFocusEvent(QEvent.FocusOut, Qt.MouseFocusReason)
            QApplication.sendEvent(bubble.textEdit, focus_event)

            self.assertTrue(bubble.textEdit.isReadOnly())
            reloaded = next(t for t in db.getTasks() if t.id == task.id)
            self.assertEqual(reloaded.text, "edited via focus loss")
            db.disconnect()
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_editing_survives_its_own_context_menu_then_saves_on_real_focus_loss(self):
        """
        Opening the task editor's own Cut/Copy/Paste context menu must not
        end editing: Qt delivers a FocusOut with Qt.PopupFocusReason to the
        editor when that popup opens, and TaskTextViewer.focusOutEvent must
        not treat that as the user leaving the field (which would save a
        half-typed draft and flip back to read-only before the chosen
        command runs). Only a focus-out with a real reason -- the user
        actually leaving the field -- must save.

        This goes through the real widgets end to end, on a shown card:
        Edit is triggered via the task's actual right-click menu (a real
        QContextMenuEvent dispatched to the card, with QMenu.exec_ stubbed
        to pick "Edit" instead of blocking), and the editor's own popup is
        triggered via a real QContextMenuEvent sent to the read-write
        textEdit itself (not a synthetic finishEditing/startEditing call),
        asserting that popup is the editor's own menu, not the task menu.
        """
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            db = self.taggy.DatabaseManager(path)
            task = self.taggy.Task("original text", timestamp="t0")
            task.save(db)

            bubble = self.taggy.TaskBubble(task, db_manager=db)
            bubble.show()
            self.app.processEvents()

            # Trigger Edit through the task's real right-click menu (not a
            # direct call to startEditing()).
            seen_task_menu = {}

            def select_edit(self_menu, *args, **kwargs):
                seen_task_menu["labels"] = [a.text() for a in self_menu.actions()]
                for action in self_menu.actions():
                    if action.text() == "Edit":
                        action.trigger()
                        break
                return None

            original_exec = QMenu.exec_
            QMenu.exec_ = select_edit
            try:
                pos = QPoint(5, 5)
                event = QContextMenuEvent(QContextMenuEvent.Mouse, pos, bubble.mapToGlobal(pos))
                QApplication.sendEvent(bubble, event)
            finally:
                QMenu.exec_ = original_exec

            self.assertEqual(
                seen_task_menu.get("labels"),
                ["Edit", "Delete", "Branch", "Best Assignee", "Copy Task Text"],
            )
            self.assertFalse(bubble.textEdit.isReadOnly())
            bubble.textEdit.setPlainText("draft while popup open")

            # Now open the editor's *own* context menu with a single real
            # QContextMenuEvent (the editor is read-write now, so
            # TaskTextViewer.contextMenuEvent must fall through to
            # QTextEdit's own default handling -- the stock Cut/Copy/Paste
            # menu -- instead of routing to the task menu). QTextEdit's
            # stock menu is a real QMenu::exec() -- a nested Qt event loop --
            # so the zero-delay dismissal QTimer below is scheduled *before*
            # the event is dispatched, and there is only one dispatch to
            # this viewport. Dispatching an earlier, unscheduled event here
            # first (as a previous version of this test did) would let
            # sendEvent() block forever in that nested loop, since nothing
            # would yet be arranged to close the popup it opens.
            #
            # The timer fires once that loop is running: it reads
            # QApplication.activePopupWidget() (proving a real popup opened)
            # and records its action labels, so the assertions below can
            # tell the editor's own Cut/Paste menu apart from the task menu
            # (Edit/Delete/Branch/Best Assignee/Copy Task Text) -- proving
            # the task menu was not reached. It also checks the field is
            # still writable and SQLite still has the pre-edit text, then
            # closes the popup so exec() returns and the test proceeds. The
            # outer try/finally closes any popup still open if an assertion
            # inside the callback raised, so the test never hangs.
            popup_seen = {}

            popup_error = {}

            def inspect_and_close_popup():
                popup = QApplication.activePopupWidget()
                try:
                    popup_seen["widget"] = popup
                    popup_seen["is_menu"] = isinstance(popup, QMenu)
                    if isinstance(popup, QMenu):
                        popup_seen["labels"] = [a.text() for a in popup.actions()]
                    popup_seen["writable_while_open"] = not bubble.textEdit.isReadOnly()
                    mid_flight = next(t for t in db.getTasks() if t.id == task.id)
                    popup_seen["text_while_open"] = mid_flight.text
                except BaseException as error:
                    popup_error["error"] = error
                finally:
                    if popup is not None:
                        popup.close()

            QTimer.singleShot(0, inspect_and_close_popup)
            try:
                pos = QPoint(5, 5)
                popup_event = QContextMenuEvent(
                    QContextMenuEvent.Mouse, pos, bubble.textEdit.mapToGlobal(pos)
                )
                QApplication.sendEvent(bubble.textEdit.viewport(), popup_event)
            finally:
                self.app.processEvents()
                still_open = QApplication.activePopupWidget()
                if still_open is not None:
                    still_open.close()
                    self.app.processEvents()

            if popup_error:
                raise popup_error["error"]

            self.assertIsNotNone(
                popup_seen.get("widget"), "the editor's stock context menu never opened"
            )
            self.assertTrue(popup_seen.get("is_menu"))
            editor_labels = popup_seen.get("labels") or []
            normalized_editor_labels = [label.replace("&", "") for label in editor_labels]
            self.assertTrue(
                any("Cut" in label for label in normalized_editor_labels),
                f"expected the editor's Cut action, got {editor_labels}",
            )
            self.assertTrue(
                any("Paste" in label for label in normalized_editor_labels),
                f"expected the editor's Paste action, got {editor_labels}",
            )
            self.assertNotEqual(
                editor_labels,
                ["Edit", "Delete", "Branch", "Best Assignee", "Copy Task Text"],
                "opening the editor's own menu while writable must not reach the task menu",
            )
            self.assertTrue(popup_seen.get("writable_while_open"))
            self.assertEqual(popup_seen.get("text_while_open"), "original text")

            # Now the user actually leaves the field: move real focus to
            # another shown widget (no injected QFocusEvent).
            other_widget = QLineEdit()
            other_widget.show()
            self.app.processEvents()
            other_widget.setFocus()
            self.app.processEvents()
            try:
                self.assertTrue(bubble.textEdit.isReadOnly())
                reloaded = next(t for t in db.getTasks() if t.id == task.id)
                self.assertEqual(reloaded.text, "draft while popup open")
            finally:
                other_widget.deleteLater()
                self.app.processEvents()
            db.disconnect()
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_branch_and_best_assignee_use_the_database_opened_after_switching(self):
        """
        Regression for File -> Open Database, exercised through the real UI
        path: stub the file picker, call MainWindow.openDatabase(), then use
        a TaskBubble the refreshed TaskListWidget actually created to branch
        and pick an assignee. Both writes must land only in the newly opened
        database, the child must carry its Doing tag, the rebuilt status
        buttons must point at the new database's own tag ids (not the old
        database's, which deliberately differ here), and an active tag
        filter from the old database must not keep hiding the new database's
        tasks.

        To actually prove the writes land in the right database (not just
        that the child is missing from the old one), the original database
        is seeded with a task sharing the *same id* as the new database's
        task and carrying a known assignee. After switching, branching and
        assigning, that original task's row must be byte-for-byte
        unaffected. Best Assignee is also driven by picking a specific named
        candidate (not just "the first entry"), and the TaskBubble used for
        it is re-fetched from the container *after* branchTask() runs (since
        branchTask() refreshes the task list and schedules the old bubble
        for deletion via deleteLater()).
        """
        fd2, path2 = tempfile.mkstemp(suffix=".db")
        os.close(fd2)
        tmp_home_dir = tempfile.mkdtemp()
        original_expanduser = self.taggy.os.path.expanduser
        original_get_open_file_name = QFileDialog.getOpenFileName
        try:
            # Keep MainWindow's default database (normally ~/todos.db) inside
            # a throwaway directory instead of the real home directory.
            self.taggy.os.path.expanduser = (
                lambda p: tmp_home_dir if p == "~" else original_expanduser(p)
            )

            # Seed the second database's tags table with a placeholder row
            # first, purely so its Doing/Completed tags land on different
            # (higher) ids than the first database's. That makes this a real
            # test of "rebuilt from the new database's own ids", not a test
            # that happens to pass because both databases coincidentally
            # assigned the same ids.
            raw_conn = self.taggy.sqlite3.connect(path2)
            raw_conn.execute(
                "CREATE TABLE tags (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, "
                "color TEXT, background_image BLOB)"
            )
            raw_conn.execute(
                "INSERT INTO tags (name, color, background_image) VALUES ('Placeholder', '#000000', NULL)"
            )
            raw_conn.commit()
            raw_conn.close()

            # Seed the database we are about to switch to, with one task
            # tagged Doing, before MainWindow ever opens it.
            second_db = self.taggy.DatabaseManager(path2)
            second_doing_tag = next(t for t in second_db.getTags() if t.name == "Doing")
            self.assertIsNotNone(second_doing_tag)
            second_task = self.taggy.Task("second db task", timestamp="t0", tags=[second_doing_tag])
            second_task.save(second_db)
            second_db.disconnect()

            # Seed the *original* (default) database too, with a task that
            # lands on the same id as second_task (both are the first task
            # ever inserted into an otherwise-empty tasks table, so both get
            # id 1) and carries a known, distinctive assignee. If any write
            # after switching databases leaked into the original database --
            # or if the "unaffected" check only looked for a stray child
            # instead of comparing this row -- this exact row would catch
            # it.
            first_db_file = os.path.join(tmp_home_dir, "todos.db")
            first_db_seed = self.taggy.DatabaseManager(first_db_file)
            first_doing_tag_seed = next(t for t in first_db_seed.getTags() if t.name == "Doing")
            original_task = self.taggy.Task(
                "original db task", timestamp="t0", tags=[first_doing_tag_seed]
            )
            original_task.assignee = "Original Assignee"
            original_task.save(first_db_seed)
            self.assertEqual(original_task.id, second_task.id)
            first_db_seed.disconnect()

            QFileDialog.getOpenFileName = staticmethod(lambda *args, **kwargs: (path2, ""))

            window = self.taggy.MainWindow()
            try:
                first_db_file = window.db_manager.db_file
                self.assertNotEqual(first_db_file, path2)

                first_doing_tag = next(t for t in window.db_manager.getTags() if t.name == "Doing")
                self.assertNotEqual(
                    first_doing_tag.id, second_doing_tag.id,
                    "test setup must give the two databases different Doing tag ids",
                )

                # Put an active filter (from the old database) in place
                # before switching, the way a user would have one set when
                # they open a different file.
                window.tagFilterWidget.addFilterTag(first_doing_tag)
                self.assertEqual(len(window.tagFilterWidget.getCurrentFilters()), 1)

                window.openDatabase()

                self.assertEqual(window.db_manager.db_file, path2)
                self.assertIs(window.taskListWidget.db_manager, window.db_manager)

                # The stale filter from the old database must be gone, or
                # updateTaskList() would filter the new database by an id
                # that means something else (or nothing) there.
                self.assertEqual(window.tagFilterWidget.getCurrentFilters(), [])

                # The rebuilt status buttons must carry the new database's
                # own tag objects/ids and be bound to the new manager, not
                # leftovers from the old database.
                status_buttons = [
                    item.widget() for item in
                    [window.statusTagLayout.itemAt(i) for i in range(window.statusTagLayout.count())]
                    if item and item.widget() is not None
                    and isinstance(item.widget(), self.taggy.TagWidget)
                ]
                status_names = {btn.tag.name for btn in status_buttons}
                self.assertEqual(status_names, {"Doing", "Completed"})
                for btn in status_buttons:
                    self.assertIs(btn.db_manager, window.db_manager)
                    if btn.tag.name == "Doing":
                        self.assertEqual(btn.tag.id, second_doing_tag.id)
                        self.assertNotEqual(btn.tag.id, first_doing_tag.id)
                    elif btn.tag.name == "Completed":
                        # Confirm the Completed button is also bound to the
                        # *new* database's own Completed tag id, not the old
                        # database's -- the old-id check for Doing alone
                        # would not catch a bug that only mis-rebuilds the
                        # second status button.
                        new_completed_tag = next(
                            t for t in window.db_manager.getTags() if t.name == "Completed"
                        )
                        self.assertEqual(btn.tag.id, new_completed_tag.id)

                # A recursive widget-tree search can still turn up cards
                # that are only scheduled for deletion via deleteLater()
                # (Qt processes DeferredDelete lazily) -- and after
                # branchTask() both the retired and the replacement card
                # share the same db_manager, so filtering by db_manager
                # alone cannot tell them apart either. The layout of
                # window.taskListWidget.container is rebuilt from scratch on
                # every refresh (refreshTasks() clears it and re-adds the
                # current TaskBubble widgets), so reading the cards directly
                # from that live layout is the only way to get exactly the
                # widgets currently in use, regardless of deferred deletes.
                def live_bubbles():
                    self.app.processEvents()
                    layout = window.taskListWidget.container.layout()
                    result = []
                    for i in range(layout.count()):
                        item = layout.itemAt(i)
                        widget = item.widget() if item else None
                        if isinstance(widget, self.taggy.TaskBubble):
                            result.append(widget)
                    return result

                bubbles = live_bubbles()
                bubble = next(b for b in bubbles if b.task.text == "second db task")
                self.assertIs(bubble.db_manager, window.db_manager)

                bubble.branchTask()

                # branchTask() refreshes the task list the same way
                # addNewTask() does, which tears down and rebuilds the
                # TaskBubble widgets (the old `bubble` is scheduled for
                # deletion via deleteLater()). Best Assignee must be driven
                # on a bubble re-fetched from the now-current container, the
                # way a real right-click after a refresh would.
                refreshed_bubbles = live_bubbles()
                parent_bubble = next(
                    b for b in refreshed_bubbles if b.task.id == second_task.id
                )
                self.assertIsNot(parent_bubble, bubble)

                # Pick a specific, named candidate rather than "whatever
                # sorts first", so this actually proves the chosen name is
                # the one persisted.
                chosen_name = "Architect Agent"

                def select_named_candidate(self_menu, *args, **kwargs):
                    for action in self_menu.actions():
                        if action.text().startswith(chosen_name + " "):
                            action.trigger()
                            return None
                    self.fail(f"{chosen_name!r} not offered among best assignees")

                original_exec = QMenu.exec_
                QMenu.exec_ = select_named_candidate
                try:
                    parent_bubble.showBestAssignees(QPoint(0, 0))
                finally:
                    QMenu.exec_ = original_exec

                children = [
                    t for t in window.db_manager.getTasks()
                    if t.parent_id == second_task.id
                ]
                self.assertEqual(len(children), 1)
                child = children[0]
                self.assertIn("Doing", [t.name for t in child.tags])

                reassigned_parent = next(
                    t for t in window.db_manager.getTasks() if t.id == second_task.id
                )
                self.assertEqual(reassigned_parent.assignee, chosen_name)

                # The original (first) database must not have received
                # either write: no stray branched child there, and -- the
                # point the previous review flagged -- its pre-existing,
                # same-id task and its assignee must be completely
                # unaffected by anything that happened in the second
                # database.
                first_db_check = self.taggy.DatabaseManager(first_db_file)
                self.assertEqual(
                    [t for t in first_db_check.getTasks() if t.parent_id == second_task.id],
                    [],
                )
                untouched_original = next(
                    t for t in first_db_check.getTasks() if t.id == second_task.id
                )
                self.assertEqual(untouched_original.text, "original db task")
                self.assertEqual(untouched_original.assignee, "Original Assignee")
                first_db_check.disconnect()
            finally:
                window.db_manager.disconnect()
        finally:
            QFileDialog.getOpenFileName = original_get_open_file_name
            self.taggy.os.path.expanduser = original_expanduser
            if os.path.exists(path2):
                os.remove(path2)
            todos_in_tmp_home = os.path.join(tmp_home_dir, "todos.db")
            if os.path.exists(todos_in_tmp_home):
                os.remove(todos_in_tmp_home)
            os.rmdir(tmp_home_dir)


if __name__ == "__main__":
    unittest.main()
