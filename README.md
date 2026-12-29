# Subtext

**Picture subtitles, read as text.**

> **Release candidate.** Subtext is nearly done and being checked before it's called stable. Check the subtitles it writes before you rely on them.
> Its window shows an orange **RC** badge (MediaFlo's plugin list still says **BETA** for now), and a **REMOTE** badge: it works with MediaFlo Remote.

![Subtext after reading three tracks](docs/screenshots/done-light.png)

Subtext is a [MediaFlo](https://github.com/mjtappert/MediaFlo) plugin that turns picture subtitles 
(PGS and VobSub) into SRT text subtitles, with optical character recognition (OCR) from
[Tesseract](https://github.com/tesseract-ocr/tesseract) or, as an option, from nOCR in
[Subtitle Edit](https://github.com/SubtitleEdit/subtitleedit).

It needs **MediaFlo 1.14.7 or later**. With MediaFlo 1.14.8 or later it can follow MediaFlo's subtitle settings,
detection, and naming.

## Install

1. In MediaFlo, open **Settings → Plugins → Install a plugin** and enter `mjtappert/Subtext`, or install the `.zip`
   from the latest [release](https://github.com/mjtappert/Subtext/releases).
2. Install an OCR engine: **Tesseract OCR** (the default), or Subtitle Edit's **nOCR** (see [Reading with nOCR](#reading-with-nocr)).
   For Tesseract, install it and the language data for the languages you read. The
   [Tesseract install guide](https://tesseract-ocr.github.io/tessdoc/Installation.html) covers every system, and
   Subtext's settings link to it (on Windows, to the installer page):
   - **Linux:** the `tesseract` (or `tesseract-ocr`) package, plus a language package for each language, such as
     `tesseract-ocr-fra` (Debian, Ubuntu) or `tesseract-data-fra` (Arch).
   - **macOS:** `brew install tesseract tesseract-lang`.
   - **Windows:** the installer from the [Tesseract for Windows](https://github.com/stweil/tesseract/wiki) page. Tick
     the languages you need while installing.

Subtext finds Tesseract on your PATH or in its usual install folders, or you can choose it in Subtext's settings. It
uses the FFmpeg that MediaFlo uses.

### Reading with nOCR

nOCR is Subtitle Edit's own pattern-matching OCR. Subtext runs it through `seconv`, the command-line converter of
Subtitle Edit 5 or later (earlier versions have no nOCR on the command line). You don't need the Subtitle Edit app.
Tesseract stays the default; nothing changes unless you choose nOCR. nOCR is part of Subtitle Edit (MIT license). It is
installed separately and is not included with Subtext; the files come from Subtitle Edit's GitHub.

**One click.** In Subtext's settings, set **OCR engine** to **nOCR (Subtitle Edit)**, then:

1. Click **Download and install nOCR**. Subtext gets two files from Subtitle Edit: the SeConv program for your
   computer (about 40 MB) and the `Latin.nocr` letter database (about 1 MB). It checks them, keeps them in its own
   folder, and runs SeConv once to make sure it works before it replaces anything. **Stop** cancels.
2. Wait until it says **Installed**. Subtext finds both files by itself.
3. Read your subtitles as usual.

**Already downloaded?** Click **Install from downloaded files…** and choose the SeConv archive (`.zip` or `.tar.gz`),
the unpacked `seconv` program, or a `.nocr` file (a `.nocr` or SeConv file in the same folder comes along). If the
SeConv file for your computer or a `.nocr` file is in your Downloads folder, Subtext offers to install it with one click.
**Show all** lists the other databases Subtitle Edit has, such as Cyrillic.

**By hand.** Download two files yourself, then use **Install from downloaded files…** (or leave them in Downloads):

- From the Subtitle Edit [releases](https://github.com/SubtitleEdit/subtitleedit/releases) page, under **Assets**, the
  SeConv file for your computer, not the full SubtitleEdit download:

  | Computer | File |
  | --- | --- |
  | Linux, Intel/AMD | `SeConv-Linux-x64.tar.gz` |
  | Linux, ARM | `SeConv-Linux-ARM64.tar.gz` |
  | macOS, Apple silicon | `SeConv-macOS-ARM64.zip` |
  | macOS, Intel | `SeConv-macOS-x64.zip` |
  | Windows, Intel/AMD | `SeConv-Windows-x64.zip` |
  | Windows, ARM | `SeConv-Windows-ARM64.zip` |

- From the Subtitle Edit [`Ocr` folder](https://github.com/SubtitleEdit/subtitleedit/tree/main/Ocr), `Latin.nocr`
  ([direct link](https://github.com/SubtitleEdit/subtitleedit/raw/main/Ocr/Latin.nocr)).

Subtext looks for its own copy first, then for `seconv` on your PATH or in Subtitle Edit's usual install folders
(`%ProgramFiles%\Subtitle Edit`, `%LocalAppData%\Programs\Subtitle Edit`, `/Applications/Subtitle Edit.app/Contents/MacOS`,
`~/.local/bin`, `/opt/subtitleedit`), and for `Latin.nocr` in Subtitle Edit's data folder (`%AppData%\Subtitle Edit\Ocr`,
`~/Library/Application Support/Subtitle Edit/Ocr`, or `~/.config/Subtitle Edit/Ocr`), in an `Ocr` or `OCR` folder, or
beside `seconv`. Use **Browse…** to choose a `seconv` or `.nocr` file anywhere else. Subtext's own copy is in the
`nocr` folder of its data folder in MediaFlo (on Linux, `~/.local/share/MediaFlo/MediaFlo/plugin-data/subtext/nocr`).
The settings say what was found and its version, and **Check for update** and **Reinstall** keep it current.

`Latin.nocr` reads Latin-script languages (English, French, German, Spanish, and so on). For another script, choose
that script's `.nocr` file. Tesseract's language setting doesn't apply to nOCR, and neither do picture cleanup, reading
several pictures at once, or keeping pictures for Clean up subtitles: nOCR reads each track in Subtitle Edit. Files are
named, tagged, and replaced exactly as with Tesseract, and **Clean up subtitles…** works on them as usual.

Subtext takes each track out of its video without changing it, a `.sup` file for Blu-ray or a one-track Matroska file
for DVD, and gives that to `seconv`, so it needs FFmpeg either way.

## Use

1. Open **Subtext** from MediaFlo's main window.
2. Add videos or drop them on the window: MKV, MP4, M2TS, or a Blu-ray backup folder (the one holding `BDMV`). Subtext
   lists each video with a menu of its picture subtitle tracks, showing their language and whether they are forced or CC/SDH.
3. Choose the tracks to read, then click **Read subtitles**. To read the same languages in every video, open the
   **All languages** menu above the list and tick just those, such as English and French. For exceptions, open the
   track menu on a video's card, such as **All 10 tracks**, and tick or untick its tracks there. Once reading starts,
   each card lists the tracks being read and how they went.

Each track becomes an SRT named like its video, the way MediaFlo names subtitles: `Movie.en.srt`, `Movie.en.cc.srt`
for CC or SDH tracks, or `Movie.en.forced.srt`. In Subtext's **Saving** settings, each tag can **Follow MediaFlo** (the default), be added only when the track is marked, or
not be added. Following MediaFlo, a track counts as CC/SDH or forced when its title says so, such as "English SDH", or,
when it doesn't, when MediaFlo finds it from the text that was read, just as it does for subtitles it renames. A Blu-ray backup's
subtitles are named after its folder, such as `Harbor Lights (2019).en.srt`, or `Harbor Lights (2019) - 00800.en.srt`
when the disc has several main clips. When the plugin that made the backup named its clips, such as episodes in a
`mediaflo-names.json` file beside `BDMV`, each clip's subtitles take that name instead, such as `Harbor Lights - S01E05.en.srt`.

Click **Open folder** to see the subtitles in your file manager. With **Beside each video**, it opens the folder of the last ones written.
**Clear list** empties the list without touching any files.

Click **Clean up subtitles…** to open the subtitles in MediaFlo's **Clean up subtitles** window, with OCR fixes, spelling,
spacing, and line-break fixes already ticked. Turn on **Open Clean up subtitles when reading finishes** to do this
every time. With MediaFlo 1.14.9 or later, the window also shows the picture each subtitle was read from, so you can
check the text against it and correct it by hand: **On screen** shows it as it appeared over the video, and **As read**
shows the cleaned-up picture Tesseract read. **Correct** shows it too.

![Clean up subtitles showing the picture a subtitle was read from](docs/screenshots/review-pictures-light.png)

### Subtitles for another plugin

A plugin can send Subtext its videos and ask for the subtitles back, such as an encoder that wants SRT files beside its
encodes. Subtext reads the tracks it chose, saves the SRTs as usual, and sends them back to it. Fixes you make later in
**Clean up subtitles…** are sent back too, so the plugin's copies stay up to date. If the plugin has stopped accepting
subtitles, Subtext says so and keeps its own copies. Needs MediaFlo 1.16.0 or later.

Subtext answers every video a plugin sends this way, so the plugin never keeps waiting: when a video can't be read,
for example because Tesseract (or `seconv`, with nOCR) is missing or the video has no picture subtitles, or reading is stopped, it says so and
why, and when **Read them right away** is off, it says the video is waiting for you to start it in Subtext. Answers
without subtitle files need MediaFlo 1.16.1 or later.

The **Working with other plugins** card in Subtext's settings lists what the handoff needs and ticks off each part once it's
set: plugins allowed to send each other files in MediaFlo, **Accept videos other plugins send**, and, optionally,
**Read them right away**. It also reminds you to turn on the encoder plugin's own setting for accepting subtitles,
so they go back to it.

![Working with other plugins in Subtext's settings, with plugins allowed and Accept videos other plugins send ticked off](docs/screenshots/settings-handoff-light.png)

The pictures are kept in Subtext's folder in MediaFlo's data only while they are useful: they're deleted when their
video leaves the list, by **Clear list** or its remove button, and any left over are deleted the next time Subtext opens
after a day.

### From another computer

With MediaFlo 1.17.0 or later, **Remote MediaFlo** on another of your computers shows Subtext's list of videos with how
each is going, and lets you add videos or a folder from this computer, choose which languages to read, switch the OCR engine, change the
fallback language, where subtitles are saved, their CC and forced tags, and whether to replace files already there, then
**Read subtitles**, remove videos, or clear the list. Older MediaFlo versions are unaffected.

## Settings

Open Subtext's settings with the gear button, and use **Back to the videos** or Escape to return. Ctrl+Enter starts reading.

![Subtext's settings](docs/screenshots/settings-light.png)

- **OCR engine:** **Tesseract** (the default) or **nOCR (Subtitle Edit)**. The settings below follow the choice.
- **Tesseract:** the Tesseract program, if Subtext doesn't find it, and the languages it has.
- **Subtitle Edit's seconv** and **nOCR database** (with nOCR): the program and the `.nocr` file, if Subtext doesn't
  find them, or if you want another database.
- **When a track's language isn't installed or is unknown:** the language Tesseract reads those tracks with.
  With nOCR it is not used, and tracks that don't say their language are named after MediaFlo's default.
  **Follow MediaFlo** uses MediaFlo's default subtitle language, which also names tracks that don't say their language.
- **Replace subtitle files already there:** off by default, so Subtext never overwrites an existing SRT.
- **Remember the queue:** on by default. Videos left in the queue come back the next time Subtext opens, with the
  tracks you left out and, for videos another plugin sent, where their subtitles go back to. Videos changed since then
  come back without your choices, and ones that are gone are left out. Needs MediaFlo 1.16.2 or later.
- **Accept videos other plugins send:** off by default. When it's on, videos another plugin sends, such as finished
  disc rips, are added to Subtext's queue. MediaFlo keeps plugins from sending each other files until you allow it; turning this on asks first. Needs MediaFlo 1.15.0 or later.
- **Read them right away:** off by default, and available while Subtext accepts videos. When it's on, Subtext reads
  the videos another plugin sends in the background, just the tracks that plugin chose, without opening anything.
  When reading finishes, it says the subtitles are **ready to review**, and **Clean up subtitles…** becomes the main button.
- **Save subtitles to:** a folder, by default `Videos/Subtext` (`Movies/Subtext` on macOS), or beside each video.
  Beside a Blu-ray backup means in its folder, beside `BDMV`, never inside the disc's own folders.
- **Open as an app:** adds Subtext to your app launcher.

### Advanced

Under **Advanced** (click **Show advanced settings**), with a count of settings changed from the defaults:

![Subtext's Advanced reading settings](docs/screenshots/settings-advanced-light.png)

- **Picture cleanup:** before Tesseract reads a subtitle, Subtext prepares its picture. Each step is on by default; turn
  one off if a disc reads worse, or click **Use the defaults** to turn them all back on.
  - **Enlarge small text:** makes small letters about the size Tesseract reads best.
  - **Crop to the text:** leaves out the empty space around the letters.
  - **Find the letters by contrast:** tells letters from their outlines and shadows by the picture's own colours,
    rather than a fixed brightness.
  - **Turn dark-on-light text around:** reads dark letters on a light box as well as light letters.
- **Pictures read at once:** 1 (the default) to 4 Tesseracts reading the same track together. More finish a long track sooner but
  use more of the computer and its memory; try 2 first.
- **Keep pictures for Clean up subtitles:** on by default. Turn it off to keep no pictures.

## Not yet

- DVD backup folders (`VIDEO_TS`). DVD subtitles inside MKV or MP4 files work.
- Text from real DVDs has had less testing than Blu-ray text.

- nOCR is checked with `Latin.nocr` and Subtitle Edit 5.5.0 and 5.6.0 on Linux. The one-click install is checked on Linux; Windows and macOS are untested, and the messages from a failed install are in English only.
- With nOCR, a VobSub track read from a disc's VOB files may have no colour table, which Subtext's Tesseract path
  guesses; nOCR's reading of those hasn't been checked.

## Credits

Text is read with [Tesseract OCR](https://github.com/tesseract-ocr/tesseract), free software under the Apache License
2.0, or with nOCR in [Subtitle Edit](https://github.com/SubtitleEdit/subtitleedit), free software under the MIT License (Subtitle Edit 5 and later).
Neither is included with Subtext; they are installed separately.

## License

MIT. See [LICENSE](LICENSE).
