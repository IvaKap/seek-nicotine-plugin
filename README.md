# Seek, a plugin for Nicotine+

Let your wishlist download itself, find out if that FLAC is really a FLAC, see what you are missing from a label, and search by pasting a link.

**[Download](https://github.com/IvaKap/seek-nicotine-plugin/releases)** · [Install](#installing) · [Report something](https://github.com/IvaKap/seek-nicotine-plugin/issues/new/choose)

![A wish that has been downloaded, with its spectrogram and the buttons Keep and Reject](docs/wishes.png)

> **This is a beta.** It is made and used on a Mac. On Windows and Linux an automatic test opens Nicotine+ and tries the main parts, but no person has used it there yet, so [please tell me how it goes](#helping-out).

## What it does

**Downloads your wishes, and waits for your OK.** Add what you are looking for to the Nicotine+ wishlist, for example `Artist Title`. Open the new **Seek** tab and turn on **Download my wishes automatically**. Seek then takes the best copy your wishlist finds, checks it, and shows it to you with its spectrogram:

- **Keep** moves it to your download folder and takes the wish off your list.
- **Reject** moves it to the trash, and Seek looks for another copy. It never offers you the rejected one again.

Until you decide, files wait in a folder called `Seek - waiting for review` inside your download folder.

Select a wish to choose between one track, a whole release, or nothing. In the plugin's settings you can ask for lossless files only, or set the lowest bitrate for MP3s. Seek prefers lossless files, then people who can send right away, then people you have downloaded from before.

Good to know:

- It is off until you turn it on, and works while Nicotine+ is open.
- Nicotine+ searches for one wish at a time, at the pace the Soulseek server allows. A long wishlist can take hours to get through.
- Seek only takes files that carry the name of your wish. It skips remixes, edits and live versions unless your wish asks for them, and MP3s that do not state their bitrate.
- Releases split into CD1 and CD2 folders are not found yet.

![Three suggestions above the search results, and two files marked as fake](docs/search.png)

**Picks the best search results.** Above the results you see up to three suggestions, each with a Download button: the best copy overall, the one that arrives fastest, and the best whole release. For a release, Seek also fetches the cover and any missing tracks. If the folder turns out to be a big pile of other music, it only downloads the tracks it showed you. The **Views** button keeps filters and columns you use often. "Lossless, can send now" is already there, and you can save your own.

**Warns about fake quality before you download.** A 320 kbps MP3 of five minutes cannot be 5 MB. When size and claim do not fit, the result says `⚠ ~128, says 320`, and Seek never picks such a file by itself. This only catches files that lie about their size. An MP3 that was converted *up* to 320 has the size of a real one, and only shows after downloading, in the check below.

![The releases of a label, marked with what you have and what is on your wishlist](docs/catalogues.png)

**Shows what you are missing from a label or artist.** Open **Catalogues** in the Seek tab and paste the address of a Bandcamp or Discogs page. Seek lists everything on it and marks what you have, going by the names of your files. It looks in your downloads and shared folders, and in one more folder you can choose in the settings. Select what you want and click **Add to Wishlist**. **Look for New Releases** marks what came out since the last time. Discogs needs a free token (see the table below).

**Imports playlists and wantlists.** Click **Import…** in the Seek tab and paste a link to a YouTube playlist or a Discogs wantlist. Seek shows what it would search for next to the original title, so you can untick or correct anything before it goes on your wishlist. Videos become single tracks and Discogs records become whole releases.

| List | What you need |
|---|---|
| YouTube playlist, up to 15 videos | Nothing. The playlist has to be public or unlisted |
| Longer YouTube playlist | A free [YouTube Data API key](https://console.cloud.google.com/apis/library/youtube.googleapis.com) |
| Your private playlists and Liked videos | [Your own Google sign-in](#your-private-youtube-playlists), about ten minutes to set up |
| Discogs wantlist and catalogues | A free [Discogs token](https://www.discogs.com/settings/developers) |

Paste the key or token in **Preferences → Plugins → Seek → Settings**. YouTube does not share mixes and Watch later with any program.

**Checks the quality of what you download.** When a song finishes, Seek looks at how high the sound in it reaches. MP3s throw away the highest sounds, and turning one into a FLAC does not bring them back. The result appears next to "Finished" in your downloads:

| You see | It means |
|---|---|
| ✓ full range | Looks like real lossless audio |
| ✓ fits 320 kbps | The MP3 is as good as it says |
| · fades by 17 kHz | Little up there, but no sign of converting. Common in old or dark recordings |
| ⚠ stops at 16 kHz | Cut off sharply. It was probably converted from a smaller file |

Right-click any finished download and choose **Check Quality…** to see the spectrogram and an explanation. Make the window bigger to see more.

This is a hint, not proof. Tried on 39 real recordings and 39 copies made from MP3 and AAC, it noticed 36 of the copies and suspected one of the real recordings. Seek never deletes or hides anything because of it. Listen, look, and decide for yourself.

**Fixes tags and covers.** Select finished music in your downloads, right-click, and choose **Fix Tags and Cover…**. Seek looks the release up on [MusicBrainz](https://musicbrainz.org) and shows every change next to what is there now. Untick or correct what you like. Nothing is written until you click **Apply**, and **Undo** puts the tags and cover back as long as the window is open. Small and brand new releases are often not on MusicBrainz.

**Sorts finished music into folders,** if you want. Turn it on in the settings, and finished music moves to `Artist/Year - Album` inside your download folder, going by its tags. Music without tags stays where it is, and nothing is ever replaced.

**Notices stuck downloads.** A download that stops moving says `Stuck for 3 min` as its status. After 10 minutes, or as long as you choose, Seek drops the connection so that Nicotine+ tries again. It leaves queued downloads alone, because giving up would cost you your place.

**Turns links into searches.** Paste a YouTube, Bandcamp or Discogs link into the normal search box. A moment later it turns into the artist and title. Read it, change it if you like, and press Enter.

**Shows who delivers.** `name ↓12` means you have downloaded 12 files from that user, and `name ↓9 of 19` that 10 others never arrived. It shows in your search results and downloads, and it starts from your current download list.

**Keeps your columns in shape.** In Nicotine+, a column that you move to the end of a list loses its width, and stays narrow when you move it back. With Seek, columns in your search results, downloads and uploads keep their width.

Nearly everything can be switched off in the plugin's settings.

### Your private YouTube playlists

Google only lets registered programs see private playlists, and registering Seek for everybody is a long process meant for companies. You can register it for yourself, for free. If that sounds like too much, set a playlist to unlisted and paste its link instead.

1. Open the [Google Cloud Console](https://console.cloud.google.com/projectcreate) and create a project. Any name will do.
2. Enable the [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) for it.
3. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview), click **Get started**, and choose **External** as the audience.
4. Under **Audience**, add your own Google address as a test user.
5. Under **Clients**, create a client of the type **Desktop app**. Copy its client ID and secret into **Preferences → Plugins → Seek → Settings**.
6. Click **Import…** in the Seek tab, then **Sign In to YouTube**. Google warns that it has not checked this app. That is expected, because the app is yours.

Seek can only look at your YouTube account, not change it. While your project is in testing, Google wants you to sign in again every week.

## Installing

You need [Nicotine+](https://nicotine-plus.org/) 3.3.10 or 3.3.11. The next big version of Nicotine+ is still being built, and Seek will need an update for it.

1. Download the `seek-….zip` file of the newest version from the [releases page](https://github.com/IvaKap/seek-nicotine-plugin/releases), and unzip it. You get a folder called `seek`. (The files called "Source code" are not what you need.)
2. In Nicotine+, open **Preferences → Plugins**, switch on **Enable plugins**, and click **Add Plugins**. This opens the plugins folder.
3. Move the `seek` folder into it.
4. Close the preferences and open them again, then tick **Seek**. A new tab called **Seek** appears.

If the button does not open the folder, it is `%AppData%\nicotine\plugins\` on Windows and `~/.local/share/nicotine/plugins/` on macOS and most of Linux.

**On Windows and Linux you also need [ffmpeg](https://ffmpeg.org/download.html)** for the quality check. On a Mac it works without, but ffmpeg can read a few more files. If Nicotine+ came from Flatpak or Snap, it may not be able to see your ffmpeg.

### Updating

When there is a new version, a bar appears in the Seek tab. **What's New** opens the release notes, and **Update** installs it. Nothing is installed until you click, and your wishes and settings stay. Seek checks that the download is the file published on GitHub, and keeps the version before it in `seek/update/previous` inside the Nicotine+ data folder.

You can switch off **Ask GitHub once a day whether there is a new version of Seek** in the plugin's settings, and replace the folder by hand instead.

## Privacy

Once a day, Seek asks GitHub whether there is a new version. It sends nothing about you, but like any website GitHub sees your IP address. You can switch this off in the settings. Apart from that, Seek only goes online when you ask it to:

- Pasting a link, importing a list or reading a catalogue asks YouTube, Bandcamp or Discogs.
- **Fix Tags and Cover…** sends the artist and album to MusicBrainz, and gets the cover from the Cover Art Archive or Deezer.

A key or token you add is only sent to the site it belongs to, and Nicotine+ keeps it in its settings file as plain text. Your Google sign-in is kept in a file only you can read, and **Sign Out** deletes it. Everything else Seek remembers stays in the `seek` folder inside the Nicotine+ data folder.

## Where this came from

Seek is made by **Mind.2**, one person who digs for underground electronic music on Soulseek.

It started as [a whole Mac app](https://github.com/IvaKap/seek) built on top of Nicotine+, with its own search, downloads, library, chat and more. Using it every day was honest feedback. Some of it stuck: pasting a link instead of typing a name, and looking at a spectrogram before trusting a file. Other parts never got used. And rebuilding what Nicotine+ already does well, such as browsing other people's files, only made it worse.

So Seek stopped trying to replace Nicotine+ and became a plugin for it: the parts that earned their place, for everyone who already uses it. It was built with the help of an AI coding assistant.

## Helping out

Seek is made and tested by one person on a Mac. On Windows and Linux, an automatic test opens a real Nicotine+ window and tries the main parts. **No person has used Seek there yet,** and real downloads have never been tried. If you use either, trying it and [opening an issue](https://github.com/IvaKap/seek-nicotine-plugin/issues/new/choose) about what happened is the most useful thing you can do, even if everything worked. Please include your Nicotine+ version and any lines starting with "Seek:" from its log.

Code is welcome too. Everything uses only what comes with Nicotine+ and Seek, so there is nothing to install. Get the Nicotine+ source code, and run all tests with:

```
python3 tests/run.py /path/to/nicotine-plus
```

They also run on GitHub for every change, on all three systems. One of them opens a real Nicotine+ window, if GTK is installed. `python3 build.py` makes the zip.

Only `seek_ui.py`, `seek_search.py`, `seek_review.py`, `seek_catalogues.py`, `seek_import.py` and `seek_tidy.py` depend on how the Nicotine+ window is built. If an update breaks them, links and quality checks keep working and results still appear in the log. Automatic downloads stop, because there would be nowhere to review them.

## Thanks

To the [Nicotine+](https://nicotine-plus.org) team, whose work all of this stands on, and to [Spek](https://www.spek.cc), which showed how much a spectrogram can tell you. Tags are read and written by [Mutagen](https://mutagen.readthedocs.io), which comes with Seek under the GNU General Public License, version 2 or later. Seek is not affiliated with any of them.

Free software under the GNU General Public License, version 3 or later.
