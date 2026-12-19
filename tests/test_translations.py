"""Every translation of the setup dialog holds exactly what the English one does: the same keys, the same placeholders, and
the examples a user copies. A missing key shows English in the middle of a translated dialog; a missing placeholder drops a link."""

import json
import pathlib
import re
import unittest

COMPONENT = pathlib.Path(__file__).parent.parent / "custom_components" / "live_track_aircraft"
EXAMPLES = ("39.81,-84.04,150; 34.0,-117.8,463", "UAL1234, DAL89", "latitude,longitude,km")


def flat(node, path=""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from flat(value, path + "/" + key)
    else:
        yield path, node


def load(path):
    return dict(flat(json.loads(path.read_text(encoding="utf-8"))))


class Translations(unittest.TestCase):
    def test_english_is_the_source(self):
        self.assertEqual(load(COMPONENT / "strings.json"), load(COMPONENT / "translations" / "en.json"))

    def test_each_language_is_complete(self):
        english = load(COMPONENT / "strings.json")
        files = sorted((COMPONENT / "translations").glob("*.json"))
        self.assertTrue({"ar", "da", "de", "en", "he", "pl", "ro", "uk"} <= {f.stem for f in files})
        for path in files:
            other = load(path)
            with self.subTest(language=path.stem):
                self.assertEqual(set(other), set(english))
                for key, text in english.items():
                    self.assertTrue(other[key].strip(), key)
                    self.assertEqual(sorted(re.findall(r"{[^}]+}", other[key])), sorted(re.findall(r"{[^}]+}", text)), key)
                    for example in EXAMPLES:
                        self.assertEqual(example in other[key], example in text, (key, example))

    def test_the_dialog_fills_its_placeholder(self):
        flow = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
        self.assertIn('description_placeholders={"issues_url": ISSUES_URL}', flow)


if __name__ == "__main__":
    unittest.main()
