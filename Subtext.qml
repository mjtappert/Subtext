pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import MediaFlo.PluginControls 1.0

// Subtext's window: videos in MediaFlo's queue, their picture subtitle tracks, and reading them into SRT files with
// subtext.py. MediaFlo's scan fills the queue, so Blu-ray folders, .m2ts clips, and MKV or MP4 files all work.
Rectangle {
    id: root
    implicitWidth: 780
    implicitHeight: 600
    color: theme.window
    property int messageInset: footerBar.height

    readonly property var host: typeof transcoder === "undefined" ? null : transcoder // qmllint disable unqualified
    readonly property var job: host ? host.state : ({})
    readonly property var saved: job.pluginSettings || ({})
    readonly property bool supported: !!host && typeof host.runAction === "function" && job.canRunActions === true
    readonly property var action: job.uploadAction || ({ name: "", running: false, ok: true, text: "", progress: -1 })
    readonly property var inputs: job.inputs || []
    readonly property bool scanning: job.scanning === true || job.busy === true && !reading
        // MediaFlo 1.14.8 and later share their subtitle settings, detection, and naming.
    readonly property bool canFollow: job.subtitleSettings !== undefined
    readonly property string mediafloLanguage: canFollow ? (job.subtitleSettings.defaultLanguage || "") : ""
    // 0.1.3 kept these as switches; one turned off still means no tag.
    readonly property string captionsTag: saved.captionsTag || (saved.markCaptions === false ? "off" : "mediaflo")
    readonly property string forcedTag: saved.forcedTag || (saved.markForced === false ? "off" : "mediaflo")
    readonly property string fallbackLanguage: saved.fallbackLanguage || (canFollow ? "mediaflo" : "eng")
    readonly property var fixes: ["ocr", "spelling", "spaces", "extra_spaces", "line_breaks", "empty"]
    readonly property int ocrWorkers: Math.max(1, Math.min(4, parseInt(saved.ocrWorkers) || 1))
    readonly property bool keepPictures: saved.keepPictures !== false
    // "tesseract" reads the pictures here with Tesseract; "nocr" hands each track to Subtitle Edit's seconv; "both" reads with
    // Tesseract and asks nOCR about the lines Tesseract doubts.
    readonly property string ocrEngine: saved.ocrEngine === "nocr" ? "nocr" : saved.ocrEngine === "both" ? "both" : "tesseract"
    readonly property bool onlyNocr: ocrEngine === "nocr"
    readonly property bool bothEngines: ocrEngine === "both"
    // Whether nOCR / Tesseract take part in reading at all.
    readonly property bool usesNocr: ocrEngine !== "tesseract"
    readonly property bool usesTesseract: ocrEngine !== "nocr"
    // seconv reads with nOCR from Subtitle Edit 5 on; an older one, whose version says so, can't.
    readonly property bool seconvTooOld: (toolInfo.seconvVersion || "") !== "" && parseInt(toolInfo.seconvVersion) < 5
    readonly property bool nocrReady: (toolInfo.seconv || "") !== "" && !seconvTooOld && (toolInfo.nocrDatabase || "") !== ""
    // With both, Tesseract is what reading needs; nOCR is a second opinion that is skipped where it isn't installed.
    readonly property bool engineReady: onlyNocr ? nocrReady : toolInfo.tesseract !== ""
    // Lines worth a second look: how sure a word must be, and whether a dictionary counts.
    readonly property int doubtLevel: Math.max(1, Math.min(100, parseInt(saved.doubtLevel) || 60))
    readonly property bool dictionaryAvailable: (toolInfo.dictionaries || []).length > 0
    // Reading settings in Advanced that differ from the defaults.
    readonly property int advancedChanges: ["prepUpscale", "prepCrop", "prepContrast", "prepInvert", "keepPictures", "doubtDictionary"]
        .filter(name => saved[name] === false).length + (ocrWorkers !== 1 ? 1 : 0) + (doubtLevel !== 60 ? 1 : 0)
        + ((saved.tessLanguages || "").trim() !== "" ? 1 : 0)

    // Installing nOCR from Subtitle Edit's GitHub, or from files the user downloaded.
    readonly property bool installing: action.running === true && ((action.name || "").indexOf("nocr-") === 0 || (action.name || "").indexOf("tess-") === 0)
    readonly property var installedHere: toolInfo.installed || ({ seconv: "", database: "", databases: [], release: "" })
    readonly property var downloadsFound: toolInfo.downloads || ({ seconv: "", databases: [] })
    readonly property bool needsSeconv: (toolInfo.seconv || "") === "" || seconvTooOld
    readonly property bool needsDatabase: (toolInfo.nocrDatabase || "") === ""
    readonly property string databaseFile: nocrChoice + ".nocr"
    // The SeConv download for this computer, such as "Linux x64", from its file name SeConv-Linux-x64.tar.gz.
    readonly property string seconvSystem: (toolInfo.seconvAsset || "").replace(/^SeConv-/, "").replace(/\.(tar\.gz|zip)$/, "").replace("-", " ")
    // What waits in Downloads that this computer lacks: the SeConv archive and/or a database.
    readonly property var downloadsToInstall: [].concat(needsSeconv && downloadsFound.seconv ? [downloadsFound.seconv] : [])
        .concat(needsDatabase && (downloadsFound.databases || []).length > 0 ? [downloadsFound.databases[0]] : [])
    property string nocrChoice: "Latin"
    property var nocrDatabases: [{ name: "Latin" }]
    // What the last install, check, or listing said: {text, level: good, warning, bad}.
    property var nocrNote: ({ text: "", level: "good" })
    property string nocrAsked: ""
    property bool nocrStopping: false

    // Installing Tesseract and its language data: the program (Windows installer, Homebrew, or a command to copy on Linux),
    // and language data in Subtext's own tessdata folder.
    readonly property var tessSetup: toolInfo.tesseractSetup || ({ system: "", oneClick: false, brew: "", linux: {}, downloads: { installer: "", languages: [] } })
    readonly property var tessdataInfo: toolInfo.tessdata || ({ folder: "", languages: [], quality: "fast" })
    readonly property string tessSystem: tessSetup.system || (Qt.platform.os === "windows" ? "windows" : Qt.platform.os === "osx" ? "macos" : "linux")
    readonly property bool tesseractFound: (toolInfo.tesseract || "") !== ""
    // Tesseract 3 has no LSTM engine, and the language data Subtext downloads are for 4 and 5.
    readonly property bool tesseractOld: (toolInfo.version || "") !== "" && parseInt(toolInfo.version) < 4
    readonly property var tessLinux: tessSetup.linux || ({})
    readonly property string tessCommand: tessSystem === "macos"
        ? "/bin/bash -c \"$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\""
        : (tessLinux.command || "")
    readonly property string tessQuality: saved.tessQuality === "best" ? "best" : "fast"
    readonly property var tessDownloads: tessSetup.downloads || ({ installer: "", languages: [] })
    readonly property var tessDownloadsToInstall: [].concat(!tesseractFound && tessDownloads.installer ? [tessDownloads.installer] : [])
                                                   .concat(tessDownloads.languages || [])
    property bool tessManagerOpen: false
    property var tessList: []
    property var tessPicked: ({})
    property var tessPreselected: []
    property var tessOutdated: []
    property bool tessProgramNewer: false
    property string tessFilter: ""
    property var tessNote: ({ text: "", level: "good" })
    property string tessAsked: ""
    property bool tessStopping: false
    readonly property var tessRows: {
        const have = {}
        for (const entry of tessdataInfo.languages || [])
            have[entry.code] = entry
        const rows = tessList.map(entry => ({ code: entry.code, name: entry.name, size: have[entry.code] ? have[entry.code].size : entry.size,
                                              installed: have[entry.code] !== undefined, own: have[entry.code] !== undefined && have[entry.code].own === true }))
        for (const entry of tessdataInfo.languages || [])
            if (!tessList.some(listed => listed.code === entry.code))
                rows.push({ code: entry.code, name: entry.name, size: entry.size, installed: true, own: entry.own === true })
        const wanted = tessFilter.trim().toLowerCase()
        // Installed languages first; the sort is made stable by the place each row had.
        return rows.map((row, place) => Object.assign({ place: place }, row))
                   .filter(row => wanted === "" || row.name.toLowerCase().indexOf(wanted) >= 0 || row.code.toLowerCase().indexOf(wanted) >= 0)
                   .sort((a, b) => a.installed === b.installed ? a.place - b.place : a.installed ? -1 : 1)
    }
    readonly property var tessPickedCodes: Object.keys(tessPicked).filter(code => tessPicked[code] === true)
    readonly property real tessPickedSize: tessRows.reduce((sum, row) => sum + (tessPicked[row.code] === true && !row.installed ? row.size : 0), 0)

    property bool showSettings: false
    readonly property bool onVideos: !showSettings && !reviewing
    // The review of doubtful lines, in place of the videos while open.
    property bool reviewing: false
    property var reviewTracks: []
    property string reviewFirst: ""
    property var toolInfo: ({ ffmpeg: "", ffprobe: "", tesseract: "", languages: [], seconv: "", seconvVersion: "", nocrDatabase: "" })
    // Per track, keyed "path|index": {state: waiting, reading, done, failed, skipped; text; srt}.
    property var results: ({})
    property var skipped: ({})
    property var waitingJobs: []
    // Every track of the current run, so the plugins that sent its videos hear how each went.
    property var runJobs: []
    property var current: null
    property bool reading: false
    property bool stopping: false
    property var written: []
    property int finishedTracks: 0
    property int totalTracks: 0

    // MediaFlo's checkbox. It shows `shownState` and says what the user picked through `chosen`, then follows
    // `shownState` again, so ticking a whole language later still updates a box the user clicked.
    component TrackCheckBox: CheckBox {
        id: box
        property int shownState: Qt.Unchecked
        signal chosen(bool on)
        checkState: shownState
        nextCheckState: function() { return box.checkState === Qt.Checked ? Qt.Unchecked : Qt.Checked }
        onClicked: {
            chosen(checkState === Qt.Checked)
            checkState = Qt.binding(() => box.shownState)
        }
        opacity: enabled ? 1 : 0.6
        spacing: 8
        indicator: Rectangle {
            x: box.leftPadding
            y: (box.height - height) / 2
            width: 18
            height: 18
            radius: 5 * theme.corner
            color: box.checkState !== Qt.Unchecked ? theme.accent : box.hovered ? theme.raised : theme.window
            border.width: box.visualFocus ? 2 : box.checkState !== Qt.Unchecked ? 0 : 1
            border.color: box.visualFocus ? theme.text : theme.border
            Glyph {
                anchors.centerIn: parent
                width: 12
                height: 12
                visible: box.checkState === Qt.Checked
                iconName: "check"
                ink: theme.accentText
            }
            Rectangle {
                anchors.centerIn: parent
                width: 8
                height: 2
                radius: 1
                visible: box.checkState === Qt.PartiallyChecked
                color: theme.accentText
            }
        }
        contentItem: Text {
            leftPadding: box.indicator.width + 8
            text: box.text
            color: theme.text
            font.pixelSize: 12
            elide: Text.ElideRight
            verticalAlignment: Text.AlignVCenter
        }
    }

    // A grey capitals heading, like MediaFlo's table headings.
    component GroupHeading: Text {
        color: theme.muted
        font.pixelSize: 11
        font.weight: Font.DemiBold
        font.letterSpacing: 1.1
        font.capitalization: Font.AllUppercase
        Accessible.role: Accessible.Heading
    }

    function key(path, index) { return path + "|" + index }

    function pictureTracks(row) {
        const kinds = { hdmv_pgs_subtitle: "PGS", dvd_subtitle: "DVD" }
        return (row.subtitleTracks || []).filter(track => kinds[track.codec_name] !== undefined).map(track => {
            const tags = track.tags || {}
            const title = tags.title || tags.TITLE || ""
            const disposition = track.disposition || {}
            const countKey = Object.keys(tags).find(name => name.toLowerCase().startsWith("number_of_frames"))
            return {
                index: track.index,
                kind: kinds[track.codec_name],
                language: tags.language || tags.LANGUAGE || "und",
                languageLabel: track.languageLabel || qsTr("Unknown language"),
                title: title,
                captions: !!disposition.hearing_impaired || /\b(sdh|cc|closed[ -]?captions?|hearing[ -]impaired)\b/i.test(title),
                forced: !!disposition.forced || /\bforced\b/i.test(title),
                count: countKey ? parseInt(tags[countKey]) || 0 : 0
            }
        })
    }

    function trackText(track) {
        const parts = [track.languageLabel, track.kind === "PGS" ? qsTr("Blu-ray") : qsTr("DVD")]
        if (track.captions)
            parts.push(qsTr("CC"))
        if (track.forced)
            parts.push(qsTr("forced"))
        if (track.count > 0)
            parts.push(qsTr("%1 pictures").arg(track.count.toLocaleString(Qt.locale(), "f", 0)))
        if (track.title)
            parts.push(track.title)
        return parts.join(" · ")
    }

    // The pictures kept for review go with the queue: once a video leaves it, nothing can show them.
    function forgetPictures(entries) {
        const indexes = entries.reduce((all, entry) => all.concat([entry.pictures || "", entry.reviewPictures || ""]), []).filter(index => index !== "")
        if (indexes.length > 0 && supported)
            host.queryAction("forget", { pictures: indexes })
    }

    function removeVideo(index) {
        if (reading)
            return
        const path = (inputs[index] || {}).path
        const next = Object.assign({}, results)
        const gone = []
        for (const name in next)
            if (name.slice(0, name.lastIndexOf("|")) === path) {
                gone.push(next[name])
                delete next[name]
            }
        forgetPictures(gone)
        results = next
        host.remove(index)
    }

    function clearQueue() {
        if (reading)
            return
        forgetPictures(Object.values(results))
        for (let index = inputs.length - 1; index >= 0; index--)
            host.remove(index)
        results = {}
        skipped = {}
        written = []
        readyToReview = false
        finishedTracks = 0
        totalTracks = 0
    }

    function setResult(path, index, value) {
        const next = Object.assign({}, results)
        next[key(path, index)] = value
        results = next
    }

    function toggleTrack(path, index, on) {
        chooseTracks([key(path, index)], on)
    }

    function chooseTracks(keys, on) {
        const next = Object.assign({}, skipped)
        for (const name of keys) {
            if (on)
                delete next[name]
            else
                next[name] = true
        }
        skipped = next
    }

    // Each language's picture tracks across every video, so one tick chooses or drops that language everywhere.
    readonly property var languageGroups: {
        const groups = {}
        for (const row of inputs)
            for (const track of pictureTracks(row)) {
                if (!groups[track.language])
                    groups[track.language] = { language: track.language, label: track.languageLabel, keys: [] }
                groups[track.language].keys.push(key(row.path, track.index))
            }
        return Object.values(groups).sort((first, second) => first.label.localeCompare(second.label))
    }
    // "All languages", or the ones chosen anywhere: "English, French +2".
    readonly property string languageSummary: {
        const chosen = languageGroups.filter(group => chosenIn(group) > 0)
        if (chosen.length === languageGroups.length && languageGroups.every(group => chosenIn(group) === group.keys.length))
            return qsTr("All languages")
        if (chosen.length === 0)
            return qsTr("No languages")
        const names = chosen.map(group => group.label.replace(/ \([^)]*\)$/, ""))
        return names.length <= 2 ? names.join(", ") : qsTr("%1, %2 +%3").arg(names[0]).arg(names[1]).arg(names.length - 2)
    }
    // A video's chosen tracks for its picker: "All 4 tracks", "No tracks", or "English, French CC +1".
    function trackSummary(path, tracks) {
        const chosen = tracks.filter(track => !skipped[key(path, track.index)])
        if (chosen.length === tracks.length)
            return tracks.length === 1 ? qsTr("1 track") : qsTr("All %1 tracks").arg(tracks.length)
        if (chosen.length === 0)
            return qsTr("No tracks")
        const names = chosen.map(track => [track.languageLabel.replace(/ \([^)]*\)$/, ""),
                                           track.captions ? qsTr("CC") : "", track.forced ? qsTr("forced") : ""].filter(Boolean).join(" "))
        return names.length <= 2 ? names.join(", ") : qsTr("%1, %2 +%3").arg(names[0]).arg(names[1]).arg(names.length - 2)
    }
    function chosenIn(group) { return group.keys.filter(name => !skipped[name]).length }

    // Videos other plugins send (MediaFlo 1.15.0 and later), queued only while the user lets Subtext accept them.
    readonly property bool canAccept: job.receivesFiles === true && typeof host.setAcceptsFiles === "function"
    readonly property bool acceptsFiles: canAccept && job.acceptsFiles === true
    readonly property bool readsReceived: acceptsFiles && saved.readReceived === true
    // MediaFlo 1.16.0 and later pass details with sent files, which is how a plugin asks for its subtitles back.
    readonly property bool canSendBack: job.canOpenPlugins === true && typeof host.sendFiles === "function"
    property int receivedSerial: 0
    property var receivedWaiting: []
    // What arrived from other plugins, keyed by the path sent: {from, fromName, sendBack}; the tracks a plugin chose,
    // applied once their video is listed; and the videos to read once listed, when Subtext reads them right away.
    property var sentBy: ({})
    property var sentTracks: ({})
    property var readWaiting: []
    // Set by a run that read sent videos on its own, until the user reviews them.
    property bool quietRun: false
    property bool readyToReview: false

    // The path a plugin sent that `path` came from: the same file, or a folder holding it, such as a disc backup.
    function sentPath(path, sent) {
        for (const name in sent)
            if (path === name || path.startsWith(name + "/") || path.startsWith(name + "\\"))
                return name
        return ""
    }

    onJobChanged: {
        const received = job.receivedFiles
        if (!received)
            return
        if (received.serial !== receivedSerial) {
            receivedSerial = received.serial
            const paths = Array.from(received.paths ?? [])
            if (acceptsFiles && paths.length) {
                const details = received.details || {}
                const tracks = details.tracks || {}
                const by = Object.assign({}, sentBy)
                const chosen = Object.assign({}, sentTracks)
                for (const path of paths) {
                    by[path] = { from: received.from || "", fromName: received.fromName || "", sendBack: details.sendBack === true }
                    if (tracks[path] !== undefined)
                        chosen[path] = Array.from(tracks[path]).map(index => parseInt(index))
                }
                sentBy = by
                sentTracks = chosen
                receivedWaiting = receivedWaiting.concat(paths)
                if (readsReceived)
                    readWaiting = readWaiting.concat(paths)
                else if (details.sendBack === true)
                    // Not read until the user starts it here, so the plugin waiting for them doesn't say they're being read.
                    Qt.callLater(() => sendBack(paths.map(path => ({ path: path, state: "waiting" })), false))
                const message = (paths.length === 1 ? qsTr("%1 sent a video.") : qsTr("%1 sent %2 videos.").arg("%1").arg(paths.length))
                    .arg(received.fromName || qsTr("A plugin"))
                Qt.callLater(() => host.showMessage(message, "good", 4000))
            }
        }
        if (receivedWaiting.length && !job.scanning && !reading) {
            Qt.callLater(queueReceived)
            return
        }
        if (!job.scanning && (Object.keys(sentTracks).length || readWaiting.length))
            Qt.callLater(afterSentListed)
    }

    // Changing the job from inside its own change handler would loop, so these run just after it.
    function queueReceived() {
        if (!receivedWaiting.length || job.scanning || reading)
            return
        const paths = receivedWaiting
        receivedWaiting = []
        if (!host.queueFiles(paths) && job.busy)
            receivedWaiting = paths.concat(receivedWaiting)
    }

    function afterSentListed() {
        if (job.scanning)
            return
        applySentTracks()
        if (readWaiting.length && !reading && !receivedWaiting.length)
            readSent()
    }

    // Tick just the tracks the sending plugin chose in each video it sent, once that video is listed.
    function applySentTracks() {
        const applied = []
        const next = Object.assign({}, skipped)
        for (const row of Array.from(inputs || [])) {
            const sent = sentPath(row.path, sentTracks)
            if (!sent)
                continue
            const chosen = sentTracks[sent]
            for (const track of pictureTracks(row)) {
                if (chosen.length === 0 || chosen.indexOf(track.index) >= 0)
                    delete next[key(row.path, track.index)]
                else
                    next[key(row.path, track.index)] = true
            }
            applied.push(sent)
        }
        if (!applied.length)
            return
        // Once applied, the user's own ticks win.
        const left = Object.assign({}, sentTracks)
        for (const sent of applied)
            delete left[sent]
        skipped = next
        sentTracks = left
    }

    // Read the sent videos now listed, in the background, then say they're ready to review.
    function readSent() {
        if (reading || job.scanning || !readWaiting.length)
            return
        const waiting = {}
        for (const path of readWaiting)
            waiting[path] = true
        readWaiting = []
        const paths = inputs.map(row => row.path).filter(path => sentPath(path, waiting) !== "")
        // Sent videos with nothing left to read: those read before go back as they are, the others say why.
        const answers = []
        for (const sent in waiting) {
            const only = {}
            only[sent] = true
            if (chosenJobs.some(entry => sentPath(entry.path, only) !== ""))
                continue
            const rows = inputs.filter(row => sentPath(row.path, only) !== "")
            const read = []
            for (const row of rows)
                for (const track of pictureTracks(row)) {
                    const result = results[key(row.path, track.index)] || {}
                    if (result.state === "done" && result.srt)
                        read.push({ path: row.path, state: "done", srt: result.srt })
                }
            answers.push(...(read.length ? read : [{ path: sent, state: "failed", text: rows.length
                ? qsTr("It has no picture subtitles to read.") : qsTr("Subtext couldn't open it.") }]))
        }
        if (answers.length)
            sendBack(answers, false)
        if (paths.length)
            start(paths, true)
    }

    // Tell each plugin that asked for subtitles back how the videos it sent went, with the video they belong to: the
    // SRT files read, and how many tracks failed; or with no files, whether they failed, were stopped, or are waiting
    // for the user to start them here, and why. So a plugin never keeps saying they're being read.
    function sendBack(entries, stopped) {
        if (!canSendBack)
            return
        const groups = {}
        for (const entry of entries) {
            const sent = sentPath(entry.path, sentBy)
            const origin = sent ? sentBy[sent] : null
            if (!origin || !origin.sendBack || !origin.from)
                continue
            const name = origin.from + "|" + sent
            const group = groups[name] = groups[name]
                || { from: origin.from, fromName: origin.fromName, video: sent, files: [], failed: 0, waiting: 0, reason: "" }
            if (entry.state === "done" && entry.srt)
                group.files.push(entry.srt)
            else if (entry.state === "waiting")
                group.waiting += 1
            else if (entry.state === "failed") {
                group.failed += 1
                group.reason = group.reason || String(entry.text || "")
            }
        }
        const missed = []
        for (const name in groups) {
            const group = groups[name]
            const status = group.files.length ? (group.failed ? "partial" : "done")
                : group.waiting && !group.failed ? "waiting" : stopped ? "stopped" : "failed"
            const reason = group.reason || (status === "stopped" ? qsTr("Reading was stopped.")
                : status === "failed" ? qsTr("No subtitles were read.") : "")
            const details = { subtitlesFor: group.video, status: status, failed: group.failed, reason: reason }
            // Sending no files needs MediaFlo 1.16.1; before it, only the files go back.
            if (!host.sendFiles(group.from, group.files, details) && group.files.length && missed.indexOf(group.fromName) < 0)
                missed.push(group.fromName)
        }
        if (missed.length)
            host.showMessage(qsTr("%1 isn't accepting subtitles from other plugins, so they stay in Subtext's folder.")
                .arg(missed.join(", ")), "warning", 7000)
    }

    // MediaFlo 1.16.2 and later keep the queue between sessions, with the tracks left out and who sent each video.
    readonly property bool canRememberQueue: supported && job.queueMemory === true
    readonly property bool remembersQueue: canRememberQueue && saved.rememberQueue !== false
    // Saving waits for the restore, so the empty queue at start-up never replaces the saved one.
    property bool queueRestored: false
    onInputsChanged: if (queueRestored) queueSaver.restart()
    onSkippedChanged: if (queueRestored) queueSaver.restart()
    onSentByChanged: if (queueRestored) queueSaver.restart()
    Timer {
        id: queueSaver
        interval: 400
        onTriggered: root.saveQueue()
    }
    // The entries of `map` that still belong to a queued video: keyed by its path, a folder holding it, or "path|index".
    function queuedOnly(map) {
        const kept = {}
        if (!map || typeof map !== "object")
            return kept
        const paths = Array.from(inputs).map(row => row.path)
        for (const name in map) {
            const path = name.indexOf("|") >= 0 ? name.slice(0, name.lastIndexOf("|")) : name
            if (paths.some(queued => queued === path || queued.startsWith(path + "/") || queued.startsWith(path + "\\")))
                kept[name] = map[name]
        }
        return kept
    }
    function saveQueue() {
        if (remembersQueue)
            host.saveQueue({ skipped: queuedOnly(skipped), sentBy: queuedOnly(sentBy) })
    }
    function restoreQueue() {
        if (remembersQueue) {
            const saved = host.restoreQueue()
            if (saved.skipped)
                skipped = queuedOnly(saved.skipped)
            if (saved.sentBy)
                sentBy = queuedOnly(saved.sentBy)
        }
        queueRestored = true
    }
    function setRememberQueue(on) {
        saveSetting("rememberQueue", on)
        if (on)
            saveQueue()
        else
            host.forgetQueue()
    }

    function saveSetting(name, value) {
        const next = Object.assign({}, saved)
        next[name] = value
        host.savePluginSettings(next)
        if (name === "tesseract" || name === "seconv" || name === "nocrDatabase")
            refreshTools()
    }

    function refreshTools() {
        if (!supported)
            return
        toolsRetry.left = 8
        askTools()
    }

    function askTools() {
        const answer = host.queryAction("tools", { tesseract: saved.tesseract || "", seconv: saved.seconv || "", nocrDatabase: saved.nocrDatabase || "" })
        try {
            toolInfo = JSON.parse(answer)
            toolsRetry.stop()
        } catch (error) {
            toolInfo = { ffmpeg: "", ffprobe: "", tesseract: "", languages: [], seconv: "", seconvVersion: "", nocrDatabase: "" }
            // MediaFlo 1.18.3 and later answer "" to a question that takes more than two seconds, such as asking
            // Tesseract its languages the first time, and keep the answer once it is in; so Subtext asks again.
            if (answer === "" && toolsRetry.left > 0)
                toolsRetry.restart()
        }
    }

    Timer {
        id: toolsRetry
        property int left: 0
        interval: 1500
        onTriggered: {
            left -= 1
            askTools()
        }
    }

    readonly property var chosenJobs: {
        const found = []
        for (const row of inputs)
            for (const track of pictureTracks(row))
                if (!skipped[key(row.path, track.index)] && (results[key(row.path, track.index)] || {}).state !== "done")
                    found.push(Object.assign({ path: row.path, name: discName(row) }, track))
        return found
    }

    // A disc's only main clip is named after the disc's folder; with several, Subtext adds each clip's name.
    function discRoot(path) {
        const match = String(path).match(/^(.*)[\\/]BDMV[\\/]STREAM[\\/][^\\/]+$/i)
        return match ? match[1] : ""
    }
    function discName(row) {
        const root = discRoot(row.path)
        if (!root || inputs.filter(other => discRoot(other.path) === root).length !== 1)
            return ""
        return root.split(/[\\/]/).pop()
    }
    // The folder the next subtitles go to, or with "Beside each video", the folder of the last ones written.
    readonly property string openableFolder: saved.saveTo === "beside"
        ? (written.length > 0 ? String(written[written.length - 1]).replace(/[\\/][^\\/]*$/, "") : "")
        : outputFolder
    function openOutputFolder() {
        const folder = saved.saveTo === "beside" ? openableFolder : host.queryAction("folder", { folder: saved.outputFolder || "" })
        if (!folder) {
            host.showMessage(qsTr("Subtext couldn't open that folder."), "bad", 5000)
            return
        }
        const path = String(folder).replace(/\\/g, "/")
        const encoded = path.split("/").map(part => /^[A-Za-z]:$/.test(part) ? part : encodeURIComponent(part)).join("/")
        Qt.openUrlExternally("file://" + (path.startsWith("/") ? "" : "/") + encoded)
    }
    readonly property string windowSize: job.windowSize ?? (job.fullScreen ? "fullScreen" : "standard")
    readonly property var windowSizes: [
        { label: qsTr("Small"), value: "small" },
        { label: qsTr("Standard"), value: "standard" },
        { label: qsTr("Large"), value: "large" },
        { label: qsTr("Maximize"), value: "maximized" },
        { label: qsTr("Full screen"), value: "fullScreen", shortcut: "F11" }
    ]
    readonly property string outputFolder: saved.outputFolder || toolInfo.defaultFolder || ""
    readonly property int pictureTrackCount: inputs.reduce((sum, row) => sum + pictureTracks(row).length, 0)
    readonly property real overallProgress: totalTracks > 0
        ? Math.min(1, (finishedTracks + (reading && action.progress >= 0 ? action.progress : 0)) / totalTracks) : 0

    // Read the chosen tracks, or only those of the videos in `paths`; `quiet` for videos another plugin sent.
    function start(paths, quiet) {
        const jobs = paths ? chosenJobs.filter(entry => paths.indexOf(entry.path) >= 0) : chosenJobs
        if (reading || jobs.length === 0)
            return
        if (!engineReady) {
            const missing = engineMissing()
            host.showMessage(missing.message, "bad", 6000)
            sendBack(jobs.map(entry => ({ path: entry.path, state: "failed", text: missing.short })), false)
            return
        }
        quietRun = quiet === true
        waitingJobs = jobs.slice()
        runJobs = jobs.slice()
        for (const entry of waitingJobs)
            setResult(entry.path, entry.index, { state: "waiting", text: "", srt: "" })
        written = []
        finishedTracks = 0
        totalTracks = waitingJobs.length
        stopping = false
        reading = true
        if (typeof host.setActivity === "function")
            host.setActivity(qsTr("Reading subtitles"), 0)
        runNext()
    }

    // What the chosen engine lacks, in a message and a short form for the list.
    function engineMissing() {
        if (!onlyNocr)
            return { message: qsTr("Tesseract was not found. Subtext's settings show how to install it."), short: qsTr("Tesseract was not found.") }
        if (!toolInfo.seconv)
            return { message: qsTr("Subtitle Edit's seconv was not found. Subtext's settings show how to install it."), short: qsTr("seconv was not found.") }
        if (seconvTooOld)
            return { message: qsTr("nOCR needs seconv from Subtitle Edit 5 or later. Subtext's settings show where to get it."), short: qsTr("seconv is too old.") }
        return { message: qsTr("No nOCR database was found. Subtext's settings show how to get one."), short: qsTr("No nOCR database was found.") }
    }

    function runNext() {
        if (stopping || waitingJobs.length === 0) {
            finish()
            return
        }
        const entry = waitingJobs[0]
        waitingJobs = waitingJobs.slice(1)
        current = entry
        setResult(entry.path, entry.index, { state: "reading", text: "", srt: "" })
        const options = {
            path: entry.path, index: entry.index, kind: entry.kind, language: entry.language,
            forced: entry.forced, captions: entry.captions, title: entry.title || "",
            captionsTag: captionsTag, forcedTag: forcedTag,
            overwrite: saved.overwrite === true, fallbackLanguage: onlyNocr && canFollow ? "mediaflo" : fallbackLanguage,
            tessLanguages: (saved.tessLanguages || "").trim(), doubtLevel: doubtLevel, doubtDictionary: saved.doubtDictionary !== false,
            tesseract: saved.tesseract || "", ocrEngine: ocrEngine, seconv: saved.seconv || "",
            nocrDatabase: saved.nocrDatabase || "", saveTo: saved.saveTo === "beside" ? "beside" : "folder",
            folder: saved.outputFolder || "", name: entry.name,
            upscale: saved.prepUpscale !== false, crop: saved.prepCrop !== false,
            contrast: saved.prepContrast !== false, invert: saved.prepInvert !== false,
            workers: ocrWorkers, keepPictures: keepPictures
        }
        if (!host.runAction("read", options) && current === entry) {
            current = null
            setResult(entry.path, entry.index, { state: "failed", text: action.text || qsTr("Could not start."), srt: "" })
            finishedTracks += 1
            Qt.callLater(runNext)
        }
    }

    function stop() {
        stopping = true
        waitingJobs = []
        if (current)
            host.cancelAction()
        else
            finish()
    }

    function fileName(path) {
        return String(path).split(/[\\/]/).pop()
    }

    function installNocr(everything) {
        const options = { seconv: everything || needsSeconv, database: everything || needsDatabase ? nocrChoice : "" }
        startNocr("nocr-install", options)
    }

    function installFiles(paths) {
        startNocr("nocr-install-files", { files: paths })
    }

    function startNocr(name, options) {
        nocrStopping = false
        nocrNote = { text: "", level: "good" }
        if (host.runAction(name, options))
            nocrAsked = name
        else
            nocrNote = { text: qsTr("Subtext is busy. Try again in a moment."), level: "warning" }
    }

    // A numbered list as rich text, like the nOCR help.
    function numbered(items) {
        return "<ol style='margin-top:0px;margin-bottom:0px;margin-left:16px;-qt-list-indent:0'>"
            + items.map(item => "<li>" + item + "</li>").join("") + "</ol>"
    }

    readonly property string guideLink: "<a href='" + (tessSetup.guide || "https://tesseract-ocr.github.io/tessdoc/Installation.html") + "'>" + qsTr("Tesseract install guide") + "</a>"

    // The exact steps for this system, as the nOCR help gives its own.
    readonly property var tesseractSteps: {
        const languages = qsTr("Open <b>Languages…</b> below and click <b>Install selected</b> for each language your videos need. Subtext ticks the ones it thinks you need.")
        const done = qsTr("Read your subtitles as usual.")
        if (tessSystem === "windows")
            return [qsTr("Click <b>Download and install Tesseract</b>. Subtext gets the installer (about 50 MB) from UB Mannheim, who build Tesseract for Windows, and installs it for you. Windows may ask for permission: click Yes."),
                    qsTr("Wait until it says Installed. Subtext finds Tesseract by itself."), languages, done]
        if (tessSystem === "macos" && tessSetup.brew)
            return [qsTr("Click <b>Install with Homebrew</b>. Subtext runs brew install tesseract in the background and shows what it prints. It can take a few minutes."),
                    qsTr("Wait until it says Installed."), languages, done]
        if (tessSystem === "macos")
            return [qsTr("Open the Terminal app. Homebrew, from %1, is the usual way to install programs on a Mac.").arg("<a href='https://brew.sh'>brew.sh</a>"),
                    qsTr("Click <b>Copy</b> below, paste the command in Terminal, press Return, and follow what it says."),
                    qsTr("Click <b>Check again</b>. A button to install Tesseract appears."), languages, done]
        if (tessLinux.command)
            return [qsTr("Open a terminal."),
                    qsTr("Click <b>Copy</b> below, paste the command in the terminal, and press Enter. It asks for your password."),
                    qsTr("Click <b>Check again</b>."), languages, done]
        return [qsTr("Install the <b>tesseract</b> package with your system's package manager. See the %1.").arg(guideLink),
                qsTr("Click <b>Check again</b>."), languages, done]
    }

    // What Linux needs besides the command: its language packages, or why there is no command.
    readonly property string tessSystemNote: {
        if (tessSystem !== "linux")
            return ""
        if (tessLinux.sealed)
            return qsTr("This system keeps its programs apart from the system, so the usual package command may not apply. Look in the %1 for yours.").arg(guideLink)
        if (!tessLinux.family)
            return ""
        return tessLinux.language
            ? qsTr("On %1, language data are separate packages named %2. Subtext can install languages itself instead, as shown below.")
                .arg(tessLinux.name || "").arg("<b>" + tessLinux.language.replace("{code}", "&lt;code&gt;") + "</b>")
            : qsTr("On %1, language data are separate packages. Subtext can install languages itself instead, as shown below.").arg(tessLinux.name || "")
    }

    function sizeText(bytes) {
        return bytes >= 1048576 ? qsTr("%1 MB").arg((bytes / 1048576).toFixed(bytes < 10485760 ? 1 : 0)) : qsTr("%1 KB").arg(Math.max(1, Math.round(bytes / 1024)))
    }

    function startTess(name, options) {
        tessStopping = false
        tessNote = { text: "", level: "good" }
        if (host.runAction(name, Object.assign({ tesseract: saved.tesseract || "", quality: tessQuality }, options)))
            tessAsked = name
        else
            tessNote = { text: qsTr("Subtext is busy. Try again in a moment."), level: "warning" }
    }

    function loadLanguages() {
        startTess("tess-languages", { defaultLanguage: mediafloLanguage, fallbackLanguage: fallbackLanguage })
    }

    function toggleLanguages() {
        tessManagerOpen = !tessManagerOpen
        if (tessManagerOpen && tessList.length === 0 && !action.running && supported)
            loadLanguages()
    }

    function chooseQuality(quality) {
        saveSetting("tessQuality", quality)
        tessList = []
        tessPicked = {}
        tessOutdated = []
        if (tessManagerOpen && !action.running)
            Qt.callLater(loadLanguages)
    }

    function pickLanguage(code, on) {
        const next = Object.assign({}, tessPicked)
        next[code] = on
        tessPicked = next
    }

    function installPickedLanguages() {
        startTess("tess-install-languages", { languages: tessPickedCodes.filter(code => tessRows.some(row => row.code === code && !row.installed)) })
    }

    function updateLanguages() {
        startTess("tess-install-languages", { languages: tessOutdated })
    }

    function chooseTesseractFile() {
        const chosen = host.chooseFile(tessSystem === "windows" ? qsTr("Choose the Tesseract installer (.exe) or a .traineddata file")
                                                                 : qsTr("Choose a .traineddata file"),
                                       (tessDownloads.installer || (tessDownloads.languages || [])[0] || "") || "~")
        if (chosen)
            startTess("tess-install-files", { files: [chosen] })
    }

    function copyCommand(edit) {
        edit.selectAll()
        edit.copy()
        edit.deselect()
        if (typeof host.showMessage === "function")
            host.showMessage(qsTr("Copied the command."), "good", 3000)
    }

    // Called once when a Tesseract install, check, or listing started here is over.
    function tessFinished() {
        const asked = tessAsked
        tessAsked = ""
        if (typeof host.setActivity === "function")
            host.setActivity("")
        if (!action.ok) {
            tessNote = { text: action.text, level: tessStopping || action.text === qsTr("Stopped.") ? "warning" : "bad" }
            return
        }
        let answer = {}
        try {
            answer = JSON.parse(action.text)
        } catch (error) {}
        if (asked === "tess-languages") {
            tessList = answer.languages || []
            tessPreselected = answer.preselected || []
            const picked = {}
            for (const code of tessPreselected)
                picked[code] = true
            tessPicked = picked
        } else if (asked === "tess-check") {
            const languages = answer.languages || {}
            const program = answer.program || {}
            tessOutdated = languages.outdated || []
            tessProgramNewer = program.newer === true
            const parts = []
            if (tessProgramNewer)
                parts.push(qsTr("A newer Tesseract is available: %1, and you have %2.").arg(program.latest || "?").arg(program.installed || "?"))
            if (tessOutdated.length > 0)
                parts.push(qsTr("%n language files have an update. Open Languages and click Update.", "", tessOutdated.length))
            tessNote = parts.length > 0 ? { text: parts.join(" "), level: "warning" }
                : { text: tessSetup.oneClick ? qsTr("Tesseract and the languages Subtext installed are the newest.")
                                             : qsTr("The languages Subtext installed are the newest. Your system's packages keep Tesseract itself current."), level: "good" }
        } else if (asked === "tess-remove-languages") {
            refreshTools()
        } else {
            const parts = []
            if (answer.program)
                parts.push(answer.version ? qsTr("Tesseract %1").arg(answer.version) : qsTr("Tesseract"))
            for (const code of answer.languages || [])
                parts.push(code)
            host.showMessage(qsTr("Installed %1.").arg(parts.join(" · ")), "good", 3500)
            tessPicked = {}
            tessOutdated = []
            tessProgramNewer = false
            refreshTools()
        }
    }

    function chooseDownloadedFile() {
        const chosen = host.chooseFile(qsTr("Choose the SeConv download (.zip or .tar.gz), the seconv program, or a .nocr file"),
                                       (downloadsFound.seconv || (downloadsFound.databases || [])[0] || "") || "~")
        if (chosen)
            installFiles([chosen])
    }

    // Called once when an install, check, or listing started here is over.
    function nocrFinished() {
        const asked = nocrAsked
        nocrAsked = ""
        if (typeof host.setActivity === "function")
            host.setActivity("")
        if (!action.ok) {
            nocrNote = { text: action.text, level: nocrStopping || action.text === qsTr("Stopped.") ? "warning" : "bad" }
            return
        }
        let answer = {}
        try {
            answer = JSON.parse(action.text)
        } catch (error) {}
        if (asked === "nocr-databases") {
            if (answer.length > 0) {
                nocrDatabases = answer
                nocrNote = { text: qsTr("%n nOCR databases are available. Choose one to download.", "", answer.length), level: "good" }
            }
        } else if (asked === "nocr-remove-databases") {
            refreshTools()
        } else if (asked === "nocr-check") {
            nocrNote = answer.newer
                ? { text: qsTr("A newer SeConv is available: %1, and you have %2. Click Reinstall to update it.").arg(answer.latest).arg(answer.installed || "?"), level: "warning" }
                : { text: qsTr("SeConv %1 is the newest.").arg(answer.installed || answer.latest), level: "good" }
        } else {
            const parts = []
            if (answer.seconv)
                parts.push(answer.seconvVersion ? qsTr("SeConv %1").arg(answer.seconvVersion) : qsTr("SeConv"))
            for (const file of answer.databases || [])
                parts.push(file)
            host.showMessage(qsTr("Installed %1.").arg(parts.join(" · ")), "good", 3500)
            refreshTools()
        }
    }

    onActionChanged: {
        if (nocrAsked !== "" && !action.running && (action.name || "") === nocrAsked) {
            nocrFinished()
        } else if (tessAsked !== "" && !action.running && (action.name || "") === tessAsked) {
            tessFinished()
        } else if (installing) {
            Qt.callLater(showInstallActivity)
        }
        if (current && action.name === "read" && !action.running) {
            const entry = current
            current = null
            if (action.ok) {
                let answer = {}
                try {
                    answer = JSON.parse(action.text)
                } catch (error) {}
                const earlier = results[key(entry.path, entry.index)] || {}
                if ((earlier.pictures && earlier.pictures !== answer.pictures) || (earlier.reviewPictures && earlier.reviewPictures !== answer.reviewPictures))
                    forgetPictures([{ pictures: earlier.pictures !== answer.pictures ? earlier.pictures : "",
                                      reviewPictures: earlier.reviewPictures !== answer.reviewPictures ? earlier.reviewPictures : "" }])
                setResult(entry.path, entry.index, { state: "done", srt: answer.srt || "", pictures: answer.pictures || "",
                    reviewPictures: answer.reviewPictures || "", doubtful: answer.doubtful || 0, summary: answer.summary || "",
                    text: qsTr("%n lines", "", answer.cues || 0) + (answer.guessed && answer.captions ? " · " + qsTr("CC") : "")
                        + (answer.guessed && answer.forced ? " · " + qsTr("forced") : "") })
                if (answer.srt)
                    written = written.concat([answer.srt])
            } else if (stopping) {
                setResult(entry.path, entry.index, { state: "skipped", text: qsTr("Stopped"), srt: "" })
            } else {
                setResult(entry.path, entry.index, { state: "failed", text: action.text, srt: "" })
            }
            finishedTracks += 1
            Qt.callLater(runNext)
        } else if (current && action.running) {
            Qt.callLater(showActivity)
        }
    }

    function showInstallActivity() {
        if (installing && typeof host.setActivity === "function")
            host.setActivity(action.text || ((action.name || "").indexOf("nocr-") === 0 ? qsTr("Installing nOCR") : qsTr("Installing Tesseract")), action.progress >= 0 ? action.progress : -1)
    }

    function showActivity() {
        if (reading && typeof host.setActivity === "function")
            host.setActivity(qsTr("Reading subtitles"), overallProgress)
    }

    function finish() {
        const wasStopped = stopping
        reading = false
        stopping = false
        current = null
        if (typeof host.setActivity === "function")
            host.setActivity("")
        for (const name in results)
            if (results[name].state === "waiting") {
                const parts = name.split("|")
                setResult(parts.slice(0, -1).join("|"), parseInt(parts[parts.length - 1]), { state: "", text: "", srt: "" })
            }
        const failed = Object.values(results).filter(entry => entry.state === "failed").length
        if (written.length > 0)
            host.badgeFiles(written)
        const parts = []
        if (written.length > 0)
            parts.push(qsTr("%n subtitle files written", "", written.length))
        if (failed > 0)
            parts.push(qsTr("%n failed", "", failed))
        if (wasStopped)
            parts.push(qsTr("stopped"))
        if (parts.length > 0)
            host.showMessage(parts.join(" · ") + ".", failed > 0 ? "bad" : wasStopped ? "warning" : "good", failed > 0 ? 6000 : 3500)
        sendBack(runJobs.map(entry => Object.assign({ path: entry.path }, results[key(entry.path, entry.index)] || {})),
                 wasStopped)
        runJobs = []
        if (!wasStopped && written.length > 0 && quietRun) {
            // Read without being asked here, so it waits for the user rather than opening a window.
            readyToReview = true
            host.notify(qsTr("Subtext"), qsTr("%n subtitle files are ready to review.", "", written.length))
        } else if (!wasStopped && written.length > 0) {
            host.notify(qsTr("Subtext"), qsTr("%n subtitle files are ready.", "", written.length))
            if (saved.reviewWhenDone === true)
                review()
        }
        quietRun = false
        Qt.callLater(readSent)
    }

    function review() {
        const done = Object.values(results).filter(entry => entry.state === "done" && entry.srt)
        const files = done.map(entry => entry.srt)
        // Newer MediaFlo versions show the pictures each subtitle was read from beside it.
        const pictures = {}
        for (const entry of done)
            if (entry.pictures)
                pictures[entry.srt] = entry.pictures
        const opened = files.length > 0 && (job.subtitlePictures === true && Object.keys(pictures).length > 0
            ? host.fixSubtitles(files, fixes, pictures) : host.fixSubtitles(files, fixes))
        if (files.length > 0 && !opened)
            host.showMessage(qsTr("Those subtitle files are gone."), "warning")
        if (opened) {
            readyToReview = false
            // The plugins that asked for these get the corrected files too.
            sendBack(Object.keys(results).filter(name => results[name].state === "done" && results[name].srt)
                .map(name => ({ path: name.slice(0, name.lastIndexOf("|")), state: "done", srt: results[name].srt })), false)
        }
    }

    readonly property int doneCount: Object.values(results).filter(entry => entry.state === "done" && entry.srt).length

    // The tracks read with lines Subtext isn't sure of, for the review.
    readonly property var doubtfulTracks: Object.keys(results).filter(name => results[name].state === "done" && results[name].srt && (results[name].doubtful || 0) > 0)
        .map(name => ({ srt: results[name].srt, name: fileName(results[name].srt), doubtful: results[name].doubtful }))
    readonly property int doubtfulTotal: doubtfulTracks.reduce((sum, track) => sum + track.doubtful, 0)

    function openReview(srt) {
        if (reading || doubtfulTracks.length === 0)
            return
        reviewTracks = doubtfulTracks
        reviewFirst = srt || ""
        showSettings = false
        reviewing = true
    }

    // A review was saved: update the track's line, hand the file on, and let go of pictures kept only for the review.
    function reviewSaved(srt, answer) {
        const name = Object.keys(results).find(each => results[each].srt === srt)
        if (!name)
            return
        const entry = Object.assign({}, results[name], { doubtful: answer.remaining || 0, summary: answer.summary || results[name].summary })
        if ((answer.remaining || 0) === 0 && entry.reviewPictures) {
            forgetPictures([{ reviewPictures: entry.reviewPictures }])
            entry.reviewPictures = ""
        }
        const next = Object.assign({}, results)
        next[name] = entry
        results = next
        // The file changed: MediaFlo marks it again, and a plugin that asked for it gets the corrected file.
        host.badgeFiles([srt])
        sendBack([{ path: name.slice(0, name.lastIndexOf("|")), state: "done", srt: srt }], false)
    }

    function addOwnLanguage() {
        const chosen = host.chooseFile(qsTr("Choose your Tesseract language data (a .traineddata file)"), "~")
        if (chosen)
            startTess("tess-install-own", { files: [chosen] })
    }

    function addOwnDatabase() {
        const chosen = host.chooseFile(qsTr("Choose your nOCR database (a .nocr file)"), "~")
        if (chosen)
            startNocr("nocr-install-own", { files: [chosen] })
    }

    function removeDatabase(entry) {
        if (entry.inUse && saved.nocrDatabase)
            saveSetting("nocrDatabase", "")
        startNocr("nocr-remove-databases", { names: [entry.name] })
    }

    property var tessLanguagesNote: ({ text: "", level: "good" })

    // Checks the "Tesseract languages" setting against what is installed before keeping it.
    function setTessLanguages(text) {
        text = text.trim()
        if (text === "") {
            tessLanguagesNote = { text: "", level: "good" }
            if ((saved.tessLanguages || "") !== "")
                saveSetting("tessLanguages", "")
            return true
        }
        let answer = {}
        try {
            answer = JSON.parse(host.queryAction("languages-check", { text: text, tesseract: saved.tesseract || "" }))
        } catch (error) {}
        if ((answer.problems || []).length > 0 || !answer.rules) {
            tessLanguagesNote = { text: (answer.problems || []).join(" ") || qsTr("Subtext couldn't check those names. Try again in a moment."), level: "bad" }
            return false
        }
        tessLanguagesNote = { text: Object.keys(answer.rules).map(language => qsTr("Tracks read as %1 use %2.").arg(language).arg(answer.rules[language])).join(" "), level: "good" }
        if (text !== (saved.tessLanguages || ""))
            saveSetting("tessLanguages", text)
        return true
    }

    function pillLevel(state) {
        return state === "done" ? "good" : state === "failed" ? "bad" : state === "reading" ? "info"
            : state === "skipped" ? "warning" : "muted"
    }

    function pillText(result) {
        if (result.state === "reading")
            return action.progress >= 0 ? qsTr("Reading %1%").arg(Math.round(action.progress * 100)) : qsTr("Reading")
        if (result.state === "done")
            return result.text
        if (result.state === "failed")
            return qsTr("Failed")
        if (result.state === "waiting")
            return qsTr("Waiting")
        if (result.state === "skipped")
            return result.text
        return ""
    }

    // MediaFlo 1.17.0 and later show the queue, a few settings, and the main buttons on the user's other computers.
    readonly property bool canRemote: !!host && job.remoteControl === true && typeof host.setRemote === "function"
    property int handledRemote: 0

    // A video's state from its chosen tracks, for the other computer's list.
    function remoteItem(row) {
        const tracks = pictureTracks(row)
        const chosen = tracks.filter(track => !skipped[key(row.path, track.index)])
        const states = chosen.map(track => (results[key(row.path, track.index)] || {}).state || "")
        const count = state => states.filter(value => value === state).length
        const item = { id: row.path, title: row.name || String(row.path).split(/[\\/]/).pop(),
                       detail: tracks.length ? trackSummary(row.path, tracks) : "" }
        if (tracks.length === 0)
            return Object.assign(item, { status: qsTr("No picture subtitles"), level: "muted" })
        if (count("reading")) {
            const progress = (count("done") + count("failed") + Math.max(0, action.progress)) / chosen.length
            return Object.assign(item, { status: pillText({ state: "reading" }), level: "info", progress: Math.min(1, progress) })
        }
        if (count("waiting"))
            return Object.assign(item, { status: qsTr("Waiting"), level: "muted", progress: (count("done") + count("failed")) / chosen.length })
        if (count("failed"))
            return Object.assign(item, { status: count("done") ? qsTr("%1 read · %2 failed").arg(count("done")).arg(count("failed"))
                                                                : qsTr("Failed"), level: count("done") ? "warning" : "bad" })
        if (count("skipped"))
            return Object.assign(item, { status: qsTr("Stopped"), level: "warning" })
        if (chosen.length && count("done") === chosen.length)
            return Object.assign(item, { status: qsTr("%n subtitle files written", "", chosen.length), level: "good", progress: 1 })
        if (chosen.length === 0)
            return Object.assign(item, { status: qsTr("No tracks"), level: "muted" })
        return Object.assign(item, { status: qsTr("%n tracks to read", "", chosen.length - count("done")), level: "muted" })
    }

    readonly property var remoteDescription: {
        const tagChoices = tag => [
            { value: "mediaflo", label: qsTr("Follow MediaFlo") },
            { value: "on", label: qsTr("Add %1 when the track is marked").arg(tag) },
            { value: "off", label: qsTr("Don't add %1").arg(tag) }
        ]
        const fallbackCodes = (canFollow ? ["mediaflo"] : []).concat(toolInfo.languages.length > 0 ? toolInfo.languages : ["eng"])
        const languages = languageGroups.slice(0, 30).map(group => ({
            key: "language." + group.language, type: "switch", label: qsTr("Read %1").arg(group.label),
            note: qsTr("%n tracks across the queue", "", group.keys.length), value: chosenIn(group) > 0, enabled: !reading }))
        return {
            summary: reading ? (action.text || qsTr("Reading subtitles"))
                : readyToReview && doneCount > 0 ? qsTr("%n subtitle files ready to review", "", doneCount)
                : inputs.length === 0 ? qsTr("No videos yet")
                : qsTr("%n videos", "", inputs.length) + " · " + qsTr("%n tracks to read", "", chosenJobs.length),
            items: inputs.slice(0, 500).map(row => remoteItem(row)),
            settings: languages.concat([
                { key: "ocrEngine", type: "choice", label: qsTr("OCR engine"), value: ocrEngine,
                  options: [{ value: "tesseract", label: qsTr("Tesseract") }, { value: "nocr", label: qsTr("nOCR (Subtitle Edit)") },
                            { value: "both", label: qsTr("Both (Tesseract, then nOCR for doubtful lines)") }] },
                { key: "fallbackLanguage", type: "choice", label: qsTr("When a track's language isn't installed or is unknown"),
                  value: fallbackCodes.indexOf(fallbackLanguage) >= 0 ? fallbackLanguage : fallbackCodes[0],
                  options: fallbackCodes.map(code => ({ value: code, label: code !== "mediaflo" ? code
                      : mediafloLanguage ? qsTr("Follow MediaFlo (%1)").arg(mediafloLanguage) : qsTr("Follow MediaFlo (none set, eng)") })) },
                { key: "saveTo", type: "choice", label: qsTr("Save subtitles to"), value: saved.saveTo === "beside" ? "beside" : "folder",
                  note: saved.saveTo === "beside" ? "" : outputFolder,
                  options: [{ value: "folder", label: qsTr("A folder") }, { value: "beside", label: qsTr("Beside each video") }] },
                { key: "captionsTag", type: "choice", label: qsTr("CC and SDH subtitles"), value: captionsTag, options: tagChoices(".cc") },
                { key: "forcedTag", type: "choice", label: qsTr("Forced subtitles"), value: forcedTag, options: tagChoices(".forced") },
                { key: "overwrite", type: "switch", label: qsTr("Replace subtitle files already there"), value: saved.overwrite === true }
            ]),
            actions: [
                { key: "add", label: qsTr("Add videos"), pick: "files", enabled: !reading,
                  extensions: ["mkv", "mp4", "m4v", "m2ts", "mts", "ts"] },
                { key: "addFolder", label: qsTr("Add folder"), pick: "folder", enabled: !reading,
                  note: qsTr("A Blu-ray folder, or a folder of videos") },
                { key: "start", label: qsTr("Read subtitles"), primary: true,
                  enabled: !reading && !scanning && chosenJobs.length > 0 },
                { key: "remove", label: qsTr("Remove"), items: true, enabled: !reading },
                { key: "clear", label: qsTr("Clear list"), enabled: !reading && !scanning && inputs.length > 0,
                  confirm: qsTr("Remove every video from Subtext's list? No files are deleted.") }
            ]
        }
    }
    // The window is torn down with MediaFlo gone first.
    onRemoteDescriptionChanged: if (canRemote && host) host.setRemote(remoteDescription)

    // Heard from MediaFlo's signal rather than through `job`: removing videos changes the job, which inside the job's
    // own change handler would loop, yet the answer has to go back right away.
    Connections {
        target: root.canRemote ? root.host : null
        function onChanged() {
            const request = root.host && root.host.state.remoteRequest || ({ serial: 0 })
            if (request.serial <= root.handledRemote)
                return
            root.handledRemote = request.serial
            const answer = root.handleRemote(request)
            root.host.remoteDone(request.serial, answer === "", answer)
        }
    }

    // Do what was asked from another computer as the window would; "" when done, else why not.
    function handleRemote(request) {
        if (request.kind === "setting") {
            if (request.key.startsWith("language.")) {
                const group = languageGroups.find(group => "language." + group.language === request.key)
                if (!group || reading)
                    return qsTr("Subtext can't change that now.")
                chooseTracks(group.keys, request.value === true)
            } else {
                saveSetting(request.key, request.value)
            }
            return ""
        }
        if (request.key === "add" || request.key === "addFolder") {
            if (reading || !host.queueFiles(request.paths))
                return qsTr("Subtext is busy. Try again in a moment.")
        } else if (request.key === "start") {
            if (reading || scanning || chosenJobs.length === 0)
                return qsTr("Choose videos with Blu-ray or DVD subtitles to read first.")
            if (!engineReady)
                return onlyNocr ? qsTr("Subtitle Edit's seconv or its nOCR database was not found on this computer. Subtext's settings show how to install them.")
                                : qsTr("Tesseract was not found on this computer. Subtext's settings show how to install it.")
            start()
            if (!reading)
                return qsTr("Subtext couldn't start reading.")
        } else if (request.key === "remove") {
            if (reading)
                return qsTr("Wait for reading to finish first.")
            const indexes = []
            inputs.forEach((row, index) => { if (request.items.indexOf(row.path) >= 0) indexes.push(index) })
            for (const index of indexes.reverse())
                removeVideo(index)
        } else if (request.key === "clear") {
            if (reading || scanning)
                return qsTr("Wait for reading to finish first.")
            clearQueue()
        } else {
            return qsTr("Subtext can't do that.")
        }
        return ""
    }

    Component.onCompleted: {
        if (canRemote)
            host.setRemote(remoteDescription)
        refreshTools()
        // Pictures left by an earlier session, which its queue can no longer reach.
        if (supported)
            host.queryAction("forget", { older: 86400 })
        restoreQueue()
    }

    DropArea {
        id: dropArea
        anchors.fill: parent
        enabled: root.supported && !root.reading && root.onVideos
        onDropped: drop => {
            if (root.host.queueFiles(drop.urls))
                drop.accept(Qt.CopyAction)
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        // Header: logo, name, tagline, then settings and about.
        RowLayout {
            Layout.fillWidth: true
            Layout.margins: 16
            Layout.bottomMargin: 10
            spacing: 10
            Image {
                source: Qt.resolvedUrl("logo.svg")
                sourceSize: Qt.size(36, 36)
                Layout.preferredWidth: 36
                Layout.preferredHeight: 36
            }
            ColumnLayout {
                spacing: 1
                RowLayout {
                    spacing: 8
                    Text {
                        text: "Subtext"
                        color: theme.text
                        // The plugin's name as TME and MediaFlo show theirs: bold, a size below MediaFlo's own title.
                        font.pixelSize: 22
                        font.weight: Font.Bold
                    }
                    Rectangle {
                        implicitWidth: betaText.implicitWidth + 12
                        implicitHeight: 16
                        radius: 4 * theme.corner
                        color: Qt.rgba(theme.orange.r, theme.orange.g, theme.orange.b, 0.16)
                        Text {
                            id: betaText
                            anchors.centerIn: parent
                            text: qsTr("RC")
                            color: theme.orange
                            font.pixelSize: 9
                            font.weight: Font.Bold
                            font.letterSpacing: 0.6
                        }
                        ToolTip.visible: betaMouse.containsMouse
                        ToolTip.text: qsTr("Subtext is a release candidate. Check what it reads before relying on it.")
                        MouseArea { id: betaMouse; anchors.fill: parent; hoverEnabled: true }
                    }
                    // Works with MediaFlo Remote, on the user's other computers and in the phone app.
                    Rectangle {
                        id: remoteBadge
                        objectName: "remoteBadge"
                        visible: typeof root.host?.setRemote === "function"
                        implicitWidth: remoteText.implicitWidth + 12
                        implicitHeight: 16
                        width: implicitWidth
                        height: implicitHeight
                        radius: 4 * theme.corner
                        color: Qt.rgba(theme.remote.r, theme.remote.g, theme.remote.b, 0.16)
                        Accessible.role: Accessible.StaticText
                        Accessible.name: qsTr("Works with MediaFlo Remote")
                        Text {
                            id: remoteText
                            anchors.centerIn: parent
                            text: qsTr("REMOTE")
                            color: theme.remote
                            font.pixelSize: 9
                            font.weight: Font.Bold
                            font.letterSpacing: 0.6
                        }
                        ToolTip.visible: remoteMouse.containsMouse
                        ToolTip.delay: 300
                        ToolTip.text: qsTr("Works with MediaFlo Remote: see and control %1 from your other computers and the MediaFlo Remote phone app. Turn it on in MediaFlo's Settings → Remote access.").arg("Subtext")
                        MouseArea { id: remoteMouse; anchors.fill: parent; hoverEnabled: true }
                    }
                }
                Text {
                    text: qsTr("Picture subtitles, read as text.")
                    color: theme.muted
                    font.pixelSize: 12
                }
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "subtextSettings"
                iconName: "settings"
                primary: root.showSettings
                enabled: !root.reviewing
                tip: root.showSettings ? qsTr("Back to the videos") : qsTr("Settings")
                onClicked: root.showSettings = !root.showSettings
            }
            AboutButton {
                id: aboutButton
                objectName: "subtextAbout"
                license: "MIT"
                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: theme.muted
                    font.pixelSize: 12
                    text: qsTr("Reads Blu-ray (PGS) and DVD (VobSub) picture subtitles and saves them as SRT files beside the video.")
                }
                Text {
                    id: tesseractCredit
                    objectName: "tesseractCredit"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: theme.muted
                    linkColor: theme.accent
                    font.pixelSize: 12
                    textFormat: Text.StyledText
                    text: qsTr("Text is read with %1 (%2), free software under the Apache License 2.0, or with %3 (%4), free software under the MIT License (Subtitle Edit 5 and later). Neither is included with Subtext; each is installed separately.")
                        .arg(root.toolInfo.version ? qsTr("Tesseract OCR %1").arg(root.toolInfo.version) : qsTr("Tesseract OCR"))
                        .arg("<a href='https://github.com/tesseract-ocr/tesseract'>github.com/tesseract-ocr/tesseract</a>")
                        .arg(root.toolInfo.seconvVersion ? qsTr("nOCR in Subtitle Edit %1").arg(root.toolInfo.seconvVersion) : qsTr("nOCR in Subtitle Edit"))
                        .arg("<a href='https://github.com/SubtitleEdit/subtitleedit'>github.com/SubtitleEdit/subtitleedit</a>")
                    onLinkActivated: link => Qt.openUrlExternally(link)
                    HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                }
                Text {
                    id: tessdataCredit
                    objectName: "tessdataCredit"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: theme.muted
                    linkColor: theme.accent
                    font.pixelSize: 12
                    textFormat: Text.StyledText
                    text: qsTr("Tesseract's language data come from %1 and %2 (Apache License 2.0).")
                        .arg("<a href='https://github.com/tesseract-ocr/tessdata_fast'>github.com/tesseract-ocr/tessdata_fast</a>")
                        .arg("<a href='https://github.com/tesseract-ocr/tessdata_best'>tessdata_best</a>")
                    onLinkActivated: link => Qt.openUrlExternally(link)
                    HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                }
            }
            ActionButton {
                id: sizeButton
                objectName: "windowSizeButton"
                implicitWidth: 30
                implicitHeight: 30
                padding: 0
                leftPadding: 0
                rightPadding: 0
                iconName: root.job.fullScreen || root.job.maximized ? "collapse" : "expand"
                Accessible.name: qsTr("Window size")
                Accessible.role: Accessible.ButtonMenu
                ToolTip.text: Accessible.name
                ToolTip.visible: hovered && !windowMenu.visible
                ToolTip.delay: 500
                onClicked: windowMenu.visible ? windowMenu.close() : windowMenu.open()

                Popup {
                    id: windowMenu
                    objectName: "windowSizeMenu"
                    y: sizeButton.height + 4
                    x: sizeButton.width - width
                    width: 200
                    padding: 6
                    focus: true
                    background: Rectangle {
                        radius: 10 * theme.corner
                        color: theme.panel
                        border.color: theme.border
                    }
                    contentItem: Column {
                        spacing: 2
                        Repeater {
                            model: root.windowSizes
                            delegate: ItemDelegate {
                                id: sizeChoice
                                required property var modelData
                                objectName: "windowSize_" + modelData.value
                                readonly property bool current: root.windowSize === modelData.value
                                width: windowMenu.availableWidth
                                implicitHeight: 32
                                leftPadding: 8
                                rightPadding: 10
                                Accessible.role: Accessible.MenuItem
                                Accessible.name: modelData.label
                                Accessible.checkable: true
                                Accessible.checked: current
                                onClicked: {
                                    windowMenu.close()
                                    root.host.setWindowSize(modelData.value)
                                }
                                contentItem: RowLayout {
                                    spacing: 8
                                    Item {
                                        implicitWidth: 14
                                        implicitHeight: 14
                                        Glyph {
                                            anchors.fill: parent
                                            visible: sizeChoice.current && drawing !== ""
                                            iconName: "check"
                                        }
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: sizeChoice.modelData.label
                                        color: theme.text
                                        font.pixelSize: 13
                                        font.weight: sizeChoice.current ? Font.DemiBold : Font.Normal
                                    }
                                    Hint {
                                        Layout.fillWidth: false
                                        visible: text !== ""
                                        text: sizeChoice.modelData.shortcut ?? ""
                                    }
                                }
                                background: Rectangle {
                                    radius: 6 * theme.corner
                                    color: sizeChoice.hovered || sizeChoice.visualFocus ? theme.raised : "transparent"
                                }
                            }
                        }
                    }
                }
                contentItem: Item {
                    Glyph {
                        anchors.centerIn: parent
                        width: 14
                        height: 14
                        iconName: sizeButton.iconName
                        ink: sizeButton.ink
                    }
                }
            }
        }

        Shortcut {
            sequence: "F11"
            onActivated: root.host.toggleFullScreen()
        }
        Shortcut {
            sequence: "Escape"
            enabled: root.showSettings
            onActivated: root.showSettings = false
        }
        Shortcut {
            sequences: ["Ctrl+Return", "Ctrl+Enter"]
            enabled: root.supported && root.onVideos && !root.reading && !root.scanning && root.chosenJobs.length > 0
            onActivated: root.start()
        }

        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.border }

        // While reading: which track, and how far along the whole run is.
        Rectangle {
            objectName: "subtextProgress"
            Layout.fillWidth: true
            visible: root.reading && !root.showSettings
            implicitHeight: progressColumn.implicitHeight + 20
            color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.07)
            ColumnLayout {
                id: progressColumn
                anchors { fill: parent; leftMargin: 16; rightMargin: 16; topMargin: 10; bottomMargin: 10 }
                spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    StatusPill {
                        level: "info"
                        label: qsTr("Reading")
                    }
                    Text {
                        objectName: "subtextProgressText"
                        Layout.fillWidth: true
                        text: root.action.text || qsTr("Starting…")
                        color: theme.text
                        font.pixelSize: 12
                        elide: Text.ElideMiddle
                    }
                    Text {
                        objectName: "subtextProgressPercent"
                        text: qsTr("%1%").arg(Math.round(root.overallProgress * 100))
                        color: theme.muted
                        font.pixelSize: 12
                        font.features: { "tnum": 1 }
                    }
                }
                MediaProgressBar {
                    Layout.fillWidth: true
                    from: 0
                    to: 1
                    value: root.overallProgress
                    indeterminate: root.action.progress < 0 && root.finishedTracks === 0
                    Accessible.name: qsTr("Reading progress")
                }
            }
        }

        // Settings, in place of the videos while open.
        Flickable {
            id: settingsView
            visible: root.showSettings
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            contentWidth: width
            contentHeight: settingsColumn.implicitHeight + 32
            ScrollBar.vertical: MediaScrollBar {}
            FastWheel { flickable: settingsView }

            ColumnLayout {
                id: settingsColumn
                x: 16
                y: 16
                width: Math.min(settingsView.width - 32, 820)
                spacing: 12

                ActionButton {
                    objectName: "subtextBack"
                    text: qsTr("Back to the videos")
                    iconName: "undo"
                    onClicked: root.showSettings = false
                }

                Card {
                    Layout.fillWidth: true
                    title: qsTr("Reading")
                    description: root.onlyNocr
                        ? qsTr("Subtext needs Subtitle Edit's seconv and an nOCR database to read pictures.")
                        : root.bothEngines
                            ? qsTr("Subtext reads with Tesseract and asks nOCR about the lines Tesseract isn't sure of. It needs Tesseract, and uses nOCR when it is installed.")
                            : qsTr("Subtext needs Tesseract OCR and the language data for each language it reads.")
                    Labeled {
                        Layout.fillWidth: true
                        label: qsTr("OCR engine")
                        FormSelect {
                            objectName: "ocrEngine"
                            model: [{ text: qsTr("Tesseract (default)"), value: "tesseract" },
                                    { text: qsTr("nOCR (Subtitle Edit)"), value: "nocr" },
                                    { text: qsTr("Both (Tesseract, then nOCR for doubtful lines)"), value: "both" }]
                            currentIndex: root.onlyNocr ? 1 : root.bothEngines ? 2 : 0
                            onActivated: root.saveSetting("ocrEngine", currentValue)
                        }
                    }
                    Hint {
                        Layout.fillWidth: true
                        text: root.onlyNocr
                            ? qsTr("nOCR matches each letter's shape against a database from Subtitle Edit. There is no language data to install, and the database decides which scripts it can read.")
                            : root.bothEngines
                                ? qsTr("Tesseract reads every line and says how sure it is of each word. Lines with an unsure word, or a word not in the dictionary, are also read by nOCR, and Subtext keeps the reading with fewer words not in the dictionary (Tesseract's when they tie). Lines still in doubt can be reviewed. Without nOCR installed, it reads with Tesseract alone.")
                                : qsTr("Tesseract reads the pictures with language data. Choose nOCR to read with Subtitle Edit instead, or both to have nOCR check the lines Tesseract is unsure of.")
                    }
                    // One click to get SeConv and a database from Subtitle Edit; or install what was downloaded already.
                    ColumnLayout {
                        objectName: "nocrInstall"
                        Layout.fillWidth: true
                        visible: root.usesNocr
                        spacing: 8

                        Hint {
                            objectName: "nocrHelp"
                            Layout.fillWidth: true
                            visible: !root.nocrReady
                            color: theme.text
                            linkColor: theme.accent
                            textFormat: Text.RichText
                            text: "<ol style='margin-top:0px;margin-bottom:0px;margin-left:16px;-qt-list-indent:0'>"
                                + "<li>" + qsTr("Click <b>Download and install nOCR</b>. Subtext gets two files from Subtitle Edit: the SeConv program for %1 (about 40 MB) and the %2 letter database (about 1 MB).")
                                    .arg(root.seconvSystem || qsTr("your computer")).arg(root.databaseFile) + "</li>"
                                + "<li>" + qsTr("Wait until it says Installed. Subtext finds both files by itself.") + "</li>"
                                + "<li>" + qsTr("Read your subtitles as usual.") + "</li></ol>"
                            onLinkActivated: link => Qt.openUrlExternally(link)
                        }
                        Hint {
                            objectName: "seconvUnsupported"
                            Layout.fillWidth: true
                            visible: !root.nocrReady && (root.toolInfo.seconvAssetProblem || "") !== ""
                            color: theme.bad
                            text: root.toolInfo.seconvAssetProblem || ""
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            ActionButton {
                                objectName: "nocrInstallButton"
                                visible: !root.nocrReady
                                text: qsTr("Download and install nOCR")
                                iconName: "import"
                                primary: true
                                enabled: !root.action.running && root.supported && (root.toolInfo.seconvAsset || "") !== ""
                                onClicked: root.installNocr(false)
                            }
                            ActionButton {
                                objectName: "nocrCheckButton"
                                visible: root.nocrReady
                                text: qsTr("Check for update")
                                iconName: "refresh"
                                enabled: !root.action.running && root.supported && (root.installedHere.seconv || "") !== ""
                                onClicked: root.startNocr("nocr-check", {})
                            }
                            ActionButton {
                                objectName: "nocrReinstallButton"
                                visible: root.nocrReady
                                text: qsTr("Reinstall")
                                iconName: "import"
                                enabled: !root.action.running && root.supported && (root.toolInfo.seconvAsset || "") !== ""
                                onClicked: root.installNocr(true)
                            }
                            ActionButton {
                                objectName: "nocrFilesButton"
                                text: qsTr("Install from downloaded files…")
                                iconName: "folder"
                                enabled: !root.action.running && root.supported
                                onClicked: root.chooseDownloadedFile()
                            }
                        }
                        ActionButton {
                            objectName: "nocrDownloadsButton"
                            Layout.fillWidth: true
                            visible: root.downloadsToInstall.length > 0
                            text: root.downloadsToInstall.length > 1
                                ? qsTr("Install %1 and %2 from Downloads").arg(root.fileName(root.downloadsToInstall[0])).arg(root.fileName(root.downloadsToInstall[1]))
                                : qsTr("Install %1 from Downloads").arg(root.fileName(root.downloadsToInstall[0] || ""))
                            iconName: "import"
                            enabled: !root.action.running && root.supported
                            onClicked: root.installFiles(root.downloadsToInstall)
                        }
                        RowLayout {
                            objectName: "nocrDatabaseChoice"
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                text: qsTr("Database to download")
                                color: theme.muted
                                font.pixelSize: 12
                            }
                            FormSelect {
                                objectName: "nocrChoice"
                                Layout.fillWidth: true
                                model: root.nocrDatabases.map(entry => ({ text: entry.name, value: entry.name }))
                                currentIndex: Math.max(0, root.nocrDatabases.findIndex(entry => entry.name === root.nocrChoice))
                                onActivated: root.nocrChoice = currentValue
                            }
                            ActionButton {
                                objectName: "nocrListButton"
                                visible: root.nocrDatabases.length < 2
                                text: qsTr("Show all")
                                enabled: !root.action.running && root.supported
                                onClicked: root.startNocr("nocr-databases", {})
                            }
                            ActionButton {
                                objectName: "nocrGetDatabaseButton"
                                visible: root.nocrReady && (root.installedHere.databases || []).indexOf(root.databaseFile) < 0
                                text: qsTr("Download %1").arg(root.databaseFile)
                                iconName: "import"
                                enabled: !root.action.running && root.supported
                                onClicked: root.startNocr("nocr-install", { seconv: false, database: root.nocrChoice })
                            }
                        }
                        ColumnLayout {
                            objectName: "nocrProgress"
                            Layout.fillWidth: true
                            visible: root.installing
                            spacing: 6
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                MediaProgressBar {
                                    Layout.fillWidth: true
                                    from: 0
                                    to: 1
                                    value: Math.max(0, root.action.progress)
                                    indeterminate: root.action.progress < 0
                                    Accessible.name: qsTr("Installing nOCR")
                                }
                                ActionButton {
                                    objectName: "nocrStop"
                                    text: qsTr("Stop")
                                    iconName: "stop"
                                    onClicked: {
                                        root.nocrStopping = true
                                        root.host.cancelAction()
                                    }
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: root.action.text
                                color: theme.muted
                                font.pixelSize: 12
                                elide: Text.ElideRight
                            }
                        }
                        Hint {
                            objectName: "nocrReady"
                            Layout.fillWidth: true
                            visible: root.nocrReady && !root.installing
                            color: theme.good
                            text: (root.toolInfo.seconvVersion ? qsTr("Installed: SeConv %1 and %2.").arg(root.toolInfo.seconvVersion).arg(root.fileName(root.toolInfo.nocrDatabase))
                                                               : qsTr("Installed: SeConv and %1.").arg(root.fileName(root.toolInfo.nocrDatabase)))
                                + (root.installedHere.seconv && root.installedHere.seconv === root.toolInfo.seconv
                                   ? " " + qsTr("Subtext keeps its copy in %1.").arg(root.toolInfo.installFolder || "") : "")
                        }
                        Hint {
                            objectName: "nocrNote"
                            Layout.fillWidth: true
                            visible: root.nocrNote.text !== "" && !root.installing
                            color: root.nocrNote.level === "bad" ? theme.bad : root.nocrNote.level === "warning" ? theme.warning : theme.good
                            text: root.nocrNote.text
                        }
                        Hint {
                            objectName: "nocrManual"
                            Layout.fillWidth: true
                            visible: !root.nocrReady
                            linkColor: theme.accent
                            textFormat: Text.StyledText
                            text: qsTr("Or download them yourself: on the %1 page, under Assets, download <b>%2</b>; on the %3 page, download <b>%4</b>. Then click Install from downloaded files. Subtext also finds them in your Downloads folder.")
                                .arg("<a href='https://github.com/SubtitleEdit/subtitleedit/releases'>" + qsTr("Subtitle Edit releases") + "</a>")
                                .arg(root.toolInfo.seconvAsset || qsTr("the SeConv file for your computer"))
                                .arg("<a href='https://github.com/SubtitleEdit/subtitleedit/tree/main/Ocr'>" + qsTr("Subtitle Edit Ocr folder") + "</a>")
                                .arg(root.databaseFile)
                            onLinkActivated: link => Qt.openUrlExternally(link)
                            HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                        }
                        Hint {
                            objectName: "nocrAttribution"
                            Layout.fillWidth: true
                            text: qsTr("nOCR is part of Subtitle Edit 5 or later (MIT license). It is installed separately and is not included with Subtext. The files come from Subtitle Edit's GitHub.")
                        }
                    }
                    // Tesseract: the program for this system, and its language data in Subtext's own folder.
                    ColumnLayout {
                        objectName: "tesseractInstall"
                        Layout.fillWidth: true
                        visible: root.usesTesseract
                        spacing: 8

                        Hint {
                            objectName: "tesseractHelp"
                            Layout.fillWidth: true
                            visible: !root.tesseractFound
                            color: theme.text
                            linkColor: theme.accent
                            textFormat: Text.RichText
                            text: root.numbered(root.tesseractSteps)
                            onLinkActivated: link => Qt.openUrlExternally(link)
                        }
                        // The command to run, with a button that copies it: Linux, and Homebrew's own installer on a Mac without it.
                        RowLayout {
                            objectName: "tesseractCommandRow"
                            Layout.fillWidth: true
                            visible: !root.tesseractFound && root.tessCommand !== "" && (root.tessSystem === "linux" || (root.tessSystem === "macos" && !root.tessSetup.brew))
                            spacing: 8
                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: commandText.implicitHeight + 16
                                radius: 6 * theme.corner
                                color: theme.raised
                                border.width: 1
                                border.color: theme.border
                                TextEdit {
                                    id: commandText
                                    objectName: "tesseractCommand"
                                    anchors.fill: parent
                                    anchors.margins: 8
                                    readOnly: true
                                    selectByMouse: true
                                    wrapMode: TextEdit.Wrap
                                    text: root.tessCommand
                                    color: theme.text
                                    font.family: "monospace"
                                    font.pixelSize: 12
                                    Accessible.name: qsTr("Command")
                                }
                            }
                            ActionButton {
                                objectName: "tesseractCopyButton"
                                text: qsTr("Copy")
                                iconName: "export"
                                onClicked: root.copyCommand(commandText)
                            }
                        }
                        Hint {
                            objectName: "tesseractSystemNote"
                            Layout.fillWidth: true
                            visible: !root.tesseractFound && root.tessSystem === "linux" && root.tessSystemNote !== ""
                            linkColor: theme.accent
                            textFormat: Text.StyledText
                            text: root.tessSystemNote
                            onLinkActivated: link => Qt.openUrlExternally(link)
                        }
                        Hint {
                            objectName: "tesseractOld"
                            Layout.fillWidth: true
                            visible: root.tesseractOld
                            color: theme.bad
                            text: qsTr("Found Tesseract %1. Subtext's language data need Tesseract 4 or later, so update Tesseract.").arg(root.toolInfo.version || "")
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            ActionButton {
                                objectName: "tesseractInstallButton"
                                visible: !root.tesseractFound && root.tessSetup.oneClick === true
                                text: root.tessSystem === "windows" ? qsTr("Download and install Tesseract") : qsTr("Install with Homebrew")
                                iconName: "import"
                                primary: true
                                enabled: !root.action.running && root.supported
                                onClicked: root.startTess("tess-install-program", { update: false })
                            }
                            ActionButton {
                                objectName: "tesseractRecheckButton"
                                visible: !root.tesseractFound && root.tessSetup.oneClick !== true
                                text: qsTr("Check again")
                                iconName: "refresh"
                                primary: true
                                enabled: !root.action.running && root.supported
                                onClicked: root.refreshTools()
                            }
                            ActionButton {
                                objectName: "tesseractUpdateButton"
                                visible: root.tesseractFound && root.tessSetup.oneClick === true && root.tessProgramNewer
                                text: root.tessSystem === "windows" ? qsTr("Update Tesseract") : qsTr("Update with Homebrew")
                                iconName: "import"
                                primary: true
                                enabled: !root.action.running && root.supported
                                onClicked: root.startTess("tess-install-program", { update: true })
                            }
                            ActionButton {
                                objectName: "tesseractCheckButton"
                                visible: root.tesseractFound
                                text: qsTr("Check for update")
                                iconName: "refresh"
                                enabled: !root.action.running && root.supported
                                onClicked: root.startTess("tess-check", {})
                            }
                            ActionButton {
                                objectName: "tesseractFilesButton"
                                text: qsTr("Install from downloaded files…")
                                iconName: "folder"
                                enabled: !root.action.running && root.supported
                                onClicked: root.chooseTesseractFile()
                            }
                        }
                        ActionButton {
                            objectName: "tesseractDownloadsButton"
                            Layout.fillWidth: true
                            visible: root.tessDownloadsToInstall.length > 0
                            text: root.tessDownloadsToInstall.length > 2
                                ? qsTr("Install %1 files from Downloads").arg(root.tessDownloadsToInstall.length)
                                : root.tessDownloadsToInstall.length > 1
                                ? qsTr("Install %1 and %2 from Downloads").arg(root.fileName(root.tessDownloadsToInstall[0])).arg(root.fileName(root.tessDownloadsToInstall[1]))
                                : qsTr("Install %1 from Downloads").arg(root.fileName(root.tessDownloadsToInstall[0] || ""))
                            iconName: "import"
                            enabled: !root.action.running && root.supported
                            onClicked: root.startTess("tess-install-files", { files: root.tessDownloadsToInstall })
                        }
                        Hint {
                            objectName: "tesseractStatus"
                            Layout.fillWidth: true
                            visible: !root.installing
                            color: root.tesseractFound ? theme.good : theme.bad
                            text: root.tesseractFound
                                ? (root.toolInfo.version ? qsTr("Found Tesseract %1 at %2.").arg(root.toolInfo.version).arg(root.toolInfo.tesseract)
                                                         : qsTr("Found Tesseract at %1.").arg(root.toolInfo.tesseract))
                                  + " " + qsTr("Languages installed: %1.").arg((root.toolInfo.languages || []).join(", ") || qsTr("none"))
                                : qsTr("Tesseract was not found.")
                        }
                        ColumnLayout {
                            objectName: "tesseractLanguages"
                            Layout.fillWidth: true
                            spacing: 8
                            ActionButton {
                                objectName: "tesseractLanguagesButton"
                                text: root.tessManagerOpen ? qsTr("Hide languages") : qsTr("Languages…")
                                iconName: root.tessManagerOpen ? "collapse" : "expand"
                                enabled: root.supported
                                onClicked: root.toggleLanguages()
                            }
                            ColumnLayout {
                                objectName: "tesseractLanguageManager"
                                Layout.fillWidth: true
                                visible: root.tessManagerOpen
                                spacing: 8
                                Hint {
                                    Layout.fillWidth: true
                                    text: qsTr("Subtext keeps the language data it installs in %1. Languages from your system's packages keep working.").arg(root.tessdataInfo.folder || "")
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        text: qsTr("Quality")
                                        color: theme.muted
                                        font.pixelSize: 12
                                    }
                                    FormSelect {
                                        objectName: "tessQuality"
                                        Layout.fillWidth: true
                                        enabled: !root.action.running
                                        model: [{ text: qsTr("Fast (smaller, default)"), value: "fast" },
                                                { text: qsTr("Best (more accurate, larger)"), value: "best" }]
                                        currentIndex: root.tessQuality === "best" ? 1 : 0
                                        onActivated: root.chooseQuality(currentValue)
                                    }
                                }
                                FormTextField {
                                    objectName: "tessFilter"
                                    Layout.fillWidth: true
                                    placeholderText: qsTr("Find a language")
                                    text: root.tessFilter
                                    onTextEdited: root.tessFilter = text
                                }
                                Hint {
                                    objectName: "tessListEmpty"
                                    Layout.fillWidth: true
                                    visible: root.tessList.length === 0 && !(root.installing && root.tessAsked === "tess-languages")
                                    text: qsTr("The list of languages comes from GitHub. Click Load the list when you are online.")
                                }
                                ActionButton {
                                    objectName: "tessLoadButton"
                                    visible: root.tessList.length === 0
                                    text: qsTr("Load the list")
                                    iconName: "refresh"
                                    enabled: !root.action.running && root.supported
                                    onClicked: root.loadLanguages()
                                }
                                Rectangle {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: Math.min(260, Math.max(48, root.tessRows.length * 36 + 8))
                                    visible: root.tessRows.length > 0
                                    color: "transparent"
                                    radius: 6 * theme.corner
                                    border.width: 1
                                    border.color: theme.border
                                    clip: true
                                    ListView {
                                        id: tessListView
                                        objectName: "tesseractLanguageList"
                                        anchors.fill: parent
                                        anchors.margins: 4
                                        clip: true
                                        boundsBehavior: Flickable.StopAtBounds
                                        model: root.tessRows
                                        ScrollBar.vertical: MediaScrollBar {}
                                        FastWheel { flickable: tessListView }
                                        delegate: RowLayout {
                                            id: languageRow
                                            required property var modelData
                                            width: tessListView.width - 14
                                            height: 36
                                            spacing: 8
                                            TrackCheckBox {
                                                Layout.fillWidth: true
                                                text: languageRow.modelData.name + " (" + languageRow.modelData.code + ")"
                                                enabled: !languageRow.modelData.installed && !root.action.running
                                                shownState: languageRow.modelData.installed || root.tessPicked[languageRow.modelData.code] === true ? Qt.Checked : Qt.Unchecked
                                                onChosen: on => root.pickLanguage(languageRow.modelData.code, on)
                                            }
                                            Text {
                                                Layout.preferredWidth: 60
                                                horizontalAlignment: Text.AlignRight
                                                text: languageRow.modelData.size > 0 ? root.sizeText(languageRow.modelData.size) : ""
                                                color: theme.muted
                                                font.pixelSize: 12
                                            }
                                            Text {
                                                Layout.preferredWidth: 70
                                                text: languageRow.modelData.own ? qsTr("Your own") : languageRow.modelData.installed ? qsTr("Installed") : ""
                                                color: theme.good
                                                font.pixelSize: 12
                                            }
                                            ActionButton {
                                                Layout.preferredWidth: 124
                                                Layout.preferredHeight: 28
                                                opacity: languageRow.modelData.installed ? 1 : 0
                                                enabled: languageRow.modelData.installed && !root.action.running && root.supported
                                                text: qsTr("Remove")
                                                iconName: "trash"
                                                Accessible.name: qsTr("Remove %1").arg(languageRow.modelData.name)
                                                onClicked: root.startTess("tess-remove-languages", { languages: [languageRow.modelData.code] })
                                            }
                                        }
                                    }
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ActionButton {
                                        objectName: "tessInstallSelected"
                                        text: root.tessPickedSize > 0 ? qsTr("Install selected (%1)").arg(root.sizeText(root.tessPickedSize)) : qsTr("Install selected")
                                        iconName: "import"
                                        primary: true
                                        enabled: !root.action.running && root.supported && root.tessPickedSize > 0
                                        onClicked: root.installPickedLanguages()
                                    }
                                    ActionButton {
                                        objectName: "tessUpdateLanguages"
                                        visible: root.tessOutdated.length > 0
                                        text: qsTr("Update %n languages", "", root.tessOutdated.length)
                                        iconName: "refresh"
                                        enabled: !root.action.running && root.supported
                                        onClicked: root.updateLanguages()
                                    }
                                    ActionButton {
                                        objectName: "tessCheckLanguages"
                                        text: qsTr("Check for update")
                                        iconName: "refresh"
                                        enabled: !root.action.running && root.supported && (root.tessdataInfo.languages || []).length > 0
                                        onClicked: root.startTess("tess-check", {})
                                    }
                                }
                            }
                        }
                        ColumnLayout {
                            objectName: "tessProgress"
                            Layout.fillWidth: true
                            visible: root.installing && (root.action.name || "").indexOf("tess-") === 0
                            spacing: 6
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                MediaProgressBar {
                                    Layout.fillWidth: true
                                    from: 0
                                    to: 1
                                    value: Math.max(0, root.action.progress)
                                    indeterminate: root.action.progress < 0
                                    Accessible.name: qsTr("Installing Tesseract")
                                }
                                ActionButton {
                                    objectName: "tessStop"
                                    text: qsTr("Stop")
                                    iconName: "stop"
                                    onClicked: {
                                        root.tessStopping = true
                                        root.host.cancelAction()
                                    }
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: root.action.text
                                color: theme.muted
                                font.pixelSize: 12
                                elide: Text.ElideRight
                            }
                        }
                        Hint {
                            objectName: "tesseractNote"
                            Layout.fillWidth: true
                            visible: root.tessNote.text !== "" && !root.installing
                            color: root.tessNote.level === "bad" ? theme.bad : root.tessNote.level === "warning" ? theme.warning : theme.good
                            text: root.tessNote.text
                        }
                        Hint {
                            objectName: "tesseractManual"
                            Layout.fillWidth: true
                            visible: !root.tesseractFound
                            linkColor: theme.accent
                            textFormat: Text.StyledText
                            text: (root.tessSystem === "windows"
                                ? qsTr("Or download the installer yourself from the %1 page, then click Install from downloaded files. ")
                                    .arg("<a href='https://github.com/UB-Mannheim/tesseract/releases'>" + qsTr("Tesseract for Windows") + "</a>")
                                : qsTr("See the %1 for other ways to install it. ")
                                    .arg("<a href='" + (root.tessSetup.guide || "https://tesseract-ocr.github.io/tessdoc/Installation.html") + "'>" + qsTr("Tesseract install guide") + "</a>"))
                                + qsTr("Language files (.traineddata) come from %1 and %2; Subtext also finds them in your Downloads folder.")
                                    .arg("<a href='https://github.com/tesseract-ocr/tessdata_fast'>tessdata_fast</a>")
                                    .arg("<a href='https://github.com/tesseract-ocr/tessdata_best'>tessdata_best</a>")
                            onLinkActivated: link => Qt.openUrlExternally(link)
                            HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                        }
                        Hint {
                            objectName: "tesseractAttribution"
                            Layout.fillWidth: true
                            text: qsTr("Tesseract OCR is free software under the Apache License 2.0. It is installed separately and is not included with Subtext. On Windows the installer comes from UB Mannheim, which builds Tesseract for Windows.")
                        }
                    }
                    Labeled {
                        visible: root.usesTesseract
                        Layout.fillWidth: true
                        label: qsTr("Tesseract")
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            FormTextField {
                                id: tesseractField
                                objectName: "tesseractPath"
                                Layout.fillWidth: true
                                text: root.saved.tesseract || ""
                                placeholderText: root.toolInfo.tesseract || qsTr("Not found")
                                onEditingFinished: if (text !== (root.saved.tesseract || "")) root.saveSetting("tesseract", text.trim())
                            }
                            ActionButton {
                                text: qsTr("Browse…")
                                iconName: "folder"
                                onClicked: {
                                    const chosen = root.host.chooseFile(qsTr("Choose Tesseract"), root.toolInfo.tesseract || "~")
                                    if (chosen)
                                        root.saveSetting("tesseract", chosen)
                                }
                            }
                        }
                    }
                    Labeled {
                        visible: root.usesNocr
                        Layout.fillWidth: true
                        label: qsTr("Subtitle Edit's seconv")
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            FormTextField {
                                objectName: "seconvPath"
                                Layout.fillWidth: true
                                text: root.saved.seconv || ""
                                placeholderText: root.toolInfo.seconv || qsTr("Not found")
                                onEditingFinished: if (text !== (root.saved.seconv || "")) root.saveSetting("seconv", text.trim())
                            }
                            ActionButton {
                                text: qsTr("Browse…")
                                iconName: "folder"
                                onClicked: {
                                    const chosen = root.host.chooseFile(qsTr("Choose seconv"), root.toolInfo.seconv || "~")
                                    if (chosen)
                                        root.saveSetting("seconv", chosen)
                                }
                            }
                        }
                    }
                    Hint {
                        objectName: "seconvStatus"
                        Layout.fillWidth: true
                        visible: root.usesNocr && root.toolInfo.seconv !== ""
                        color: root.seconvTooOld ? theme.bad : theme.muted
                        text: root.seconvTooOld ? qsTr("Found seconv from Subtitle Edit %1, which has no nOCR. Subtitle Edit 5 or later is needed.").arg(root.toolInfo.seconvVersion)
                            : root.toolInfo.seconvVersion ? qsTr("Found seconv from Subtitle Edit %1.").arg(root.toolInfo.seconvVersion)
                                                          : qsTr("Found seconv.")
                    }
                    Labeled {
                        visible: root.usesNocr
                        Layout.fillWidth: true
                        label: qsTr("nOCR database")
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            FormTextField {
                                objectName: "nocrDatabasePath"
                                Layout.fillWidth: true
                                text: root.saved.nocrDatabase || ""
                                placeholderText: root.toolInfo.nocrDatabase || qsTr("Not found")
                                onEditingFinished: if (text !== (root.saved.nocrDatabase || "")) root.saveSetting("nocrDatabase", text.trim())
                            }
                            ActionButton {
                                text: qsTr("Browse…")
                                iconName: "folder"
                                onClicked: {
                                    const chosen = root.host.chooseFile(qsTr("Choose an nOCR database"), root.toolInfo.nocrDatabase || "~")
                                    if (chosen)
                                        root.saveSetting("nocrDatabase", chosen)
                                }
                            }
                        }
                    }
                    Hint {
                        objectName: "nocrDatabaseNote"
                        Layout.fillWidth: true
                        visible: root.usesNocr
                        color: root.usesNocr && root.toolInfo.nocrDatabase === "" ? (root.bothEngines ? theme.warning : theme.bad) : theme.muted
                        text: root.toolInfo.nocrDatabase !== ""
                            ? qsTr("Reading with %1. Latin.nocr reads Latin-script languages, such as English, French, and German. Choose another .nocr file for another script.").arg(root.toolInfo.nocrDatabase)
                            : root.saved.nocrDatabase ? qsTr("That nOCR database file was not found.")
                            : qsTr("No Latin.nocr was found in Subtitle Edit's data folder. Choose a .nocr file above.")
                    }
                    Labeled {
                        label: qsTr("When a track's language isn't installed or is unknown")
                        FormSelect {
                            objectName: "fallbackLanguage"
                            enabled: root.usesTesseract
                            readonly property var codes: (root.canFollow ? ["mediaflo"] : [])
                                .concat(root.toolInfo.languages.length > 0 ? root.toolInfo.languages : ["eng"])
                            model: codes.map(code => ({
                                text: code !== "mediaflo" ? code
                                    : root.mediafloLanguage ? qsTr("Follow MediaFlo (%1)").arg(root.mediafloLanguage)
                                    : qsTr("Follow MediaFlo (none set, eng)"),
                                value: code }))
                            currentIndex: Math.max(0, codes.indexOf(root.fallbackLanguage))
                            onActivated: root.saveSetting("fallbackLanguage", currentValue)
                        }
                    }
                    Hint {
                        objectName: "nocrLanguageNote"
                        Layout.fillWidth: true
                        visible: root.onlyNocr
                        text: qsTr("Not used with nOCR, which reads with one database whatever the language. A track that doesn't say its language is named after MediaFlo's default language, if one is set.")
                    }
                    FormSwitch {
                        objectName: "overwriteSubtitles"
                        Layout.fillWidth: true
                        text: qsTr("Replace subtitle files already there")
                        checked: root.saved.overwrite === true
                        onToggled: root.saveSetting("overwrite", checked)
                    }
                    Hint {
                        text: qsTr("Off, Subtext leaves an SRT file that is already there and skips that track.")
                    }
                    FormSwitch {
                        objectName: "reviewWhenDone"
                        Layout.fillWidth: true
                        text: qsTr("Open Clean up subtitles when reading finishes")
                        checked: root.saved.reviewWhenDone === true
                        onToggled: root.saveSetting("reviewWhenDone", checked)
                    }
                    Hint {
                        text: qsTr("MediaFlo's Clean up subtitles opens with the new files, to check and fix them.")
                    }
                    FormSwitch {
                        objectName: "rememberQueue"
                        visible: root.canRememberQueue
                        Layout.fillWidth: true
                        text: qsTr("Remember the queue")
                        checked: root.remembersQueue
                        onToggled: {
                            root.setRememberQueue(checked)
                            checked = Qt.binding(() => root.remembersQueue)
                        }
                    }
                    Hint {
                        visible: root.canRememberQueue
                        text: qsTr("Videos left in the queue come back the next time Subtext opens, with the tracks you left out.")
                    }
                }

                Card {
                    objectName: "ownTraining"
                    Layout.fillWidth: true
                    title: qsTr("Your own training files")
                    description: qsTr("Language data or databases you trained yourself, or got from someone who did. Subtext copies them into its own folder and reads with them as they are.")
                    Hint {
                        objectName: "ownTrainingHelp"
                        Layout.fillWidth: true
                        linkColor: theme.accent
                        textFormat: Text.StyledText
                        text: qsTr("nOCR databases are trained in Subtitle Edit's desktop app (Tools → OCR with nOCR, where you teach it letters), and Tesseract models with Tesseract's training tools (%1). Subtext doesn't train or change them: it uses them as they are.")
                            .arg("<a href='https://tesseract-ocr.github.io/tessdoc/tess5/TrainingTesseract-5.html'>" + qsTr("how to train Tesseract 5") + "</a>")
                        onLinkActivated: link => Qt.openUrlExternally(link)
                        HoverHandler { cursorShape: parent.hoveredLink ? Qt.PointingHandCursor : Qt.ArrowCursor }
                    }

                    // Tesseract: .traineddata files.
                    ColumnLayout {
                        objectName: "ownTesseract"
                        Layout.fillWidth: true
                        visible: root.usesTesseract
                        spacing: 8
                        GroupHeading { text: qsTr("Tesseract language data") }
                        ActionButton {
                            objectName: "ownLanguageAdd"
                            text: qsTr("Add your own language data…")
                            iconName: "add"
                            enabled: !root.action.running && root.supported
                            onClicked: root.addOwnLanguage()
                        }
                        Repeater {
                            model: (root.tessdataInfo.languages || []).filter(entry => entry.own === true)
                            delegate: RowLayout {
                                id: ownLanguage
                                required property var modelData
                                objectName: "ownLanguage_" + modelData.code
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    Layout.fillWidth: true
                                    text: ownLanguage.modelData.code
                                    color: theme.text
                                    font.pixelSize: 12
                                    elide: Text.ElideRight
                                }
                                Text {
                                    text: root.sizeText(ownLanguage.modelData.size)
                                    color: theme.muted
                                    font.pixelSize: 12
                                }
                                StatusPill {
                                    level: "info"
                                    label: qsTr("Your own")
                                }
                                ActionButton {
                                    Layout.preferredHeight: 28
                                    text: qsTr("Remove")
                                    iconName: "trash"
                                    enabled: !root.action.running && root.supported
                                    Accessible.name: qsTr("Remove %1").arg(ownLanguage.modelData.code)
                                    onClicked: root.startTess("tess-remove-languages", { languages: [ownLanguage.modelData.code] })
                                }
                            }
                        }
                        Hint {
                            Layout.fillWidth: true
                            text: qsTr("Choose a .traineddata file, such as a model fine-tuned from eng and named eng_custom. It shows under Languages… as Your own. To read with it, pick it under \"When a track's language isn't installed or is unknown\", or, under Advanced, write it in Tesseract languages, such as eng+eng_custom. Add one file at a time.")
                        }
                    }

                    // nOCR: .nocr files.
                    ColumnLayout {
                        objectName: "ownNocr"
                        Layout.fillWidth: true
                        visible: root.usesNocr
                        spacing: 8
                        GroupHeading { text: qsTr("nOCR databases") }
                        ActionButton {
                            objectName: "ownDatabaseAdd"
                            text: qsTr("Add your own nOCR database…")
                            iconName: "add"
                            enabled: !root.action.running && root.supported
                            onClicked: root.addOwnDatabase()
                        }
                        Repeater {
                            model: root.toolInfo.databases || []
                            delegate: RowLayout {
                                id: databaseRow
                                required property var modelData
                                objectName: "database_" + modelData.name
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    Layout.fillWidth: true
                                    text: databaseRow.modelData.name
                                    color: theme.text
                                    font.pixelSize: 12
                                    elide: Text.ElideRight
                                }
                                StatusPill {
                                    level: databaseRow.modelData.own ? "info" : "muted"
                                    label: databaseRow.modelData.own ? qsTr("Your own") : qsTr("From Subtitle Edit")
                                }
                                Text {
                                    visible: databaseRow.modelData.inUse
                                    text: qsTr("In use")
                                    color: theme.good
                                    font.pixelSize: 12
                                }
                                ActionButton {
                                    objectName: "databaseUse"
                                    Layout.preferredHeight: 28
                                    visible: !databaseRow.modelData.inUse
                                    text: qsTr("Use")
                                    iconName: "check"
                                    Accessible.name: qsTr("Read with %1").arg(databaseRow.modelData.name)
                                    onClicked: root.saveSetting("nocrDatabase", databaseRow.modelData.path)
                                }
                                ActionButton {
                                    objectName: "databaseRemove"
                                    Layout.preferredHeight: 28
                                    visible: databaseRow.modelData.own
                                    text: qsTr("Remove")
                                    iconName: "trash"
                                    enabled: !root.action.running && root.supported
                                    Accessible.name: qsTr("Remove %1").arg(databaseRow.modelData.name)
                                    onClicked: root.removeDatabase(databaseRow.modelData)
                                }
                            }
                        }
                        Hint {
                            Layout.fillWidth: true
                            text: qsTr("Choose a .nocr file, such as one trained in Subtitle Edit. It is listed here as Your own; click Use to read with it. A file named like one Subtitle Edit ships, such as Latin.nocr, isn't replaced: rename yours first. Add one file at a time.")
                        }
                    }
                }

                Card {
                    id: advancedCard
                    objectName: "advancedCard"
                    Layout.fillWidth: true
                    title: qsTr("Advanced")
                    description: qsTr("How Subtext prepares each picture and how many it reads at once. The defaults suit most discs.")
                    RowLayout {
                        objectName: "advancedReading"
                        Layout.fillWidth: true
                        spacing: 10
                        ActionButton {
                            objectName: "advancedToggle"
                            text: root.saved.advancedReading === true ? qsTr("Hide advanced settings") : qsTr("Show advanced settings")
                            iconName: root.saved.advancedReading === true ? "up" : "down"
                            onClicked: root.saveSetting("advancedReading", root.saved.advancedReading !== true)
                        }
                        StatusPill {
                            visible: root.saved.advancedReading !== true && root.advancedChanges > 0
                            level: "warning"
                            label: qsTr("%n non-default settings", "", root.advancedChanges)
                        }
                        Item { Layout.fillWidth: true }
                    }

                    Hint {
                        objectName: "nocrAdvancedNote"
                        Layout.fillWidth: true
                        visible: root.onlyNocr && root.saved.advancedReading === true
                        text: qsTr("nOCR reads each track in Subtitle Edit, so picture cleanup, reading several pictures at once, and keeping pictures for Clean up subtitles don't apply to it.")
                    }

                    GridLayout {
                        objectName: "advancedReadingSettings"
                        Layout.fillWidth: true
                        enabled: root.usesTesseract
                        visible: root.saved.advancedReading === true
                        columns: width >= 600 ? 2 : 1
                        columnSpacing: 24
                        rowSpacing: 16

                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.alignment: Qt.AlignTop
                            spacing: 6
                            GroupHeading { text: qsTr("Picture cleanup") }
                            Hint {
                                Layout.fillWidth: true
                                text: qsTr("Subtext prepares each subtitle picture before Tesseract reads it. Turn a step off if a disc reads worse.")
                            }
                            Repeater {
                                model: [
                                    { key: "prepUpscale", text: qsTr("Enlarge small text"),
                                      tip: qsTr("Small letters are enlarged up to three times, to the size Tesseract reads best.") },
                                    { key: "prepCrop", text: qsTr("Crop to the text"),
                                      tip: qsTr("Empty space around the letters is cut away, so specks there aren't read as letters.") },
                                    { key: "prepContrast", text: qsTr("Find the letters by contrast"),
                                      tip: qsTr("Each picture's own light and dark are told apart, so dim, grey, or soft-edged letters still read. Off, only bright letters count.") },
                                    { key: "prepInvert", text: qsTr("Turn dark-on-light text around"),
                                      tip: qsTr("Pictures that are mostly a light box are flipped, so their letters read too.") }
                                ]
                                FormSwitch {
                                    id: prepSwitch
                                    required property var modelData
                                    objectName: modelData.key
                                    Layout.fillWidth: true
                                    text: modelData.text
                                    checked: root.saved[modelData.key] !== false
                                    onToggled: root.saveSetting(modelData.key, checked)
                                    ToolTip.visible: hovered
                                    ToolTip.text: modelData.tip
                                    ToolTip.delay: 600
                                }
                            }
                            ActionButton {
                                objectName: "readingDefaults"
                                text: qsTr("Use the defaults")
                                enabled: root.advancedChanges > 0
                                onClicked: {
                                    const next = Object.assign({}, root.saved)
                                    for (const name of ["prepUpscale", "prepCrop", "prepContrast", "prepInvert", "keepPictures", "ocrWorkers", "doubtLevel", "doubtDictionary", "tessLanguages"])
                                        delete next[name]
                                    root.host.savePluginSettings(next)
                                }
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.alignment: Qt.AlignTop
                            spacing: 6
                            GroupHeading { text: qsTr("Speed and review") }
                            Labeled {
                                Layout.fillWidth: true
                                label: qsTr("Pictures read at once")
                                FormSelect {
                                    objectName: "ocrWorkers"
                                    model: [1, 2, 3, 4].map(count => ({
                                        text: count === 1 ? qsTr("1 (default)") : String(count), value: count }))
                                    currentIndex: root.ocrWorkers - 1
                                    onActivated: root.saveSetting("ocrWorkers", currentValue)
                                }
                            }
                            Hint {
                                Layout.fillWidth: true
                                text: qsTr("More can read a long track sooner, but use more of the computer and its memory. Try 2 first.")
                            }
                            FormSwitch {
                                objectName: "keepPictures"
                                Layout.fillWidth: true
                                text: qsTr("Keep pictures for Clean up subtitles")
                                checked: root.keepPictures
                                onToggled: root.saveSetting("keepPictures", checked)
                            }
                            Hint {
                                Layout.fillWidth: true
                                text: root.job.subtitlePictures === true
                                    ? qsTr("Clean up subtitles shows the picture each subtitle was read from, to check the text against. They're deleted when their video leaves the queue.")
                                    : qsTr("Needs a newer MediaFlo to show them in Clean up subtitles. They're deleted when their video leaves the queue.")
                            }
                        }
                    }

                    ColumnLayout {
                        objectName: "advancedDoubtful"
                        Layout.fillWidth: true
                        visible: root.saved.advancedReading === true && root.usesTesseract
                        spacing: 6
                        GroupHeading { text: qsTr("Doubtful lines") }
                        Hint {
                            Layout.fillWidth: true
                            text: qsTr("A line is doubtful when Tesseract is unsure of one of its words, or a word isn't in the dictionary (names, numbers, and capitalised words are left out). Doubtful lines can be reviewed, and with Both, nOCR reads them too.")
                        }
                        Labeled {
                            Layout.fillWidth: true
                            label: qsTr("A word Tesseract is less sure of than this makes the line doubtful")
                            FormSelect {
                                objectName: "doubtLevel"
                                readonly property var levels: [40, 50, 60, 70, 80, 90].concat([40, 50, 60, 70, 80, 90].indexOf(root.doubtLevel) < 0 ? [root.doubtLevel] : []).sort((a, b) => a - b)
                                model: levels.map(level => ({ text: level === 60 ? qsTr("%1% (default)").arg(level) : qsTr("%1%").arg(level), value: level }))
                                currentIndex: Math.max(0, levels.indexOf(root.doubtLevel))
                                onActivated: root.saveSetting("doubtLevel", currentValue)
                            }
                        }
                        Hint {
                            Layout.fillWidth: true
                            text: qsTr("A line whose words average less than 15 points above that is doubtful too.")
                        }
                        FormSwitch {
                            objectName: "doubtDictionary"
                            Layout.fillWidth: true
                            text: qsTr("Count words missing from the dictionary")
                            checked: root.saved.doubtDictionary !== false
                            onToggled: root.saveSetting("doubtDictionary", checked)
                        }
                        Hint {
                            objectName: "dictionaryNote"
                            Layout.fillWidth: true
                            text: root.dictionaryAvailable
                                ? qsTr("Uses MediaFlo's spelling dictionary for the language being read, when it has one.")
                                : qsTr("The spelling dictionary isn't available here, so only Tesseract's confidence counts. With Both, nOCR then never replaces Tesseract's reading.")
                        }
                        GroupHeading { text: qsTr("Tesseract languages") }
                        Hint {
                            Layout.fillWidth: true
                            text: qsTr("Leave empty to read each track with its own language. To read with your own language data, write names joined with + as Tesseract does, such as eng+eng_custom. Each entry is used for the language its first name starts with (eng_custom is for eng), or write the language first: eng=mine.")
                        }
                        FormTextField {
                            objectName: "tessLanguages"
                            Layout.fillWidth: true
                            text: root.saved.tessLanguages || ""
                            placeholderText: qsTr("Automatic")
                            onEditingFinished: root.setTessLanguages(text)
                        }
                        Hint {
                            objectName: "tessLanguagesNote"
                            Layout.fillWidth: true
                            visible: root.tessLanguagesNote.text !== ""
                            color: root.tessLanguagesNote.level === "bad" ? theme.bad : theme.good
                            text: root.tessLanguagesNote.text
                        }
                    }
                }

                Card {
                    Layout.fillWidth: true
                    title: qsTr("Saving")
                    description: qsTr("Subtitles are named like their video, the way MediaFlo names subtitles: Movie.en.srt, Movie.en.cc.srt for CC or SDH, Movie.en.forced.srt. A disc backup's are named after its folder.")
                    Hint {
                        text: root.canFollow
                            ? qsTr("Following MediaFlo, a track is CC/SDH or forced when its title says so, as in \"English SDH\", or, when it doesn't, when MediaFlo finds it from the text read.")
                            : qsTr("MediaFlo 1.14.8 or later can also tell CC/SDH and forced subtitles from their text.")
                    }
                    Repeater {
                        model: [
                            { key: "captionsTag", label: qsTr("CC and SDH subtitles"), tag: ".cc", value: root.captionsTag },
                            { key: "forcedTag", label: qsTr("Forced subtitles"), tag: ".forced", value: root.forcedTag }
                        ]
                        Labeled {
                            id: tagRow
                            required property var modelData
                            Layout.fillWidth: true
                            label: modelData.label
                            FormSelect {
                                objectName: tagRow.modelData.key
                                readonly property var choices: [
                                    { text: root.canFollow ? qsTr("Follow MediaFlo") : qsTr("Follow MediaFlo (needs MediaFlo 1.14.8)"), value: "mediaflo" },
                                    { text: qsTr("Add %1 when the track is marked").arg(tagRow.modelData.tag), value: "on" },
                                    { text: qsTr("Don't add %1").arg(tagRow.modelData.tag), value: "off" }
                                ]
                                model: choices
                                currentIndex: Math.max(0, choices.findIndex(choice => choice.value === tagRow.modelData.value))
                                onActivated: root.saveSetting(tagRow.modelData.key, currentValue)
                            }
                        }
                    }
                    Labeled {
                        Layout.fillWidth: true
                        label: qsTr("Save subtitles to")
                        FormSelect {
                            objectName: "saveTo"
                            model: [
                                { text: qsTr("A folder"), value: "folder" },
                                { text: qsTr("Beside each video"), value: "beside" }
                            ]
                            currentIndex: root.saved.saveTo === "beside" ? 1 : 0
                            onActivated: root.saveSetting("saveTo", currentValue)
                        }
                    }
                    Labeled {
                        Layout.fillWidth: true
                        visible: root.saved.saveTo !== "beside"
                        label: qsTr("Folder")
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            FormTextField {
                                objectName: "outputFolder"
                                Layout.fillWidth: true
                                text: root.saved.outputFolder || ""
                                placeholderText: root.toolInfo.defaultFolder || ""
                                onEditingFinished: if (text !== (root.saved.outputFolder || "")) root.saveSetting("outputFolder", text.trim())
                            }
                            ActionButton {
                                text: qsTr("Browse…")
                                iconName: "folder"
                                onClicked: {
                                    const chosen = root.host.chooseFolder(qsTr("Save subtitles to"), root.outputFolder || "~")
                                    if (chosen)
                                        root.saveSetting("outputFolder", chosen)
                                }
                            }
                        }
                    }
                    Hint {
                        Layout.fillWidth: true
                        text: root.saved.saveTo === "beside"
                            ? qsTr("A disc backup's subtitles go in its folder, beside BDMV, never inside it.")
                            : qsTr("Subtext makes the folder if it isn't there yet.")
                    }
                }

                Card {
                    id: handoffCard
                    objectName: "handoffCard"
                    visible: root.canAccept
                    Layout.fillWidth: true
                    title: qsTr("Working with other plugins")
                    description: qsTr("An encoder plugin can send its videos here to have their picture subtitles read, and get the SRT files back to save beside its encodes.")
                    // What a handoff from an encoder plugin needs, ticked off as each is set.
                    ColumnLayout {
                        objectName: "handoffSetup"
                        Layout.fillWidth: true
                        spacing: 6
                        readonly property var steps: [
                            { name: "connected", shown: root.job.pluginsIsolated !== undefined, done: root.job.pluginsIsolated !== true,
                              text: root.job.pluginsIsolated !== true ? qsTr("MediaFlo lets plugins send each other files.")
                                                                       : qsTr("Let plugins send each other files in MediaFlo."),
                              action: root.job.pluginsIsolated === true && typeof root.host.askToConnectPlugins === "function" ? qsTr("Allow") : "" },
                            { name: "accepting", shown: true, done: root.acceptsFiles,
                              text: root.acceptsFiles ? qsTr("Subtext accepts the videos other plugins send.")
                                                      : qsTr("Turn on \u201cAccept videos other plugins send\u201d below.") },
                            { name: "reading", shown: true, done: root.readsReceived,
                              text: root.readsReceived ? qsTr("They're read in the background as they arrive.")
                                                       : qsTr("Optional: turn on \u201cRead them right away\u201d below to read them in the background without asking.") },
                            { name: "encoder", shown: true, info: true,
                              text: qsTr("In the encoder plugin, turn on its setting to accept subtitles other plugins send, so they go back to it.") }
                        ].filter(step => step.shown)
                        Repeater {
                            model: parent.steps
                            delegate: RowLayout {
                                id: handoffStep
                                required property var modelData
                                objectName: "handoffStep_" + modelData.name
                                Layout.fillWidth: true
                                spacing: 8
                                Item {
                                    Layout.alignment: Qt.AlignTop
                                    Layout.topMargin: 1
                                    implicitWidth: 14
                                    implicitHeight: 14
                                    Glyph {
                                        anchors.fill: parent
                                        visible: handoffStep.modelData.done === true
                                        iconName: "check"
                                        ink: theme.ready
                                    }
                                    Rectangle {
                                        anchors.centerIn: parent
                                        visible: handoffStep.modelData.done !== true
                                        width: handoffStep.modelData.info ? 5 : 11
                                        height: width
                                        radius: width / 2
                                        color: handoffStep.modelData.info ? theme.muted : "transparent"
                                        border.width: handoffStep.modelData.info ? 0 : 1.5
                                        border.color: theme.yellow
                                    }
                                }
                                Text {
                                    objectName: "handoffStepText"
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: handoffStep.modelData.done === true ? theme.muted : theme.text
                                    font.pixelSize: 12
                                    text: handoffStep.modelData.text
                                }
                                ActionButton {
                                    visible: !!handoffStep.modelData.action
                                    text: handoffStep.modelData.action ?? ""
                                    onClicked: root.host.askToConnectPlugins()
                                }
                            }
                        }
                    }
                    FormSwitch {
                        objectName: "acceptFiles"
                        Layout.fillWidth: true
                        text: qsTr("Accept videos other plugins send")
                        checked: root.acceptsFiles
                        onToggled: {
                            // Plugins are kept apart until the user allows it in MediaFlo's own question.
                            if (!checked || root.job.pluginsIsolated !== true || typeof root.host.askToConnectPlugins !== "function"
                                    || root.host.askToConnectPlugins())
                                root.host.setAcceptsFiles(checked)
                            checked = Qt.binding(() => root.acceptsFiles)
                        }
                    }
                    FormSwitch {
                        objectName: "readReceived"
                        Layout.fillWidth: true
                        enabled: root.acceptsFiles
                        text: qsTr("Read them right away")
                        checked: root.readsReceived
                        onToggled: {
                            root.saveSetting("readReceived", checked)
                            checked = Qt.binding(() => root.readsReceived)
                        }
                    }
                    Hint {
                        text: root.readsReceived
                            ? qsTr("Videos another plugin sends are read in the background, with the tracks it chose, and Subtext tells you when they're ready to review. A plugin that asked for the subtitles gets them, and gets them again after you fix them.")
                            : qsTr("Videos another plugin sends are added to the list for you to read.")
                    }
                }

                Card {
                    visible: !!root.job.app && root.job.app.supported === true
                    Layout.fillWidth: true
                    title: qsTr("Open as an app")
                    description: qsTr("Add Subtext to your app launcher to open it on its own, without the MediaFlo window. MediaFlo waits in the system tray meanwhile.")
                    FormSwitch {
                        id: appSwitch
                        objectName: "subtextApp"
                        Layout.fillWidth: true
                        text: qsTr("Subtext in the app launcher")
                        checked: !!root.job.app && root.job.app.added === true
                        onToggled: {
                            appProblem.text = root.host.setAppLauncher(checked)
                            checked = Qt.binding(() => !!root.job.app && root.job.app.added === true)
                        }
                    }
                    Hint {
                        id: appProblem
                        visible: text !== ""
                        color: theme.warning
                    }
                }
            }
        }

        // Older MediaFlo: no worker actions.
        EmptyState {
            visible: root.onVideos && !root.supported
            Layout.fillWidth: true
            Layout.fillHeight: true
            iconName: "warning"
            title: qsTr("Subtext needs a newer MediaFlo")
            hint: qsTr("Update MediaFlo to 1.14.7 or later to read subtitles.")
        }

        // The videos, empty.
        EmptyState {
            objectName: "subtextEmpty"
            visible: root.onVideos && root.supported && root.inputs.length === 0
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 16
            iconName: "video"
            busy: root.scanning
            title: root.scanning ? qsTr("Looking for subtitles…") : qsTr("No videos yet")
            hint: qsTr("Add videos or a Blu-ray folder, or drop them here.")
            dropTarget: true
            dropping: dropArea.containsDrag
            dropTitle: qsTr("Drop to add")
            ActionButton { text: qsTr("Add videos"); iconName: "add"; primary: true; onClicked: root.host.pickFiles() }
            ActionButton { text: qsTr("Add folder"); iconName: "folder"; onClicked: root.host.pickFolder() }
        }

        RowLayout {
            id: queueBar
            objectName: "subtextQueueBar"
            visible: root.onVideos && root.supported && root.inputs.length > 0
            Layout.fillWidth: true
            Layout.topMargin: 10
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            spacing: 8
            // Labels stay while the row's buttons fit with room left for the count.
            readonly property real labelledWidth: (languagesButton.visible ? languagesButton.labelledWidth + spacing : 0)
                + clearButton.labelledWidth + spacing
            readonly property bool roomy: width >= labelledWidth + 90
            Text {
                Layout.fillWidth: true
                text: qsTr("%n videos", "", root.inputs.length)
                color: theme.muted
                font.pixelSize: 12
                elide: Text.ElideRight
            }
            // Each language across every video: tick English and French to read those in all of them.
            ActionButton {
                id: languagesButton
                objectName: "subtextLanguages"
                visible: root.languageGroups.length > 1
                text: root.languageSummary + " \u25be"
                iconName: "tag"
                roomy: queueBar.roomy
                Layout.maximumWidth: Math.max(160, queueBar.width * 0.6)
                enabled: !root.reading
                tip: qsTr("Choose which languages to read in every video")
                Accessible.name: qsTr("Languages: %1").arg(root.languageSummary)
                onClicked: languagesMenu.opened ? languagesMenu.close() : languagesMenu.popup(languagesButton, 0, languagesButton.height + 4)
                Menu {
                    id: languagesMenu
                    objectName: "subtextLanguagesMenu"
                    MenuItem {
                        objectName: "subtextLanguagesAll"
                        iconName: "check"
                        leadWidth: 18
                        text: qsTr("All languages")
                        onTriggered: root.chooseTracks(root.languageGroups.reduce((keys, group) => keys.concat(group.keys), []), true)
                    }
                    MenuItem {
                        objectName: "subtextLanguagesNone"
                        iconName: "remove"
                        leadWidth: 18
                        text: qsTr("No languages")
                        onTriggered: root.chooseTracks(root.languageGroups.reduce((keys, group) => keys.concat(group.keys), []), false)
                    }
                    MenuSeparator {}
                    Instantiator {
                        model: root.languageGroups
                        // Check boxes rather than menu items, so the menu stays open while several are ticked.
                        delegate: TrackCheckBox {
                            id: languageCheck
                            required property var modelData
                            readonly property int total: modelData.keys.length
                            readonly property int chosenCount: root.chosenIn(modelData)
                            objectName: "subtextLanguage_" + modelData.language
                            width: languagesMenu.availableWidth
                            leftPadding: 10
                            rightPadding: 12
                            topPadding: 6
                            bottomPadding: 6
                            shownState: chosenCount === total ? Qt.Checked : chosenCount === 0 ? Qt.Unchecked : Qt.PartiallyChecked
                            text: chosenCount > 0 && chosenCount < total
                                ? qsTr("%1 · %2 of %3").arg(modelData.label).arg(chosenCount).arg(total)
                                : qsTr("%1 · %2").arg(modelData.label).arg(total)
                            Accessible.name: qsTr("%1: %2 of %3 tracks chosen").arg(modelData.label).arg(chosenCount).arg(total)
                            onChosen: on => root.chooseTracks(languageCheck.modelData.keys, on)
                        }
                        onObjectAdded: (index, object) => languagesMenu.insertItem(index + 3, object)
                        onObjectRemoved: (index, object) => languagesMenu.removeItem(object)
                    }
                }
            }
            ActionButton {
                id: clearButton
                objectName: "subtextClear"
                text: qsTr("Clear list")
                iconName: "trash"
                roomy: queueBar.roomy
                enabled: !root.reading && !root.scanning
                tip: qsTr("Remove every video from Subtext's list. No files are deleted.")
                onClicked: root.clearQueue()
            }
        }

        // The lines Subtext isn't sure of, in place of the videos.
        Review {
            id: reviewPanel
            objectName: "subtextReviewView"
            visible: root.reviewing && root.supported
            Layout.fillWidth: true
            Layout.fillHeight: true
            host: root.host
            tracks: root.reviewTracks
            first: root.reviewFirst
            active: visible
            onClosed: root.reviewing = false
            onSaved: (srt, answer) => root.reviewSaved(srt, answer)
        }

        // The videos and their picture subtitle tracks.
        ListView {
            id: videoList
            objectName: "subtextVideos"
            visible: root.onVideos && root.supported && root.inputs.length > 0
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.topMargin: 8
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            clip: true
            spacing: 8
            boundsBehavior: Flickable.StopAtBounds
            model: root.inputs
            ScrollBar.vertical: MediaScrollBar {}
            FastWheel { flickable: videoList; enabled: videoList.contentHeight > videoList.height }

            Rectangle {
                anchors.fill: parent
                visible: dropArea.containsDrag
                color: "transparent"
                border.width: 2
                border.color: theme.accent
                radius: 10 * theme.corner
                z: 5
            }

            delegate: Rectangle {
                id: videoCard
                required property var modelData
                required property int index
                readonly property var tracks: root.pictureTracks(modelData)
                width: videoList.width
                implicitHeight: videoColumn.implicitHeight + 24
                radius: 10 * theme.corner
                color: theme.panel
                border.color: theme.border

                ColumnLayout {
                    id: videoColumn
                    x: 14
                    y: 12
                    width: parent.width - 28
                    spacing: 6
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            Text {
                                Layout.fillWidth: true
                                text: videoCard.modelData.name
                                color: theme.text
                                font.pixelSize: 13
                                font.weight: Font.Medium
                                elide: Text.ElideMiddle
                            }
                            Text {
                                Layout.fillWidth: true
                                text: videoCard.modelData.summary || ""
                                color: theme.muted
                                font.pixelSize: 12
                                elide: Text.ElideRight
                            }
                        }
                        ActionButton {
                            id: trackButton
                            objectName: "subtextTracks"
                            visible: videoCard.tracks.length > 0
                            Layout.maximumWidth: Math.max(120, videoCard.width * 0.45)
                            text: root.trackSummary(videoCard.modelData.path, videoCard.tracks) + " \u25be"
                            iconName: "image"
                            roomy: videoCard.width >= 480
                            enabled: !root.reading
                            tip: qsTr("Choose which subtitle tracks to read in this video")
                            Accessible.name: qsTr("Tracks: %1").arg(root.trackSummary(videoCard.modelData.path, videoCard.tracks))
                            onClicked: trackMenu.opened ? trackMenu.close() : trackMenu.popup(trackButton, trackButton.width - trackMenu.width, trackButton.height + 4)
                            Menu {
                                id: trackMenu
                                objectName: "subtextTrackMenu"
                                MenuItem {
                                    text: qsTr("All tracks")
                                    iconName: "check"
                                    leadWidth: 18
                                    onTriggered: root.chooseTracks(videoCard.tracks.map(track => root.key(videoCard.modelData.path, track.index)), true)
                                }
                                MenuItem {
                                    text: qsTr("No tracks")
                                    iconName: "remove"
                                    leadWidth: 18
                                    onTriggered: root.chooseTracks(videoCard.tracks.map(track => root.key(videoCard.modelData.path, track.index)), false)
                                }
                                MenuSeparator {}
                                Instantiator {
                                    model: videoCard.tracks
                                    // Check boxes rather than menu items, so the menu stays open while several are ticked.
                                    delegate: TrackCheckBox {
                                        id: trackCheck
                                        required property var modelData
                                        readonly property string trackKey: root.key(videoCard.modelData.path, modelData.index)
                                        objectName: "subtextTrack_" + modelData.index
                                        width: trackMenu.availableWidth
                                        leftPadding: 10
                                        rightPadding: 12
                                        topPadding: 6
                                        bottomPadding: 6
                                        shownState: root.skipped[trackKey] ? Qt.Unchecked : Qt.Checked
                                        text: root.trackText(modelData)
                                        onChosen: on => root.toggleTrack(videoCard.modelData.path, trackCheck.modelData.index, on)
                                    }
                                    onObjectAdded: (index, object) => trackMenu.insertItem(index + 3, object)
                                    onObjectRemoved: (index, object) => trackMenu.removeItem(object)
                                }
                            }
                        }
                        ActionButton {
                            iconName: "remove"
                            enabled: !root.reading
                            tip: qsTr("Remove from the list")
                            onClicked: root.removeVideo(videoCard.index)
                        }
                    }
                    Text {
                        visible: videoCard.tracks.length === 0
                        Layout.fillWidth: true
                        text: qsTr("No picture subtitles. Text subtitles need no reading.")
                        color: theme.muted
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }
                    Repeater {
                        model: videoCard.tracks
                        // Only the tracks being or already read are listed, with how they went; the picker chooses.
                        delegate: ColumnLayout {
                            id: trackRow
                            required property var modelData
                            readonly property string trackKey: root.key(videoCard.modelData.path, modelData.index)
                            readonly property var result: root.results[trackKey] || ({ state: "", text: "", srt: "" })
                            visible: result.state !== ""
                            Layout.fillWidth: true
                            Layout.leftMargin: 4
                            spacing: 4
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    Layout.fillWidth: true
                                    text: root.trackText(trackRow.modelData)
                                    color: theme.text
                                    font.pixelSize: 12
                                    elide: Text.ElideRight
                                }
                                StatusPill {
                                    visible: label !== ""
                                    label: root.pillText(trackRow.result)
                                    level: root.pillLevel(trackRow.result.state)
                                    ToolTip.visible: trackRow.result.state === "failed" && pillMouse.containsMouse
                                    ToolTip.text: trackRow.result.text
                                    MouseArea { id: pillMouse; anchors.fill: parent; hoverEnabled: true }
                                }
                            }
                            // How the track was read, and the way into reviewing its doubtful lines.
                            RowLayout {
                                objectName: "subtextTrackSummary"
                                visible: trackRow.result.state === "done" && (trackRow.result.summary || "") !== ""
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    Layout.fillWidth: true
                                    text: trackRow.result.summary || ""
                                    color: theme.muted
                                    font.pixelSize: 11
                                    wrapMode: Text.WordWrap
                                }
                                ActionButton {
                                    objectName: "subtextTrackReview"
                                    visible: (trackRow.result.doubtful || 0) > 0
                                    Layout.preferredHeight: 28
                                    text: qsTr("Review %n doubtful lines", "", trackRow.result.doubtful || 0)
                                    iconName: "edit"
                                    enabled: !root.reading
                                    onClicked: root.openReview(trackRow.result.srt)
                                }
                            }
                        }
                    }
                }
            }
            footer: Item { width: 1; height: 8 }
        }

        // Footer: what's ready or written, then the actions.
        Rectangle {
            id: footerBar
            Layout.fillWidth: true
            implicitHeight: footerRow.implicitHeight + 20
            color: theme.panel
            visible: root.onVideos && root.supported
            Rectangle { anchors.top: parent.top; width: parent.width; height: 1; color: theme.border }
            RowLayout {
                id: footerRow
                anchors { fill: parent; margins: 10; leftMargin: 16; rightMargin: 16 }
                spacing: 10
                // Labels stay while every button fits with its label and room is left for the summary.
                readonly property real labelledWidth: (addButton.visible ? addButton.labelledWidth + spacing : 0)
                    + openFolderButton.labelledWidth + (doubtfulButton.visible ? doubtfulButton.labelledWidth + spacing : 0)
                    + reviewButton.labelledWidth + startButton.labelledWidth + 2 * spacing
                readonly property bool roomy: width >= labelledWidth + 200
                StatusPill {
                    id: statusPill
                    objectName: "subtextStatus"
                    visible: !root.reading && root.doneCount > 0 && (root.readyToReview || root.chosenJobs.length === 0)
                    level: "good"
                    label: qsTr("%n files written", "", root.doneCount)
                }
                Text {
                    objectName: "subtextSummary"
                    visible: !statusPill.visible
                    Layout.fillWidth: true
                    color: theme.muted
                    font.pixelSize: 12
                    elide: Text.ElideRight
                    text: root.reading ? qsTr("%1 of %2 tracks read").arg(root.finishedTracks).arg(root.totalTracks)
                        : root.pictureTrackCount === 0 ? qsTr("Add videos with Blu-ray or DVD subtitles.")
                        : qsTr("%n tracks to read", "", root.chosenJobs.length)
                }
                Item { Layout.fillWidth: true; visible: statusPill.visible }
                ActionButton {
                    id: addButton
                    visible: root.inputs.length > 0
                    text: qsTr("Add videos")
                    iconName: "add"
                    roomy: footerRow.roomy
                    enabled: !root.reading
                    onClicked: root.host.pickFiles()
                }
                ActionButton {
                    id: openFolderButton
                    objectName: "subtextOpenFolder"
                    text: qsTr("Open folder")
                    iconName: "folder"
                    roomy: footerRow.roomy
                    enabled: root.openableFolder !== ""
                    tip: root.saved.saveTo === "beside" ? qsTr("Open the folder of the last subtitles written")
                        : qsTr("Open %1").arg(root.openableFolder)
                    onClicked: root.openOutputFolder()
                }
                ActionButton {
                    id: doubtfulButton
                    objectName: "subtextReviewDoubtful"
                    visible: root.doubtfulTotal > 0 && !root.reading
                    text: qsTr("Review %n doubtful lines", "", root.doubtfulTotal)
                    iconName: "edit"
                    roomy: footerRow.roomy
                    tip: qsTr("Check the lines Subtext wasn't sure of against their pictures")
                    onClicked: root.openReview("")
                }
                ActionButton {
                    id: reviewButton
                    objectName: "subtextReview"
                    text: qsTr("Clean up subtitles…")
                    iconName: "wand"
                    roomy: footerRow.roomy
                    primary: root.readyToReview && !root.reading
                    enabled: !root.reading && root.doneCount > 0
                    tip: qsTr("Open the written subtitles in MediaFlo's Clean up subtitles window")
                    onClicked: root.review()
                }
                ActionButton {
                    id: startButton
                    objectName: "subtextStart"
                    primary: !root.reading && !root.readyToReview
                    danger: root.reading
                    text: root.reading ? qsTr("Stop") : qsTr("Read subtitles")
                    iconName: root.reading ? "stop" : "play"
                    roomy: footerRow.roomy
                    tip: root.reading ? "" : qsTr("Read the chosen subtitle tracks (Ctrl+Enter)")
                    enabled: root.reading ? !root.stopping : root.chosenJobs.length > 0 && !root.scanning
                    onClicked: root.reading ? root.stop() : root.start()
                }
            }
        }
    }
}
