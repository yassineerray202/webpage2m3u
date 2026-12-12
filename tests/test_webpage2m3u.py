import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from webpage2m3u import build_playlist, extract_streams, is_direct_stream


class ExtractStreamsTest(unittest.TestCase):
    def test_finds_absolute_hls_in_script(self):
        page = '<script>var src = "https://cdn.example.com/live/index.m3u8?token=abc";</script>'
        self.assertEqual(
            extract_streams(page, "https://example.com/watch"),
            ["https://cdn.example.com/live/index.m3u8?token=abc"],
        )

    def test_unescapes_json_urls_and_prefers_hls(self):
        page = r'{"mp4":"https:\/\/cdn.example.com\/v.mp4","hls":"https:\/\/cdn.example.com\/v.m3u8"}'
        streams = extract_streams(page, "https://example.com/watch")
        self.assertEqual(streams[0], "https://cdn.example.com/v.m3u8")

    def test_resolves_relative_urls(self):
        page = '<video src="/live/stream.m3u8"></video>'
        self.assertEqual(
            extract_streams(page, "https://example.com/watch/page"),
            ["https://example.com/live/stream.m3u8"],
        )

    def test_no_stream_found(self):
        self.assertEqual(extract_streams("<p>hello</p>", "https://example.com"), [])


class PlaylistTest(unittest.TestCase):
    def test_build_playlist(self):
        playlist = build_playlist(
            [{"name": "Demo", "stream_url": "https://example.com/a.m3u8", "group": "Live"}]
        )
        self.assertTrue(playlist.startswith("#EXTM3U\n"))
        self.assertIn('#EXTINF:-1 group-title="Live",Demo', playlist)
        self.assertIn("https://example.com/a.m3u8", playlist)

    def test_is_direct_stream(self):
        self.assertTrue(is_direct_stream("https://example.com/a.m3u8?x=1"))
        self.assertFalse(is_direct_stream("https://example.com/watch"))


if __name__ == "__main__":
    unittest.main()
