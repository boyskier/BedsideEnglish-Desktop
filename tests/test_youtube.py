"""Tests for YouTube transcription fetcher (app/utils/youtube.py)."""
import unittest
from unittest.mock import MagicMock, patch

from app.utils import youtube


class TestYouTubeExtractor(unittest.TestCase):
    def test_extract_video_id_valid_formats(self):
        self.assertEqual(youtube.extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(youtube.extract_video_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(youtube.extract_video_id("https://www.youtube.com/shorts/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(youtube.extract_video_id("dQw4w9WgXcQ"), "dQw4w9WgXcQ")

    def test_extract_video_id_embed_format_fails(self):
        # Embed format is extremely common, but extract_video_id doesn't parse it (fails with None in current code)
        self.assertEqual(youtube.extract_video_id("https://www.youtube.com/embed/dQw4w9WgXcQ"), "dQw4w9WgXcQ")


if __name__ == "__main__":
    unittest.main()
