#!/usr/bin/env python3
"""
webpage2m3u - turn a public web page that embeds a stream into an M3U playlist.

What it does:
  1. Fetches a web page (or takes a direct stream URL).
  2. Looks for publicly embedded stream URLs (.m3u8 HLS, .mpd DASH, .mp4).
  3. Writes an .m3u playlist you can paste into an IPTV player
     (VLC, TiviMate, IPTV Smarters, Kodi, etc.).

What it does NOT do:
  - It does not bypass DRM, paywalls, logins, or geo-blocking.
  - Only use it for streams you own, have permission to use,
    or that are offered publicly for free.

Examples:
  # One page -> playlist.m3u
  python3 webpage2m3u.py "https://example.com/live" --name "My Channel"

  # Direct stream URL
  python3 webpage2m3u.py "https://example.com/stream.m3u8" --name "My Channel"

  # Many channels from channels.json (used by the GitHub Action)
  python3 webpage2m3u.py --config channels.json --out playlist.m3u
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

# Absolute URLs ending in a stream extension (query string allowed).
ABS_STREAM_RE = re.compile(
    r"https?://[^\s\"'<>\\]+?\.(?:m3u8|mpd|mp4)(?:\?[^\s\"'<>\\]*)?",
    re.IGNORECASE,
)
# Relative / root-relative stream paths, e.g. /live/stream.m3u8?token=abc
REL_STREAM_RE = re.compile(
    r"(?<=[\"'=(])((?:/|\./|\.\./)[^\s\"'<>\\]+?\.(?:m3u8|mpd|mp4)(?:\?[^\s\"'<>\\]*)?)",
    re.IGNORECASE,
)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def is_direct_stream(url: str) -> bool:
    path = urllib.parse.urlparse(url).path.lower()
    return path.endswith(STREAM_EXTENSIONS)


def clean_candidate(raw: str) -> str:
    """Undo the escaping web pages commonly apply to stream URLs."""
    url = html.unescape(raw.strip())
    url = url.replace("\\/", "/").replace("\\u0026", "&").replace("\\u003d", "=")
    # Trim trailing punctuation that is almost never part of the URL.
    return url.rstrip(").,;]")


def extract_streams(page_text: str, base_url: str) -> list[str]:
    """Find stream URLs in page HTML/JS, best format first, de-duplicated."""
    text = page_text.replace("\\/", "/")
    found: list[str] = []

    for match in ABS_STREAM_RE.finditer(text):
        found.append(clean_candidate(match.group(0)))
    for match in REL_STREAM_RE.finditer(text):
        found.append(urllib.parse.urljoin(base_url, clean_candidate(match.group(1))))

    seen: set[str] = set()
    unique: list[str] = []
    for url in found:
        if url not in seen:
            seen.add(url)
            unique.append(url)

    # Prefer HLS (.m3u8) for IPTV players, then DASH, then plain MP4.
    rank = {".m3u8": 0, ".mpd": 1, ".mp4": 2}
    unique.sort(key=lambda u: rank.get(Path(urllib.parse.urlparse(u).path.lower()).suffix, 3))
    return unique


def extract_title(page_text: str) -> str | None:
    match = TITLE_RE.search(page_text)
    if not match:
        return None
    title = html.unescape(re.sub(r"\s+", " ", match.group(1))).strip()
    return title or None


def fetch_page(url: str, user_agent: str, referer: str | None, timeout: int = 20) -> str:
    headers = {"User-Agent": user_agent, "Accept": "text/html,*/*"}
    if referer:
        headers["Referer"] = referer
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def resolve_channel(channel: dict) -> dict:
    """Return a channel dict with a concrete stream_url, or raise ValueError."""
    name = channel.get("name") or "Channel"
    user_agent = channel.get("user_agent") or DEFAULT_USER_AGENT
    referer = channel.get("referer")

    if channel.get("stream_url"):
        return {**channel, "name": name, "stream_url": channel["stream_url"]}

    page_url = channel.get("page_url") or channel.get("url")
    if not page_url:
        raise ValueError(f"{name}: needs either 'page_url' or 'stream_url'")

    if is_direct_stream(page_url):
        return {**channel, "name": name, "stream_url": page_url}

    page_text = fetch_page(page_url, user_agent, referer)
    streams = extract_streams(page_text, page_url)
    if not streams:
        raise ValueError(
            f"{name}: no public .m3u8/.mpd/.mp4 stream found on {page_url}. "
            "The page may load the stream with JavaScript, require a login, "
            "or protect it with DRM - this tool cannot (and will not) bypass that."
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
        # Headers some players (VLC, TiviMate) understand.
        if channel.get("referer"):
            lines.append(f'#EXTVLCOPT:http-referrer={channel["referer"]}')
        if channel.get("user_agent"):
            lines.append(f'#EXTVLCOPT:http-user-agent={channel["user_agent"]}')
        lines.append(channel["stream_url"])
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("urls", nargs="*", help="Web page URL(s) or direct stream URL(s)")
    parser.add_argument("--name", help="Channel name (single URL only)")
    parser.add_argument("--logo", help="Channel logo URL (single URL only)")
    parser.add_argument("--group", help='Group title, e.g. "Live" (single URL only)')
    parser.add_argument("--referer", help="Referer header the stream expects, if any")
    parser.add_argument("--config", default=None, help="channels.json file with many channels")
    parser.add_argument("--out", default="playlist.m3u", help="Output playlist (default: playlist.m3u)")
    args = parser.parse_args(argv)

    channels_in: list[dict] = []
    if args.config:
        channels_in.extend(json.loads(Path(args.config).read_text(encoding="utf-8")))
    for url in args.urls:
        channels_in.append(
            {
                "name": args.name,
                "page_url": url,
                "logo": args.logo,
                "group": args.group,
                "referer": args.referer,
            }
        )
    if not channels_in:
        parser.error("give at least one URL, or --config channels.json")

    resolved, failures = [], []
    for channel in channels_in:
        try:
            resolved.append(resolve_channel(channel))
        except (ValueError, urllib.error.URLError, TimeoutError) as exc:
            failures.append(str(exc))

    for failure in failures:
        print(f"WARNING: {failure}", file=sys.stderr)
    if not resolved:
        print("No channels resolved - playlist not written.", file=sys.stderr)
        return 1

    Path(args.out).write_text(build_playlist(resolved), encoding="utf-8")
    print(f"Wrote {args.out} with {len(resolved)} channel(s):")
    for channel in resolved:
        print(f"  - {channel['name']}: {channel['stream_url']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
