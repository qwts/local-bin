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


if __name__ == "__main__":
    unittest.main()
