import unittest

class ScaffoldTest(unittest.TestCase):
    def test_contract_exists(self):
        import pathlib
        self.assertTrue((pathlib.Path(__file__).parent.parent / "CONTRACT.md").exists())

if __name__ == "__main__":
    unittest.main()
