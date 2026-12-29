pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import MediaFlo.PluginControls 1.0

// Subtext's review panel: the lines Subtext isn't sure of in one subtitle file, each with the picture it was read from, its
// time, its text to correct, and what the other engine read. Decisions are kept until Save writes them into the SRT.
Rectangle {
    id: panel
    objectName: "subtextReviewPanel"
    color: theme.window

    // MediaFlo's plugin host, the files to review ({srt, name, doubtful}), and the one to show first.
    property var host: null
    property var tracks: []
    property string first: ""
    // Whether the panel is showing; it loads its file when it opens.
    property bool active: false
    signal closed()
    signal saved(string srt, var answer)

    property string srt: ""
    property var info: ({ srt: "", name: "", summary: "", doubtful: [], total: 0 })
    property int current: 0
    // What was decided so far, by cue number: {status: "accepted", "fine", or "edited", text}.
    property var decisions: ({})
    property bool showRead: false
    property bool leaving: false
    property string note: ""
    readonly property var cues: info.doubtful || []
    readonly property var cue: current >= 0 && current < cues.length ? cues[current] : null
    readonly property int decided: Object.keys(decisions).length
    readonly property bool dirty: decided > 0
    readonly property int edited: Object.values(decisions).filter(entry => entry.status === "edited").length

    function fileUrl(path) {
        const text = String(path).replace(/\\/g, "/")
        return "file://" + (text.startsWith("/") ? "" : "/") + text.split("/").map(part => /^[A-Za-z]:$/.test(part) ? part : encodeURIComponent(part)).join("/")
    }

    function load(path, keepPlace) {
        srt = path
        let answer = {}
        try {
            answer = JSON.parse(host.queryAction("review", { srt: path }))
        } catch (error) {}
        info = answer.doubtful !== undefined ? answer : { srt: path, name: String(path).split(/[\\/]/).pop(), summary: "", doubtful: [], total: 0 }
        decisions = ({})
        leaving = false
        current = keepPlace ? Math.max(0, Math.min(current, cues.length - 1)) : 0
        showCue()
    }

    function open() {
        note = ""
        const wanted = first || (tracks[0] || {}).srt || ""
        if (wanted !== "")
            load(wanted, false)
    }

    onActiveChanged: if (active) open()

    function showCue() {
        field.text = cue ? (decisions[cue.number] || {}).text ?? cue.text : ""
        field.cursorPosition = field.length
        if (active && cue)
            field.forceActiveFocus()
    }

    function typed(text) {
        if (!cue)
            return
        const next = Object.assign({}, decisions)
        if (text !== cue.text)
            next[cue.number] = { status: "edited", text: text }
        else if (next[cue.number] && next[cue.number].status === "edited")
            delete next[cue.number]
        decisions = next
    }

    function decide(status, text) {
        const next = Object.assign({}, decisions)
        next[cue.number] = { status: status, text: text }
        decisions = next
    }

    function go(step) {
        if (cues.length === 0)
            return
        current = Math.max(0, Math.min(cues.length - 1, current + step))
        showCue()
    }

    // Keep the line as it stands, with any change typed, and move on.
    function accept() {
        if (!cue || field.text.trim() === "")
            return
        decide(field.text === cue.text ? "accepted" : "edited", field.text)
        note = ""
        if (current < cues.length - 1)
            go(1)
        else
            note = qsTr("That was the last one. Click Save to keep your changes.")
    }

    // The line is right as Subtext read it, whatever was typed.
    function markFine() {
        if (!cue)
            return
        decide("fine", cue.text)
        note = ""
        if (current < cues.length - 1)
            go(1)
        else {
            showCue()
            note = qsTr("That was the last one. Click Save to keep your changes.")
        }
    }

    function useAlternative() {
        if (!cue || !cue.alt)
            return
        field.text = cue.alt.text
        typed(field.text)
        field.forceActiveFocus()
    }

    function save() {
        if (!dirty || srt === "")
            return true
        const edits = {}
        const accepted = []
        for (const number in decisions)
            if (decisions[number].status === "edited")
                edits[number] = decisions[number].text
            else
                accepted.push(parseInt(number))
        let answer = {}
        try {
            answer = JSON.parse(host.queryAction("review-save", { srt: srt, edits: edits, accepted: accepted }))
        } catch (error) {
            answer = { error: qsTr("Subtext couldn't save.") }
        }
        if (answer.error) {
            note = answer.error
            return false
        }
        const name = srt
        load(name, true)
        note = answer.skipped > 0 ? qsTr("Saved %n lines. %1 couldn't be placed because the file changed.", "", answer.saved).arg(answer.skipped)
                                  : qsTr("Saved %n lines.", "", answer.saved)
        saved(name, answer)
        return true
    }

    function back() {
        if (dirty)
            leaving = true
        else
            closed()
    }

    function statusOf(number) {
        return (decisions[number] || {}).status || ""
    }

    function confidenceText(entry) {
        const parts = [entry.engine === "nocr" ? qsTr("Read by nOCR.") : qsTr("Read by Tesseract.")]
        if (entry.min !== null && entry.min !== undefined)
            parts.push(qsTr("Least sure word: %1%. Average: %2%.").arg(Math.round(entry.min)).arg(Math.round(entry.mean)))
        if (entry.unknown && entry.unknown.length > 0)
            parts.push(qsTr("Not in the dictionary: %1.").arg(entry.unknown.join(", ")))
        return parts.join(" ")
    }

    Shortcut {
        sequence: "Escape"
        enabled: panel.active
        onActivated: panel.back()
    }
    Shortcut {
        sequence: "Ctrl+S"
        enabled: panel.active
        onActivated: panel.save()
    }
    Shortcut {
        sequences: ["Ctrl+Right", "Ctrl+Down"]
        enabled: panel.active && !field.activeFocus
        onActivated: panel.go(1)
    }
    Shortcut {
        sequences: ["Ctrl+Left", "Ctrl+Up"]
        enabled: panel.active && !field.activeFocus
        onActivated: panel.go(-1)
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        RowLayout {
            Layout.fillWidth: true
            Layout.margins: 16
            Layout.bottomMargin: 8
            spacing: 10
            ActionButton {
                objectName: "reviewBack"
                text: qsTr("Back to the videos")
                iconName: "undo"
                onClicked: panel.back()
            }
            Text {
                Layout.fillWidth: true
                text: panel.tracks.length > 1 ? "" : qsTr("Doubtful lines in %1").arg(panel.info.name)
                color: theme.text
                font.pixelSize: 13
                font.weight: Font.DemiBold
                elide: Text.ElideMiddle
            }
            FormSelect {
                objectName: "reviewTrack"
                visible: panel.tracks.length > 1
                Layout.fillWidth: true
                Layout.maximumWidth: 420
                enabled: !panel.dirty
                model: panel.tracks.map(track => ({ text: track.name, value: track.srt }))
                currentIndex: Math.max(0, panel.tracks.findIndex(track => track.srt === panel.srt))
                onActivated: panel.load(currentValue, false)
                ToolTip.visible: !enabled && hovered
                ToolTip.text: qsTr("Save or go back before choosing another file.")
            }
            StatusPill {
                objectName: "reviewPosition"
                visible: panel.cue !== null
                level: "info"
                label: qsTr("%1 of %2").arg(panel.current + 1).arg(panel.cues.length)
            }
        }

        Text {
            objectName: "reviewSummary"
            Layout.fillWidth: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            Layout.bottomMargin: 8
            visible: text !== ""
            text: panel.info.summary || ""
            color: theme.muted
            font.pixelSize: 12
            wrapMode: Text.WordWrap
        }

        // Asked when leaving with changes that aren't saved.
        Rectangle {
            objectName: "reviewLeaving"
            Layout.fillWidth: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            Layout.bottomMargin: 8
            visible: panel.leaving
            implicitHeight: leavingRow.implicitHeight + 20
            radius: 10 * theme.corner
            color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.12)
            border.color: theme.warning
            Flow {
                id: leavingRow
                anchors { fill: parent; margins: 10 }
                spacing: 8
                Text {
                    width: Math.min(implicitWidth, parent.width)
                    height: 34
                    verticalAlignment: Text.AlignVCenter
                    text: qsTr("Your changes aren't saved yet.")
                    color: theme.text
                    font.pixelSize: 12
                }
                ActionButton {
                    objectName: "reviewLeaveSave"
                    text: qsTr("Save and go back")
                    iconName: "check"
                    primary: true
                    onClicked: if (panel.save()) panel.closed()
                }
                ActionButton {
                    objectName: "reviewLeaveDiscard"
                    text: qsTr("Discard changes")
                    iconName: "trash"
                    danger: true
                    onClicked: panel.closed()
                }
                ActionButton {
                    text: qsTr("Keep reviewing")
                    onClicked: panel.leaving = false
                }
            }
        }

        // Nothing left to review.
        ColumnLayout {
            objectName: "reviewEmpty"
            visible: panel.cue === null
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 16
            Item { Layout.fillHeight: true }
            Glyph {
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: 28
                Layout.preferredHeight: 28
                iconName: "check"
                ink: theme.good
            }
            Text {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignHCenter
                text: qsTr("No doubtful lines are left in this file.")
                color: theme.text
                font.pixelSize: 14
                font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                visible: panel.note !== ""
                horizontalAlignment: Text.AlignHCenter
                text: panel.note
                color: theme.muted
                font.pixelSize: 12
            }
            Item { Layout.fillHeight: true }
        }

        RowLayout {
            visible: panel.cue !== null
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.leftMargin: 16
            Layout.rightMargin: 16
            spacing: 12

            // The doubtful lines.
            Rectangle {
                Layout.preferredWidth: Math.max(180, Math.min(260, panel.width * 0.3))
                Layout.fillHeight: true
                radius: 10 * theme.corner
                color: theme.panel
                border.color: theme.border
                clip: true
                ListView {
                    id: cueList
                    objectName: "reviewList"
                    anchors { fill: parent; margins: 4 }
                    clip: true
                    boundsBehavior: Flickable.StopAtBounds
                    model: panel.cues
                    currentIndex: panel.current
                    ScrollBar.vertical: MediaScrollBar {}
                    FastWheel { flickable: cueList }
                    onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)
                    delegate: Rectangle {
                        id: cueRow
                        required property var modelData
                        required property int index
                        readonly property string status: panel.statusOf(modelData.number)
                        width: cueList.width - 10
                        height: 46
                        radius: 7 * theme.corner
                        color: index === panel.current ? theme.raised : "transparent"
                        MouseArea {
                            anchors.fill: parent
                            onClicked: {
                                panel.current = cueRow.index
                                panel.showCue()
                            }
                        }
                        RowLayout {
                            anchors { fill: parent; leftMargin: 8; rightMargin: 8 }
                            spacing: 8
                            StatusDot {
                                level: cueRow.status === "" ? "warning" : cueRow.status === "edited" ? "info" : "good"
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                Text {
                                    Layout.fillWidth: true
                                    text: cueRow.modelData.time.split(" → ")[0]
                                    color: theme.muted
                                    font.pixelSize: 11
                                    font.features: { "tnum": 1 }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: ((panel.decisions[cueRow.modelData.number] || {}).text ?? cueRow.modelData.text).split("\n")[0]
                                    color: theme.text
                                    font.pixelSize: 12
                                    elide: Text.ElideRight
                                }
                            }
                        }
                    }
                }
            }

            // The line being reviewed.
            Flickable {
                id: detail
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                contentWidth: width
                contentHeight: detailColumn.implicitHeight + 8
                ScrollBar.vertical: MediaScrollBar {}
                FastWheel { flickable: detail }

                ColumnLayout {
                    id: detailColumn
                    width: detail.width - 12
                    spacing: 10

                    // The pictures. Subtitles are drawn for a dark screen, so they sit on dark.
                    Rectangle {
                        objectName: "reviewPicture"
                        Layout.fillWidth: true
                        implicitHeight: pictures.implicitHeight + 20
                        radius: 10 * theme.corner
                        color: "#1b1d22"
                        ColumnLayout {
                            id: pictures
                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                            spacing: 6
                            Repeater {
                                model: panel.cue ? panel.cue.pictures : []
                                Image {
                                    id: shown
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Layout.maximumWidth: implicitWidth
                                    Layout.alignment: Qt.AlignHCenter
                                    Layout.preferredHeight: Math.max(24, Math.min(96, implicitHeight))
                                    visible: source != ""
                                    source: panel.showRead ? (modelData.read ? panel.fileUrl(modelData.read) : "")
                                                           : (modelData.source ? panel.fileUrl(modelData.source) : "")
                                    cache: false
                                    asynchronous: false
                                    fillMode: Image.PreserveAspectFit
                                    smooth: true
                                    Rectangle {
                                        anchors.fill: parent
                                        z: -1
                                        visible: panel.showRead
                                        color: "white"
                                    }
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                visible: !panel.cue || panel.cue.pictures.length === 0 || (panel.cue.pictures[0].source === "" && panel.cue.pictures[0].read === "")
                                horizontalAlignment: Text.AlignHCenter
                                text: qsTr("The picture for this line is no longer kept.")
                                color: "#9aa0aa"
                                font.pixelSize: 12
                            }
                        }
                        Rectangle {
                            objectName: "reviewShowRead"
                            anchors { right: parent.right; top: parent.top; margins: 6 }
                            implicitWidth: readLabel.implicitWidth + 20
                            implicitHeight: 24
                            radius: 6 * theme.corner
                            color: readMouse.containsMouse ? "#3a3e47" : "#2a2d34"
                            border.color: "#555a66"
                            Accessible.role: Accessible.Button
                            Accessible.name: readLabel.text
                            Text {
                                id: readLabel
                                anchors.centerIn: parent
                                text: panel.showRead ? qsTr("On screen") : qsTr("As read")
                                color: "#e6e8ec"
                                font.pixelSize: 11
                            }
                            MouseArea {
                                id: readMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: panel.showRead = !panel.showRead
                            }
                            ToolTip.visible: readMouse.containsMouse
                            ToolTip.text: panel.showRead ? qsTr("Show the picture as it appeared over the video") : qsTr("Show the cleaned-up picture Tesseract read")
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Text {
                            objectName: "reviewTime"
                            text: panel.cue ? panel.cue.time : ""
                            color: theme.text
                            font.pixelSize: 12
                            font.weight: Font.DemiBold
                            font.features: { "tnum": 1 }
                        }
                        StatusPill {
                            visible: panel.cue !== null && panel.statusOf(panel.cue.number) !== ""
                            level: panel.cue && panel.statusOf(panel.cue.number) === "edited" ? "info" : "good"
                            label: panel.cue ? (panel.statusOf(panel.cue.number) === "edited" ? qsTr("Changed")
                                : panel.statusOf(panel.cue.number) === "fine" ? qsTr("Marked as fine") : qsTr("Accepted")) : ""
                        }
                        Item { Layout.fillWidth: true }
                    }

                    TextArea {
                        id: field
                        objectName: "reviewText"
                        Layout.fillWidth: true
                        Layout.minimumHeight: 76
                        wrapMode: TextEdit.Wrap
                        font.pixelSize: 15
                        color: theme.text
                        selectionColor: theme.accent
                        selectedTextColor: theme.accentText
                        selectByMouse: true
                        padding: 10
                        Accessible.name: qsTr("Subtitle text")
                        background: Rectangle {
                            radius: 8 * theme.corner
                            color: theme.panel
                            border.width: 1
                            border.color: field.activeFocus ? theme.accent : theme.border
                        }
                        onTextChanged: if (activeFocus) panel.typed(text)
                        Keys.onPressed: event => {
                            const key = event.key
                            if ((key === Qt.Key_Return || key === Qt.Key_Enter) && !(event.modifiers & Qt.ShiftModifier)) {
                                panel.accept()
                                event.accepted = true
                            } else if ((event.modifiers & Qt.ControlModifier) && (key === Qt.Key_Right || key === Qt.Key_Down)) {
                                panel.go(1)
                                event.accepted = true
                            } else if ((event.modifiers & Qt.ControlModifier) && (key === Qt.Key_Left || key === Qt.Key_Up)) {
                                panel.go(-1)
                                event.accepted = true
                            }
                        }
                    }

                    // What the other engine read, to use instead.
                    Rectangle {
                        objectName: "reviewAlternative"
                        Layout.fillWidth: true
                        visible: panel.cue !== null && !!panel.cue.alt
                        implicitHeight: alternative.implicitHeight + 20
                        radius: 8 * theme.corner
                        color: altMouse.containsMouse ? theme.raised : "transparent"
                        border.color: theme.border
                        ColumnLayout {
                            id: alternative
                            anchors { fill: parent; margins: 10 }
                            spacing: 3
                            Text {
                                Layout.fillWidth: true
                                text: panel.cue && panel.cue.alt
                                    ? (panel.cue.alt.engine === "nocr" ? qsTr("nOCR read this instead. Click to use it.") : qsTr("Tesseract read this instead. Click to use it."))
                                    : ""
                                color: theme.muted
                                font.pixelSize: 11
                            }
                            Text {
                                Layout.fillWidth: true
                                text: panel.cue && panel.cue.alt ? panel.cue.alt.text : ""
                                color: theme.text
                                font.pixelSize: 14
                                wrapMode: Text.WordWrap
                            }
                        }
                        MouseArea {
                            id: altMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: panel.useAlternative()
                        }
                        Accessible.role: Accessible.Button
                        Accessible.name: qsTr("Use the other reading")
                    }

                    Text {
                        objectName: "reviewConfidence"
                        Layout.fillWidth: true
                        text: panel.cue ? panel.confidenceText(panel.cue) : ""
                        color: theme.muted
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        ActionButton {
                            objectName: "reviewPrevious"
                            text: qsTr("Previous")
                            iconName: "up"
                            enabled: panel.current > 0
                            tip: qsTr("Previous line (Ctrl+Left)")
                            onClicked: panel.go(-1)
                        }
                        ActionButton {
                            objectName: "reviewNext"
                            text: qsTr("Next")
                            iconName: "down"
                            enabled: panel.current < panel.cues.length - 1
                            tip: qsTr("Next line (Ctrl+Right)")
                            onClicked: panel.go(1)
                        }
                        ActionButton {
                            objectName: "reviewFine"
                            text: qsTr("Mark as fine")
                            iconName: "check"
                            tip: qsTr("The line is right as it was read")
                            onClicked: panel.markFine()
                        }
                        ActionButton {
                            objectName: "reviewAccept"
                            text: qsTr("Accept and next")
                            iconName: "check"
                            primary: true
                            tip: qsTr("Keep this text and go to the next line (Enter)")
                            onClicked: panel.accept()
                        }
                    }
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            implicitHeight: bottomRow.implicitHeight + 20
            color: theme.panel
            Rectangle { anchors.top: parent.top; width: parent.width; height: 1; color: theme.border }
            RowLayout {
                id: bottomRow
                anchors { fill: parent; margins: 10; leftMargin: 16; rightMargin: 16 }
                spacing: 10
                Text {
                    objectName: "reviewHint"
                    Layout.fillWidth: true
                    text: panel.note !== "" && panel.cue !== null ? panel.note
                        : qsTr("Enter accepts and goes on. Shift+Enter adds a line. Ctrl+arrows move between lines. Ctrl+S saves.")
                    color: theme.muted
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
                ActionButton {
                    objectName: "reviewSave"
                    text: panel.dirty ? qsTr("Save %n changes", "", panel.decided) : qsTr("Save")
                    iconName: "check"
                    primary: panel.dirty
                    enabled: panel.dirty
                    onClicked: panel.save()
                }
            }
        }
    }
}
