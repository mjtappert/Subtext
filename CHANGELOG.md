# Changelog

## 0.6.0

- **Both engines, and a second look at doubtful lines.** **OCR engine** has a third choice, **Both (Tesseract, then nOCR
  for doubtful lines)**. Tesseract reads every line and now says how sure it is of each word. A line is doubtful when a
  word is under 60% sure, when its words average under 75%, or when a word isn't in MediaFlo's spelling dictionary for
  the language (names, numbers, and capitalised words are left out). nOCR then reads the track, its lines are matched to
  Tesseract's by time (a line it split in two still matches), and for each doubtful line Subtext keeps the reading with
  fewer words missing from the dictionary, Tesseract's when they tie. Without nOCR installed, or when it fails, Tesseract's
  reading is kept and the summary says so. Tesseract alone and nOCR alone work as before, and Tesseract's text is unchanged.
- **A summary for each track**, such as "Read 412 lines: 398 by Tesseract, 14 checked with nOCR (9 changed). 3 lines still
  doubtful.", shown under the track.
- **Review doubtful lines.** **Review N doubtful lines** appears beside each track and in the footer. The review shows
  each doubtful line's picture, time, and text to correct, what the other engine read (click to use it), and how sure
  Tesseract was. Enter accepts and goes on, Shift+Enter adds a line, Ctrl/Cmd+arrows move between lines, **Mark as fine**
  and **Save**. Saving changes only the text of the lines you edited in the SRT (numbers and times stay), and MediaFlo and
  any plugin that asked for the file are told. Pictures of doubtful lines are kept for the review even when **Keep pictures**
  is off, and are deleted once none is left doubtful. What was read, line by line, is kept in Subtext's data folder, not
  beside your videos.
- **Your own training files.** **Add your own language data…** copies `.traineddata` files (such as a fine-tuned model) into
  Subtext's tessdata folder, where they are listed as **Your own** with **Remove**, and **Add your own nOCR database…**
  does the same for `.nocr` files, with **Use** to choose one. Under Advanced, **Tesseract languages** takes Tesseract's
  `eng+eng_custom` syntax, checked against what is installed. The settings explain where each kind is trained.
- **Advanced:** how sure a word must be, and whether the dictionary counts.
- Available in French.

- **"1 line", not "1 lines".** Counts in English read correctly with MediaFlo 1.20.3 or later, which reads the plugin's new English plural forms.

## 0.5.1

- **One-click Tesseract language data, on every system.** **Languages…** in Subtext's settings lists Tesseract's
  languages with their names and sizes from `tessdata_fast` or `tessdata_best` (**Fast** or **Best**), ticks the ones
  your videos need (MediaFlo's default language, the fallback language, and `osd`), and installs them into Subtext's own
  folder after checking each file's size and git SHA, so a bad download changes nothing. Installed languages have
  **Remove**, and **Check for update** compares them with GitHub. Subtext reads a language from its own folder with
  `--tessdata-dir` when it has it there; languages from your system's packages keep working and are listed together.
  A note appears for Tesseract older than 4.
- **Installing the Tesseract program.** Windows: **Download and install Tesseract** gets UB Mannheim's installer, checks
  its size and digital signature, and installs it for you without a window, per user, with an update check. macOS:
  **Install with Homebrew** and **Update with Homebrew** run `brew` in the background with progress and Stop; without
  Homebrew, the steps and its install command. Linux: the exact command for your distribution (Arch, Debian, Fedora,
  openSUSE, Alpine, and those based on them) with a **Copy** button. **Install from downloaded files…** and the Downloads
  offer now take the Tesseract installer and `.traineddata` files too.
- **Both credits in About.** The About box names Tesseract and nOCR with their versions, and the language data's source,
  whichever engine is chosen.
- **Install messages in French.** Errors and progress of the install, for Tesseract and nOCR, now show in MediaFlo's
  interface language.

## 0.5.0

- **nOCR as an OCR engine.** Subtext's settings have a new **OCR engine** choice: Tesseract, as before, or Subtitle Edit's
  nOCR, which Subtext runs through `seconv`, the command-line converter of Subtitle Edit 5 or later. Only the SeConv
  download is needed, about 40 MB, not the Subtitle Edit app, and an older `seconv` without nOCR is pointed out. Subtext finds `seconv` and
  `Latin.nocr` on its own where Subtitle Edit installs them, shows what it found with a link to Subtitle Edit's
  releases, and lets you choose another `seconv` or another `.nocr` database. Blu-ray and DVD tracks are saved, named,
  and replaced exactly as with Tesseract, and Stop works. Tesseract's language setting, picture cleanup, and kept
  pictures don't apply to nOCR, and the settings say so. Tesseract stays the default. MediaFlo Remote can switch the
  engine too. Available in French.
- **One-click nOCR install.** **Download and install nOCR** gets the newest SeConv for your system and processor and
  `Latin.nocr` (or another database from Subtitle Edit's list) from Subtitle Edit's GitHub, checks size and SHA-256,
  unpacks them safely into Subtext's own data folder, and replaces an earlier copy only after the new `seconv` runs.
  It runs in the background with progress and Stop, and says plainly when there is no network, GitHub's request limit is
  reached, or nothing fits this computer. Subtext's copy is found first. **Install from downloaded files…** installs a
  SeConv `.zip` or `.tar.gz`, the unpacked program, or a `.nocr` file, and offers to install the ones it finds in your
  Downloads folder with one click. **Check for update** and **Reinstall** appear once nOCR is installed, and the help
  names the exact files for your system and links to the releases and `Ocr` pages for downloading by hand.

## 0.4.9

- **RC and REMOTE in the header.** The badge beside the name now says RC, for release candidate, where it said BETA, and a REMOTE badge shows that it works with MediaFlo Remote, on your other computers and in the phone app.

## 0.4.8

- The plugin's name in its window is bold and the same size as in TME, as MediaFlo shows its own title.

## 0.4.7

- **Settings.** A **Back to the videos** button and the Escape key close Settings. The settings are now separate cards (Reading, Advanced, Saving, Working with other plugins), each with a short description and notes under the switches that need one, and they stop growing wider than 820 pixels.
- **Progress.** While Subtext reads, a strip under the header shows what it is reading and the overall percentage. The footer keeps the counts and says how many files were written.
- **Buttons.** All buttons follow MediaFlo's Button labels setting, and menu buttons end in ▾. **Review and fix…** is now **Clean up subtitles…**, and **Clear** is **Clear list**. Ctrl+Enter starts reading.
- **Look.** The BETA badge uses the same orange as the other plugins, and the empty window's hint is shorter.
## 0.4.6

- **French.** With MediaFlo 1.19.4 or later set to French, Subtext shows in French: its window, settings, messages, and its part in AutomationFlo. Older MediaFlo is unaffected.

## 0.4.5

- Subtext shows up in MediaFlo 1.18.4's AutomationFlo with what it does and where its SRT files go: beside each
  video, or in the folder you chose, following the setting. Open in AutomationFlo opens Subtext's settings. Older
  MediaFlo is unaffected.

## 0.4.4

- With MediaFlo 1.18.3 or later, Subtext no longer says Tesseract is missing when it is slow to answer the first time,
  as it can be just after the computer starts. MediaFlo 1.18.3 gives a plugin's quick questions two seconds, so Subtext
  asks again until Tesseract has said which languages it reads.

## 0.4.3

- Subtext can be seen and controlled from MediaFlo on another computer: its list of videos with their progress, the
  languages to read and a few saving settings, and Add videos, Add folder, Read subtitles, Remove, and Clear. Needs
  MediaFlo 1.17.0 for remote control; older MediaFlo versions are unaffected.
