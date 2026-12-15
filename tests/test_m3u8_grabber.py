import importlib.machinery
import importlib.util
import inspect
import pathlib
import unittest
from unittest import mock


SCRIPT = pathlib.Path(__file__).parents[1] / "media" / "m3u8-grabber"
LOADER = importlib.machinery.SourceFileLoader("m3u8_grabber", str(SCRIPT))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
m3u8_grabber = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(m3u8_grabber)


def make_item(collection):
    row = mock.MagicMock(name="row")
    row.winfo_exists.return_value = True
    thumbnail = mock.MagicMock(name="thumbnail")
    content = mock.MagicMock(name="content")
    item = {
        "row": row,
        "thumbnail": thumbnail,
        "image_label": mock.MagicMock(name="image_label"),
        "content": content,
        "text_label": mock.MagicMock(name="text_label"),
        "url_label": mock.MagicMock(name="url_label"),
        "description_label": None,
        "tile_status_label": mock.MagicMock(name="tile_status"),
        "source_image": None,
        "list_image": None,
        "zoom_images": {},
    }
    collection.append(item)
    return item


def make_app(tile_view):
    app = m3u8_grabber.GrabberApp.__new__(m3u8_grabber.GrabberApp)
    app.canvas = mock.MagicMock(name="canvas")
    app.canvas.winfo_width.return_value = 700
    app.gallery = mock.MagicMock(name="gallery")
    app.tile_view_var = mock.MagicMock(name="tile_view_var")
    app.tile_view_var.get.side_effect = lambda: tile_view[0]
    app._tile_columns = 1
    return app


class ScrollWiringTests(unittest.TestCase):
    def test_scrollbar_created_and_linked(self):
        src = inspect.getsource(m3u8_grabber.GrabberApp._build_ui)
        self.assertIn("ttk.Scrollbar", src)
        self.assertIn("command=self.canvas.yview", src)
        self.assertIn("yscrollcommand", src)
        self.assertIn("self.scrollbar.pack", src)

    def test_scrollregion_guarded_against_empty_bbox(self):
        src = inspect.getsource(m3u8_grabber.GrabberApp._build_ui)
        self.assertIn('bbox = self.canvas.bbox("all")', src)
        self.assertIn("if bbox:", src)

    def test_wheel_does_not_hijack_log_or_crash_without_delta(self):
        src = inspect.getsource(m3u8_grabber.GrabberApp._build_ui)
        self.assertIn("_over_native_scroll", src)
        self.assertIn('"TScrollbar"', src)
        self.assertIn('getattr(e, "delta"', src)
        self.assertNotIn("delta = e.delta", src)

    def test_gallery_rows_use_single_geometry_manager(self):
        src = inspect.getsource(m3u8_grabber.GrabberApp._layout_gallery)
        self.assertIn("row.grid(", src)
        self.assertNotIn("row.pack(", src)


class LayoutToggleTests(unittest.TestCase):
    def test_toggle_tile_and_back_does_not_raise(self):
        tile_view = [False]
        app = make_app(tile_view)
        items = [make_item([]), make_item([])]
        app.gallery_items = items

        app._layout_gallery()  # list mode
        tile_view[0] = True
        app._layout_gallery()  # tile mode
        tile_view[0] = False
        app._layout_gallery()  # back to list mode

        for item in items:
            self.assertTrue(item["row"].grid.called)
            self.assertFalse(item["row"].pack.called)
        # list mode re-grids into a single column with horizontal fill
        _, kwargs = items[0]["row"].grid.call_args
        self.assertEqual(kwargs.get("column"), 0)
        self.assertIn("ew", kwargs.get("sticky", ""))


class PageIdentityTests(unittest.TestCase):
    def test_youtube_video_ids_distinguish_pages(self):
        a = m3u8_grabber.page_identity_key(
            "https://www.youtube.com/watch?v=6D__H_DO2Xk")
        b = m3u8_grabber.page_identity_key(
            "https://www.youtube.com/watch?v=ujs0_cpAnaw")
        self.assertNotEqual(a, b)

    def test_tracking_params_do_not_fork_identity(self):
        a = m3u8_grabber.page_identity_key(
            "https://www.youtube.com/watch?v=abc123&t=59s")
        b = m3u8_grabber.page_identity_key(
            "https://www.youtube.com/watch?v=abc123&list=PLxyz")
        self.assertEqual(a, b)

    def test_viewkey_still_distinguishes_pages(self):
        a = m3u8_grabber.page_identity_key(
            "https://example.com/view_video.php?viewkey=aa")
        b = m3u8_grabber.page_identity_key(
            "https://example.com/view_video.php?viewkey=bb")
        self.assertNotEqual(a, b)


class ListRowHeightTests(unittest.TestCase):
    def test_list_rows_capped_at_thumbnail_height(self):
        tile_view = [False]
        app = make_app(tile_view)
        items = [make_item([])]
        app.gallery_items = items

        app._layout_gallery()  # list mode

        row = items[0]["row"]
        row.pack_propagate.assert_called_with(False)
        row.configure.assert_any_call(
            width=0, height=m3u8_grabber.LIST_THUMB_H + 12
        )

    def test_tile_rows_are_not_capped_at_thumbnail_height(self):
        tile_view = [True]
        app = make_app(tile_view)
        items = [make_item([])]
        app.gallery_items = items

        app._layout_gallery()  # tile mode

        capped = mock.call(width=0, height=m3u8_grabber.LIST_THUMB_H + 12)
        self.assertNotIn(capped, items[0]["row"].configure.call_args_list)

    def test_status_line_reserved_before_description(self):
        # With the row height capped, pack order decides what gets clipped:
        # the status must claim its bottom slot before the description packs.
        src = inspect.getsource(m3u8_grabber.GrabberApp.add_gallery_button)
        status_pack = src.index('status_label.pack(side="bottom"')
        description_pack = src.index("description_label.pack(")
        self.assertLess(status_pack, description_pack)


class YtDlpProbeErrorTests(unittest.TestCase):
    def run_probe(self, **run_kwargs):
        with mock.patch.object(m3u8_grabber.subprocess, "run", **run_kwargs):
            return m3u8_grabber.yt_dlp_probe("https://example.com/v")

    def test_success_returns_metadata_and_no_error(self):
        completed = mock.Mock(returncode=0, stdout='{"title": "T"}', stderr="")
        data, error = self.run_probe(return_value=completed)
        self.assertEqual(data, {"title": "T"})
        self.assertEqual(error, "")

    def test_nonzero_exit_includes_yt_dlp_error_lines(self):
        stderr = ("[generic] Extracting URL\n"
                  "WARNING: something minor\n"
                  "ERROR: Unsupported URL: https://example.com/v\n")
        completed = mock.Mock(returncode=1, stdout="", stderr=stderr)
        data, error = self.run_probe(return_value=completed)
        self.assertIsNone(data)
        self.assertIn("exit 1", error)
        self.assertIn("ERROR: Unsupported URL", error)
        self.assertNotIn("Extracting URL", error)

    def test_timeout_is_reported(self):
        import subprocess
        data, error = self.run_probe(
            side_effect=subprocess.TimeoutExpired(cmd="yt-dlp", timeout=90))
        self.assertIsNone(data)
        self.assertIn("timed out", error)

    def test_missing_binary_is_reported(self):
        data, error = self.run_probe(side_effect=FileNotFoundError("nope"))
        self.assertIsNone(data)
        self.assertIn("failed to start", error)

    def test_invalid_json_is_reported(self):
        completed = mock.Mock(returncode=0, stdout="not json", stderr="")
        data, error = self.run_probe(return_value=completed)
        self.assertIsNone(data)
        self.assertIn("invalid JSON", error)


class TitleFileStemTests(unittest.TestCase):
    def test_keeps_title_and_dots(self):
        self.assertEqual(m3u8_grabber.title_file_stem("Episode 1.5 Intro", "x"),
                         "Episode 1.5 Intro")

    def test_replaces_only_illegal_characters(self):
        self.assertEqual(m3u8_grabber.title_file_stem("A/B: C?", "x"), "A_B_ C_")

    def test_uses_fallback_when_title_empty(self):
        self.assertEqual(m3u8_grabber.title_file_stem("  ", "fallback"), "fallback")

    def test_truncates_multibyte_titles_within_byte_limit(self):
        stem = m3u8_grabber.title_file_stem("あ" * 100, "fallback")
        self.assertLessEqual(len(stem.encode("utf-8")), 200)

    def test_dot_only_title_uses_fallback(self):
        self.assertEqual(m3u8_grabber.title_file_stem("..", "fallback"), "fallback")


class DownloadFilenameTests(unittest.TestCase):
    def build(self, metadata, page_title=""):
        return m3u8_grabber.GrabberApp._build_target_from_probe(
            None, "https://example.com/watch/1", metadata, page_title=page_title)

    def test_page_title_names_the_file_not_the_media_link(self):
        target = self.build({"title": "x36xhzz"}, page_title="Cool Clip - Site")
        self.assertEqual(target["output_stem"], "Cool Clip - Site")

    def test_falls_back_to_yt_dlp_title_without_page_title(self):
        target = self.build({"title": "Video Title"})
        self.assertEqual(target["output_stem"], "Video Title")

    def test_direct_media_link_does_not_name_file_from_link(self):
        target = m3u8_grabber.GrabberApp._build_target_from_probe(
            None, "https://cdn.example.net/x36xhzz/x36xhzz.m3u8",
            {"title": "x36xhzz"})
        self.assertTrue(target["output_stem"].isdigit())

    def test_falls_back_to_epoch_when_no_title(self):
        stem = self.build({}).get("output_stem", "")
        self.assertTrue(stem.isdigit())
        self.assertGreaterEqual(int(stem), 1700000000)


class YtDlpOutputTemplateTests(unittest.TestCase):
    def test_escapes_percent_for_yt_dlp(self):
        self.assertEqual(
            m3u8_grabber.yt_dlp_output_template("/tmp/100% Pure %(x)s.mp4"),
            "/tmp/100%% Pure %%(x)s.mp4",
        )


class DirectMediaAndCollisionTests(unittest.TestCase):
    def test_html_page_title_skips_direct_media_urls(self):
        app = m3u8_grabber.GrabberApp.__new__(m3u8_grabber.GrabberApp)
        with mock.patch.object(m3u8_grabber, "fetch_html") as mocked:
            self.assertEqual(
                app._html_page_title("https://cdn.example.net/video.mp4"), "")
            self.assertEqual(
                app._html_page_title("https://cdn.example.net/stream.m3u8"), "")
            mocked.assert_not_called()

    def test_resolve_output_path_disambiguates_collisions(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmpdir:
            first = m3u8_grabber.resolve_output_path(
                tmpdir, "Same Title", "mp4", "https://example.com/1")
            self.assertEqual(first, os.path.join(tmpdir, "Same Title.mp4"))
            with open(first, "wb"):
                pass

            second = m3u8_grabber.resolve_output_path(
                tmpdir, "Same Title", "mp4", "https://example.com/2")
            self.assertIsNotNone(second)
            self.assertNotEqual(second, first)
            with open(second, "wb"):
                pass

            duplicate = m3u8_grabber.resolve_output_path(
                tmpdir, "Same Title", "mp4", "https://example.com/2")
            self.assertIsNone(duplicate)


if __name__ == "__main__":
    unittest.main()
