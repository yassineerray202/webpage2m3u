#!/usr/bin/env python3
"""Extract publicly exposed live stream URLs from web pages and build an M3U.

Supports direct HLS/DASH/MP4 URLs, URLs embedded in HTML/JavaScript, and
public player requests observed by headless Chromium (Playwright).

It does not bypass DRM, authentication, paywalls, geo-restrictions, or access
controls. Use only streams you own or are authorized to access.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

STREAM_EXTENSIONS = (".m3u8", ".mpd", ".mp4")
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
ABS_STREAM_RE = re.compile(
    r"https?://[^\s\"'<>\\]+?\.(?:m3u8|mpd|mp4)(?:\?[^\s\"'<>\\]*)?",
    re.I,
)
REL_STREAM_RE = re.compile(
    r"""(?<=[\"'=(])((?:/|\./|\.\./)[^\s\"'<>\\]+?\.(?:m3u8|mpd|mp4)(?:\?[^\s\"'<>\\]*)?)""",
    re.I,
)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
MANIFEST_TYPES = (
    "application/vnd.apple.mpegurl",
    "application/x-mpegurl",
    "application/mpegurl",
    "application/dash+xml",
)


def is_direct_stream(url: str) -> bool:
    return urllib.parse.urlparse(url).path.lower().endswith(STREAM_EXTENSIONS)


def clean_candidate(raw: str) -> str:
    value = html.unescape(raw.strip())
    value = (value.replace("\\/", "/").replace("\\u0026", "&")
             .replace("\\u003d", "=").replace("\\u002f", "/"))
    return value.rstrip(").,;]}")


def rank_url(url: str) -> int:
    path = urllib.parse.urlparse(url).path.lower()
    for index, ext in enumerate(STREAM_EXTENSIONS):
        if path.endswith(ext):
            return index
    return 3


def unique_streams(candidates: list[str], base_url: str) -> list[str]:
    found: list[str] = []
    for raw in candidates:
        value = clean_candidate(raw)
        if value.startswith(("/", "./", "../")):
            value = urllib.parse.urljoin(base_url, value)
        parsed = urllib.parse.urlparse(value)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            if is_direct_stream(value) or any(
                marker in value.lower() for marker in ("m3u8", ".mpd", ".mp4")
            ):
                found.append(value)
    unique = list(dict.fromkeys(found))
    return sorted(unique, key=rank_url)


def extract_streams(page_text: str, base_url: str) -> list[str]:
    text = page_text.replace("\\/", "/")
    candidates = [m.group(0) for m in ABS_STREAM_RE.finditer(text)]
    candidates += [m.group(1) for m in REL_STREAM_RE.finditer(text)]
    # Also decode common JSON/HTML escaping before scanning a second time.
    decoded = clean_candidate(text)
    candidates += [m.group(0) for m in ABS_STREAM_RE.finditer(decoded)]
    return unique_streams(candidates, base_url)


def extract_title(page_text: str) -> str | None:
    match = TITLE_RE.search(page_text)
    if not match:
        return None
    title = html.unescape(re.sub(r"\s+", " ", match.group(1))).strip()
    return title or None


def fetch_page(url: str, user_agent: str, referer: str | None, timeout: int = 25) -> str:
    headers = {"User-Agent": user_agent, "Accept": "text/html,*/*"}
    if referer:
        headers["Referer"] = referer
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def browser_extract(url: str, user_agent: str, referer: str | None,
                    timeout_ms: int = 30000) -> list[str]:
    """Observe requests made by a public player; no login or DRM workarounds."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Install it with "
            "'pip install playwright' and 'playwright install chromium'."
        ) from exc

    observed: list[str] = []
    manifest_urls: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=user_agent,
            ignore_https_errors=True,
            extra_http_headers={"Referer": referer} if referer else {},
        )
        page = context.new_page()

        def on_request(request):
            observed.append(request.url)

        def on_response(response):
            try:
                content_type = response.headers.get("content-type", "").lower()
                if any(kind in content_type for kind in MANIFEST_TYPES):
                    manifest_urls.append(response.url)
            except Exception:
                pass

        page.on("request", on_request)
        page.on("response", on_response)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(5000)
            # Read player/iframe/resource URLs already exposed by the page.
            for frame in page.frames:
                try:
                    data = frame.evaluate("""() => ({
                      urls: [
                        ...Array.from(document.querySelectorAll('video,source'))
                          .map(e => e.currentSrc || e.src).filter(Boolean),
                        ...Array.from(document.querySelectorAll('iframe'))
                          .map(e => e.src).filter(Boolean),
                        ...performance.getEntriesByType('resource').map(e => e.name)
                      ],
                      html: document.documentElement.outerHTML
                    })""")
                    observed.extend(data.get("urls", []))
                    observed.extend(extract_streams(data.get("html", ""), frame.url))
                except Exception:
                    continue
            # Some public players only request the manifest after playback starts.
            try:
                page.evaluate("""() => {
                  for (const video of document.querySelectorAll('video')) {
                    const p = video.play();
                    if (p && p.catch) p.catch(() => {});
                  }
                }""")
            except Exception:
                pass
            page.wait_for_timeout(10000)
        except Exception as exc:
            print(f"Browser note for {url}: {exc}", file=sys.stderr)
        finally:
            browser.close()

    # MIME-typed manifests can have extensionless or signed endpoint URLs.
    valid_manifests = [u for u in manifest_urls if urllib.parse.urlparse(u).scheme in ("http", "https")]
    return sorted(set(unique_streams(observed, url) + valid_manifests), key=rank_url)


def resolve_channel(channel: dict, use_browser: bool = True) -> dict:
    name = channel.get("name") or "Channel"
    user_agent = channel.get("user_agent") or DEFAULT_USER_AGENT
    referer = channel.get("referer")

    direct = channel.get("stream_url")
    if direct:
        return {**channel, "name": name, "stream_url": direct}

    page_url = channel.get("page_url") or channel.get("url")
    if not page_url:
        raise ValueError(f"{name}: needs either 'page_url' or 'stream_url'")
    if is_direct_stream(page_url):
        return {**channel, "name": name, "stream_url": page_url}

    candidates: list[str] = []
    page_text = ""
    try:
        page_text = fetch_page(page_url, user_agent, referer)
        candidates.extend(extract_streams(page_text, page_url))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"HTML fetch note for {name}: {exc}", file=sys.stderr)

    # Browser network inspection catches JS-created players and iframe streams.
    if use_browser:
        try:
            candidates.extend(browser_extract(page_url, user_agent, referer))
        except Exception as exc:
            print(f"Browser extraction note for {name}: {exc}", file=sys.stderr)

    streams = unique_streams(candidates, page_url)
    if not streams:
        raise ValueError(
            f"{name}: no public HLS/DASH/MP4 stream was exposed by {page_url}. "
            "The player may need an authorized session, may use DRM, or may "
            "load its stream through a protected/private API. This tool will "
            "not bypass those protections."
        )
    if not channel.get("name"):
        name = extract_title(page_text) or name
    return {**channel, "name": name, "stream_url": streams[0]}


def build_playlist(channels: list[dict]) -> str:
    lines = ["#EXTM3U"]
    for channel in channels:
        attrs = []
        if channel.get("logo"):
            attrs.append(f'tvg-logo="{channel["logo"]}"')
        if channel.get("group"):
            attrs.append(f'group-title="{channel["group"]}"')
        attr_text = (" " + " ".join(attrs)) if attrs else ""
        lines.append(f'#EXTINF:-1{attr_text},{channel["name"]}')
        if channel.get("referer"):
            lines.append(f'#EXTVLCOPT:http-referrer={channel["referer"]}')
        if channel.get("user_agent"):
            lines.append(f'#EXTVLCOPT:http-user-agent={channel["user_agent"]}')
        lines.append(channel["stream_url"])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("urls", nargs="*", help="Web page URL(s) or direct stream URL(s)")
    parser.add_argument("--name", help="Channel name (single URL only)")
    parser.add_argument("--logo", help="Channel logo URL (single URL only)")
    parser.add_argument("--group", help="Group title (single URL only)")
    parser.add_argument("--referer", help="Optional Referer header")
    parser.add_argument("--config", help="JSON file containing channel objects")
    parser.add_argument("--out", default="playlist.m3u", help="Output playlist")
    parser.add_argument("--no-browser", action="store_true",
                        help="Use HTML extraction only; do not launch Chromium")
    args = parser.parse_args(argv)

    channels_in: list[dict] = []
    if args.config:
        channels_in.extend(json.loads(Path(args.config).read_text(encoding="utf-8")))
    for url in args.urls:
        channels_in.append({
            "name": args.name, "page_url": url, "logo": args.logo,
            "group": args.group, "referer": args.referer,
        })
    if not channels_in:
        parser.error("give at least one URL, or --config channels.json")

    resolved, failures = [], []
    for channel in channels_in:
        try:
            item = resolve_channel(channel, use_browser=not args.no_browser)
            resolved.append(item)
            print(f"FOUND: {item['name']} -> {item['stream_url']}")
        except Exception as exc:
            failures.append(str(exc))

    for failure in failures:
        print(f"WARNING: {failure}", file=sys.stderr)
    if not resolved:
        print("No channels resolved - playlist not written.", file=sys.stderr)
        return 1

    Path(args.out).write_text(build_playlist(resolved), encoding="utf-8")
    print(f"Wrote {args.out} with {len(resolved)} channel(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
