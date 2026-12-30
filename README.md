# HouseDJ

HouseDJ is a self-hosted music player for Plex, Jellyfin, or both. This repository is the free server and the free Windows app. Each person runs the server next to their own music library. The Android app is a separate paid product and is not included here.

Browse artists, albums, genres, styles, moods, and decades, see albums released on this day in history, play and edit Plex playlists, sing along with karaoke lyrics, and start hit-focused sonic radio stations. The same server also serves the website, so a browser can play without the Android app.

## What is free

- The HouseDJ server
- The website served by that server
- The Windows desktop app
- The Stream Deck plugin

The Android app will be sold separately on Google Play. People you choose can still receive it free with a Play promo code. That store setup happens after the Android app is ready.

## Server setup

The server runs in Docker. On the first visit, HouseDJ asks whether to use Plex, Jellyfin, or both, and saves that choice. You can also put the same details in `.env` before starting it.

1. Find your Plex token:
   - Open Plex Web, pick any item, and choose **⋯ → Get Info → View XML**.
   - Copy the value after `X-Plex-Token=` in the address bar.
   - Use the server owner's token. The app uses it only to load shared library metadata and to find each listener's own active session and play history.
2. Create your config and fill it in:
   ```sh
   cp .env.example .env
   nano .env
   ```
   | Variable | Meaning |
   |---|---|
   | `PLEX_URL` | Your server, e.g. `http://192.168.1.10:32400`. Use the LAN IP, because `localhost` inside the container points at the container. |
   | `PLEX_TOKEN` | The token from step 1. |
   | `PLEX_MUSIC_LIBRARY` | Name of your music library. |
   | `PORT` | Web port, default `8088`. |
3. Start it and open `http://<server-ip>:8088`:
   ```sh
   docker compose up -d --build
   ```

Sonic analysis must be enabled in Plex (requires Plex Pass): **Settings → Library → Analyze audio tracks for sonic features**. Tracks without analysis still work through the fallbacks below.

## Sign-in

Everyone signs in with their own Plex account. Only accounts that have access to the music library get in. Each listener gets their own ratings, play counts, history, playlist, saved filters and recent stations. Sessions and preferences live in the `data` Docker volume and sessions last 30 days (`SESSION_DAYS`).

## Lyrics

The microphone button opens full-screen karaoke lyrics. The app uses the best-timed lyrics it finds in Plex or on [LRCLIB](https://lrclib.net). LRCLIB lookups send the song title and artist to that service. Set `LYRICS_ONLINE=false` to use Plex only.

## More features

- **Made for you** on Home has daily mixes and a weekly discovery mix for each listener.
- **Don't play this** in the ⋯ menu hides a song or artist from radio, mixes and recommendations. Undo it in **Settings** (account menu).
- **Settings** also holds streaming quality, crossfade, gapless playback and volume levelling, saved per device.
- Regular Plex playlists can be reordered by dragging, renamed and deleted. Plex fixes the order of smart playlists, so dragging there only changes your queue.
- Saved albums, followed artists and shared playlists are stored by this app.
- **Global Playlists** are playlists in the server owner's Plex account that everyone can play. Titles matching `GLOBAL_PLAYLISTS` (default ARIA) start global, and the owner can change any playlist from its ⋯ menu.
- **Stats & Wrapped** uses each listener's Plex play history.
- Starting playback on one of your devices pauses your other devices. Home can show what other listeners are playing, and each person can hide that in Settings. Shared playlists can be joined with an invite link that lasts 7 days.
- The devices button moves playback between your open browsers and starts a listening session. Behind a reverse proxy, allow WebSockets on `/api/live`. Opening HouseDJ on another device continues the song, position and queue from the device you last played on.
- Search tolerates typos and matches lyrics of three or more words. Plex lyrics for `LYRICS_INDEX_LIMIT` songs (default 3000, 0 disables) are indexed in the background, and any lyrics you open are added too.

## Desktop app and Stream Deck

The Windows app asks for your HouseDJ server address the first time it opens. Enter the address of the server you installed, for example `http://192.168.1.10:8088`.

Both downloads appear in **Settings → Apps & Stream Deck** when the files are in `/data/downloads` inside the container.

- Desktop: `cd desktop && npm install && ./build.sh` (needs the NSIS files electron-builder caches; run `npx electron-builder --win nsis` once to fetch them).
- Stream Deck: `PLAYWRIGHT=/path/to/playwright node streamdeck/build.js`.
- Publish: `docker exec housedj mkdir -p /data/downloads`, then `docker cp <file> housedj:/data/downloads/`.

The Stream Deck plugin asks for the same server address when you link it.

## How radio works

- A track passes if it meets **any** enabled rule: popularity (`ratingCount` ≥ 50,000), your rating (4★+) or your plays (3+). Switch to **Match all** to require every rule.
- **Put my favourites first** brings your rated and often-played songs forward. The heart button saves a 5★ rating to your Plex account.
- If fewer than 10 tracks pass, the app widens the sonic distance, then lowers the popularity bar, then pulls hits from similar artists and from the same mood, style or genre. Skip and recent-play exclusions are never relaxed.
- Plays are reported to Plex after half the track or 4 minutes of listening. Progress sent to the Plex dashboard stops at 80% so Plex doesn't count the same play twice.
- **Save → Sync to "Hits Radio" playlist** in the queue replaces the contents of `Hits Radio - Live` with the current and upcoming tracks.
- With **Endless** (or **Autoplay**) on in the queue, more tracks are added when three remain.
- The library is cached in memory for 15 minutes. Shortcuts: `/` to search, `Space` to play or pause.

Use HTTPS through a reverse proxy if you expose the app outside your LAN.

## Development

```sh
pip install -r requirements.txt pytest
pytest
```

To try the UI without Plex, run `uvicorn tests.mock_plex:app --port 32499` and start the app with `PLEX_URL=http://localhost:32499 PLEX_TV_URL=http://localhost:32499 PLEX_AUTH_URL=http://localhost:32499/auth PLEX_TOKEN=test-token uvicorn app.main:app`.
