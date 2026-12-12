# webpage2m3u

Turn a public web page that embeds a live stream into an **M3U playlist**
hosted on GitHub, so you can watch it in any IPTV player
(VLC, TiviMate, IPTV Smarters, Kodi, ...).

## How it works

```
web page with a stream          this repo                 your IPTV player
─────────────────────────       ─────────────────────     ─────────────────
https://example.com/live   ──▶  channels.json        ──▶  paste the raw
                                webpage2m3u.py            playlist.m3u link
                                playlist.m3u
```

1. You list your pages in `channels.json`.
2. `webpage2m3u.py` fetches each page and finds the publicly embedded
   stream URL (`.m3u8` HLS first, then `.mpd`, then `.mp4`).
3. It writes `playlist.m3u`.
4. A GitHub Action re-runs this every 6 hours (and whenever you edit
   `channels.json`), so the playlist stays fresh if a stream URL changes.
5. Your IPTV player loads the playlist from GitHub's raw link:

   ```
   https://raw.githubusercontent.com/<your-username>/webpage2m3u/main/playlist.m3u
   ```

> GitHub only hosts the playlist file — it does not proxy or re-stream
> the video. Your player connects directly to the original stream.

## The website

`index.html` is the website: paste a web page link, give the channel a
name, and it saves the channel to this repo through the GitHub API and
gives you back the raw `playlist.m3u` link for your IPTV player.

To put it online with GitHub Pages (free):

1. In the repo, go to **Settings → Pages**.
2. Under "Build and deployment", choose **Deploy from a branch**,
   branch `main`, folder `/ (root)`, and save.
3. After a minute the website is live at:

   ```
   https://<your-username>.github.io/webpage2m3u/
   ```

The website needs a GitHub token to save to your repo (a static page
has no server of its own). Create a
[fine-grained token](https://github.com/settings/personal-access-tokens/new)
for **only this repository** with **Contents: Read and write**. The
token is sent only to `api.github.com` from your browser.

## Add a channel

Edit `channels.json`. Each entry is either a page to extract from:

```json
[
  {
    "name": "My Channel",
    "page_url": "https://example.com/live",
    "group": "Live",
    "logo": "https://example.com/logo.png"
  }
]
```

...or a direct stream URL you already have:

```json
[
  {
    "name": "My Channel",
    "stream_url": "https://example.com/stream.m3u8",
    "group": "Live"
  }
]
```

Optional fields: `referer` and `user_agent`, for streams that check
those headers (written as `#EXTVLCOPT` lines many players understand).

Commit the change and the GitHub Action regenerates `playlist.m3u`.
You can also run it yourself from the repo's **Actions** tab
("Update playlist" → "Run workflow").

## Use it in your IPTV player

Add a playlist by URL and paste:

```
https://raw.githubusercontent.com/<your-username>/webpage2m3u/main/playlist.m3u
```

Replace `<your-username>` with your GitHub username. The repo must be
**public** for the raw link to work without a login in most players.

## Run locally

No dependencies — Python 3.10+ standard library only.

```bash
# One page -> playlist.m3u
python3 webpage2m3u.py "https://example.com/live" --name "My Channel"

# All channels in channels.json
python3 webpage2m3u.py --config channels.json --out playlist.m3u

# Tests
python3 -m unittest discover -s tests
```

## Limits — please read

- Only use this for streams **you own, have permission to use, or that
  are offered publicly for free**.
- It does **not** bypass DRM, paywalls, logins, or geo-blocking, and it
  will simply report "no stream found" for protected pages.
- Some pages load the stream with JavaScript after the page opens; a
  plain fetch won't see that URL. In that case, find the `.m3u8` link
  in your browser's developer tools (Network tab) and add it as a
  `stream_url` instead.
- If a stream URL contains a short-lived token, the scheduled Action
  keeps the playlist updated — shorten the cron interval in
  `.github/workflows/update-playlist.yml` if tokens rotate faster.
