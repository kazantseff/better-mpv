"""Coverage of application-owned labels and language preferences."""
import ast
import json
from pathlib import Path
import re
from string import Formatter
import tempfile
import unittest

import i18n


class TranslationTests(unittest.TestCase):
    def test_catalog_has_unique_text_entries(self):
        path = Path(i18n.__file__).with_name("en.json")
        pairs = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=list)
        self.assertEqual(len(pairs), len(i18n.ENGLISH))
        for key, value in pairs:
            self.assertIsInstance(value, str)
            self.assertEqual(i18n.ENGLISH[key], value)

    def test_catalog_covers_ui_keys_and_format_fields(self):
        app = Path(__file__).resolve().parents[1]
        keys = set()
        for path in (app / "qml").glob("*.qml"):
            for match in re.finditer(r"""T\.t\((['"].*?['"])\)""", path.read_text(encoding="utf-8")):
                keys.add(ast.literal_eval(match[1]))
        for path in app.rglob("*.py"):
            if "tests" in path.relative_to(app).parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id == "tr" and isinstance(node.args[0], ast.Constant)):
                    keys.add(node.args[0].value)
        self.assertFalse(keys - i18n.ENGLISH.keys())
        fmt = Formatter()
        for source, translation in i18n.ENGLISH.items():
            self.assertNotRegex(translation, "[а-яА-ЯёЁ]")
            self.assertEqual([x[1:] for x in fmt.parse(source) if x[1] is not None],
                             [x[1:] for x in fmt.parse(translation) if x[1] is not None], source)

    def test_profiles_are_independent_and_unsupported_languages_are_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            a, b = Path(root) / "one", Path(root) / "two"
            i18n.save_preference(a, "en")
            self.assertEqual(i18n.read_preference(a), "en")
            self.assertEqual(i18n.read_preference(b), "ru")
            with self.assertRaises(ValueError):
                i18n.save_preference(a, "invalid")
            self.assertEqual(i18n.read_preference(a), "en")
            (a / "language.txt").write_bytes(b"invalid")
            self.assertEqual(i18n.read_preference(a), "ru")
