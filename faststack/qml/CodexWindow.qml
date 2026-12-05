pragma ComponentBehavior: Bound
import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Controls.Material 2.15
import QtQuick.Layouts 1.15
import QtQuick.Window 2.15

// The Codex chat for one upload card: what Codex said, follow-up questions,
// Refine ID (local iNaturalist records and close-up crops), and buttons that
// put its name in the card's name field or its reasoning in the notes.
// Declared inside the (application-modal) upload window, which makes this a
// child window that stays usable while the uploader is open.
Window {
    id: win
    title: "Codex identification" + (chat.exists ? " · " + chat.title : "")
    width: 700
    height: 640
    minimumWidth: 480
    minimumHeight: 420
    visible: false
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint | Qt.WindowMinMaxButtonsHint
    modality: Qt.NonModal
    color: "#1e1e1e"

    Material.theme: Material.Dark
    Material.accent: "#6366f1"

    property var uploader: null
    property int cardId: 0
    property var chat: ({ exists: false })
    property var models: []          // [{slug, efforts, defaultEffort}]
    readonly property color mutedText: "#9a9a9a"
    readonly property color errColor: "#ef5350"
    readonly property color okColor: "#9ccc65"

    function openFor(id) {
        if (id !== cardId) {
            question.text = ""
            sentQuestion = ""
        }
        cardId = id
        models = uploader ? uploader.codexModels() : []
        reload(true)
        show()
        raise()
        requestActivate()
        question.forceActiveFocus()
    }

    function reload(resetOptions) {
        if (!uploader || cardId === 0) return
        var before = chat.transcript ? chat.transcript.length : 0
        chat = uploader.codexChat(cardId)
        if (!chat.exists) { close(); return }
        if (resetOptions) {
            buildModelEntries()
            setOptions(chat.model, chat.effort)
        }
        promptPicker.currentIndex = chat.prompts.length - 1
        if (chat.transcript.length !== before) scrollTimer.restart()
    }

    // Model picker entries: the CLI's image-capable models, the one this
    // conversation used if the catalog no longer lists it, then the default.
    // Built when the window opens: rebuilding them on every answer would put
    // the pickers back to the first model.
    property var modelEntries: []
    function buildModelEntries() {
        var out = []
        var seen = {}
        for (var i = 0; i < models.length; i++) {
            out.push({ text: models[i].slug, value: models[i].slug })
            seen[models[i].slug] = true
        }
        if (chat.model && !seen[chat.model]) out.push({ text: chat.model, value: chat.model })
        out.push({ text: "Codex default", value: "" })
        modelEntries = out
    }
    function modelInfo(slug) {
        for (var i = 0; i < models.length; i++) if (models[i].slug === slug) return models[i]
        return null
    }
    function effortEntries(slug, preferred) {
        var info = modelInfo(slug)
        if (info) return info.efforts.map(function(e) { return { text: e, value: e } })
        // The CLI picks the model, so let it pick the effort as well.
        if (!slug) return [{ text: "Default", value: "" }]
        return [{ text: preferred || "Default", value: preferred || "" }]
    }
    function setOptions(slug, effort) {
        var index = 0
        for (var i = 0; i < modelEntries.length; i++) if (modelEntries[i].value === slug) index = i
        modelBox.currentIndex = index
        setEfforts(effort)
    }
    function setEfforts(preferred) {
        var slug = modelBox.currentIndex >= 0 ? modelEntries[modelBox.currentIndex].value : ""
        var info = modelInfo(slug)
        var entries = effortEntries(slug, preferred)
        effortBox.model = entries
        if (info && info.efforts.indexOf(preferred) < 0) preferred = info.defaultEffort
        var index = 0
        for (var i = 0; i < entries.length; i++) if (entries[i].value === preferred) index = i
        effortBox.currentIndex = index
    }
    function currentModel() { return modelBox.currentIndex >= 0 ? modelEntries[modelBox.currentIndex].value : "" }
    function currentEffort() {
        var entries = effortBox.model
        return entries && effortBox.currentIndex >= 0 ? entries[effortBox.currentIndex].value : ""
    }

    function send() {
        var text = question.text.trim()
        if (!text || chat.busy || !chat.hasConversation || !chat.canApply) return
        sentQuestion = text
        uploader.askCodex(cardId, text, currentModel(), currentEffort())
    }
    // The question waits in the box until Codex has answered it, so a failed
    // request can be sent again without retyping.
    property string sentQuestion: ""

    Connections {
        target: win.uploader
        function onCodexChanged(changedId) {
            if (!win.visible || changedId !== win.cardId) return
            var wasBusy = win.chat.busy
            var turns = win.chat.prompts ? win.chat.prompts.length : 0
            win.reload(false)
            if (wasBusy && !win.chat.busy && win.chat.prompts.length > turns
                    && win.sentQuestion !== "" && question.text.trim() === win.sentQuestion)
                question.text = ""
            if (!win.chat.busy) win.sentQuestion = ""
        }
        function onCardsChanged() {
            // The card went away (merged, split, every photo left out).
            if (win.visible) win.reload(false)
        }
    }

    Timer {
        id: scrollTimer
        interval: 0
        onTriggered: transcriptView.positionViewAtEnd()
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 12
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true
                text: win.chat.hasConversation ? win.chat.headline
                      : (win.chat.busy ? "Codex is looking at the photos…" : "No Codex identification yet")
                color: "white"
                font.pixelSize: 18
                font.bold: true
                font.italic: win.chat.name !== "" && win.chat.name !== undefined
                elide: Text.ElideRight
            }
        }

        TabBar {
            id: tabs
            Layout.fillWidth: true
            TabButton { text: "Chat" }
            TabButton { text: "Sent prompts" }
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: tabs.currentIndex

            // Chat
            ColumnLayout {
                spacing: 8
                Rectangle {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    color: "#262626"
                    border.color: "#3a3a3a"
                    radius: 6
                    ListView {
                        id: transcriptView
                        anchors.fill: parent
                        anchors.margins: 8
                        clip: true
                        spacing: 12
                        model: win.chat.transcript || []
                        ScrollBar.vertical: ScrollBar {}
                        delegate: Column {
                            id: entry
                            required property var modelData
                            width: transcriptView.width - 12
                            spacing: 2
                            Text {
                                text: entry.modelData.who
                                color: entry.modelData.who === "You" ? "#a5b4fc" : win.okColor
                                font.pixelSize: 12
                                font.bold: true
                            }
                            TextEdit {
                                width: parent.width
                                text: entry.modelData.text
                                textFormat: TextEdit.PlainText
                                readOnly: true
                                selectByMouse: true
                                wrapMode: TextEdit.Wrap
                                color: "white"
                                selectionColor: "#6366f1"
                                font.pixelSize: 13
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Label { text: "Model"; color: win.mutedText }
                    ComboBox {
                        id: modelBox
                        Layout.fillWidth: true
                        enabled: !win.chat.busy
                        model: win.modelEntries
                        textRole: "text"
                        onActivated: win.setEfforts(win.currentEffort())
                    }
                    Label { text: "Effort"; color: win.mutedText }
                    ComboBox {
                        id: effortBox
                        implicitWidth: 130
                        enabled: !win.chat.busy
                        textRole: "text"
                    }
                }

                ScrollView {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 80
                    TextArea {
                        id: question
                        objectName: "codexQuestion"
                        placeholderText: "Ask a follow-up or add details about the specimen (smell, spore print, size)…"
                        wrapMode: TextArea.Wrap
                        readOnly: win.chat.busy === true
                        Keys.onPressed: function(event) {
                            if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter)
                                    && (event.modifiers & Qt.ControlModifier)) {
                                win.send()
                                event.accepted = true
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.fillWidth: true
                        text: win.chat.busy ? "Waiting for Codex…" : (win.chat.error || "")
                        color: win.chat.busy ? win.mutedText : win.errColor
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        font.pixelSize: 12
                    }
                    Button {
                        text: "Refine ID"
                        enabled: win.chat.hasConversation === true && win.chat.canApply === true && !win.chat.busy
                        onClicked: win.uploader.refineCodex(win.cardId, win.currentModel(), win.currentEffort())
                        ToolTip.visible: hovered
                        ToolTip.text: "Check which of Codex's candidates iNaturalist has records of near this observation, add the close-up crops Codex asked for, and ask Codex to revise the identification."
                    }
                    Button {
                        text: "Send"
                        highlighted: true
                        enabled: win.chat.hasConversation === true && win.chat.canApply === true
                                 && !win.chat.busy && question.text.trim() !== ""
                        onClicked: win.send()
                        ToolTip.visible: hovered
                        ToolTip.text: "Send the follow-up (Ctrl+Enter)"
                    }
                }
            }

            // Sent prompts
            ColumnLayout {
                spacing: 8
                ComboBox {
                    id: promptPicker
                    Layout.fillWidth: true
                    model: win.chat.prompts || []
                    textRole: "label"
                }
                ScrollView {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    TextArea {
                        readOnly: true
                        wrapMode: TextArea.Wrap
                        selectByMouse: true
                        text: {
                            var prompts = win.chat.prompts || []
                            var i = promptPicker.currentIndex
                            return i >= 0 && i < prompts.length ? prompts[i].text : ""
                        }
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Button {
                visible: win.chat.name !== "" && win.chat.name !== undefined
                text: win.chat.nameApplied ? "✓ " + win.chat.name + " is the name" : "Apply " + win.chat.name
                enabled: win.chat.canApply === true && !win.chat.nameApplied && !win.chat.busy
                onClicked: win.uploader.applyCodexName(win.cardId)
                ToolTip.visible: hovered
                ToolTip.text: win.chat.canApply ? "Put Codex's current identification in the card's name field."
                                                : "This observation is already on iNaturalist."
            }
            Button {
                visible: win.chat.reasoning !== "" && win.chat.reasoning !== undefined
                text: win.chat.reasoningApplied ? "✓ Reasoning in notes" : "Add reasoning to notes"
                enabled: win.chat.canApply === true && !win.chat.reasoningApplied && !win.chat.busy
                onClicked: win.uploader.applyCodexReasoning(win.cardId)
                ToolTip.visible: hovered
                ToolTip.text: "Add Codex's suggested ID comment to the end of the card's notes (its description on iNaturalist), marked as suggested by Codex."
            }
            Item { Layout.fillWidth: true }
            Button {
                flat: true
                text: "Start over"
                enabled: win.chat.canApply === true && !win.chat.busy
                onClicked: win.uploader.restartCodex(win.cardId, win.currentModel(), win.currentEffort())
                ToolTip.visible: hovered
                ToolTip.text: "Ask Codex for a fresh identification of these photos. Its answer replaces this conversation."
            }
            Button {
                text: "Close"
                onClicked: win.close()
            }
        }
    }
}
