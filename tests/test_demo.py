import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).parent.parent
INDEX = ROOT / "index.html"
JS = ROOT / "web" / "hologram.js"
CSS = ROOT / "web" / "style.css"


class DemoFilesTest(unittest.TestCase):
    def test_files_exist(self):
        for path in (INDEX, JS, CSS):
            self.assertTrue(path.is_file(), f"missing {path.relative_to(ROOT)}")

    def test_no_external_resources(self):
        for path in (INDEX, JS, CSS):
            text = path.read_text(encoding="utf-8")
            # The SVG favicon's xmlns is a namespace identifier, not a fetch.
            text = text.replace("http://www.w3.org/2000/svg", "")
            # No other http(s) URLs: everything is local or a data URI.
            self.assertNotRegex(text, r"https?://", f"external URL in {path.name}")
            self.assertNotIn("@import", text)
            self.assertNotRegex(text, r"""src\s*=\s*["']//""")

    def test_index_references_local_assets_and_favicon(self):
        html = INDEX.read_text(encoding="utf-8")
        self.assertIn('href="web/style.css"', html)
        self.assertIn('src="web/hologram.js"', html)
        self.assertIn('rel="icon"', html)
        self.assertIn("data:image/svg+xml", html)  # inline favicon, no 404

    def test_key_labels_and_ids_present(self):
        html = INDEX.read_text(encoding="utf-8")
        for element_id in (
            "loading", "app", "preset", "input-text", "k-slider", "n-slider",
            "k-value", "n-value", "shatter-btn", "shard-grid", "shard-status",
            "rebuild-btn", "rebuild-status", "output-text",
            "counter-overhead", "counter-replication", "counter-losable",
            "hash-original", "hash-rebuilt", "hash-status",
        ):
            self.assertIn(f'id="{element_id}"', html, f"missing #{element_id}")
        self.assertIn("In-browser simulation", html)
        self.assertIn("Shatter into shards", html)
        self.assertIn("Rebuild from surviving shards", html)

    def test_js_generates_gf_tables_not_hardcoded_results(self):
        js = JS.read_text(encoding="utf-8")
        # GF(256) tables are built at runtime from poly 0x11d / generator 2.
        self.assertIn("0x11d", js)
        self.assertIn("buildGfTables", js)
        self.assertIn("GF_EXP", js)
        self.assertIn("GF_LOG", js)
        self.assertRegex(js, r"for\s*\(let i = 0; i < 255; i\+\+\)")
        # Real encode/decode functions, any-k semantics, honest refusal.
        for name in ("gfMul", "gfDiv", "gfInv", "gfPow",
                     "encodingMatrix", "rsEncode", "rsDecode"):
            self.assertIn(f"function {name}", js, f"missing {name}")
        self.assertIn("Cannot rebuild", js)
        # No giant hard-coded table literal masquerading as generated tables.
        self.assertNotRegex(js, r"GF_EXP\s*=\s*\[[\d,\s]{200,}\]")

    def test_accessibility_hooks(self):
        html = INDEX.read_text(encoding="utf-8")
        js = JS.read_text(encoding="utf-8")
        css = CSS.read_text(encoding="utf-8")
        self.assertIn('aria-live="polite"', html)
        self.assertIn("aria-pressed", js)          # shard toggle state
        self.assertIn("SURVIVING", js)             # status in words...
        self.assertIn("LOST", js)                  # ...not colour alone
        self.assertIn("prefers-reduced-motion", css)


if __name__ == "__main__":
    unittest.main()
