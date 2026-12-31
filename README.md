# HouseDJ

HouseDJ is a self-hosted music player for a Plex or Jellyfin library. The music files stay in Plex or Jellyfin. HouseDJ runs beside that library and serves the website, the Windows app, and a test Android app.

![HouseDJ home](docs/screenshots/home.png)

## What you get

- The HouseDJ server, which also serves the website
- A Windows desktop app with tray controls and media keys
- A test Android app for this trial, with offline downloads and lock-screen controls
- A Stream Deck plugin

Ready-built installers are on the [latest release](https://github.com/ha11sy/housedj/releases/latest). The server itself is started from this repository with Docker.

## Screenshots

First visit, before the music server is connected:

![Connect Plex or Jellyfin](docs/screenshots/setup.png)

Artists in the library:

![Artist library](docs/screenshots/artists.png)

Search, playback, and the queue:

![Search and queue](docs/screenshots/playing.png)

Settings, including app downloads once the installer files are in place:

![Settings](docs/screenshots/settings.png)

## 1. Host the music

HouseDJ does not store songs. Put the music in Plex or Jellyfin first, then point HouseDJ at that server.

**Plex.** Install Plex Media Server, add a music library, and let it finish scanning. Sonic analysis is optional and needs Plex Pass: **Settings → Library → Analyze audio tracks for sonic features**. Tracks without analysis still play.

**Jellyfin.** Install Jellyfin, add a music library, and let the scan finish. If Jellyfin is not installed yet, this repository includes a Docker example:

```sh
cd examples/jellyfin
MUSIC_DIR=/path/to/Music docker compose up -d
```

Then open `http://<server-ip>:8096`, create the Jellyfin admin account, and add a library named `Music` whose folder is `/music`. Use the machine's LAN address. `localhost` inside Docker is the container, not the other server.

## 2. Install the HouseDJ server

You need Docker and Docker Compose on the machine that will run HouseDJ. That machine must be able to reach Plex or Jellyfin.

```sh
git clone https://github.com/ha11sy/housedj.git
cd housedj
cp .env.example .env
```

Leave the library details in `.env` blank if you want the setup screen. `PORT` defaults to `8088`.

Download these files from the [latest release](https://github.com/ha11sy/housedj/releases/latest) into the `downloads` folder:

- `HouseDJ-Setup.exe`
- `HouseDJ.apk`
- `app.housedj.streamDeckPlugin`

Then start the server:

```sh
docker compose up -d --build
```

Open `http://<server-ip>:8088`.

On the setup screen choose Plex or Jellyfin. HouseDJ uses one music server, not both.

- Plex needs the server address, for example `http://192.168.1.10:32400`, and the server owner's token. In Plex Web, open any item, choose **⋯ → Get Info → View XML**, and copy the value after `X-Plex-Token=`.
- Jellyfin needs the server address, for example `http://192.168.1.10:8096`, and a Jellyfin username and password.

Save, then sign in. Each person signs in with their own account on that same server. Only accounts that can see the music library get in.

The first library load can take a minute on a large collection. The page says it is loading the music library while that happens.

## 3. Windows app

1. Download `HouseDJ-Setup.exe` from the release, or from **Settings → Apps & Stream Deck** after the file is in `downloads`.
2. Run the installer.
3. The first time it opens, enter the HouseDJ address, for example `http://192.168.1.10:8088`.

The app is unsigned, so Windows may ask you to confirm that you want to run it.

## 4. Android test app

This APK is a test build for this trial. It is not a Play Store release.

1. Download `HouseDJ.apk` from the release, or from Settings after the file is in `downloads`.
2. On the phone, allow installs from the browser or Files app that opened the APK.
3. Open HouseDJ and enter the server address, for example `http://192.168.1.10:8088`. The phone and the server need to be on the same network, or the server needs to be reachable another way.

The phone app can download albums and playlists for listening offline.

## 5. Stream Deck

1. Download `app.housedj.streamDeckPlugin` and open it to install.
2. In HouseDJ, open **Settings → Apps & Stream Deck** and choose **Get code**.
3. Enter the HouseDJ server address and that code in the Stream Deck key. The code lasts 10 minutes.

## Using it

- Browse artists, albums, genres, and decades, or search songs, artists, albums, and lyrics.
- Heart a song to like it. On Plex that saves the rating to the Plex account.
- Radio builds hit-focused stations from the library. A track is kept when it meets any enabled rule: popularity, your rating, or your plays.
- The queue can keep adding songs with Autoplay. The devices button moves playback to another open HouseDJ window. Starting playback on one device pauses your other devices.
- **Your Library** shows likes, saved albums, follows, and playlists. Until something is saved, it opens the artist list and says why.
- Lyrics come from Plex or Jellyfin when they are there, and otherwise from [LRCLIB](https://lrclib.net). Set `LYRICS_ONLINE=false` in `.env` to stay on the library server only.

Sessions and each listener's HouseDJ data live in the Docker volume. They are not the music files.

## If something does not connect

- Use the LAN address of each server. From inside the HouseDJ container, `localhost` is HouseDJ itself.
- If the setup screen cannot reach Jellyfin, open `http://<jellyfin-ip>:8096` from the HouseDJ machine and check that the music library has finished scanning.
- The Windows app, the phone, and Stream Deck all need the HouseDJ address, not the Plex or Jellyfin address.
- App downloads appear in Settings only when the installer files are in the `downloads` folder before the server starts. If you add them later, run `docker compose up -d` again.

## Build the apps yourself

The release files are enough to install. To rebuild them:

- Windows: `cd desktop && npm install && ./build.sh`. This needs the NSIS files electron-builder caches. Run `npx electron-builder --win nsis` once if the build cannot find `makensis`.
- Android: install a JDK and the Android SDK, create `android/keystore.properties`, then run `android/build.sh`. Keep that keystore if later test builds should install as updates.
- Stream Deck: `PLAYWRIGHT=/path/to/playwright node streamdeck/build.js`.

## Development

```sh
pip install -r requirements.txt pytest
pytest
```
