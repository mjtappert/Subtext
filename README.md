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
2. Install an OCR engine: **Tesseract OCR** (the default, below), or Subtitle Edit's **nOCR** (see [Reading with nOCR](#reading-with-nocr)).

Subtext uses the FFmpeg that MediaFlo uses.

### Reading with Tesseract

Tesseract needs two things: the program, and language data for each language you read. Subtext's settings show the
exact steps for your computer and a **Languages…** list that installs the language data in one click, on every system.
Tesseract is free software (Apache License 2.0). It is installed separately and is not included with Subtext.

**The program**

- **Windows, one click.** Click **Download and install Tesseract**. Subtext gets the installer from
  [UB Mannheim](https://github.com/UB-Mannheim/tesseract/releases), who build Tesseract for Windows (about 50 MB), checks its
  size (and its digital signature, where it has one), and installs it for you in
  `%LocalAppData%\Programs\Tesseract-OCR`. Windows may ask for permission: click Yes. **Check for update** compares the
  installed version with the newest one and shows **Update Tesseract**.
- **macOS, one click with Homebrew.** Click **Install with Homebrew**. Subtext runs `brew install tesseract` in the
  background and shows what it prints; **Stop** cancels. **Update with Homebrew** runs `brew upgrade tesseract`. Without
  Homebrew, Subtext shows the steps: open Terminal, paste Homebrew's install command from [brew.sh](https://brew.sh) (the
  **Copy** button copies it), then click **Check again**.
- **Linux, one command.** Subtext can't install programs for you here, so it shows the exact command for your
  distribution, with a **Copy** button. Open a terminal, paste it, press Enter, type your password, then click
  **Check again**:

  | Distribution | Command |
  | --- | --- |
  | Arch, Manjaro, EndeavourOS, CachyOS | `sudo pacman -S tesseract tesseract-data-eng` |
  | Debian, Ubuntu, Linux Mint, Pop!_OS | `sudo apt install tesseract-ocr` |
  | Fedora, RHEL, Rocky, AlmaLinux | `sudo dnf install tesseract` |
  | openSUSE | `sudo zypper install tesseract-ocr` |
  | Alpine | `sudo apk add tesseract-ocr` |

  Distributions based on one of these are found by their `ID_LIKE`. For any other system, Subtext links to the
  [Tesseract install guide](https://tesseract-ocr.github.io/tessdoc/Installation.html).

**The languages.** Open **Languages…** in the settings. Subtext lists Tesseract's languages with their names and sizes,
and ticks the ones it thinks you need: MediaFlo's default subtitle language, Subtext's fallback language, and `osd`
(which tells Tesseract which way a picture is turned). Choose **Fast (smaller, default)** or **Best (more accurate,
larger)**, then click **Install selected**. Subtext downloads each file from
[tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast) or
[tessdata_best](https://github.com/tesseract-ocr/tessdata_best), checks its size and git SHA, and only then puts
it in its own folder (`tesseract/tessdata` in Subtext's data folder). Installed languages are listed with **Remove**, and
**Check for update** compares them with GitHub's. Languages from your system's packages keep working; when a language
is in Subtext's folder, Subtext reads it from there. Tesseract 4 or later is needed (Subtext says so when it finds an
older one).

**Already downloaded?** Click **Install from downloaded files…** and choose the installer (`.exe`, Windows) or
`.traineddata` files. If they are in your Downloads folder, Subtext offers to install them with one click.

Subtext finds Tesseract on your PATH or in its usual install folders, or you can choose it in the settings.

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

### Reading with both engines

Set **OCR engine** to **Both (Tesseract, then nOCR for doubtful lines)**. Tesseract reads the whole track and says how
sure it is of each word. A line is **doubtful** when one word is under 60% sure, its words average under 75%, or a word
isn't in MediaFlo's spelling dictionary for the language (names, numbers, and capitalised words are left out; with no
dictionary for the language, only confidence counts). If any line is doubtful and nOCR is installed, nOCR reads the track
too. Its lines are matched to Tesseract's by time, within half a second, and a line it split in two still matches. For
each doubtful line Subtext keeps the reading with fewer words missing from the dictionary, and Tesseract's when they tie
(so without a dictionary nOCR never replaces Tesseract). When both read the same words, the line is no longer doubtful.
Without nOCR, Subtext reads with Tesseract alone and says "nOCR isn't installed, doubtful lines were kept as Tesseract
read them". Under each track Subtext says what happened, such as "Read 412 lines: 398 by Tesseract, 14 checked with nOCR
(9 changed). 3 lines still doubtful." Tesseract on its own scores lines too, and reads the same text as before.

### Reviewing doubtful lines

Click **Review N doubtful lines**, beside a track or in the footer. Each doubtful line shows the picture it was read from
(**As read** switches to the cleaned-up picture), its time, its text to correct, the other engine's reading (click to use
it), and how sure Tesseract was. **Enter** accepts the line and goes on, **Shift+Enter** adds a line break,
**Ctrl+Left/Right** (Cmd on a Mac) move between lines, **Mark as fine** keeps the line as read, and **Save** (Ctrl+S) writes
your changes into the SRT: only the text of the lines you changed, with numbering and timing kept. MediaFlo's badge is
refreshed, and a plugin that asked for the file gets the corrected one. If you leave with unsaved changes, Subtext asks.
Pictures of doubtful lines are kept for the review even when **Keep pictures for Clean up subtitles** is off, and deleted
once the review leaves no doubtful line. The line-by-line record is in Subtext's data folder (`review`), never beside your
videos. nOCR on its own has no confidence scores, so it has no review. In Advanced, set how sure a word must be (60% by
default) and whether the dictionary counts.

### Your own training files

Subtext uses language data and databases you trained as they are; it doesn't train them. Tesseract models are trained with
[Tesseract's training tools](https://tesseract-ocr.github.io/tessdoc/tess5/TrainingTesseract-5.html), and nOCR databases in
Subtitle Edit's desktop app (Tools → OCR with nOCR).

- **Tesseract:** **Add your own language data…** (in **Your own training files**) copies a `.traineddata` file, such as a
  model fine-tuned from `eng` and named `eng_custom`, into Subtext's tessdata folder. It appears in **Languages…** and in
  the list there as **Your own**, with **Remove**. Choose it as the fallback language, or, under Advanced, write it in
  **Tesseract languages** with Tesseract's `+` syntax, such as `eng+eng_custom`. Several entries are separated by commas; an
  entry is used for the language its first name starts with (`eng_custom` is for `eng`), or write the language first,
  `eng=mine`. Names must be installed. A file named like downloaded data, such as `eng.traineddata`, is refused.
  Add one file at a time.
- **nOCR:** **Add your own nOCR database…** copies a `.nocr` file into Subtext's `nocr` folder. It is listed with **Use**
  (to read with it) and **Remove**. A name Subtitle Edit ships, such as `Latin.nocr`, is refused.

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

- **OCR engine:** **Tesseract** (the default), **nOCR (Subtitle Edit)**, or **Both**. The settings below follow the choice.
- **Your own training files:** language data and nOCR databases you trained (see above).
- **Tesseract:** the install button and steps for your system, **Languages…**, and the Tesseract program, if Subtext doesn't find it.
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
- **Keep pictures for Clean up subtitles:** on by default. Turn it off to keep no pictures, except those of doubtful lines.
- **Doubtful lines:** how sure a word must be (60% by default), and whether words missing from the dictionary count.
- **Tesseract languages:** your own language choice, such as `eng+eng_custom`. Empty reads each track with its own language.

## Not yet

- DVD backup folders (`VIDEO_TS`). DVD subtitles inside MKV or MP4 files work.
- Text from real DVDs has had less testing than Blu-ray text.

- nOCR is checked with `Latin.nocr` and Subtitle Edit 5.5.0 and 5.6.0 on Linux. The one-click install is checked on Linux; Windows and macOS are untested, and the messages from a failed install are in English only.
- With nOCR, a VobSub track read from a disc's VOB files may have no colour table, which Subtext's Tesseract path
  guesses; nOCR's reading of those hasn't been checked.

## Credits

Text is read with [Tesseract OCR](https://github.com/tesseract-ocr/tesseract), free software under the Apache License
2.0, or with nOCR in [Subtitle Edit](https://github.com/SubtitleEdit/subtitleedit), free software under the MIT License (Subtitle Edit 5 and later).
Neither is included with Subtext; each is installed separately. Tesseract's language data come from
[tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast) and
[tessdata_best](https://github.com/tesseract-ocr/tessdata_best) (Apache License 2.0). On Windows, Tesseract's installer
is built by [UB Mannheim](https://github.com/UB-Mannheim/tesseract).

## License

MIT. See [LICENSE](LICENSE).
