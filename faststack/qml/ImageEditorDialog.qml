pragma ComponentBehavior: Bound

import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Controls.Material 2.15
import QtQuick.Layouts 1.15
import QtQuick.Window 2.15
import "SliderCurve.js" as SliderCurve
import "SliderInput.js" as SliderInput

Window {
    id: imageEditorDialog
    width: 800
    height: 820
    property var uiStateRef: null
    property var controllerRef: null
    property var histogramModeOwner: null
    readonly property bool histogramOverlaidMode: histogramModeOwner
                                                   ? histogramModeOwner.histogramOverlaidMode
                                                   : true
    title: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.editorFilename ? "Image Editor - " + imageEditorDialog.uiStateRef.editorFilename + " (" + imageEditorDialog.uiStateRef.editorBitDepth + "-bit)" : "Image Editor"
    visible: imageEditorDialog.uiStateRef ? (imageEditorDialog.uiStateRef.isEditorOpen && imageEditorDialog.uiStateRef.isEditorExpanded) : false
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint
    property int updatePulse: 0
    property color backgroundColor: "#1e1e1e" // Default dark background
    property color textColor: "white" // Default text color
    property bool sourceExpanded: true
    readonly property int secondaryButtonHeight: 30

    // Modern Color Palette
    readonly property color accentColor: "#6366f1" // Modern Indigo
    readonly property color accentColorHover: "#818cf8"
    readonly property color accentColorSubtle: "#306366f1"
    readonly property color controlBg: "#10ffffff"
    readonly property color controlBorder: "#30ffffff"
    readonly property color separatorColor: "#20ffffff"
    readonly property bool darkTheme: imageEditorDialog.uiStateRef
                                      ? imageEditorDialog.uiStateRef.theme === 0
                                      : true
    readonly property color sliderTrackColor: darkTheme ? "#2e2e2e" : "#d9d6d2"
    readonly property color sliderTrackBorderColor: darkTheme ? "#383838" : "#aaa5a1"
    readonly property color sliderHandleColor: darkTheme ? "#e8e6e3" : "#3f3b39"
    readonly property color sliderHandleBorderColor: darkTheme ? "#5a5755" : "#7a7470"
    readonly property color sliderValueColor: darkTheme ? "#e8e6e3" : "#292624"
    readonly property color sliderZeroValueColor: darkTheme ? "#9a9591" : "#6b6764"

    Component.onCompleted: {
        imageEditorDialog.uiStateRef = uiState
        imageEditorDialog.controllerRef = controller
    }

    Material.theme: (imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.theme === 0) ? Material.Dark : Material.Light
    Material.accent: accentColor

    onClosing: (close) => {
        close.accepted = false
        imageEditorDialog.requestClose()
    }

    onVisibleChanged: {
        if (visible && imageEditorDialog.controllerRef) {
            imageEditorDialog.controllerRef.update_histogram()
        }
    }
    
    // Auto-update histogram when pulse changes (buttons, double-taps, spinbox)
    onUpdatePulseChanged: {
        if (visible && imageEditorDialog.controllerRef) {
            imageEditorDialog.controllerRef.update_histogram()
        }
    }

    function getBackendValue(key) {
        var _dependency = updatePulse;
        if (imageEditorDialog.uiStateRef && key in imageEditorDialog.uiStateRef) return imageEditorDialog.uiStateRef[key];
        return 0.0;
    }

    function sliderEditScale(key) {
        if (key === "contrast") return 0.5
        return (key === "exposure" || key === "whites") ? 2.0 : 1.0
    }

    function requestClose() {
        if (imageEditorDialog.controllerRef && imageEditorDialog.controllerRef.has_unsaved_edits()) {
            if (!discardDialog.opened) discardDialog.open()
        } else {
            if (imageEditorDialog.uiStateRef) imageEditorDialog.uiStateRef.isEditorOpen = false
        }
    }

    // Background
    color: imageEditorDialog.backgroundColor

    Shortcut {
        sequence: "Escape"
        context: Qt.WindowShortcut
        enabled: !discardDialog.opened
        onActivated: {
            imageEditorDialog.requestClose()
        }
    }
    Shortcut {
        sequence: "S"
        context: Qt.WindowShortcut
        enabled: !discardDialog.opened
                 && (imageEditorDialog.uiStateRef ? !imageEditorDialog.uiStateRef.isSaving : true)
        onActivated: {
            if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.save_edited_image()
            // Note: Editor closes automatically via _on_save_finished callback
        }
    }
    Dialog {
        id: discardDialog
        title: "Discard Edits?"
        modal: true
        anchors.centerIn: parent
        width: 280
        standardButtons: Dialog.Yes | Dialog.No

        onAboutToShow: if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.dialog_opened("qml-expanded-discard")
        onClosed: if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.dialog_closed("qml-expanded-discard")
        Component.onDestruction: if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.dialog_closed("qml-expanded-discard")

        Label {
            text: "You have unsaved edits.\nDiscard and close?"
            wrapMode: Text.WordWrap
        }

        onAccepted: {
            if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.discard_edit_parameters()
            if (imageEditorDialog.uiStateRef) imageEditorDialog.uiStateRef.isEditorOpen = false
        }
    }

    // Component for Section Separator
    Component {
        id: sectionSeparator
        Rectangle {
            Layout.fillWidth: true
            Layout.topMargin: 20
            Layout.bottomMargin: 5
            height: 1
            color: imageEditorDialog.separatorColor
        }
    }

    // Component for Section Header
    Component {
        id: sectionHeader
        ColumnLayout {
            property alias text: sectionHeaderText.text

            Layout.fillWidth: true
            Layout.topMargin: 5
            Layout.bottomMargin: 10
            spacing: 6

            Text {
                id: sectionHeaderText
                Layout.fillWidth: true
                font.pixelSize: 10
                font.weight: Font.DemiBold
                font.letterSpacing: 1.2
                color: "#9a9795"
            }

            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: "#2e2e2e"
            }
        }
    }

    ScrollView {
        anchors.fill: parent
        anchors.margins: 10
        anchors.topMargin: 5
        clip: true
        contentWidth: availableWidth

        RowLayout {
            width: parent.width
            spacing: 30

            // --- LEFT COLUMN ---
            ColumnLayout { 
                Layout.fillWidth: true
                Layout.preferredWidth: (parent.width - 30) / 2
                Layout.alignment: Qt.AlignTop
                spacing: 15

                // --- Light Group ---
                Loader { 
                    sourceComponent: sectionHeader 
                    Layout.topMargin: 0 // Remove top margin for the very first item
                    onLoaded: item.text = "LIGHT"
                }
                ListModel {
                    id: lightModel
                    ListElement { name: "Exposure"; key: "exposure"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Brightness"; key: "brightness"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Highlights"; key: "highlights"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Whites"; key: "whites"; reverse: false; min: -100; max: 300 }
                    ListElement { name: "Shadows"; key: "shadows"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Blacks"; key: "blacks"; reverse: false; min: -300; max: 100 }
                    ListElement { name: "Contrast"; key: "contrast"; reverse: false; min: -100; max: 100 }
                }
                Repeater { model: lightModel; delegate: editSlider }

                Loader { sourceComponent: sectionSeparator }

                // --- Detail Group ---
                Loader { 
                    sourceComponent: sectionHeader
                    onLoaded: item.text = "DETAIL"
                }
                ListModel {
                    id: detailModel
                    ListElement { name: "Clarity"; key: "clarity"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Texture"; key: "texture"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Sharpness"; key: "sharpness"; reverse: false; min: -100; max: 100 }
                }
                Repeater { model: detailModel; delegate: editSlider }

                HistogramModeToggle {
                    Layout.fillWidth: true
                    Layout.topMargin: 8
                    overlaidMode: imageEditorDialog.histogramOverlaidMode
                    onModeRequested: (overlaid) => {
                        if (imageEditorDialog.histogramModeOwner)
                            imageEditorDialog.histogramModeOwner.histogramOverlaidMode = overlaid
                    }
                }

                // Histogram display (overlaid or 3-channel)
                Item {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 140

                    OverlaidHistogram {
                        anchors.fill: parent
                        visible: imageEditorDialog.histogramOverlaidMode
                        rData: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["r"] || []) : []
                        gData: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["g"] || []) : []
                        bData: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["b"] || []) : []
                        rClip: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["r_clip"] || 0) : 0
                        gClip: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["g_clip"] || 0) : 0
                        bClip: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["b_clip"] || 0) : 0
                        rPreClip: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["r_preclip"] || 0) : 0
                        gPreClip: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["g_preclip"] || 0) : 0
                        bPreClip: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["b_preclip"] || 0) : 0
                        gridLineColor: imageEditorDialog.controlBorder
                    }

                    RowLayout {
                        anchors.fill: parent
                        visible: !imageEditorDialog.histogramOverlaidMode
                        spacing: 5

                        SingleChannelHistogram {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            channelName: "Red"; channelColor: "#e15050"
                            gridLineColor: imageEditorDialog.controlBorder
                            dangerColor: "#40ff0000"; textColor: imageEditorDialog.textColor; minimal: false
                            histogramData: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["r"] || []) : []
                            clipCount: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["r_clip"] || 0) : 0
                            preClipCount: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["r_preclip"] || 0) : 0
                        }
                        SingleChannelHistogram {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            channelName: "Green"; channelColor: "#50e150"
                            gridLineColor: imageEditorDialog.controlBorder
                            dangerColor: "#40ff0000"; textColor: imageEditorDialog.textColor; minimal: false
                            histogramData: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["g"] || []) : []
                            clipCount: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["g_clip"] || 0) : 0
                            preClipCount: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["g_preclip"] || 0) : 0
                        }
                        SingleChannelHistogram {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            channelName: "Blue"; channelColor: "#5050e1"
                            gridLineColor: imageEditorDialog.controlBorder
                            dangerColor: "#40ff0000"; textColor: imageEditorDialog.textColor; minimal: false
                            histogramData: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["b"] || []) : []
                            clipCount: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["b_clip"] || 0) : 0
                            preClipCount: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.histogramData ? (imageEditorDialog.uiStateRef.histogramData["b_preclip"] || 0) : 0
                        }
                    }
                }

                // Highlight State Indicators
                RowLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: 2
                    spacing: 15
                    
                    Label {
                        visible: (imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.highlightState && imageEditorDialog.uiStateRef.highlightState.headroom_pct > 0.001)
                        text: "📈 Headroom: " + (imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.highlightState ? (imageEditorDialog.uiStateRef.highlightState.headroom_pct * 100).toFixed(1) : "0.0") + "%"
                        font.pixelSize: 10
                        color: "#50e150"  // Green - good, recoverable
                        opacity: 0.8
                    }
                    Label {
                        visible: (imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.highlightState && imageEditorDialog.uiStateRef.highlightState.source_clipped_pct > 0.01)
                        text: "⚠ Clipped: " + (imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.highlightState ? (imageEditorDialog.uiStateRef.highlightState.source_clipped_pct * 100).toFixed(1) : "0.0") + "%"
                        font.pixelSize: 10
                        color: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.highlightState && imageEditorDialog.uiStateRef.highlightState.source_clipped_pct > 0.05 ? "#e15050" : "#e1a050"  // Red if severe, orange if mild
                        opacity: 0.8
                    }
                    Item { Layout.fillWidth: true }  // Spacer
                }
            }

            // --- RIGHT COLUMN ---
            ColumnLayout { 
                Layout.fillWidth: true
                Layout.preferredWidth: (parent.width - 30) / 2
                Layout.alignment: Qt.AlignTop
                spacing: 15

                // --- Source Group ---
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: 0 // Remove top margin for the very first item
                    visible: imageEditorDialog.uiStateRef ? imageEditorDialog.uiStateRef.hasRaw : false
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6

                        Text {
                            text: imageEditorDialog.sourceExpanded ? "▾" : "▸"
                            font.pixelSize: 10
                            color: "#9a9795"
                            Layout.alignment: Qt.AlignVCenter
                        }

                        Text {
                            text: "SOURCE"
                            font.pixelSize: 10
                            font.weight: Font.DemiBold
                            font.letterSpacing: 1.2
                            color: "#9a9795"
                            Layout.alignment: Qt.AlignVCenter
                        }

                        Rectangle {
                            Layout.alignment: Qt.AlignVCenter
                            implicitWidth: sourceBadgeText.implicitWidth + 10
                            implicitHeight: sourceBadgeText.implicitHeight + 4
                            color: "#2a2010"
                            border.color: "#3a3010"
                            border.width: 1
                            radius: 3

                            Text {
                                id: sourceBadgeText
                                anchors.centerIn: parent
                                text: "experimental"
                                font.pixelSize: 9
                                font.family: "IBM Plex Mono"
                                color: "#7a6a3a"
                            }
                        }

                        Item { Layout.fillWidth: true }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        height: 1
                        color: "#2e2e2e"
                    }

                    TapHandler {
                        acceptedButtons: Qt.LeftButton
                        onTapped: imageEditorDialog.sourceExpanded = !imageEditorDialog.sourceExpanded
                    }
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    visible: (imageEditorDialog.uiStateRef ? imageEditorDialog.uiStateRef.hasRaw : false) && imageEditorDialog.sourceExpanded
                    opacity: 0.65
                    spacing: 8

                    Button {
                        // RAW mode and back: "Edit JPG" leaves it for the JPG's own edits.
                        readonly property bool rawLoaded: imageEditorDialog.uiStateRef ? (imageEditorDialog.uiStateRef.isRawActive && imageEditorDialog.uiStateRef.hasRawDevelop) : false
                        readonly property bool leavesRaw: rawLoaded && (imageEditorDialog.uiStateRef ? imageEditorDialog.uiStateRef.hasJpeg : false)
                        text: (imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.isRawDeveloping) ? "Developing RAW..." : (leavesRaw ? "Edit JPG" : (rawLoaded ? "RAW Loaded" : (imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.hasRawDevelop ? "Edit RAW" : "Develop RAW")))
                        Layout.fillWidth: true
                        Layout.preferredHeight: imageEditorDialog.secondaryButtonHeight
                        font.pixelSize: 12
                        enabled: imageEditorDialog.uiStateRef ? (!imageEditorDialog.uiStateRef.isRawDeveloping && (leavesRaw || !rawLoaded)) : false
                        onClicked: {
                            if (imageEditorDialog.uiStateRef) {
                                if (leavesRaw) imageEditorDialog.uiStateRef.editJpeg()
                                else imageEditorDialog.uiStateRef.enableRawEditing()
                            }
                            imageEditorDialog.updatePulse++
                        }
                    }
                }

                Label {
                    text: imageEditorDialog.uiStateRef ? imageEditorDialog.uiStateRef.saveBehaviorMessage : ""
                    visible: text.length > 0
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 11
                    color: imageEditorDialog.textColor
                    opacity: 0.7
                    font.italic: true
                }
                Loader { 
                    sourceComponent: sectionSeparator 
                    visible: (imageEditorDialog.uiStateRef ? imageEditorDialog.uiStateRef.hasRaw : false) && imageEditorDialog.sourceExpanded
                }

                // --- Color Group ---
                Loader { 
                    sourceComponent: sectionHeader 
                    Layout.topMargin: (imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.hasRaw) ? 5 : 0 // Adjust logic if needed
                    onLoaded: item.text = "COLOR"
                }
                ListModel {
                    id: colorModel
                    ListElement { name: "Saturation"; key: "saturation"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Vibrance"; key: "vibrance"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Temp (Blue/Yel)"; key: "white_balance_by"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Tint (Grn/Mag)"; key: "white_balance_mg"; reverse: false; min: -100; max: 100 }
                }
                Repeater { model: colorModel; delegate: editSlider }
                
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Button {
                        id: autoWbButton
                        text: "Auto WB"
                        Layout.fillWidth: true
                        Layout.preferredHeight: imageEditorDialog.secondaryButtonHeight
                        font.pixelSize: 12
                        onClicked: {
                            if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.auto_white_balance()
                            imageEditorDialog.updatePulse++
                        }
                    }
                    Button {
                        id: autoLevelsButton
                        text: "Auto Levels"
                        Layout.fillWidth: true
                        Layout.preferredHeight: imageEditorDialog.secondaryButtonHeight
                        font.pixelSize: 12
                        onClicked: {
                            if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.auto_levels()
                            imageEditorDialog.updatePulse++
                        }
                    }
                }

                // --- Color Mix Group (per-hue saturation) ---
                Loader {
                    sourceComponent: sectionHeader
                    Layout.topMargin: 5
                    onLoaded: item.text = "COLOR MIX"
                }
                ListModel {
                    id: colorMixModel
                    ListElement { name: "Red"; key: "color_sat_red"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Orange"; key: "color_sat_orange"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Yellow"; key: "color_sat_yellow"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Green"; key: "color_sat_green"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Aqua"; key: "color_sat_aqua"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Blue"; key: "color_sat_blue"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Purple"; key: "color_sat_purple"; reverse: false; min: -100; max: 100 }
                    ListElement { name: "Magenta"; key: "color_sat_magenta"; reverse: false; min: -100; max: 100 }
                }
                Repeater { model: colorMixModel; delegate: editSlider }

                Loader { sourceComponent: sectionSeparator }

                // --- Effects Group ---
                Loader { 
                    sourceComponent: sectionHeader
                    onLoaded: item.text = "EFFECTS"
                }
                ListModel {
                    id: effectsModel
                    ListElement { name: "Vignette"; key: "vignette"; reverse: false; min: 0; max: 100 }
                }
                Repeater { model: effectsModel; delegate: editSlider }

                Loader { sourceComponent: sectionSeparator }

                // --- Transform Group ---
                Loader { 
                    sourceComponent: sectionHeader
                    onLoaded: item.text = "TRANSFORM"
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 15
                    Label { 
                        text: "Rotation" 
                        color: imageEditorDialog.textColor 
                        font.pixelSize: 14
                    }
                    Item { Layout.fillWidth: true } // Spacer
                    Button { 
                        text: "↶ -90°" 
                        onClicked: { if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.rotate_image_ccw() }
                        Layout.preferredWidth: 80
                    }
                    Button { 
                        text: "↷ +90°" 
                        onClicked: { if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.rotate_image_cw() }
                        Layout.preferredWidth: 80
                    }
                }

                // --- Action Buttons ---
                Item { Layout.fillHeight: true; Layout.minimumHeight: 30 }
                
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10

                    // Reset (Tertiary)
                    Button {
                        id: resetButton
                        text: "Reset"
                        flat: true
                        Layout.preferredWidth: 80
                        Material.foreground: "#6b6764"
                        onClicked: {
                            if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.reset_edit_parameters()
                            imageEditorDialog.updatePulse++
                        }
                        background: Rectangle {
                            color: "transparent"
                            radius: 4
                            border.color: "transparent"
                        }
                    }

                    // Compact (collapse to compact editor)
                    Button {
                        id: compactButton
                        text: "Compact"
                        flat: true
                        Layout.preferredWidth: 80
                        Material.foreground: "#6b6764"
                        onClicked: {
                            if (imageEditorDialog.uiStateRef) imageEditorDialog.uiStateRef.isEditorExpanded = false
                        }
                        background: Rectangle {
                            color: "transparent"
                            radius: 4
                            border.color: "transparent"
                        }
                    }

                    Item { Layout.fillWidth: true } // Spacer

                    // Close (Secondary)
                    Button { 
                        id: closeEditorButton
                        text: "Close"
                        Layout.preferredWidth: 100
                        onClicked: { 
                            imageEditorDialog.requestClose()
                        }
                        contentItem: Text {
                            text: closeEditorButton.text
                            font: closeEditorButton.font
                            opacity: closeEditorButton.enabled ? 1.0 : 0.3
                            color: imageEditorDialog.textColor
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            color: closeEditorButton.down ? "#20ffffff" : "transparent"
                            radius: 4
                            border.color: closeEditorButton.hovered ? "#60ffffff" : imageEditorDialog.controlBorder
                            border.width: 1
                        }
                    }

                    // Save (Primary)
                    Button { 
                        id: saveEditorButton
                        text: imageEditorDialog.uiStateRef && imageEditorDialog.uiStateRef.isSaving ? "Saving..." : "Save"
                        Layout.preferredWidth: 100
                        highlighted: true
                        enabled: imageEditorDialog.uiStateRef ? !imageEditorDialog.uiStateRef.isSaving : true
                        Material.background: imageEditorDialog.accentColor
                        onClicked: {
                            if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.save_edited_image()
                            // Note: Editor closes automatically via _on_save_finished callback
                        }
                        background: Rectangle {
                            color: saveEditorButton.enabled ? (saveEditorButton.down ? Qt.darker(imageEditorDialog.accentColor, 1.1) : imageEditorDialog.accentColor) : Qt.darker(imageEditorDialog.accentColor, 1.5)
                            radius: 4
                            // Subtle shadow simulation
                            layer.enabled: true
                        }
                    }
                }
            }
        }
    }

    Component {
        id: editSlider
        RowLayout {
            id: sliderRow
            required property string name
            required property string key
            required property bool reverse
            required property real min
            required property real max

            Layout.fillWidth: true
            spacing: 15
            
            property bool isReversed: reverse
            property real minVal: min
            property real maxVal: max
            
            // Label
            Text {
                text: sliderRow.name
                color: imageEditorDialog.textColor
                font.pixelSize: 13
                font.weight: Font.Medium
                Layout.preferredWidth: 90
                Layout.alignment: Qt.AlignVCenter
                elide: Text.ElideRight
            }
            
            // Slider
                Slider {
                    id: slider
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignVCenter
                    focusPolicy: Qt.StrongFocus
                    // slider.value is the handle position (-100..+100, 0 in the
                    // middle); minVal/maxVal are the value range, which can
                    // reach further on one side (see SliderCurve.js). A
                    // one-sided control (Vignette, 0..100) keeps its own side.
                    from: sliderRow.minVal < 0 ? -100 : 0
                    to: sliderRow.maxVal > 0 ? 100 : 0
                    stepSize: 1
                    property real editScale: imageEditorDialog.sliderEditScale(sliderRow.key)
                
                // The edit in display units: 100 per edit unit (x editScale).
                property real backendValue: {
                    var val = imageEditorDialog.getBackendValue(sliderRow.key) / slider.editScale * 100
                    return sliderRow.isReversed ? -val : val
                }
                property real backendPosition: SliderCurve.positionForValue(slider.backendValue, sliderRow.minVal, sliderRow.maxVal)

                function displayValueForPosition(pos) {
                    return SliderCurve.valueForPosition(pos, sliderRow.minVal, sliderRow.maxVal)
                }

                function editValueFromSliderValue(pos) {
                    var shown = slider.displayValueForPosition(pos)
                    var sendValue = sliderRow.isReversed ? -shown : shown
                    return sendValue / 100 * slider.editScale
                }
                
                // Auto-sync visual slider with backend changes when not dragging
                Binding {
                    target: slider
                    property: "value"
                    value: slider.backendPosition
                    when: !slider.pressed && !slider.isResetting
                }

                property real _pendingValue: 0
                property real _lastSentValue: 0
                Timer {
                    id: sendTimer
                    interval: 16 // ~60fps throttle
                    repeat: true
                    onTriggered: {
                        if (Math.abs(slider._pendingValue - slider._lastSentValue) > 0.001) {
                            var keyHold = slider._keyAdjusting && !slider.pressed
                            slider._lastSentValue = slider._pendingValue
                            // The edit changed under a key hold (auto levels,
                            // another key): drop the hold's stale step.
                            if (keyHold && !SliderInput.keyHoldCurrent(slider._keySentValue, slider.backendValue)) {
                                slider.value = slider.backendPosition
                                return
                            }
                            if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.set_edit_parameter(sliderRow.key, slider.editValueFromSliderValue(slider._pendingValue))
                            if (keyHold) slider._keySentValue = slider.displayValueForPosition(slider._pendingValue)
                        }
                    }
                }
                
                // Double-click reset using TapHandler (coexists with Slider drag)
                TapHandler {
                    acceptedButtons: Qt.LeftButton
                    gesturePolicy: TapHandler.DragThreshold
                    onDoubleTapped: {
                        if (!slider.isResetting)
                            slider.triggerReset()
                    }
                }

                property bool isResetting: false
                
                // Timer to handle reset state duration
                Timer {
                    id: resetTimer
                    interval: 100 // Lock for 100ms to prevent accidental drags during reset
                    repeat: false
                    onTriggered: {
                        slider.isResetting = false
                    }
                }
                
                function triggerReset() {
                    slider.isResetting = true
                    sendTimer.stop()
                    if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.set_edit_parameter(sliderRow.key, 0.0)
                    slider.value = 0.0
                    _pendingValue = 0.0
                    slider._lastSentValue = 0.0
                    imageEditorDialog.updatePulse++
                    resetTimer.restart()
                }

                // Keyboard steps move the shown value by one, starting from the
                // edit itself rather than slider.value: Qt bounds the handle to
                // from..to, so an edit past the slider's end (an extreme
                // auto-levels result) would otherwise snap to the endpoint. It
                // may step back toward the range but never jumps. A held key
                // steps on from the value it reached; a new press, or the edit
                // changing under the hold, starts again from the edit (see
                // SliderInput.js), so a lost key release cannot bring back an
                // old value.
                property bool _keyAdjusting: false
                property real _keyValue: 0
                // The edit the current key hold last left in place.
                property real _keySentValue: 0
                function nudgeByKeyboard(step, fresh) {
                    if (slider.isResetting) return false
                    var holding = !fresh && slider._keyAdjusting
                        && SliderInput.keyHoldCurrent(slider._keySentValue, slider.backendValue)
                    var base = holding ? slider._keyValue : slider.backendValue
                    if (!holding) slider._keySentValue = slider.backendValue
                    var nextValue = SliderInput.keyStep(base, step, sliderRow.minVal, sliderRow.maxVal)
                    slider._keyAdjusting = true
                    slider._keyValue = nextValue
                    if (nextValue === base) return true
                    var pos = SliderCurve.positionForValue(nextValue, sliderRow.minVal, sliderRow.maxVal)
                    slider.value = pos
                    _pendingValue = pos
                    if (!sendTimer.running) sendTimer.start()
                    return true
                }

                function commitKeyboardAdjust() {
                    var keyed = slider._keyAdjusting
                        && SliderInput.keyHoldCurrent(slider._keySentValue, slider.backendValue)
                    slider._keyAdjusting = false
                    if (slider.isResetting) {
                        if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.set_edit_parameter(sliderRow.key, 0.0)
                    } else if (keyed) {
                        // A keyboard adjust commits the stepped value itself, so a
                        // step that could not move (already at the end) leaves
                        // the edit exactly as it was.
                        var edit = (sliderRow.isReversed ? -slider._keyValue : slider._keyValue) / 100 * slider.editScale
                        if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.set_edit_parameter(sliderRow.key, edit)
                    } else {
                        // No hold of ours behind this release (it already ended),
                        // or something else changed the edit meanwhile: leave it.
                        slider.value = slider.backendPosition
                        return
                    }
                    if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.update_histogram()
                }

                // A key let go after focus moved on never reaches this slider:
                // end the hold here instead.
                onActiveFocusChanged: {
                    if (activeFocus || !slider._keyAdjusting) return
                    if (!slider.pressed) sendTimer.stop()
                    slider.commitKeyboardAdjust()
                }

                Keys.priority: Keys.BeforeItem

                Keys.onPressed: function(event) {
                    if (slider.isResetting) {
                        if (event.key === Qt.Key_Up || event.key === Qt.Key_Right || event.key === Qt.Key_Down || event.key === Qt.Key_Left) {
                            event.accepted = true
                        }
                        return
                    }
                    if (event.key === Qt.Key_Up || event.key === Qt.Key_Right) {
                        if (slider.nudgeByKeyboard(1, !event.isAutoRepeat)) event.accepted = true
                    } else if (event.key === Qt.Key_Down || event.key === Qt.Key_Left) {
                        if (slider.nudgeByKeyboard(-1, !event.isAutoRepeat)) event.accepted = true
                    }
                }

                Keys.onReleased: function(event) {
                    if (event.isAutoRepeat) return
                    if (slider.isResetting) {
                        if (event.key === Qt.Key_Up || event.key === Qt.Key_Right || event.key === Qt.Key_Down || event.key === Qt.Key_Left) {
                            event.accepted = true
                        }
                        return
                    }
                    if (event.key === Qt.Key_Up || event.key === Qt.Key_Right || event.key === Qt.Key_Down || event.key === Qt.Key_Left) {
                        sendTimer.stop()
                        slider.commitKeyboardAdjust()
                        event.accepted = true
                    }
                }

                // A press beside the handle jumps there; a press on the handle
                // only grabs it until the pointer moves (SliderInput.js). A
                // click leaves the edit as it is, even one past the slider's end.
                property real _pressValue: 0
                property bool _grabbed: false
                property real _grabValue: 0
                property bool _dragging: false

                // Some Qt versions (reported for 6.5) emit no moved for a
                // press on the handle's centre, as the handle stays put; the
                // first moved is then the pointer's own travel, which must not
                // become the grab point. Once Qt has handled the press, one
                // that no moved has classified yet grabs the handle where it is.
                function grabIfUnmoved() {
                    if (slider.pressed && !slider._grabbed && !slider._dragging) {
                        slider._grabbed = true
                        slider._grabValue = slider.value
                    }
                }

                onPressedChanged: {
                    if (pressed) {
                        // Qt has not moved the handle to the press point yet.
                        slider._pressValue = value
                        slider._grabbed = false
                        slider._dragging = false
                        Qt.callLater(slider.grabIfUnmoved)
                        // Initialize drag logic only if not resetting
                        if (!slider.isResetting) {
                            _pendingValue = value
                            slider._lastSentValue = value
                            if (!sendTimer.running) sendTimer.start()
                        }
                    } else {
                        sendTimer.stop()
                        var dragged = slider._dragging
                        slider._dragging = false

                        if (slider.isResetting) {
                             // Force backend to 0 on release (redundant but safe)
                             if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.set_edit_parameter(sliderRow.key, 0.0)
                        } else if (dragged) {
                             // Send final value immediately
                             if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.set_edit_parameter(sliderRow.key, slider.editValueFromSliderValue(value))
                        }

                        if (imageEditorDialog.controllerRef) imageEditorDialog.controllerRef.update_histogram()
                    }
                }

                onMoved: {
                    if (slider.isResetting) return
                    if (slider.pressed && !slider._dragging) {
                        var step = SliderInput.pressMove(slider._pressValue, slider._grabbed, slider._grabValue, value,
                                                         slider.handle ? slider.handle.width : 0,
                                                         slider.availableWidth, slider.from, slider.to)
                        if (step === "grab") {
                            slider._grabbed = true
                            slider._grabValue = value
                        }
                        if (step !== "drag") return
                        slider._dragging = true
                    }
                    _pendingValue = value
                    if (!sendTimer.running) sendTimer.start()
                }

                // Smooth transition for value changes from backend
                Behavior on value {
                    enabled: !slider.pressed && !slider.isResetting
                    NumberAnimation { duration: 200; easing.type: Easing.OutQuad }
                }
                
                background: Item {
                    x: slider.leftPadding
                    y: slider.topPadding + slider.availableHeight / 2 - height / 2
                    width: slider.availableWidth
                    height: 6
                    
                    // Track Background
                    Rectangle {
                        anchors.fill: parent
                        radius: 3
                        color: imageEditorDialog.sliderTrackColor
                        border.color: imageEditorDialog.sliderTrackBorderColor
                        border.width: 1
                    }

                    // Fill Indicator (From 0/Center to Value)
                    Rectangle {
                        id: fillRect
                        property real range: slider.to - slider.from
                        // Determine anchor point (0 if within range, else min or max)
                        property real anchorVal: Math.max(slider.from, Math.min(slider.to, 0))
                        property real anchorPos: (anchorVal - slider.from) / range
                        
                        x: Math.min(slider.visualPosition, anchorPos) * parent.width
                        width: Math.abs(slider.visualPosition - anchorPos) * parent.width
                        height: parent.height
                        radius: 3
                        color: imageEditorDialog.accentColor
                        opacity: 0.6 // Reduced opacity as requested
                        
                        Behavior on width { NumberAnimation { duration: 100 } }
                        Behavior on x { NumberAnimation { duration: 100 } }
                    }
                }

                handle: Rectangle {
                     x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width)
                     y: slider.topPadding + slider.availableHeight / 2 - height / 2
                     width: 12
                     height: 12
                     radius: 6
                     color: imageEditorDialog.sliderHandleColor
                     border.color: slider.pressed ? imageEditorDialog.accentColor
                                                  : imageEditorDialog.sliderHandleBorderColor
                     border.width: 1
                     
                     // Glow/Scale effect on hover
                     scale: hoverHandler.hovered || slider.pressed ? 1.3 : 1.0
                     Behavior on scale { NumberAnimation { duration: 150; easing.type: Easing.OutBack } }
                     Behavior on color { ColorAnimation { duration: 150 } }

                     HoverHandler {
                          id: hoverHandler
                     }
                }
            }

            Text {
                id: valueReadout
                // Read the edit itself when idle so a value past the slider's
                // end shows its real number instead of the pinned endpoint.
                property real shownValue: slider.pressed ? slider.displayValueForPosition(slider.value) : slider.backendValue
                property int displayValue: Math.round(sliderRow.isReversed ? -shownValue : shownValue)

                text: displayValue === 0 ? "0" : (displayValue > 0 ? "+" + displayValue : "−" + Math.abs(displayValue))
                Layout.preferredWidth: 40
                Layout.alignment: Qt.AlignVCenter
                horizontalAlignment: Text.AlignRight
                verticalAlignment: Text.AlignVCenter
                font.family: "IBM Plex Mono"
                font.pixelSize: 11
                color: displayValue === 0 ? imageEditorDialog.sliderZeroValueColor
                                         : imageEditorDialog.sliderValueColor

                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        if (!slider.isResetting)
                            slider.triggerReset()
                    }
                }
            }
        }
    }
}
