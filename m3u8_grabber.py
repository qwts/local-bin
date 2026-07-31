#!/usr/bin/env python3
"""m3u8 grabber - a small Tkinter GUI for grabbing videos from page URLs.

Usage:
    python3 m3u8_grabber.py

Prereqs (macOS):
    brew install ffmpeg vlc yt-dlp

What it does:
  - Paste/enter a page URL (clipboard watching is always on).
  - yt-dlp extracts the video from the page directly; no manual m3u8/mp4
    selection in application code.
  - Primary-only mode auto-downloads the submitted page's video.
  - "Load more videos" mode probes the page with yt-dlp, then uses
    configurable CSS selectors (run against Brave's rendered DOM) to find
    related video pages and thumbnails. Each related page is probed with
    yt-dlp and shown in the gallery for manual download.
  - Existing videos in the chosen download folder are loaded as clickable
    tiles that open in VLC.

Pure stdlib + Tkinter. No pip packages.
"""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
import uuid
from datetime import datetime
from tkinter import (
    Tk, StringVar, BooleanVar, PhotoImage, filedialog, BOTH, END, NORMAL,
    DISABLED,
)

THUMB_W = 320
THUMB_H = 180
TILE_THUMB_W = 240
TILE_THUMB_H = 135
LIST_THUMB_W = 160
LIST_THUMB_H = 90
THUMB_TIMEOUT = 15
MAX_THUMB_BYTES = 8 * 1024 * 1024
MAX_PREVIEW_DURATION = 30.5
DOWNLOADS_PER_DOMAIN = 2
DOMAIN_DOWNLOAD_SLOTS = {}
DOMAIN_DOWNLOAD_SLOTS_LOCK = threading.Lock()
PANEL_BG = "#2b2b2b"
PANEL_BG_HOVER = "#3a3a3a"
MAX_CRAWL_PAGES = 10
MAX_VIDEOS_PER_SCAN = 10
CONFIG_PATH = os.path.expanduser(
    "~/Library/Application Support/m3u8 grabber/settings.json"
)
DEFAULT_LINK_SELECTOR = 'a[href*="view_video.php"]'
DEFAULT_THUMB_SELECTOR = "img"
LOCAL_VIDEO_EXTENSIONS = (
    ".mp4", ".m4v", ".mov", ".mpg", ".mpeg", ".avi", ".mkv", ".webm",
    ".ts", ".flv", ".wmv",
)
IMAGE_EXTENSIONS = (
    ".avif", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"
)

HTTP_TIMEOUT = 15
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
)
MAX_TITLE_LEN = 120
ILLEGAL_CHARS = re.compile(r'[\\/:*?"<>|\0\r\n\t]')
WHITESPACE = re.compile(r"\s+")
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def normalized_host(url):
    host = urllib.parse.urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def download_slot_for(url):
    """Return the concurrency semaphore for a URL's normalized hostname."""
    host = normalized_host(url) or "local"
    with DOMAIN_DOWNLOAD_SLOTS_LOCK:
        slot = DOMAIN_DOWNLOAD_SLOTS.get(host)
        if slot is None:
            slot = threading.BoundedSemaphore(DOWNLOADS_PER_DOMAIN)
            DOMAIN_DOWNLOAD_SLOTS[host] = slot
    return host, slot


def is_image_url(url):
    """Return True when a URL directly identifies an image asset."""
    return urllib.parse.urlparse(url).path.lower().endswith(IMAGE_EXTENSIONS)


def sanitize_title(title):
    """Turn a page <title> into a safe filename stem."""
    if not title:
        return ""
    t = title.strip()
    root, _ = os.path.splitext(t)
    if root:
        t = root
    t = ILLEGAL_CHARS.sub("_", t)
    t = WHITESPACE.sub(" ", t).strip()
    t = t.strip(". ")
    if len(t) > MAX_TITLE_LEN:
        t = t[:MAX_TITLE_LEN].rstrip()
    return t or ""


def fallback_title(page_url):
    try:
        host = urllib.parse.urlparse(page_url).netloc or "video"
    except Exception:
        host = "video"
    host = ILLEGAL_CHARS.sub("_", host) or "video"
    return f"{host}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def output_stem_for(page_url, title, video_id=""):
    """Build a unique filename stem from title and a short page-URL hash."""
    base = sanitize_title(title) or "video"
    if video_id:
        base = f"{base}_{re.sub(r'[^A-Za-z0-9_-]', '_', str(video_id))[:12]}"
    else:
        digest = hashlib.sha256(page_url.encode("utf-8")).hexdigest()[:8]
        base = f"{base}_{digest}"
    return base


def page_identity_key(url):
    """Identify a page independently of fragments; keep viewkey distinctions."""
    parsed = urllib.parse.urlparse(url)
    path = urllib.parse.unquote(parsed.path or "/")
    path = re.sub(r"/+", "/", path).rstrip("/") or "/"
    identity = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path.lower()}"
    viewkeys = [
        (key.lower(), value)
        for key, value in urllib.parse.parse_qsl(
            parsed.query, keep_blank_values=True
        )
        if key.lower() == "viewkey"
    ]
    if viewkeys:
        identity += "?" + urllib.parse.urlencode(viewkeys)
    return identity


def format_media_duration(seconds):
    """Format seconds as H:MM:SS or M:SS."""
    total = max(0, int(round(seconds or 0)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def clipboard_change_count():
    """Return NSPasteboard's change counter, or None when unavailable."""
    script = (
        'ObjC.import("AppKit");'
        'Number($.NSPasteboard.generalPasteboard.changeCount).toString()'
    )
    try:
        result = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", script],
            capture_output=True, text=True, timeout=2,
        )
        if result.returncode == 0:
            return int(result.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def extract_title(html):
    m = TITLE_RE.search(html)
    if not m:
        return ""
    t = m.group(1)
    t = (t.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
           .replace("&#39;", "'").replace("&quot;", '"').replace("&nbsp;", " "))
    return t.strip()


def fetch_html(url):
    """Fetch page HTML as text. Raises on network/HTTP errors."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    opener = urllib.request.build_opener()
    with opener.open(req, timeout=HTTP_TIMEOUT) as resp:
        raw = resp.read()
    charset = resp.headers.get_content_charset() or "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except (LookupError, TypeError):
        return raw.decode("utf-8", errors="replace")


def brave_rendered_html(expected_url):
    """Return the active Brave tab's rendered HTML when on the same site."""
    expected = expected_url.split("#", 1)[0]
    jxa = (
        'const app = Application("com.brave.Browser");'
        'const windows = app.windows();'
        'if (windows.length === 0) throw new Error("Brave has no windows");'
        'const tab = windows[0].activeTab;'
        f'const expected = {json.dumps(expected)};'
        'const site = value => value.replace(/^https?:\\/\\//i, "")'
        '.split("/")[0].replace(/^www\\./i, "").toLowerCase();'
        'if (site(tab.url()) !== site(expected)) '
        'throw new Error("active Brave tab is on a different site");'
        'tab.execute({javascript: '
        + json.dumps("document.documentElement.outerHTML")
        + '});'
    )
    try:
        result = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", jxa],
            capture_output=True, text=True, timeout=15,
        )
    except Exception as error:
        return "", str(error)
    if result.returncode != 0:
        return "", result.stderr.strip()
    return result.stdout, ""


def brave_dom_query(expected_url, link_selector, thumb_selector):
    """Run CSS selectors against Brave's rendered DOM.

    Returns (pairs, error) where pairs is a list of {href, thumb} dicts.
    """
    expected = expected_url.split("#", 1)[0]
    page_script = (
        "(() => {"
        f"  const links = [...document.querySelectorAll({json.dumps(link_selector)})];"
        f"  const thumbs = [...document.querySelectorAll({json.dumps(thumb_selector)})];"
        "  const pick = el => {"
        "    if (!el) return '';"
        "    return el.src || el.getAttribute('data-src') ||"
        "           el.getAttribute('poster') || el.getAttribute('href') || '';"
        "  };"
        "  const pairs = links.map((link, i) => {"
        f"    let thumb = link.querySelector ? link.querySelector({json.dumps(thumb_selector)}) : null;"
        "    let thumbUrl = pick(thumb);"
        "    if (!thumbUrl && thumbs[i]) thumbUrl = pick(thumbs[i]);"
        "    return {href: link.href || '', thumb: thumbUrl};"
        "  });"
        "  return JSON.stringify(pairs);"
        "})()"
    )
    jxa = (
        'const app = Application("com.brave.Browser");'
        'const windows = app.windows();'
        'if (windows.length === 0) throw new Error("Brave has no windows");'
        'const tab = windows[0].activeTab;'
        f'const expected = {json.dumps(expected)};'
        'const site = value => value.replace(/^https?:\\/\\//i, "")'
        '.split("/")[0].replace(/^www\\./i, "").toLowerCase();'
        'if (site(tab.url()) !== site(expected)) '
        'throw new Error("active Brave tab is on a different site");'
        f'tab.execute({{javascript: {json.dumps(page_script)}}});'
    )
    try:
        result = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", jxa],
            capture_output=True, text=True, timeout=15,
        )
    except Exception as error:
        return [], str(error)
    if result.returncode != 0:
        return [], result.stderr.strip()
    try:
        payload = json.loads(result.stdout.strip())
    except (ValueError, TypeError):
        return [], "Brave returned invalid data"
    if not isinstance(payload, list):
        return [], "Brave returned invalid data"
    pairs = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        href = item.get("href", "")
        thumb = item.get("thumb", "")
        if isinstance(href, str) and href:
            pairs.append({"href": href, "thumb": thumb if isinstance(thumb, str) else ""})
    return pairs, ""


def open_in_brave(url):
    """Open a URL in Brave Browser (non-blocking)."""
    try:
        subprocess.Popen(
            ["open", "-a", "Brave Browser", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except OSError:
        return False


def yt_dlp_probe(url):
    """Return yt-dlp metadata dict for a page URL, or None."""
    try:
        result = subprocess.run(
            [
                "yt-dlp", "--dump-single-json", "--skip-download",
                "--no-playlist", url,
            ],
            capture_output=True, text=True, timeout=90,
        )
    except Exception:
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def probe_thumbnail_urls(metadata):
    """Collect thumbnail URLs from yt-dlp metadata in preference order."""
    found = []
    seen = set()
    direct = metadata.get("thumbnail", "")
    if isinstance(direct, str) and direct:
        found.append(direct)
        seen.add(direct)
    for item in metadata.get("thumbnails", []) or []:
        if isinstance(item, dict):
            url = item.get("url", "")
        else:
            url = item
        if isinstance(url, str) and url and url not in seen:
            found.append(url)
            seen.add(url)
    return found


def fetch_thumbnail_png(image_url, referer=""):
    """Fetch a page preview image and return a resized PNG entirely in memory."""
    try:
        command = [
            "curl", "--fail", "--location", "--silent", "--show-error",
            "--max-time", str(THUMB_TIMEOUT),
            "--max-filesize", str(MAX_THUMB_BYTES),
            "--user-agent", USER_AGENT,
            "--header", "Accept: image/avif,image/webp,image/png,image/jpeg,image/*",
        ]
        if referer:
            command.extend(["--referer", referer])
        command.append(image_url)
        fetched = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=THUMB_TIMEOUT + 2,
        )
        if fetched.returncode != 0:
            return b""
        raw = fetched.stdout
        if not raw or len(raw) > MAX_THUMB_BYTES:
            return b""
        result = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "info",
                "-i", "pipe:0",
                "-frames:v", "1",
                "-vf",
                f"scale={THUMB_W}:{THUMB_H}:force_original_aspect_ratio=decrease,"
                f"pad={THUMB_W}:{THUMB_H}:(ow-iw)/2:(oh-ih)/2:black",
                "-f", "image2pipe", "-vcodec", "png", "pipe:1",
            ],
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=THUMB_TIMEOUT,
        )
    except Exception:
        return b""
    return result.stdout if result.returncode == 0 else b""


def fetch_local_video_thumbnail(path):
    """Extract a local-video thumbnail without modifying the file."""
    for seek in (5, 1, 0):
        try:
            result = subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-ss", str(seek),
                    "-i", path,
                    "-frames:v", "1",
                    "-vf",
                    f"scale={THUMB_W}:{THUMB_H}:"
                    "force_original_aspect_ratio=increase,"
                    f"crop={THUMB_W}:{THUMB_H}",
                    "-f", "image2pipe", "-vcodec", "png", "pipe:1",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=THUMB_TIMEOUT,
            )
        except Exception:
            continue
        if result.returncode == 0 and result.stdout:
            return result.stdout
    return b""


class GrabberApp:
    def __init__(self, root):
        self.root = root
        root.title("m3u8 grabber")
        root.geometry("520x560")
        root.minsize(420, 420)

        self.download_dir = os.path.expanduser("~/Downloads")
        self.url_var = StringVar()
        self.status_var = StringVar(value="Ready.")
        self.count_var = StringVar(value="0 videos")
        self.more_enabled_var = BooleanVar(value=True)
        self.load_more_enabled = True
        self.preview_filter_var = BooleanVar(value=True)
        self.tile_view_var = BooleanVar(value=False)
        self.more_link_var = StringVar(value=DEFAULT_LINK_SELECTOR)
        self.more_thumb_var = StringVar(value=DEFAULT_THUMB_SELECTOR)
        self.current_title = ""
        self.current_page_url = ""
        self.clipboard_last = ""
        self.clipboard_thread = None
        self.clipboard_stop = threading.Event()
        self.active_workers = []
        self.thumb_keep = {}
        self.thumb_counter = 0
        self.thumbnail_cache = {}
        self.gallery_item_count = 0
        self.added_page_keys = set()
        self.ignored_page_keys = set()
        self.gallery_items = []
        self.added_local_paths = set()
        self._tile_columns = 1
        self._layout_suspended = False

        self._build_ui()

        if not shutil.which("ffmpeg"):
            self.log("WARNING: ffmpeg not found. Install with: brew install ffmpeg")
        if not shutil.which("yt-dlp"):
            self.log("WARNING: yt-dlp not found. Install with: brew install yt-dlp")

        self.root.after(0, self._start_background_workers)

    def _start_background_workers(self):
        threading.Thread(target=self._load_settings_worker, daemon=True).start()
        self.clipboard_stop.clear()
        self.clipboard_thread = threading.Thread(
            target=self._clipboard_watcher, daemon=True)
        self.clipboard_thread.start()

    def _build_ui(self):
        from tkinter import ttk
        from tkinter import Entry, Label, Text, Frame, Canvas, Checkbutton

        self.root.config(bg=PANEL_BG)
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Dark.TButton", background="#3a3a3a", foreground="#ffffff",
                         borderwidth=0, focusthickness=0, padding=(10, 4))
        style.map("Dark.TButton",
                  background=[("active", "#4a4a4a"), ("pressed", "#2f2f2f")])
        style.configure(
            "Mini.TButton", background="#3a3a3a", foreground="#ffffff",
            borderwidth=0, focusthickness=0, padding=(6, 2),
            font=("Helvetica", 10)
        )
        style.map(
            "Mini.TButton",
            background=[("active", "#505050"), ("pressed", "#252525")]
        )
        style.configure("TScrollbar", background=PANEL_BG,
                         troughcolor=PANEL_BG, bordercolor=PANEL_BG,
                         arrowcolor="#ffffff", darkcolor=PANEL_BG,
                         lightcolor=PANEL_BG, gripcount=0)
        style.map("TScrollbar",
                  background=[("active", "#4a4a4a")],
                  arrowcolor=[("active", "#ffffff")])

        top = Frame(self.root, bg=PANEL_BG)
        top.pack(fill="x", padx=8, pady=(8, 4))

        Label(top, text="Page URL:", bg=PANEL_BG, fg="#ffffff").pack(anchor="w")
        row = Frame(top, bg=PANEL_BG)
        row.pack(fill="x", pady=(2, 4))
        self.entry = Entry(row, textvariable=self.url_var,
                           bg="#1c1c1c", fg="#ffffff", insertbackground="#ffffff",
                           relief="flat", bd=0, highlightthickness=1,
                           highlightbackground="#444", highlightcolor="#666")
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda _e: self.on_fetch())
        ttk.Button(row, text="Fetch", command=self.on_fetch,
                   style="Dark.TButton").pack(side="left", padx=(4, 0))

        Label(top, text="More link CSS selector:", bg=PANEL_BG,
              fg="#ffffff").pack(anchor="w", pady=(6, 0))
        link_row = Frame(top, bg=PANEL_BG)
        link_row.pack(fill="x", pady=(2, 4))
        self.link_entry = Entry(
            link_row, textvariable=self.more_link_var,
            bg="#1c1c1c", fg="#ffffff", insertbackground="#ffffff",
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground="#444", highlightcolor="#666",
        )
        self.link_entry.pack(side="left", fill="x", expand=True)
        self.link_entry.bind(
            "<FocusOut>", lambda _event: self._save_settings_async()
        )

        Label(top, text="More thumbnail CSS selector:", bg=PANEL_BG,
              fg="#ffffff").pack(anchor="w")
        thumb_row = Frame(top, bg=PANEL_BG)
        thumb_row.pack(fill="x", pady=(2, 4))
        self.thumb_entry = Entry(
            thumb_row, textvariable=self.more_thumb_var,
            bg="#1c1c1c", fg="#ffffff", insertbackground="#ffffff",
            relief="flat", bd=0, highlightthickness=1,
            highlightbackground="#444", highlightcolor="#666",
        )
        self.thumb_entry.pack(side="left", fill="x", expand=True)
        self.thumb_entry.bind(
            "<FocusOut>", lambda _event: self._save_settings_async()
        )

        row2 = Frame(top, bg=PANEL_BG)
        row2.pack(fill="x", pady=(2, 0))
        Checkbutton(
            row2, text="Load more videos",
            variable=self.more_enabled_var,
            command=self._update_more_buttons,
            bg=PANEL_BG, fg="#ffffff",
            activebackground=PANEL_BG, activeforeground="#ffffff",
            selectcolor="#1c1c1c", relief="flat", bd=0, highlightthickness=0,
        ).pack(side="left")
        Checkbutton(
            row2, text="Tile view",
            variable=self.tile_view_var,
            command=self._layout_gallery,
            bg=PANEL_BG, fg="#ffffff",
            activebackground=PANEL_BG, activeforeground="#ffffff",
            selectcolor="#1c1c1c", relief="flat", bd=0, highlightthickness=0,
        ).pack(side="left", padx=(10, 0))
        Checkbutton(
            row2, text="Filter previews",
            variable=self.preview_filter_var,
            command=self._save_settings_async,
            bg=PANEL_BG, fg="#ffffff",
            activebackground=PANEL_BG, activeforeground="#ffffff",
            selectcolor="#1c1c1c", relief="flat", bd=0, highlightthickness=0,
        ).pack(side="left", padx=(10, 0))
        Label(
            row2, textvariable=self.count_var,
            bg=PANEL_BG, fg="#9aa0a6",
        ).pack(side="left", padx=(10, 0))
        ttk.Button(row2, text="Choose folder…", command=self.on_choose_folder,
                   style="Dark.TButton").pack(side="right")
        self.folder_label = Label(row2, text=self._short_dir(self.download_dir),
                                  bg=PANEL_BG, fg="#9aa0a6")
        self.folder_label.pack(side="right", padx=(0, 6))

        mid = Frame(self.root, bg=PANEL_BG)
        mid.pack(fill=BOTH, expand=True, padx=8, pady=4)
        self.canvas = Canvas(
            mid, highlightthickness=0, bg=PANEL_BG,
            width=480, height=240, takefocus=True, yscrollincrement=24
        )
        self.gallery = Frame(self.canvas, bg=PANEL_BG)
        self.gallery.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.gallery_id = self.canvas.create_window((0, 0), window=self.gallery, anchor="nw")

        def _canvas_resized(event):
            self.canvas.itemconfig(self.gallery_id, width=event.width)
            if self.tile_view_var.get():
                self.root.after_idle(self._layout_gallery)
        self.canvas.bind("<Configure>", _canvas_resized)
        self.canvas.pack(side="left", fill=BOTH, expand=True)

        def _wheel(e):
            try:
                delta = e.delta
                if not delta:
                    return
                steps = max(1, min(5, abs(int(delta / 120)) or 1))
                self.canvas.yview_scroll(-steps if delta > 0 else steps, "units")
            except Exception:
                pass
            return "break"

        def _button_wheel(direction):
            def scroll(_event):
                self.canvas.yview_scroll(direction, "units")
                return "break"
            return scroll

        def _key_scroll(event):
            focused = self.root.focus_get()
            if focused is not None and focused.winfo_class() in (
                "Entry", "TEntry", "Text"
            ):
                return
            if event.keysym == "Up":
                self.canvas.yview_scroll(-1, "units")
            elif event.keysym == "Down":
                self.canvas.yview_scroll(1, "units")
            elif event.keysym == "Prior":
                self.canvas.yview_scroll(-1, "pages")
            elif event.keysym == "Next":
                self.canvas.yview_scroll(1, "pages")
            elif event.keysym == "Home":
                self.canvas.yview_moveto(0)
            elif event.keysym == "End":
                self.canvas.yview_moveto(1)
            return "break"

        self.canvas.bind_all("<MouseWheel>", _wheel)
        self.canvas.bind_all("<Button-4>", _button_wheel(-1))
        self.canvas.bind_all("<Button-5>", _button_wheel(1))
        for sequence in ("<Up>", "<Down>", "<Prior>", "<Next>", "<Home>", "<End>"):
            self.root.bind_all(sequence, _key_scroll)
        self.canvas.bind("<Button-1>", lambda _event: self.canvas.focus_set())
        self._gallery_buttons = []
        self._more_buttons = []

        bottom = Frame(self.root, bg=PANEL_BG)
        bottom.pack(fill="x", padx=8, pady=(4, 8))
        self.status_label = Label(bottom, textvariable=self.status_var,
                                  anchor="w", bg=PANEL_BG, fg="#ffffff")
        self.status_label.pack(fill="x")
        Label(bottom, text="Log:", bg=PANEL_BG, fg="#9aa0a6").pack(anchor="w")
        self.log_text = Text(bottom, height=6, state=DISABLED, wrap="word",
                             bg="#1c1c1c", fg="#ffffff", relief="flat", bd=0,
                             highlightthickness=1,
                             highlightbackground="#444", highlightcolor="#664",
                             insertbackground="#ffffff", padx=6, pady=4)
        self.log_text.pack(fill="x")

    def _short_dir(self, p):
        home = os.path.expanduser("~")
        if p == home:
            return "~"
        if p.startswith(home + os.sep):
            return "~" + p[len(home):]
        return p

    def set_status(self, msg):
        self.root.after(0, lambda: self.status_var.set(msg))

    def set_row_status(self, target, msg):
        status_var = target.get("_status_var") if isinstance(target, dict) else None
        if status_var is not None:
            self.root.after(0, lambda: status_var.set(msg))

    def log(self, msg):
        def _do():
            self.log_text.config(state=NORMAL)
            self.log_text.insert(END, msg.rstrip("\n") + "\n")
            self.log_text.see(END)
            self.log_text.config(state=DISABLED)
        self.root.after(0, _do)

    def clear_gallery(self):
        for b in self._gallery_buttons:
            try:
                b.destroy()
            except Exception:
                pass
        self._gallery_buttons = []
        self._more_buttons = []
        self.thumb_keep.clear()
        self.gallery_item_count = 0
        self.gallery_items = []
        self._update_gallery_count()

    def _layout_gallery(self):
        """Reflow existing gallery cards between list and tile layouts."""
        live_items = []
        for item in self.gallery_items:
            row = item["row"]
            try:
                if not row.winfo_exists():
                    continue
            except Exception:
                continue
            live_items.append(item)
            row.pack_forget()
            row.grid_forget()
            item["thumbnail"].pack_forget()
            item["content"].pack_forget()

        self.gallery_items = live_items
        tile_view = self.tile_view_var.get()
        if tile_view:
            available_width = max(1, self.canvas.winfo_width())
            max_columns = max(1, (available_width + THUMB_W - 1) // THUMB_W)
            columns = min(max_columns, max(1, len(live_items)))
        else:
            available_width = self.canvas.winfo_width()
            columns = 1
        previous_columns = self._tile_columns
        self._tile_columns = columns
        for column in range(max(previous_columns, columns)):
            self.gallery.grid_columnconfigure(
                column,
                weight=(0 if tile_view else (1 if column == 0 else 0)),
            )

        for index, item in enumerate(live_items):
            row = item["row"]
            thumbnail = item["thumbnail"]
            content = item["content"]
            text_label = item["text_label"]
            url_label = item["url_label"]
            description_label = item["description_label"]
            if tile_view:
                column = index % columns
                base_width, remainder = divmod(available_width, columns)
                cell_width = base_width + (1 if column < remainder else 0)
                cell_height = max(1, round(cell_width * 9 / 16))
                row.pack_propagate(False)
                row.configure(width=cell_width, height=cell_height)
                thumbnail.configure(width=cell_width, height=cell_height)
                if item.get("source_image") is not None:
                    zoom = max(
                        1,
                        (cell_width + THUMB_W - 1) // THUMB_W,
                        (cell_height + THUMB_H - 1) // THUMB_H,
                    )
                    zoom_images = item["zoom_images"]
                    if zoom not in zoom_images:
                        zoom_images[zoom] = item["source_image"].zoom(zoom, zoom)
                    item["image_label"].configure(image=zoom_images[zoom])
                item["tile_status_label"].place(x=4, rely=1.0, y=-4, anchor="sw")
                row.grid(row=index // columns, column=index % columns,
                         sticky="n", padx=0, pady=0)
                thumbnail.pack(anchor="center")
            else:
                row.pack_propagate(True)
                thumbnail.configure(width=LIST_THUMB_W, height=LIST_THUMB_H)
                if item.get("list_image") is not None:
                    item["image_label"].configure(image=item["list_image"])
                item["tile_status_label"].place_forget()
                row.pack(fill="x", pady=3, padx=2)
                thumbnail.pack(side="left", padx=(4, 6), pady=4)
                content.pack(side="left", fill="x", expand=True, padx=6, pady=8)
                text_label.configure(wraplength=270)
                url_label.configure(wraplength=270)
                if description_label is not None:
                    description_label.configure(wraplength=270)

    def add_gallery_button(self, label, target, thumbnail_png=b""):
        """Add a numbered gallery row; downloading requires an explicit click."""
        from tkinter import ttk
        from tkinter import Frame, Label
        self.gallery_item_count += 1
        label = f"{self.gallery_item_count}. {label}"
        row = Frame(self.gallery, relief="flat", bd=0, bg=PANEL_BG)

        thumbnail = Frame(
            row, width=LIST_THUMB_W, height=LIST_THUMB_H,
            bg="#1c1c1c", relief="flat", bd=0,
        )
        thumbnail.pack_propagate(False)
        image_label = Label(
            thumbnail, text="no preview", width=22, height=6,
            bg="#1c1c1c", fg="#777"
        )
        image_label.pack(fill="both", expand=True)

        is_local_file = bool(
            isinstance(target, dict) and target.get("local_path")
        )
        if not is_local_file:
            more_button = ttk.Button(
                thumbnail, text="More",
                command=lambda t=target: self.on_more(t),
                style="Mini.TButton",
            )
            if not self.more_enabled_var.get():
                more_button.configure(state=DISABLED)
            more_button.place(relx=1.0, rely=1.0, x=-4, y=-4, anchor="se")
            self._more_buttons.append(more_button)
        remove_button = ttk.Button(
            thumbnail, text="×",
            command=lambda r=row, t=target: self.remove_gallery_item(r, t),
            style="Mini.TButton", width=3,
        )
        remove_button.place(relx=1.0, x=-4, y=4, anchor="ne")

        content = Frame(row, bg=PANEL_BG)
        content.pack(side="left", fill="x", expand=True, padx=6, pady=8)
        text_label = Label(
            content, text=label, anchor="w", justify="left",
            bg=PANEL_BG, fg="#ffffff", font=("Helvetica", 12, "bold")
        )
        text_label.pack(fill="x")
        media_url = target.get("url", "") if isinstance(target, dict) else ""
        url_label = Label(
            content, text=media_url, anchor="w", justify="left",
            bg=PANEL_BG, fg="#7aa2d6", font=("Helvetica", 9), wraplength=270,
        )
        url_label.pack(fill="x", pady=(3, 0))
        description = (
            target.get("description", "") if isinstance(target, dict) else ""
        )
        description_label = None
        if description:
            description_label = Label(
                content, text=description, anchor="w", justify="left",
                bg=PANEL_BG, fg="#b7b7b7", font=("Helvetica", 9), wraplength=270,
            )
            description_label.pack(fill="x", pady=(3, 0))
        row_status = StringVar(value="")
        status_label = Label(
            content, textvariable=row_status, anchor="w", justify="left",
            bg=PANEL_BG, fg="#9aa0a6", font=("Helvetica", 10)
        )
        status_label.pack(fill="x", pady=(3, 0))
        tile_status_label = Label(
            thumbnail, textvariable=row_status, anchor="w", justify="left",
            bg="#111111", fg="#ffffff", font=("Helvetica", 9, "bold"),
            padx=4, pady=2,
        )
        if isinstance(target, dict):
            target["_status_var"] = row_status

        def _click(_event=None, t=target):
            self.on_stream_click(t)

        def _force_click(_event=None, t=target):
            self.on_stream_click(t, force=True)
            return "break"

        clickable = [
            row, thumbnail, image_label, content, text_label, url_label,
            status_label, tile_status_label,
        ]
        if description_label is not None:
            clickable.append(description_label)
        for w in clickable:
            w.bind("<Button-1>", _click)
            w.bind("<Command-Button-1>", _force_click)
            w.bind("<Enter>", lambda _e: row.config(bg=PANEL_BG_HOVER))
            w.bind("<Leave>", lambda _e: row.config(bg=PANEL_BG))

        self._gallery_buttons.append(row)
        self._gallery_buttons.append(thumbnail)
        self._gallery_buttons.append(image_label)
        self._gallery_buttons.append(content)
        self._gallery_buttons.append(text_label)
        self._gallery_buttons.append(url_label)
        if description_label is not None:
            self._gallery_buttons.append(description_label)
        self._gallery_buttons.append(status_label)
        self._gallery_buttons.append(tile_status_label)

        gallery_item = {
            "row": row,
            "thumbnail": thumbnail,
            "image_label": image_label,
            "content": content,
            "text_label": text_label,
            "url_label": url_label,
            "description_label": description_label,
            "tile_status_label": tile_status_label,
            "source_image": None,
            "list_image": None,
            "zoom_images": {},
        }
        self.gallery_items.append(gallery_item)
        if not self._layout_suspended:
            self._layout_gallery()
            self._update_gallery_count()

        if thumbnail_png:
            self.thumb_counter += 1
            thumb_id = self.thumb_counter
            try:
                image = PhotoImage(
                    data=base64.b64encode(thumbnail_png).decode("ascii"),
                    format="png",
                )
                list_image = image.subsample(2, 2)
                self.thumb_keep[thumb_id] = (image, list_image)
                gallery_item["source_image"] = image
                gallery_item["list_image"] = list_image
                gallery_item["zoom_images"] = {1: image}
                image_label.config(text="")
                image_label.image = image
                if not self._layout_suspended:
                    self._layout_gallery()
            except Exception:
                pass

    # ---- actions ----
    def _update_gallery_count(self):
        count = 0
        for item in self.gallery_items:
            try:
                if item["row"].winfo_exists():
                    count += 1
            except Exception:
                pass
        noun = "video" if count == 1 else "videos"
        self.count_var.set(f"{count} {noun}")

    def _update_more_buttons(self):
        self.load_more_enabled = self.more_enabled_var.get()
        state = NORMAL if self.more_enabled_var.get() else DISABLED
        for button in self._more_buttons:
            try:
                button.configure(state=state)
            except Exception:
                pass

    def on_more(self, target):
        if not self.more_enabled_var.get():
            self.set_status("More videos is disabled.")
            return
        source_url = target.get("page_url", "") if isinstance(target, dict) else ""
        if not source_url:
            self.set_status("No source page available.")
            return
        self.set_status("Opening source page in Brave…")
        self.log(f"More from: {source_url}")
        if not open_in_brave(source_url):
            self.log("Could not open Brave; scanning with yt-dlp only.")
            self._submit_url(source_url)
            return
        self.root.after(2500, lambda: self._submit_url(source_url))

    def remove_gallery_item(self, row, target):
        page_key = (
            target.get("page_key") if isinstance(target, dict) else ""
        ) or (
            page_identity_key(target.get("url", ""))
            if isinstance(target, dict) and target.get("url")
            else ""
        )
        if page_key:
            self.ignored_page_keys.add(page_key)
        try:
            row.destroy()
        except Exception:
            pass
        self.root.after_idle(self._refresh_gallery_after_remove)
        self.set_status("Removed junk video.")

    def _refresh_gallery_after_remove(self):
        self._layout_gallery()
        self._update_gallery_count()

    def _load_settings_worker(self):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as config_file:
                settings = json.load(config_file)
            saved_dir = settings.get("download_dir", "")
            if not isinstance(saved_dir, str) or not os.path.isdir(saved_dir):
                saved_dir = self.download_dir
            saved_link = settings.get("more_link_selector", "")
            saved_thumb = settings.get("more_thumb_selector", "")
            saved_preview_filter = settings.get("filter_previews", True)
        except (OSError, ValueError, TypeError):
            saved_dir = self.download_dir
            saved_link = ""
            saved_thumb = ""
            saved_preview_filter = True

        def apply_settings():
            self.download_dir = saved_dir
            self.folder_label.config(text=self._short_dir(saved_dir))
            if isinstance(saved_link, str) and saved_link.strip():
                self.more_link_var.set(saved_link)
            if isinstance(saved_thumb, str) and saved_thumb.strip():
                self.more_thumb_var.set(saved_thumb)
            self.preview_filter_var.set(bool(saved_preview_filter))
            self._start_folder_scan(saved_dir)

        self.root.after(0, apply_settings)

    def _save_settings_worker(self, settings):
        temp_path = f"{CONFIG_PATH}.{threading.get_ident()}.tmp"
        try:
            os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
            with open(temp_path, "w", encoding="utf-8") as config_file:
                json.dump(settings, config_file)
            os.replace(temp_path, CONFIG_PATH)
        except OSError as error:
            self.log(f"Could not remember settings: {error}")
            try:
                os.remove(temp_path)
            except OSError:
                pass

    def _save_settings_async(self):
        settings = {
            "download_dir": self.download_dir,
            "more_link_selector": self.more_link_var.get().strip(),
            "more_thumb_selector": self.more_thumb_var.get().strip(),
            "filter_previews": self.preview_filter_var.get(),
        }
        threading.Thread(
            target=self._save_settings_worker,
            args=(settings,),
            daemon=True,
        ).start()

    def on_choose_folder(self):
        d = filedialog.askdirectory(initialdir=self.download_dir,
                                    title="Choose download folder")
        if d:
            self.download_dir = d
            self.folder_label.config(text=self._short_dir(d))
            self._start_folder_scan(d)
            self._save_settings_async()

    def _start_folder_scan(self, folder):
        self.set_status("Loading saved video thumbnails…")
        threading.Thread(
            target=self._folder_scan_worker, args=(folder,), daemon=True,
        ).start()

    def _folder_scan_worker(self, folder):
        try:
            paths = []
            for current_dir, _child_dirs, filenames in os.walk(folder):
                for filename in filenames:
                    if filename.lower().endswith(LOCAL_VIDEO_EXTENSIONS):
                        paths.append(os.path.join(current_dir, filename))
            paths.sort(key=lambda path: path.lower())
        except OSError as error:
            self.log(f"Could not scan download folder: {error}")
            return

        results = []
        for candidate_path in paths:
            path = os.path.realpath(candidate_path)
            if path in self.added_local_paths:
                continue
            self.added_local_paths.add(path)
            thumbnail_png = fetch_local_video_thumbnail(path)
            filename = os.path.basename(path)
            target = {
                "url": path,
                "title": os.path.splitext(filename)[0],
                "description": "",
                "local_path": path,
                "output_ext": os.path.splitext(filename)[1].lstrip("."),
                "page_key": f"local:{path}",
            }
            results.append((filename, target, thumbnail_png))
        if results:
            self.root.after(
                0, self._add_local_gallery_batch, folder, results
            )
        else:
            self.set_status("Ready.")

    def _add_local_gallery_result(self, label, target, thumbnail_png):
        self.add_gallery_button(label, target, thumbnail_png)
        self.set_row_status(target, "Saved video · click to play")

    def _add_local_gallery_batch(self, folder, results):
        """Add startup folder thumbnails in one layout pass."""
        self._layout_suspended = True
        try:
            for label, target, thumbnail_png in results:
                self._add_local_gallery_result(
                    label, target, thumbnail_png
                )
        finally:
            self._layout_suspended = False
        self._layout_gallery()
        self._update_gallery_count()
        self.set_status("Ready.")
        self.log(f"Loaded {len(results)} existing video(s) from {folder}.")

    def _clipboard_watcher(self):
        last = self.clipboard_last
        last_count = None
        initialized = False
        while not self.clipboard_stop.is_set():
            change_count = clipboard_change_count()
            should_read = (
                change_count is None or not initialized
                or change_count != last_count
            )
            if not should_read:
                time.sleep(1)
                continue
            try:
                out = subprocess.run(
                    ["pbpaste"], capture_output=True, text=True, timeout=2
                )
                clip = out.stdout.strip() if out.returncode == 0 else ""
            except Exception:
                clip = ""

            changed = (
                initialized
                and (
                    (change_count is not None and change_count != last_count)
                    or (change_count is None and clip != last)
                )
            )
            if not initialized:
                last = clip
                self.clipboard_last = clip
                initialized = True
            elif changed:
                last = clip
                self.clipboard_last = clip
                if clip.lower().startswith(("http://", "https://")):
                    if is_image_url(clip):
                        self.set_status("Ignoring clipboard image URL.")
                    else:
                        self.root.after(
                            0, lambda c=clip: self._submit_url(c, from_clipboard=True),
                        )
            if change_count is not None:
                last_count = change_count
            time.sleep(1)

    def on_fetch(self):
        url = self.url_var.get().strip()
        if not url:
            return
        self._submit_url(url)

    def _submit_url(self, url, from_clipboard=False):
        if not shutil.which("yt-dlp"):
            self.log("yt-dlp missing. Install with: brew install yt-dlp")
            return
        self.set_status("Fetching page…")
        self.log(f"Fetching: {url}")
        load_more = self.more_enabled_var.get()
        filter_previews = self.preview_filter_var.get()
        self.load_more_enabled = load_more
        threading.Thread(
            target=self._fetch_worker,
            args=(url, load_more, filter_previews),
            daemon=True,
        ).start()

    def _build_target_from_probe(self, page_url, metadata, fallback_thumb=""):
        """Build a gallery target dict from yt-dlp metadata."""
        title = (metadata.get("title") or metadata.get("fulltitle")
                 or extract_title("") or fallback_title(page_url))
        duration = metadata.get("duration")
        if isinstance(duration, str):
            try:
                duration = float(duration)
            except ValueError:
                duration = None
        video_id = metadata.get("id") or ""
        thumb_urls = probe_thumbnail_urls(metadata)
        if fallback_thumb and fallback_thumb not in thumb_urls:
            thumb_urls.insert(0, fallback_thumb)
        stem = output_stem_for(page_url, title, video_id)
        return {
            "url": metadata.get("webpage_url") or page_url,
            "page_url": page_url,
            "title": title,
            "description": metadata.get("description", "") or "",
            "duration": duration,
            "output_stem": stem,
            "output_ext": "mp4",
            "thumbnail_urls": thumb_urls,
            "page_key": page_identity_key(page_url),
        }

    def _fetch_worker(
        self, url, load_more=True, filter_previews=True
    ):
        self.root.after(0, lambda: self.url_var.set(url))
        page_key = page_identity_key(url)
        if page_key in self.ignored_page_keys:
            self.set_status("Ignoring removed page.")
            self.log(f"Ignored removed page: {url}")
            return

        self.set_status("Probing page with yt-dlp…")
        self.log(f"Probing: {url}")
        metadata = yt_dlp_probe(url)
        if not metadata:
            self.set_status("yt-dlp could not extract this page.")
            self.log(f"yt-dlp failed to extract: {url}")
            return

        title = (metadata.get("title") or metadata.get("fulltitle")
                or fallback_title(url))
        duration = metadata.get("duration")
        if (
            filter_previews
            and isinstance(duration, (int, float))
            and duration <= MAX_PREVIEW_DURATION
        ):
            self.set_status(
                f"Ignoring {format_media_duration(duration)} preview"
            )
            self.log(
                f"Ignored short preview ({duration:.1f}s): {url}"
            )
            return

        if page_key in self.added_page_keys:
            self.set_status("Ignoring duplicate page.")
            self.log(f"Ignored duplicate page: {url}")
            return
        self.added_page_keys.add(page_key)
        if url == self.current_page_url:
            pass
        self.current_title = (metadata.get("title") or "")
        self.current_page_url = url
        self.log(f"Scanned: {title}")

        target = self._build_target_from_probe(url, metadata)
        thumbnail_png = self._load_thumbnail(target)
        self.root.after(
            0, self._add_gallery_result, title, target, thumbnail_png,
            not load_more,
        )

        if not load_more:
            self.set_status("Ready.")
            return

        self._discover_more(url, page_key, filter_previews)

    def _discover_more(
        self, primary_url, primary_key, filter_previews=True
    ):
        """Use Brave DOM + CSS selectors to find and probe related pages."""
        link_selector = self.more_link_var.get().strip() or DEFAULT_LINK_SELECTOR
        thumb_selector = self.more_thumb_var.get().strip() or DEFAULT_THUMB_SELECTOR
        self.set_status("Reading related links from Brave…")

        pairs, error = brave_dom_query(primary_url, link_selector, thumb_selector)
        if error:
            if "different site" in error or "no windows" in error:
                self.log("Opening page in Brave for related-link scan…")
                if open_in_brave(primary_url):
                    time.sleep(2.5)
                    pairs, error = brave_dom_query(
                        primary_url, link_selector, thumb_selector
                    )
            if error:
                self.log(f"Brave DOM scan unavailable: {error}")
                self.set_status("Ready. Click a stream to download.")
                return

        if not pairs:
            self.log("No related links matched the CSS selector.")
            self.set_status("Ready. Click a stream to download.")
            return

        self.log(f"Brave exposed {len(pairs)} related link(s).")
        queued = 0
        for pair in pairs:
            if queued >= MAX_VIDEOS_PER_SCAN:
                break
            href = pair.get("href", "")
            thumb = pair.get("thumb", "")
            if not href:
                continue
            parsed = urllib.parse.urlparse(href)
            if parsed.scheme not in ("http", "https"):
                continue
            if normalized_host(href) != normalized_host(primary_url):
                continue
            if is_image_url(href):
                continue
            key = page_identity_key(href)
            if key == primary_key:
                continue
            if key in self.ignored_page_keys or key in self.added_page_keys:
                continue
            self.added_page_keys.add(key)
            self.log(f"Following related page: {href}")
            self.set_status(
                f"Probing related page {queued + 1}/{MAX_VIDEOS_PER_SCAN}…"
            )
            related_meta = yt_dlp_probe(href)
            if not related_meta:
                self.log(f"yt-dlp could not extract: {href}")
                continue
            rel_duration = related_meta.get("duration")
            if (
                filter_previews
                and isinstance(rel_duration, (int, float))
                and rel_duration <= MAX_PREVIEW_DURATION
            ):
                self.log(
                    f"Ignored short preview ({rel_duration:.1f}s): {href}"
                )
                continue
            rel_title = (related_meta.get("title") or related_meta.get("fulltitle")
                          or fallback_title(href))
            rel_target = self._build_target_from_probe(href, related_meta, thumb)
            rel_thumb_png = self._load_thumbnail(rel_target)
            self.root.after(
                0, self._add_gallery_result, rel_title, rel_target,
                rel_thumb_png, False,
            )
            queued += 1
        self.set_status("Ready. Click a stream to download.")
        self.log(f"Scan complete: {queued} related video(s) added.")

    def _load_thumbnail(self, target):
        referer = target.get("page_url", "")
        for candidate in target.get("thumbnail_urls", []):
            png = self._get_thumbnail_png(candidate, referer)
            if png:
                return png
        return b""

    def _get_thumbnail_png(self, thumbnail_url, referer=""):
        if not thumbnail_url:
            return b""
        cache_key = (thumbnail_url, referer)
        if cache_key not in self.thumbnail_cache:
            thumbnail_png = fetch_thumbnail_png(thumbnail_url, referer)
            if thumbnail_png:
                self.thumbnail_cache[cache_key] = thumbnail_png
            return thumbnail_png
        return self.thumbnail_cache[cache_key]

    def _add_gallery_result(self, label, target, thumbnail_png, auto_download=False):
        self.add_gallery_button(label, target, thumbnail_png)
        if auto_download:
            self.log("Primary-only mode: starting download automatically.")
            self.root.after(100, lambda: self.on_stream_click(target))

    def on_stream_click(self, target, force=False):
        local_path = (
            target.get("local_path", "") if isinstance(target, dict) else ""
        )
        if local_path:
            if not os.path.isfile(local_path):
                self.set_row_status(target, "Local file is missing.")
                return
            self.set_row_status(target, "Opening in VLC…")
            try:
                subprocess.Popen(
                    ["open", "-a", "VLC", local_path],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                self.set_row_status(target, "Saved video · click to play")
            except OSError as error:
                self.set_row_status(target, "Could not open VLC.")
                self.log(f"VLC open failed: {error}")
            return
        if not shutil.which("yt-dlp"):
            self.set_row_status(target, "yt-dlp missing.")
            return
        if isinstance(target, dict) and target.get("_downloading"):
            self.set_row_status(target, "Download already running.")
            return
        page_url = target.get("url", "") if isinstance(target, dict) else ""
        if not page_url:
            return
        output_stem = (
            target.get("output_stem", "") or uuid.uuid4().hex
            if isinstance(target, dict) else uuid.uuid4().hex
        )
        output_ext = target.get("output_ext", "mp4") if isinstance(target, dict) else "mp4"
        referer = target.get("page_url", "") or page_url
        if not os.path.isdir(self.download_dir):
            try:
                os.makedirs(self.download_dir, exist_ok=True)
            except Exception as e:
                self.set_row_status(target, "Invalid download folder.")
                self.log(f"Bad download folder: {e}")
                return
        out_path = os.path.join(self.download_dir, f"{output_stem}.{output_ext}")
        if os.path.exists(out_path):
            self.set_row_status(target, "Duplicate: file already exists.")
            self.log(f"Ignoring duplicate file: {out_path}")
            return
        self.log(f"Downloading -> {out_path}")
        duration = target.get("duration") if isinstance(target, dict) else None
        if duration:
            self.log(f"Video duration: {format_media_duration(duration)}")
        self.set_row_status(target, "Queued for download…")
        if isinstance(target, dict):
            target["_downloading"] = True
        worker = self._yt_dlp_worker
        args = (page_url, out_path, referer, target, output_ext)
        t = threading.Thread(
            target=self._queued_download_worker,
            args=(worker, args, target, force), daemon=True,
        )
        t.start()
        self.active_workers.append(t)

    def _queued_download_worker(self, worker, args, target, force=False):
        if force:
            self.set_row_status(target, "Forced download starting…")
            try:
                worker(*args)
            except Exception as error:
                self.set_row_status(target, "Download failed · see log.")
                self.log(f"Download worker failed: {error}")
                if isinstance(target, dict):
                    target["_downloading"] = False
            return
        download_url = (
            target.get("page_url") or target.get("url") or ""
            if isinstance(target, dict)
            else ""
        )
        domain, slot = download_slot_for(download_url)
        self.set_row_status(target, f"Waiting for {domain} download slot…")
        with slot:
            self.set_row_status(target, "Starting download…")
            try:
                worker(*args)
            except Exception as error:
                self.set_row_status(target, "Download failed · see log.")
                self.log(f"Download worker failed: {error}")
                if isinstance(target, dict):
                    target["_downloading"] = False

    def _yt_dlp_worker(self, page_url, out_path, referer, target, output_ext):
        command = [
            "yt-dlp",
            "--no-playlist",
            "--no-overwrites",
            "--newline",
            "--progress",
            "--hls-prefer-native",
            "--abort-on-unavailable-fragments",
            "--referer", referer,
            "--add-header", "Accept:*/*",
            "--format", "best[height=1080]/best[height=720]/best",
            "--output", out_path,
        ]
        if output_ext == "mp4":
            command.extend([
                "--merge-output-format", "mp4",
                "--remux-video", "mp4",
            ])
        command.append(page_url)

        process = None
        tail = []
        try:
            process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1,
            )
            for raw_line in process.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                tail.append(line)
                if len(tail) > 200:
                    tail.pop(0)
                if line.startswith("[download]"):
                    progress = line[len("[download]"):].strip()
                    if progress:
                        self.set_row_status(target, progress)
            process.wait()
        except FileNotFoundError:
            self.set_row_status(target, "yt-dlp missing.")
            self.log("yt-dlp not found. Install with: brew install yt-dlp")
            return
        except Exception as error:
            self.set_row_status(target, "Download failed · see log.")
            self.log(f"yt-dlp failed to start: {error}")
            return
        finally:
            if isinstance(target, dict):
                target["_downloading"] = False

        valid_output = (
            process.returncode == 0
            and os.path.exists(out_path)
            and os.path.getsize(out_path) > 0
        )
        if valid_output and output_ext != "webp":
            self.set_row_status(target, "Validating downloaded video…")
            try:
                probe = subprocess.run(
                    [
                        "ffprobe", "-v", "error",
                        "-select_streams", "v:0",
                        "-show_entries", "stream=codec_name",
                        "-of", "default=noprint_wrappers=1:nokey=1",
                        out_path,
                    ],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, timeout=30,
                )
                valid_output = (
                    probe.returncode == 0 and bool(probe.stdout.strip())
                )
                if not valid_output:
                    detail = probe.stderr.strip() or "no readable video stream"
                    tail.append(f"Validation failed: {detail}")
            except Exception as error:
                valid_output = False
                tail.append(f"Validation failed: {error}")

        if valid_output:
            if isinstance(target, dict):
                target["local_path"] = out_path
                self.added_local_paths.add(os.path.realpath(out_path))
            self.set_row_status(target, "Download complete.")
            self.log(f"Download complete: {out_path}")
            try:
                subprocess.run(["open", "-a", "VLC", out_path], check=False)
            except Exception as error:
                self.log(f"Could not open downloaded file: {error}")
            return

        self.set_row_status(target, "Download failed · see log.")
        for line in (tail[-8:] or ["(no yt-dlp output)"]):
            self.log(line)
        if process.returncode:
            self.log(f"yt-dlp exited with code {process.returncode}.")
        else:
            self.log("Downloaded file failed video validation.")
        for partial_path in (out_path, out_path + ".part"):
            try:
                if os.path.exists(partial_path):
                    os.remove(partial_path)
            except OSError:
                pass


def main():
    root = Tk()
    app = GrabberApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
