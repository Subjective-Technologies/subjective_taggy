import ast
import importlib.util
import os
import pathlib
import tempfile
import unittest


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


if __name__ == "__main__":
    unittest.main()
