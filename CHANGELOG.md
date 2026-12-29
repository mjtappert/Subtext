# Changelog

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
