import os
import unittest
import tkinter as tk
from unittest.mock import MagicMock, patch

from app.ui.help_window import HelpWikiWindow
import app.i18n

class TestHelpWiki(unittest.TestCase):
    root = None

    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"no Tk display: {exc}")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            if cls.root is not None:
                cls.root.destroy()
        except Exception:
            pass

    def test_slugify(self):
        window = HelpWikiWindow(self.root)
        
        # English slugify tests
        self.assertEqual(window._slugify("Hello World"), "hello-world")
        self.assertEqual(window._slugify("My Test Header - 1"), "my-test-header-1")
        
        # Korean slugify tests
        self.assertEqual(window._slugify("1. 시작하기 전에 — API 키 발급 및 설정"), "1-시작하기-전에-api-키-발급-및-설정")
        self.assertEqual(window._slugify("평가 및 진단 모드 (Exam & Diagnostic Mode)"), "평가-및-진단-모드-exam-diagnostic-mode")
        
        window.win.destroy()

    def test_resolve_guide_path(self):
        window = HelpWikiWindow(self.root)
        path = window._resolve_guide_path()
        self.assertTrue(os.path.exists(path))
        self.assertTrue(path.endswith(".md"))
        window.win.destroy()

    def test_markdown_rendering_does_not_crash(self):
        window = HelpWikiWindow(self.root)
        sample_md = """# H1 Header
## H2 Header
### H3 Header

- Bullet item 1
- Bullet item 2

1. Numbered item 1
2. Numbered item 2

> This is a blockquote
> with multiple lines

```python
def test_func():
    return True
```

This is **bold** and *italic* and ***bold-italic*** text.
Check this [Google Link](https://google.com) and an internal [Anchor](#h1-header).
"""
        # Render markdown and verify no exceptions
        window._render_markdown(sample_md)
        
        # Verify text was written
        text_content = window.text_view.get("1.0", "end-1c")
        self.assertIn("H1 Header", text_content)
        self.assertIn("Bullet item 1", text_content)
        self.assertIn("test_func", text_content)
        self.assertIn("bold-italic", text_content)
        
        # Check slugs are generated
        self.assertIn("h1-header", window.slug_to_index)
        self.assertIn("h2-header", window.slug_to_index)
        self.assertIn("h3-header", window.slug_to_index)
        
        window.win.destroy()

    def test_search_and_highlighting(self):
        window = HelpWikiWindow(self.root)
        sample_md = "This is a search test. Apple is a fruit. Banana is another fruit."
        window._render_markdown(sample_md)
        
        # Perform search
        window.search_entry.delete(0, tk.END)
        window.search_entry.insert(0, "fruit")
        # §UI-07: _on_search_changed now only schedules a debounced scan;
        # _run_search is the synchronous scan itself.
        window._run_search()
        
        # Verify search matches
        self.assertEqual(len(window.search_matches), 2)
        self.assertEqual(window.current_match_idx, 0)
        
        # Verify next/prev cycling
        window._next_match()
        self.assertEqual(window.current_match_idx, 1)
        window._prev_match()
        self.assertEqual(window.current_match_idx, 0)
        
        window.win.destroy()

    @patch("webbrowser.open")
    def test_link_clicking(self, mock_web_open):
        window = HelpWikiWindow(self.root)
        sample_md = "# Title Header\n[Link](https://example.com) and [Anchor](#title-header)"
        window._render_markdown(sample_md)
        
        # Test external link click
        window._on_link_click("https://example.com")
        mock_web_open.assert_called_once_with("https://example.com")
        
        # Test internal link scroll
        window.text_view.see = MagicMock()
        window._on_link_click("#title-header")
        window.text_view.see.assert_called()
        
        window.win.destroy()

    def test_table_rendering(self):
        window = HelpWikiWindow(self.root)
        table_md = """
| Col A | Col B |
| :--- | :---: |
| **Row 1** | [Link](https://google.com) |
"""
        window._render_markdown(table_md)
        
        # Verify raw table text is not printed directly
        text_content = window.text_view.get("1.0", "end-1c")
        self.assertNotIn("| Col A |", text_content)
        self.assertNotIn("| :--- |", text_content)
        
        # Verify an embedded window (the table Frame) was created
        dump_data = window.text_view.dump("1.0", "end", window=True)
        self.assertTrue(len(dump_data) > 0)
        
        window.win.destroy()

    def test_language_switching(self):
        window = HelpWikiWindow(self.root)
        
        # Test available languages scan
        langs = window._find_available_guide_languages()
        self.assertIn("en", langs)
        self.assertIn("ko", langs)
        
        # Simulate selecting Korean
        korean_display = window.lang_names.get("ko")
        window.lang_var.set(korean_display)
        window._on_language_changed()
        self.assertEqual(window.selected_lang, "ko")
        
        # Simulate selecting English
        english_display = window.lang_names.get("en")
        window.lang_var.set(english_display)
        window._on_language_changed()
        self.assertEqual(window.selected_lang, "en")
        
        window.win.destroy()

if __name__ == "__main__":
    unittest.main()
