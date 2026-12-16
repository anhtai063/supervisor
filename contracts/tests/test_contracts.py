"""Run with python -m unittest discover -s contracts/tests."""
import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

HERE = Path(__file__).resolve().parent


class WireContractTests(unittest.TestCase):
    def test_examples(self):
        fixtures = sorted((HERE / "fixtures").glob("*.json"))
        self.assertTrue(fixtures)
        for path in fixtures:
            name = path.name.split(".")[0]
            schema = json.loads((HERE.parent / "v1" / f"{name}.schema.json").read_text())
            Draft202012Validator.check_schema(schema)
            validator = Draft202012Validator(schema, format_checker=FormatChecker())
            instance = json.loads(path.read_text())
            with self.subTest(example=path.name):
                self.assertEqual(".invalid." not in path.name, validator.is_valid(instance))
