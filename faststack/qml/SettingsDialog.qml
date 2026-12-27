pragma ComponentBehavior: Bound
import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Controls.Material 2.15
import QtQuick.Layouts 1.15
import QtQuick.Window 2.15

Window {
    id: settingsDialog
    title: "Settings"
    width: 700
    height: 800
    visible: false
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint
    modality: Qt.ApplicationModal
    
    // Make window close button (X) behave like Cancel
    onClosing: function(close) {
        close.accepted = false
        visible = false
    }
    
    // Properties matching the original dialog
    property string focusStackerPath: ""
    property double cacheSize: 1.5
    property double autoLevelClippingThreshold: 0.1
    property double autoLevelBlackThreshold: 0.0
    property double autoLevelWhiteThreshold: 0.0
    property double autoLevelStrength: 1.0
    property bool autoLevelStrengthAuto: false
    property bool autoVibranceEnabled: true
    property bool autoLevelMidtone: true
    property double autoLevelMidtoneTarget: 0.38
    property double autoLevelChannelBudget: 3.0
    property bool levelsSoftKnee: true
    property bool exportDither: true
    property int prefetchRadius: 20
    property int navigationRateFps: 30
    property string heldNavigationQuality: "balanced"
    // 0 = match the window; otherwise a long-edge pixel count.
    property int editorPreviewLongEdge: 0
    readonly property var editorPreviewValues: [0, 1920, 2560, 3840]
    property int theme: 0
    property string defaultDirectory: ""
    property string imageEditorPath: ""
    property var imageEditorHistory: []
    property string rawtherapeePath: ""
    property string rawtherapeeEditorPath: ""
    property string mainPhotoDir: ""
    property string rawSourceDir: ""
    property string secondaryRawSourceDir: ""
    property string additionalRawSourceDirs: ""
    property string optimizeFor: "speed"
    property bool updateCheckEnabled: true
    property bool swapMouseButtons: false

    property string awbMode: "lab"
    property double awbStrength: 0.7
    property int awbWarmBias: 6
    property int awbTintBias: 0
    property double awbTintDamp: 0.6

    property int awbLumaLowerBound: 30
    property int awbLumaUpperBound: 220
    property int awbRgbLowerBound: 5
    property int awbRgbUpperBound: 250
    property var uiStateRef: null
    property var controllerRef: null

    // Live cache usage value (updated by timer)
    property real cacheUsage: 0.0

    // Modern Color Palette (copied from ImageEditorDialog)
    property color backgroundColor: "#1e1e1e"
    property color textColor: "white"
    readonly property color accentColor: "#6366f1" // Modern Indigo
    readonly property color accentColorHover: "#818cf8"
    readonly property color accentColorSubtle: "#306366f1"
    readonly property color controlBg: "#10ffffff"
    readonly property color controlBorder: "#30ffffff"
    readonly property color separatorColor: "#20ffffff"
    readonly property string autoVibranceTooltip: "When enabled, FastStack may add a small vibrance boost to quick auto levels (l) and quick auto adjust (Shift+L)."

    Material.theme: Material.Dark
    Material.accent: accentColor
    color: backgroundColor

    Component.onCompleted: {
        settingsDialog.uiStateRef = uiState
        settingsDialog.controllerRef = controller
    }

    function loaderItem(loader) {
        return loader ? loader.item : null
    }

    // Combo index for a stored long edge. A hand-edited config value that is
    // not one of the offered sizes shows as the nearest one rather than
    // silently reading as "Match Window".
    function editorPreviewIndexFor(value) {
        var values = settingsDialog.editorPreviewValues
        var exact = values.indexOf(value)
        if (exact >= 0)
            return exact
        var best = 0
        var bestDelta = -1
        for (var i = 1; i < values.length; ++i) {
            var delta = Math.abs(values[i] - value)
            if (bestDelta < 0 || delta < bestDelta) {
                best = i
                bestDelta = delta
            }
        }
        return best
    }

    function loaderProperty(loader, propertyName, fallbackValue) {
        var control = settingsDialog.loaderItem(loader)
        var value = control ? control[propertyName] : undefined
        return value === undefined ? fallbackValue : value
    }

    function setLoaderProperty(loader, propertyName, value) {
        var control = settingsDialog.loaderItem(loader)
        if (control) {
            control[propertyName] = value
        }
    }

    function setLoaderBinding(loader, propertyName, bindingFn) {
        var control = settingsDialog.loaderItem(loader)
        if (control) {
            control[propertyName] = Qt.binding(bindingFn)
        }
    }

    function connectLoaderSignal(loader, signalName, callback) {
        var control = settingsDialog.loaderItem(loader)
        var signal = control ? control[signalName] : null
        if (signal && typeof signal.connect === "function") {
            signal.connect(callback)
        }
    }

    function openFileDialog(currentPath) {
        return settingsDialog.uiStateRef ? settingsDialog.uiStateRef.open_file_dialog(currentPath || "") : ""
    }

    function openDirectoryDialog(currentPath) {
        return settingsDialog.uiStateRef ? settingsDialog.uiStateRef.open_directory_dialog(currentPath || "") : ""
    }

    function pathIsExecutable(path) {
        return settingsDialog.uiStateRef ? settingsDialog.uiStateRef.check_executable_path(path) : false
    }

    function focusStackerPathIsValid(path) {
        return settingsDialog.uiStateRef ? settingsDialog.uiStateRef.check_focus_stacker_path(path) : false
    }

    function refreshTextFields() {
        settingsDialog.setLoaderProperty(focusStackerField, "text", settingsDialog.focusStackerPath)
        imageEditorField.editText = settingsDialog.imageEditorPath
        settingsDialog.setLoaderProperty(rawtherapeeField, "text", settingsDialog.rawtherapeePath)
        settingsDialog.setLoaderProperty(rawtherapeeEditorField, "text", settingsDialog.rawtherapeeEditorPath)
        settingsDialog.setLoaderProperty(mainPhotoDirField, "text", settingsDialog.mainPhotoDir)
        settingsDialog.setLoaderProperty(rawSourceDirField, "text", settingsDialog.rawSourceDir)
        settingsDialog.setLoaderProperty(additionalRawSourceDirsField, "text", settingsDialog.additionalRawSourceDirs)
        settingsDialog.setLoaderProperty(secondaryRawSourceDirField, "text", settingsDialog.secondaryRawSourceDir)
        settingsDialog.setLoaderProperty(defaultDirField, "text", settingsDialog.defaultDirectory)
        settingsDialog.setLoaderProperty(cacheSizeField, "text", settingsDialog.cacheSize.toFixed(1))
        settingsDialog.setLoaderProperty(prefetchRadiusLoader, "value", settingsDialog.prefetchRadius)
        settingsDialog.setLoaderProperty(navigationRateFpsLoader, "value", settingsDialog.navigationRateFps)
    }

    onPrefetchRadiusChanged: settingsDialog.setLoaderProperty(prefetchRadiusLoader, "value", settingsDialog.prefetchRadius)
    onNavigationRateFpsChanged: settingsDialog.setLoaderProperty(navigationRateFpsLoader, "value", settingsDialog.navigationRateFps)

    // Helper to open the dialog
    function open() {
        // Reload all properties from uiState to ensure Cancel discards edits
        if (settingsDialog.uiStateRef) {
            settingsDialog.focusStackerPath = settingsDialog.uiStateRef.get_focus_stacker_path()
            settingsDialog.imageEditorPath = settingsDialog.uiStateRef.get_image_editor_path()
            settingsDialog.imageEditorHistory = settingsDialog.uiStateRef.get_image_editor_history()
            settingsDialog.rawtherapeePath = settingsDialog.uiStateRef.get_rawtherapee_path()
            settingsDialog.rawtherapeeEditorPath = settingsDialog.uiStateRef.get_rawtherapee_editor_path()
            settingsDialog.mainPhotoDir = settingsDialog.uiStateRef.get_main_photo_dir()
            settingsDialog.rawSourceDir = settingsDialog.uiStateRef.get_raw_source_dir()
            settingsDialog.secondaryRawSourceDir = settingsDialog.uiStateRef.get_secondary_raw_source_dir()
            settingsDialog.additionalRawSourceDirs = settingsDialog.uiStateRef.get_additional_raw_source_dirs()
            settingsDialog.cacheSize = settingsDialog.uiStateRef.get_cache_size()
            settingsDialog.prefetchRadius = settingsDialog.uiStateRef.get_prefetch_radius()
            settingsDialog.navigationRateFps = settingsDialog.uiStateRef.get_navigation_rate_fps()
            settingsDialog.heldNavigationQuality = settingsDialog.uiStateRef.get_held_navigation_quality()
            settingsDialog.editorPreviewLongEdge = settingsDialog.uiStateRef.get_editor_preview_long_edge()
            settingsDialog.theme = settingsDialog.uiStateRef.theme
            settingsDialog.defaultDirectory = settingsDialog.uiStateRef.get_default_directory()
            settingsDialog.optimizeFor = settingsDialog.uiStateRef.get_optimize_for()
            settingsDialog.updateCheckEnabled = settingsDialog.uiStateRef.get_update_check_enabled()
            settingsDialog.swapMouseButtons = settingsDialog.uiStateRef.swapMouseButtons
            settingsDialog.autoLevelClippingThreshold = settingsDialog.uiStateRef.autoLevelClippingThreshold
            settingsDialog.autoLevelBlackThreshold = settingsDialog.uiStateRef.autoLevelBlackThreshold
            settingsDialog.autoLevelWhiteThreshold = settingsDialog.uiStateRef.autoLevelWhiteThreshold
            settingsDialog.autoLevelStrength = settingsDialog.uiStateRef.autoLevelStrength
            settingsDialog.autoLevelStrengthAuto = settingsDialog.uiStateRef.autoLevelStrengthAuto
            settingsDialog.autoVibranceEnabled = settingsDialog.uiStateRef.autoVibranceEnabled
            settingsDialog.autoLevelMidtone = settingsDialog.uiStateRef.autoLevelMidtone
            settingsDialog.autoLevelMidtoneTarget = settingsDialog.uiStateRef.autoLevelMidtoneTarget
            settingsDialog.autoLevelChannelBudget = settingsDialog.uiStateRef.autoLevelChannelBudget
            settingsDialog.levelsSoftKnee = settingsDialog.uiStateRef.levelsSoftKnee
            settingsDialog.exportDither = settingsDialog.uiStateRef.exportDither
            settingsDialog.awbMode = settingsDialog.uiStateRef.awbMode
            settingsDialog.awbStrength = settingsDialog.uiStateRef.awbStrength
            settingsDialog.awbWarmBias = settingsDialog.uiStateRef.awbWarmBias
            settingsDialog.awbTintBias = settingsDialog.uiStateRef.awbTintBias
            settingsDialog.awbTintDamp = settingsDialog.uiStateRef.awbTintDamp
            settingsDialog.awbLumaLowerBound = settingsDialog.uiStateRef.awbLumaLowerBound
            settingsDialog.awbLumaUpperBound = settingsDialog.uiStateRef.awbLumaUpperBound
            settingsDialog.awbRgbLowerBound = settingsDialog.uiStateRef.awbRgbLowerBound
            settingsDialog.awbRgbUpperBound = settingsDialog.uiStateRef.awbRgbUpperBound
        }
        settingsDialog.visible = true
        settingsDialog.raise()
        settingsDialog.requestActivate()
    }

    Shortcut {
        sequence: "Escape"
        context: Qt.WindowShortcut
        onActivated: settingsDialog.visible = false
    }

    onVisibleChanged: {
        cacheUsageTimer.running = settingsDialog.visible
        if (settingsDialog.visible) {
            if (settingsDialog.controllerRef) {
                settingsDialog.controllerRef.dialog_opened("qml-settings")
            }
            settingsDialog.refreshTextFields()
        } else {
            if (settingsDialog.controllerRef) {
                settingsDialog.controllerRef.dialog_closed("qml-settings")
            }
        }
    }

    Component.onDestruction: {
        if (settingsDialog.controllerRef)
            settingsDialog.controllerRef.dialog_closed("qml-settings")
    }

    function saveSettings() {
        var state = settingsDialog.uiStateRef
        if (!state) {
            settingsDialog.visible = false
            return
        }

        // The number fields take their text over when they lose the focus. On
        // macOS a click on Save leaves it where it is, so move it here.
        saveButton.forceActiveFocus()

        state.set_focus_stacker_path(settingsDialog.focusStackerPath)
        state.set_image_editor_path(settingsDialog.imageEditorPath)
        state.set_rawtherapee_path(settingsDialog.rawtherapeePath)
        state.set_rawtherapee_editor_path(settingsDialog.rawtherapeeEditorPath)
        state.set_main_photo_dir(settingsDialog.mainPhotoDir)
        state.set_raw_source_dir(settingsDialog.rawSourceDir)
        state.set_secondary_raw_source_dir(settingsDialog.secondaryRawSourceDir)
        state.set_additional_raw_source_dirs(settingsDialog.additionalRawSourceDirs)
        state.set_cache_size(settingsDialog.cacheSize)
        state.set_prefetch_radius(settingsDialog.prefetchRadius)
        state.set_navigation_rate_fps(settingsDialog.navigationRateFps)
        state.set_held_navigation_quality(settingsDialog.heldNavigationQuality)
        state.set_editor_preview_long_edge(settingsDialog.editorPreviewLongEdge)
        state.set_theme(settingsDialog.theme)
        state.set_default_directory(settingsDialog.defaultDirectory)
        state.set_optimize_for(settingsDialog.optimizeFor)
        state.set_update_check_enabled(settingsDialog.updateCheckEnabled)
        state.swapMouseButtons = settingsDialog.swapMouseButtons
        state.autoLevelClippingThreshold = settingsDialog.autoLevelClippingThreshold
        state.autoLevelBlackThreshold = settingsDialog.autoLevelBlackThreshold
        state.autoLevelWhiteThreshold = settingsDialog.autoLevelWhiteThreshold
        state.autoLevelStrength = settingsDialog.autoLevelStrength
        state.autoLevelStrengthAuto = settingsDialog.autoLevelStrengthAuto
        state.autoVibranceEnabled = settingsDialog.autoVibranceEnabled
        state.autoLevelMidtone = settingsDialog.autoLevelMidtone
        state.autoLevelMidtoneTarget = settingsDialog.autoLevelMidtoneTarget
        state.autoLevelChannelBudget = settingsDialog.autoLevelChannelBudget
        state.levelsSoftKnee = settingsDialog.levelsSoftKnee
        state.exportDither = settingsDialog.exportDither

        state.awbMode = settingsDialog.awbMode
        state.awbStrength = settingsDialog.awbStrength
        state.awbWarmBias = settingsDialog.awbWarmBias
        state.awbTintBias = settingsDialog.awbTintBias
        state.awbTintDamp = settingsDialog.awbTintDamp

        state.awbLumaLowerBound = settingsDialog.awbLumaLowerBound
        state.awbLumaUpperBound = settingsDialog.awbLumaUpperBound
        state.awbRgbLowerBound = settingsDialog.awbRgbLowerBound
        state.awbRgbUpperBound = settingsDialog.awbRgbUpperBound

        settingsDialog.visible = false
    }

    // Component for Section Separator
    Component {
        id: sectionSeparator
        Rectangle {
            Layout.fillWidth: true
            Layout.topMargin: 20
            Layout.bottomMargin: 5
            height: 1
            color: settingsDialog.separatorColor
        }
    }

    // Component for Section Header
    Component {
        id: sectionHeader
        Label {
            font.bold: true
            font.pixelSize: 15
            font.letterSpacing: 1.0
            color: settingsDialog.accentColorHover
            Layout.topMargin: 5
            Layout.bottomMargin: 10
        }
    }

    // Custom Styled TextField
    Component {
        id: styledTextField
        TextField {
            id: control
            color: settingsDialog.textColor
            placeholderTextColor: "#80ffffff"
            selectionColor: settingsDialog.accentColor
            selectedTextColor: "#ffffff"
            font.pixelSize: 13
            background: Rectangle {
                color: control.enabled ? "transparent" : "#05ffffff"
                border.color: control.activeFocus ? settingsDialog.accentColor : settingsDialog.controlBorder
                border.width: 1
                radius: 4
            }
        }
    }

    // Styled Slider Component
    Component {
        id: styledSlider
        Slider {
            id: control
            
            background: Item {
                x: control.leftPadding
                y: control.topPadding + control.availableHeight / 2 - height / 2
                width: control.availableWidth
                height: 6
                
                Rectangle {
                    anchors.fill: parent
                    radius: 3
                    color: settingsDialog.controlBg
                    border.color: settingsDialog.controlBorder
                    border.width: 1
                }

                Rectangle {
                    width: control.visualPosition * parent.width
                    height: parent.height
                    radius: 3
                    color: settingsDialog.accentColor
                    opacity: 0.8
                }
            }

            handle: Rectangle {
                 x: control.leftPadding + control.visualPosition * (control.availableWidth - width)
                 y: control.topPadding + control.availableHeight / 2 - height / 2
                 width: 16
                 height: 16
                 radius: 8
                 color: control.pressed ? settingsDialog.accentColor : "white"
                 border.color: control.pressed ? "white" : settingsDialog.accentColor
                 border.width: 2
            }
        }
    }

    // Styled SpinBox Component
    Component {
        id: styledSpinBox
        SpinBox {
            id: control
            editable: true
            
            contentItem: TextInput {
                z: 2
                text: control.displayText
                font.pixelSize: 13
                color: settingsDialog.textColor
                selectionColor: settingsDialog.accentColor
                selectedTextColor: "#ffffff"
                horizontalAlignment: Qt.AlignHCenter
                verticalAlignment: Qt.AlignVCenter
                readOnly: !control.editable
                validator: control.validator
                inputMethodHints: Qt.ImhFormattedNumbersOnly
                
                // Update control.value when user finishes typing
                onEditingFinished: {
                    var parsedValue = parseInt(text, 10)
                    if (!isNaN(parsedValue)) {
                        control.value = parsedValue
                    }
                }
            }

            up.indicator: Item {
                x: parent.width - width
                height: parent.height
                width: 20
                Rectangle {
                    anchors.centerIn: parent
                    width: 16; height: 16
                    radius: 2
                    color: control.up.pressed ? settingsDialog.accentColor : "transparent"
                    Text {
                        text: "+"
                        anchors.centerIn: parent
                        color: settingsDialog.textColor
                    }
                }
            }

            down.indicator: Item {
                x: 0
                height: parent.height
                width: 20
                Rectangle {
                    anchors.centerIn: parent
                    width: 16; height: 16
                    radius: 2
                    color: control.down.pressed ? settingsDialog.accentColor : "transparent"
                    Text {
                        text: "-"
                        anchors.centerIn: parent
                        color: settingsDialog.textColor
                    }
                }
            }

            background: Rectangle {
                implicitWidth: 100
                color: "transparent"
                border.color: settingsDialog.controlBorder
                border.width: 1
                radius: 4
            }
        }
    }

    // State
    property int currentTab: 0

    // Component for Tab Button
    Component {
        id: tabButton
        Rectangle {
            id: tabButtonRoot
            property string text
            property int index
            
            anchors.fill: parent
            color: "transparent"
            
            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width
                height: 2
                color: settingsDialog.currentTab === tabButtonRoot.index ? settingsDialog.accentColor : "transparent"
                Behavior on color { ColorAnimation { duration: 200 } }
            }
            
            Text {
                anchors.centerIn: parent
                text: tabButtonRoot.text
                color: settingsDialog.currentTab === tabButtonRoot.index ? settingsDialog.accentColor : "#80ffffff"
                font.bold: settingsDialog.currentTab === tabButtonRoot.index
                font.pixelSize: 14
            }
            
            MouseArea {
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: settingsDialog.currentTab = tabButtonRoot.index
            }
        }
    }

    // Main Layout container
    ColumnLayout {
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: bottomBar.top
        spacing: 0

        // --- Custom Tab Bar ---
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 50
            color: "#1e1e1e"
            z: 10
            
            RowLayout {
                anchors.fill: parent
                anchors.margins: 20
                anchors.bottomMargin: 0
                spacing: 20
                
                Loader { 
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    sourceComponent: tabButton
                    onLoaded: { item.text = "General"; item.index = 0 }
                }
                Loader { 
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    sourceComponent: tabButton
                    onLoaded: { item.text = "Auto Adjustments"; item.index = 1 }
                }
            }
            
            // Bottom border for tab bar
            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width
                height: 1
                color: "#20ffffff"
            }
        }

        // --- Content Stack ---
        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: settingsDialog.currentTab
            
            // --- TAB 1: GENERAL ---
            Item {
                ScrollView {
                    anchors.fill: parent
                    anchors.margins: 20
                    clip: true
                    contentWidth: availableWidth
                    // Keep the scrollbar visible so it is obvious the page scrolls.
                    ScrollBar.vertical.policy: contentHeight > availableHeight ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded
                    // effectiveScrollBarWidth is Qt 6.6+; compute it so Qt 6.5 still works.
                    rightPadding: (ScrollBar.vertical && ScrollBar.vertical.visible ? ScrollBar.vertical.width : 0) + 8

                    ColumnLayout {
                        width: parent.width
                        spacing: 15

                        Loader { 
                            sourceComponent: sectionHeader
                            onLoaded: item.text = "General Settings"
                        }

                        // Focus stacker path
                        Label { text: "Focus Stacker Path"; color: "#aaaaaa"; font.pixelSize: 12 }
                        RowLayout {
                            Layout.fillWidth: true
                            Loader {
                                id: focusStackerField
                                sourceComponent: styledTextField
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(focusStackerField, "text", settingsDialog.focusStackerPath)
                                    settingsDialog.connectLoaderSignal(focusStackerField, "textEdited", function() {
                                        settingsDialog.focusStackerPath = settingsDialog.loaderProperty(focusStackerField, "text", settingsDialog.focusStackerPath)
                                    })
                                }
                            }
                            Button {
                                id: focusStackerBrowseButton
                                text: "Browse"
                                flat: true
                                onClicked: {
                                    var path = settingsDialog.openFileDialog(settingsDialog.loaderProperty(focusStackerField, "text", settingsDialog.focusStackerPath))
                                    if (path) {
                                        settingsDialog.focusStackerPath = path
                                        settingsDialog.setLoaderProperty(focusStackerField, "text", path)
                                    }
                                }
                                background: Rectangle { color: focusStackerBrowseButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: focusStackerBrowseButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                            Label {
                                text: "✔"
                                color: "#4ade80"
                                visible: settingsDialog.focusStackerPathIsValid(settingsDialog.focusStackerPath)
                            }
                        }
                        Label {
                            text: "OpenFocus: select main.py or enter its project folder. Helicon: select its executable."
                            color: "#777777"
                            font.pixelSize: 11
                        }

                        // Image Editor Path
                        Label { text: "Image Editor Path"; color: "#aaaaaa"; font.pixelSize: 12; Layout.topMargin: 5 }
                        RowLayout {
                            Layout.fillWidth: true
                            ComboBox {
                                id: imageEditorField
                                Layout.fillWidth: true
                                editable: true
                                model: settingsDialog.imageEditorHistory
                                currentIndex: -1
                                editText: settingsDialog.imageEditorPath
                                onActivated: {
                                    settingsDialog.imageEditorPath = model[index]
                                    editText = settingsDialog.imageEditorPath
                                }
                                contentItem: TextField {
                                    text: imageEditorField.editText
                                    color: settingsDialog.textColor
                                    selectByMouse: true
                                    background: null
                                    onTextEdited: {
                                        settingsDialog.imageEditorPath = text
                                        imageEditorField.editText = text
                                    }
                                }
                                delegate: ItemDelegate {
                                    required property string modelData
                                    required property int index
                                    width: imageEditorField.width
                                    text: modelData
                                    highlighted: imageEditorField.highlightedIndex === index
                                }
                            }
                            Button {
                                id: imageEditorBrowseButton
                                text: "Browse"
                                flat: true
                                onClicked: {
                                    var path = settingsDialog.openFileDialog(settingsDialog.imageEditorPath)
                                    if (path) {
                                        settingsDialog.imageEditorPath = path
                                        imageEditorField.editText = path
                                    }
                                }
                                background: Rectangle { color: imageEditorBrowseButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: imageEditorBrowseButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                            Label {
                                text: "✔"
                                color: "#4ade80"
                                visible: settingsDialog.pathIsExecutable(settingsDialog.imageEditorPath)
                            }
                        }

                        // RawTherapee Path
                        Label { text: "RawTherapee CLI Path (RAW develop, W)"; color: "#aaaaaa"; font.pixelSize: 12; Layout.topMargin: 5 }
                        RowLayout {
                            Layout.fillWidth: true
                            Loader {
                                id: rawtherapeeField
                                sourceComponent: styledTextField
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(rawtherapeeField, "text", settingsDialog.rawtherapeePath)
                                    settingsDialog.connectLoaderSignal(rawtherapeeField, "textEdited", function() {
                                        settingsDialog.rawtherapeePath = settingsDialog.loaderProperty(rawtherapeeField, "text", settingsDialog.rawtherapeePath)
                                    })
                                }
                            }
                            Button {
                                id: rawtherapeeBrowseButton
                                text: "Browse"
                                flat: true
                                onClicked: {
                                    var path = settingsDialog.openFileDialog(settingsDialog.loaderProperty(rawtherapeeField, "text", settingsDialog.rawtherapeePath))
                                    if (path) {
                                        settingsDialog.rawtherapeePath = path
                                        settingsDialog.setLoaderProperty(rawtherapeeField, "text", path)
                                    }
                                }
                                background: Rectangle { color: rawtherapeeBrowseButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: rawtherapeeBrowseButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                            Label {
                                text: "✔"
                                color: "#4ade80"
                                visible: settingsDialog.pathIsExecutable(settingsDialog.rawtherapeePath)
                            }
                        }

                        // RawTherapee Editor (R)
                        Label { text: "RawTherapee Editor for R (optional; empty = GUI next to the CLI)"; color: "#aaaaaa"; font.pixelSize: 12; Layout.topMargin: 5 }
                        RowLayout {
                            Layout.fillWidth: true
                            Loader {
                                id: rawtherapeeEditorField
                                sourceComponent: styledTextField
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(rawtherapeeEditorField, "text", settingsDialog.rawtherapeeEditorPath)
                                    settingsDialog.connectLoaderSignal(rawtherapeeEditorField, "textEdited", function() {
                                        settingsDialog.rawtherapeeEditorPath = settingsDialog.loaderProperty(rawtherapeeEditorField, "text", settingsDialog.rawtherapeeEditorPath)
                                    })
                                }
                            }
                            Button {
                                id: rawtherapeeEditorBrowseButton
                                text: "Browse"
                                flat: true
                                onClicked: {
                                    var path = settingsDialog.openFileDialog(settingsDialog.loaderProperty(rawtherapeeEditorField, "text", settingsDialog.rawtherapeeEditorPath))
                                    if (path) {
                                        settingsDialog.rawtherapeeEditorPath = path
                                        settingsDialog.setLoaderProperty(rawtherapeeEditorField, "text", path)
                                    }
                                }
                                background: Rectangle { color: rawtherapeeEditorBrowseButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: rawtherapeeEditorBrowseButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                            Label {
                                text: "✔"
                                color: "#4ade80"
                                visible: settingsDialog.pathIsExecutable(settingsDialog.rawtherapeeEditorPath)
                            }
                        }

                        // Default Directory
                        Label { text: "Default Image Directory"; color: "#aaaaaa"; font.pixelSize: 12; Layout.topMargin: 5 }
                        RowLayout {
                            Layout.fillWidth: true
                            Loader {
                                id: defaultDirField
                                sourceComponent: styledTextField
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(defaultDirField, "text", settingsDialog.defaultDirectory)
                                    settingsDialog.connectLoaderSignal(defaultDirField, "textEdited", function() {
                                        settingsDialog.defaultDirectory = settingsDialog.loaderProperty(defaultDirField, "text", settingsDialog.defaultDirectory)
                                    })
                                }
                            }
                            Button {
                                id: defaultDirBrowseButton
                                text: "Browse"
                                flat: true
                                onClicked: {
                                    var path = settingsDialog.openDirectoryDialog(settingsDialog.loaderProperty(defaultDirField, "text", settingsDialog.defaultDirectory))
                                    if (path) {
                                        settingsDialog.defaultDirectory = path
                                        settingsDialog.setLoaderProperty(defaultDirField, "text", path)
                                    }
                                }
                                background: Rectangle { color: defaultDirBrowseButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: defaultDirBrowseButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                        }

                        Loader { sourceComponent: sectionSeparator }

                        Loader {
                            sourceComponent: sectionHeader
                            onLoaded: item.text = "Restack RAW Locations"
                        }

                        Label { text: "Main Photo Directory (root of your stacked images)"; color: "#aaaaaa"; font.pixelSize: 12 }
                        RowLayout {
                            Layout.fillWidth: true
                            Loader {
                                id: mainPhotoDirField
                                sourceComponent: styledTextField
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(mainPhotoDirField, "text", settingsDialog.mainPhotoDir)
                                    settingsDialog.connectLoaderSignal(mainPhotoDirField, "textEdited", function() {
                                        settingsDialog.mainPhotoDir = settingsDialog.loaderProperty(mainPhotoDirField, "text", settingsDialog.mainPhotoDir)
                                    })
                                }
                            }
                            Button {
                                id: mainPhotoDirBrowseButton
                                text: "Browse"
                                flat: true
                                onClicked: {
                                    var path = settingsDialog.openDirectoryDialog(settingsDialog.loaderProperty(mainPhotoDirField, "text", settingsDialog.mainPhotoDir))
                                    if (path) {
                                        settingsDialog.mainPhotoDir = path
                                        settingsDialog.setLoaderProperty(mainPhotoDirField, "text", path)
                                    }
                                }
                                background: Rectangle { color: mainPhotoDirBrowseButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: mainPhotoDirBrowseButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                        }

                        Label { text: "Primary RAW Source Directory"; color: "#aaaaaa"; font.pixelSize: 12; Layout.topMargin: 5 }
                        RowLayout {
                            Layout.fillWidth: true
                            Loader {
                                id: rawSourceDirField
                                sourceComponent: styledTextField
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(rawSourceDirField, "text", settingsDialog.rawSourceDir)
                                    settingsDialog.connectLoaderSignal(rawSourceDirField, "textEdited", function() {
                                        settingsDialog.rawSourceDir = settingsDialog.loaderProperty(rawSourceDirField, "text", settingsDialog.rawSourceDir)
                                    })
                                }
                            }
                            Button {
                                id: rawSourceDirBrowseButton
                                text: "Browse"
                                flat: true
                                onClicked: {
                                    var path = settingsDialog.openDirectoryDialog(settingsDialog.loaderProperty(rawSourceDirField, "text", settingsDialog.rawSourceDir))
                                    if (path) {
                                        settingsDialog.rawSourceDir = path
                                        settingsDialog.setLoaderProperty(rawSourceDirField, "text", path)
                                    }
                                }
                                background: Rectangle { color: rawSourceDirBrowseButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: rawSourceDirBrowseButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                        }

                        Label { text: "Secondary RAW Source Directory"; color: "#aaaaaa"; font.pixelSize: 12; Layout.topMargin: 5 }
                        RowLayout {
                            Layout.fillWidth: true
                            Loader {
                                id: secondaryRawSourceDirField
                                sourceComponent: styledTextField
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(secondaryRawSourceDirField, "text", settingsDialog.secondaryRawSourceDir)
                                    settingsDialog.connectLoaderSignal(secondaryRawSourceDirField, "textEdited", function() {
                                        settingsDialog.secondaryRawSourceDir = settingsDialog.loaderProperty(secondaryRawSourceDirField, "text", settingsDialog.secondaryRawSourceDir)
                                    })
                                }
                            }
                            Button {
                                id: secondaryRawSourceDirBrowseButton
                                text: "Browse"
                                flat: true
                                onClicked: {
                                    var path = settingsDialog.openDirectoryDialog(settingsDialog.loaderProperty(secondaryRawSourceDirField, "text", settingsDialog.secondaryRawSourceDir))
                                    if (path) {
                                        settingsDialog.secondaryRawSourceDir = path
                                        settingsDialog.setLoaderProperty(secondaryRawSourceDirField, "text", path)
                                    }
                                }
                                background: Rectangle { color: secondaryRawSourceDirBrowseButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: secondaryRawSourceDirBrowseButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                        }

                        Label { text: "Additional RAW Source Directories (; separated)"; color: "#aaaaaa"; font.pixelSize: 12; Layout.topMargin: 5 }
                        RowLayout {
                            Layout.fillWidth: true
                            Loader {
                                id: additionalRawSourceDirsField
                                sourceComponent: styledTextField
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(additionalRawSourceDirsField, "text", settingsDialog.additionalRawSourceDirs)
                                    settingsDialog.connectLoaderSignal(additionalRawSourceDirsField, "textEdited", function() {
                                        settingsDialog.additionalRawSourceDirs = settingsDialog.loaderProperty(additionalRawSourceDirsField, "text", settingsDialog.additionalRawSourceDirs)
                                    })
                                }
                            }
                            Button {
                                id: additionalRawSourceDirsBrowseButton
                                text: "Add"
                                flat: true
                                onClicked: {
                                    var path = settingsDialog.openDirectoryDialog("")
                                    if (path) {
                                        var current = settingsDialog.loaderProperty(additionalRawSourceDirsField, "text", settingsDialog.additionalRawSourceDirs).trim()
                                        var updated = current ? current + "; " + path : path
                                        settingsDialog.additionalRawSourceDirs = updated
                                        settingsDialog.setLoaderProperty(additionalRawSourceDirsField, "text", updated)
                                    }
                                }
                                background: Rectangle { color: additionalRawSourceDirsBrowseButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: additionalRawSourceDirsBrowseButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                        }

                        Loader { sourceComponent: sectionSeparator }

                        // Grid for Cache/Theme/Etc
                        GridLayout {
                            columns: 2
                            columnSpacing: 20
                            rowSpacing: 15
                            Layout.fillWidth: true
                            Layout.topMargin: 5

                            // Cache
                            Label { 
                                text: "Cache Size (GB)"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: cacheSizeHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: cacheSizeHover.containsMouse
                                ToolTip.text: "Decoded images are cached in RAM for faster browsing. Higher values allow more images to be kept in memory, reducing re-decode times. Lower values use less RAM. Recommended: 2-8 GB depending on available memory."
                            }
                            RowLayout {
                                Loader {
                                    id: cacheSizeField
                                    sourceComponent: styledTextField
                                    Layout.preferredWidth: 80
                                    onLoaded: {
                                        settingsDialog.setLoaderProperty(cacheSizeField, "text", settingsDialog.cacheSize.toFixed(1))
                                        settingsDialog.connectLoaderSignal(cacheSizeField, "editingFinished", function() {
                                            var value = parseFloat(settingsDialog.loaderProperty(cacheSizeField, "text", settingsDialog.cacheSize.toFixed(1)))
                                            if (!isNaN(value) && value >= 0.5 && value <= 16) {
                                                settingsDialog.cacheSize = value
                                                settingsDialog.setLoaderProperty(cacheSizeField, "text", settingsDialog.cacheSize.toFixed(1))
                                            } else {
                                                settingsDialog.setLoaderProperty(cacheSizeField, "text", settingsDialog.cacheSize.toFixed(1))
                                            }
                                        })
                                    }
                                }
                                Label { 
                                    text: "In use: " + settingsDialog.cacheUsage.toFixed(2) + " GB"
                                    color: settingsDialog.accentColorHover
                                    font.pixelSize: 11
                                }
                            }

                            // Prefetch
                            Label { 
                                text: "Prefetch Radius"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: prefetchHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: prefetchHover.containsMouse
                                ToolTip.text: "Number of fast navigation images to keep warm around the current image. Higher values absorb longer held-key bursts but use more CPU/RAM. Recommended: 16-24 for smooth loupe navigation."
                            }
                            Loader {
                                id: prefetchRadiusLoader
                                sourceComponent: styledSpinBox
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(prefetchRadiusLoader, "from", 1)
                                    settingsDialog.setLoaderProperty(prefetchRadiusLoader, "to", 40)
                                    settingsDialog.setLoaderProperty(prefetchRadiusLoader, "value", settingsDialog.prefetchRadius)
                                    settingsDialog.connectLoaderSignal(prefetchRadiusLoader, "valueChanged", function() {
                                        settingsDialog.prefetchRadius = settingsDialog.loaderProperty(prefetchRadiusLoader, "value", settingsDialog.prefetchRadius)
                                    })
                                }
                            }

                            Label {
                                text: "Held-key Speed (FPS)"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: navigationRateHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: navigationRateHover.containsMouse
                                ToolTip.text: "How many photos per second are displayed after the initial keyboard repeat delay. Lower values are easier to follow; higher values browse faster. FastStack slows down by itself when photos cannot be decoded in time. Default: 30."
                            }
                            Loader {
                                id: navigationRateFpsLoader
                                sourceComponent: styledSpinBox
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(navigationRateFpsLoader, "from", 1)
                                    settingsDialog.setLoaderProperty(navigationRateFpsLoader, "to", 30)
                                    settingsDialog.setLoaderProperty(navigationRateFpsLoader, "value", settingsDialog.navigationRateFps)
                                    settingsDialog.connectLoaderSignal(navigationRateFpsLoader, "valueChanged", function() {
                                        settingsDialog.navigationRateFps = settingsDialog.loaderProperty(navigationRateFpsLoader, "value", settingsDialog.navigationRateFps)
                                    })
                                }
                            }

                            Label {
                                text: "Held-key Image Quality"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: heldNavigationQualityHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: heldNavigationQualityHover.containsMouse
                                ToolTip.text: "Resolution used while an arrow key is held. Performance: approximately 648×486 for these photos. Balanced: 1296×972 (current default). Detailed: 1944×1458. Highest: 2592×1944. Actual sizes follow the source aspect ratio and JPEG decode steps; higher quality uses more CPU and RAM and may lower the achieved FPS. Settled images always upgrade to full display quality."
                            }
                            ComboBox {
                                id: heldNavigationQualityCombo
                                model: ["Performance", "Balanced", "Detailed", "Highest"]
                                currentIndex: Math.max(0, model.indexOf(
                                    settingsDialog.heldNavigationQuality.charAt(0).toUpperCase()
                                    + settingsDialog.heldNavigationQuality.slice(1)
                                ))
                                onActivated: settingsDialog.heldNavigationQuality = model[currentIndex].toLowerCase()
                                Layout.preferredWidth: 150
                                delegate: ItemDelegate {
                                    id: heldNavigationQualityOption
                                    required property string modelData
                                    width: heldNavigationQualityCombo.width
                                    contentItem: Text { text: heldNavigationQualityOption.modelData; color: settingsDialog.textColor; font: heldNavigationQualityOption.font; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
                                    background: Rectangle { color: heldNavigationQualityOption.highlighted ? "#20ffffff" : "transparent" }
                                }
                                contentItem: Text { text: heldNavigationQualityCombo.displayText; color: settingsDialog.textColor; verticalAlignment: Text.AlignVCenter; leftPadding: 10 }
                                background: Rectangle { color: "#10ffffff"; border.color: settingsDialog.controlBorder; radius: 4 }
                            }

                            Label {
                                text: "Editing Preview Resolution"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: editorPreviewHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: editorPreviewHover.containsMouse
                                ToolTip.text: "Resolution edits are rendered at while you work. Match Window renders at the size the photo is actually displayed, so an edit looks sharp the moment it appears. A fixed size below your window makes each edit land faster but soft for a moment, until the sharp version replaces it — pick one if editing feels sluggish on a high-resolution screen. Saved files are always full resolution."
                            }
                            ComboBox {
                                id: editorPreviewCombo
                                model: ["Match Window", "1920 px", "2560 px", "3840 px"]
                                currentIndex: settingsDialog.editorPreviewIndexFor(settingsDialog.editorPreviewLongEdge)
                                onActivated: settingsDialog.editorPreviewLongEdge = settingsDialog.editorPreviewValues[currentIndex]
                                Layout.preferredWidth: 150
                                delegate: ItemDelegate {
                                    id: editorPreviewOption
                                    required property string modelData
                                    width: editorPreviewCombo.width
                                    contentItem: Text { text: editorPreviewOption.modelData; color: settingsDialog.textColor; font: editorPreviewOption.font; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
                                    background: Rectangle { color: editorPreviewOption.highlighted ? "#20ffffff" : "transparent" }
                                }
                                contentItem: Text { text: editorPreviewCombo.displayText; color: settingsDialog.textColor; verticalAlignment: Text.AlignVCenter; leftPadding: 10 }
                                background: Rectangle { color: "#10ffffff"; border.color: settingsDialog.controlBorder; radius: 4 }
                            }

                            // Optimize For
                            Label { 
                                text: "Optimize For"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: optimizeHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: optimizeHover.containsMouse
                                ToolTip.text: "Speed: Faster JPEG decoding using hardware acceleration (may have slight quality loss). Quality: Slower but pixel-perfect decoding. Choose Speed for general browsing, Quality for critical image inspection."
                            }
                            ComboBox {
                                id: optimizeCombo
                                model: ["speed", "quality"]
                                currentIndex: Math.max(0, model.indexOf(settingsDialog.optimizeFor))
                                onActivated: settingsDialog.optimizeFor = model[currentIndex]
                                Layout.preferredWidth: 150
                                delegate: ItemDelegate {
                                    id: optimizeOption
                                    required property string modelData
                                    width: optimizeCombo.width
                                    contentItem: Text { text: optimizeOption.modelData; color: settingsDialog.textColor; font: optimizeOption.font; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter }
                                    background: Rectangle { color: optimizeOption.highlighted ? "#20ffffff" : "transparent" }
                                }
                                contentItem: Text { text: optimizeCombo.displayText; color: settingsDialog.textColor; verticalAlignment: Text.AlignVCenter; leftPadding: 10 }
                                background: Rectangle { color: "#10ffffff"; border.color: settingsDialog.controlBorder; radius: 4 }
                            }

                            // Theme
                            Label { text: "Theme"; color: settingsDialog.textColor }
                            ComboBox {
                                id: themeCombo
                                model: ["Dark", "Light"]
                                currentIndex: settingsDialog.theme
                                onActivated: settingsDialog.theme = currentIndex
                                Layout.preferredWidth: 150
                                delegate: ItemDelegate {
                                    id: themeOption
                                    required property string modelData
                                    width: themeCombo.width
                                    contentItem: Text { text: themeOption.modelData; color: settingsDialog.textColor; verticalAlignment: Text.AlignVCenter }
                                    background: Rectangle { color: themeOption.highlighted ? "#20ffffff" : "transparent" }
                                }
                                contentItem: Text { text: themeCombo.displayText; color: settingsDialog.textColor; verticalAlignment: Text.AlignVCenter; leftPadding: 10 }
                                background: Rectangle { color: "#10ffffff"; border.color: settingsDialog.controlBorder; radius: 4 }
                            }
                        }

                        Loader { sourceComponent: sectionSeparator }

                        Loader {
                            sourceComponent: sectionHeader
                            onLoaded: item.text = "Mouse"
                        }

                        GridLayout {
                            columns: 2
                            columnSpacing: 20
                            rowSpacing: 12
                            Layout.fillWidth: true

                            Label {
                                text: "Swap Mouse Buttons"
                                color: settingsDialog.textColor
                            }
                            CheckBox {
                                id: swapMouseCheckBox
                                text: "Enabled"
                                Accessible.name: "Swap Mouse Buttons"
                                checked: settingsDialog.swapMouseButtons
                                onCheckedChanged: settingsDialog.swapMouseButtons = checked
                                contentItem: Text { text: swapMouseCheckBox.text; color: settingsDialog.textColor; leftPadding: swapMouseCheckBox.indicator.width + swapMouseCheckBox.spacing; verticalAlignment: Text.AlignVCenter }
                                indicator: Rectangle {
                                    implicitWidth: 18; implicitHeight: 18
                                    x: swapMouseCheckBox.leftPadding; y: parent.height / 2 - height / 2
                                    radius: 3
                                    border.color: settingsDialog.accentColor
                                    color: swapMouseCheckBox.checked ? settingsDialog.accentColor : "transparent"
                                    Text { text: "✓"; color: "white"; anchors.centerIn: parent; visible: swapMouseCheckBox.checked; font.bold: true }
                                }
                            }

                            Label {
                                text: "Swaps what the left and right buttons do on the image (pan vs. crop, paint vs. erase), on thumbnails (open vs. select) and on the map. Buttons and menus are not affected."
                                color: settingsDialog.textColor
                                opacity: 0.7
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                Layout.columnSpan: 2
                                Layout.fillWidth: true
                            }
                        }

                        Loader { sourceComponent: sectionSeparator }

                        Loader {
                            sourceComponent: sectionHeader
                            onLoaded: item.text = "Updates"
                        }

                        GridLayout {
                            columns: 2
                            columnSpacing: 20
                            rowSpacing: 12
                            Layout.fillWidth: true

                            Label {
                                text: "Check for Updates"
                                color: settingsDialog.textColor
                            }
                            CheckBox {
                                id: updateCheckBox
                                text: "Enabled"
                                checked: settingsDialog.updateCheckEnabled
                                onCheckedChanged: settingsDialog.updateCheckEnabled = checked
                                contentItem: Text { text: updateCheckBox.text; color: settingsDialog.textColor; leftPadding: updateCheckBox.indicator.width + updateCheckBox.spacing; verticalAlignment: Text.AlignVCenter }
                                indicator: Rectangle {
                                    implicitWidth: 18; implicitHeight: 18
                                    x: updateCheckBox.leftPadding; y: parent.height / 2 - height / 2
                                    radius: 3
                                    border.color: settingsDialog.accentColor
                                    color: updateCheckBox.checked ? settingsDialog.accentColor : "transparent"
                                    Text { text: "✓"; color: "white"; anchors.centerIn: parent; visible: updateCheckBox.checked; font.bold: true }
                                }
                            }

                            Label {
                                text: "FastStack tells you when a new version is out. It does not download or install updates."
                                color: settingsDialog.textColor
                                opacity: 0.7
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                Layout.columnSpan: 2
                                Layout.fillWidth: true
                            }

                            Label {
                                text: "Manual Check"
                                color: settingsDialog.textColor
                            }
                            Button {
                                id: updateCheckNowButton
                                text: "Check Now"
                                flat: true
                                onClicked: {
                                    if (settingsDialog.controllerRef) {
                                        settingsDialog.visible = false
                                        settingsDialog.controllerRef.check_for_updates(true)
                                    }
                                }
                                background: Rectangle { color: updateCheckNowButton.pressed ? "#20ffffff" : "#10ffffff"; radius: 4 }
                                contentItem: Text { text: updateCheckNowButton.text; color: settingsDialog.textColor; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                            }
                        }
                        
                        Item { Layout.fillHeight: true } // Spacer
                    }
                }
            }
            
            // --- TAB 2: AUTO ADJUSTMENTS ---
            Item {
                ScrollView {
                    anchors.fill: parent
                    anchors.margins: 20
                    clip: true
                    contentWidth: availableWidth
                    // Keep the scrollbar visible so it is obvious the page scrolls.
                    ScrollBar.vertical.policy: contentHeight > availableHeight ? ScrollBar.AlwaysOn : ScrollBar.AsNeeded
                    // effectiveScrollBarWidth is Qt 6.6+; compute it so Qt 6.5 still works.
                    rightPadding: (ScrollBar.vertical && ScrollBar.vertical.visible ? ScrollBar.vertical.width : 0) + 8

                    ColumnLayout {
                        width: parent.width
                        spacing: 15

                        // --- Auto Levels ---
                        Loader { 
                            sourceComponent: sectionHeader
                            onLoaded: item.text = "Auto Levels"
                        }

                        GridLayout {
                            columns: 2
                            columnSpacing: 20
                            rowSpacing: 10
                            Layout.fillWidth: true

                            Label { 
                                text: "Clip Threshold %"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: clipThresholdHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: clipThresholdHover.containsMouse
                                ToolTip.text: "Percentage of pixels to clip at the dark and light ends of the histogram when auto-levels is applied. Higher values (e.g., 5%) increase contrast but risk making highlights appear clipped. Lower values (e.g., 0.1%) preserve more dynamic range. Whites Clip % and Blacks Clip % override it for one end. Default: 0.1%"
                            }
                            Loader {
                                id: clipThresholdLoader
                                sourceComponent: styledTextField
                                Layout.preferredWidth: 80
                                onLoaded: {
                                     settingsDialog.setLoaderProperty(clipThresholdLoader, "text", settingsDialog.autoLevelClippingThreshold.toFixed(4))
                                     settingsDialog.connectLoaderSignal(clipThresholdLoader, "editingFinished", function() {
                                         var value = parseFloat(settingsDialog.loaderProperty(clipThresholdLoader, "text", settingsDialog.autoLevelClippingThreshold.toFixed(4)))
                                         if (!isNaN(value) && value >= 0.0 && value <= 10.0) {
                                             settingsDialog.autoLevelClippingThreshold = value
                                         }
                                         settingsDialog.setLoaderProperty(clipThresholdLoader, "text", settingsDialog.autoLevelClippingThreshold.toFixed(4))
                                     })
                                }
                                Binding {
                                    target: clipThresholdLoader.item
                                    property: "text"
                                    value: settingsDialog.autoLevelClippingThreshold.toFixed(4)
                                    when: clipThresholdLoader.item && !settingsDialog.loaderProperty(clipThresholdLoader, "activeFocus", false)
                                }
                            }

                            Label {
                                text: "Whites Clip %"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: whiteThresholdHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: whiteThresholdHover.containsMouse
                                ToolTip.text: "Clips the bright end only, separately from Clip Threshold and Blacks Clip. 0 means follow Clip Threshold. Lower it (try 0.01-0.02%) when auto levels brightens too far and blows out highlights; use 0.0001 for almost no clipping. While set, it also keeps the midtone brightening from pushing the brightest pixels toward white. A dark photo with no bright pixels is still brightened all the way, because this limits how many pixels may clip, not how far the image is lifted."
                            }
                            Loader {
                                id: whiteThresholdLoader
                                sourceComponent: styledTextField
                                Layout.preferredWidth: 80
                                onLoaded: {
                                     settingsDialog.setLoaderProperty(whiteThresholdLoader, "text", settingsDialog.autoLevelWhiteThreshold.toFixed(4))
                                     settingsDialog.connectLoaderSignal(whiteThresholdLoader, "editingFinished", function() {
                                         var value = parseFloat(settingsDialog.loaderProperty(whiteThresholdLoader, "text", settingsDialog.autoLevelWhiteThreshold.toFixed(4)))
                                         if (!isNaN(value) && value >= 0.0 && value <= 1.0) {
                                             // Below 0.0001 the field would read 0.0000, which
                                             // looks like "follow Clip Threshold"; round up.
                                             if (value > 0.0 && value < 0.0001) value = 0.0001
                                             settingsDialog.autoLevelWhiteThreshold = value
                                         }
                                         settingsDialog.setLoaderProperty(whiteThresholdLoader, "text", settingsDialog.autoLevelWhiteThreshold.toFixed(4))
                                     })
                                }
                                Binding {
                                    target: whiteThresholdLoader.item
                                    property: "text"
                                    value: settingsDialog.autoLevelWhiteThreshold.toFixed(4)
                                    when: whiteThresholdLoader.item && !settingsDialog.loaderProperty(whiteThresholdLoader, "activeFocus", false)
                                }
                            }

                            Label {
                                text: "Blacks Clip %"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: blackThresholdHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: blackThresholdHover.containsMouse
                                ToolTip.text: "Clips the dark end only, separately from Clip Threshold. 0 means follow Clip Threshold. Raise it (try 1-3%) when backgrounds that should read as black come out grey - it forces that share of the darkest pixels to black, so shadow detail goes with them. This is the only setting that deepens blacks."
                            }
                            Loader {
                                id: blackThresholdLoader
                                sourceComponent: styledTextField
                                Layout.preferredWidth: 80
                                onLoaded: {
                                     settingsDialog.setLoaderProperty(blackThresholdLoader, "text", settingsDialog.autoLevelBlackThreshold.toFixed(4))
                                     settingsDialog.connectLoaderSignal(blackThresholdLoader, "editingFinished", function() {
                                         var value = parseFloat(settingsDialog.loaderProperty(blackThresholdLoader, "text", settingsDialog.autoLevelBlackThreshold.toFixed(4)))
                                         if (!isNaN(value) && value >= 0.0 && value <= 50.0) {
                                             settingsDialog.autoLevelBlackThreshold = value
                                         }
                                         settingsDialog.setLoaderProperty(blackThresholdLoader, "text", settingsDialog.autoLevelBlackThreshold.toFixed(4))
                                     })
                                }
                                Binding {
                                    target: blackThresholdLoader.item
                                    property: "text"
                                    value: settingsDialog.autoLevelBlackThreshold.toFixed(4)
                                    when: blackThresholdLoader.item && !settingsDialog.loaderProperty(blackThresholdLoader, "activeFocus", false)
                                }
                            }

                            Label { 
                                text: "Strength"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: autoLevelStrengthHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: autoLevelStrengthHover.containsMouse
                                ToolTip.text: "How much of the auto-levels correction to apply. 1.0 applies the full mathematical correction, lower values blend with the original for a subtler effect. The 'Auto' checkbox enables automatic strength reduction to avoid excessive clipping."
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                Loader {
                                    id: autoLevelStrengthLoader
                                    sourceComponent: styledSlider
                                    Layout.fillWidth: true
                                    onLoaded: {
                                        settingsDialog.setLoaderProperty(autoLevelStrengthLoader, "from", 0.0)
                                        settingsDialog.setLoaderProperty(autoLevelStrengthLoader, "to", 1.0)
                                        settingsDialog.setLoaderProperty(autoLevelStrengthLoader, "stepSize", 0.05)
                                        settingsDialog.setLoaderProperty(autoLevelStrengthLoader, "value", settingsDialog.autoLevelStrength)
                                        settingsDialog.connectLoaderSignal(autoLevelStrengthLoader, "valueChanged", function() {
                                            settingsDialog.autoLevelStrength = settingsDialog.loaderProperty(autoLevelStrengthLoader, "value", settingsDialog.autoLevelStrength)
                                        })
                                        settingsDialog.setLoaderBinding(autoLevelStrengthLoader, "enabled", function() { return !autoLvlAuto.checked })
                                        settingsDialog.setLoaderBinding(autoLevelStrengthLoader, "opacity", function() { return autoLvlAuto.checked ? 0.5 : 1.0 })
                                    }
                                    Binding {
                                        target: autoLevelStrengthLoader.item
                                        property: "value"
                                        value: settingsDialog.autoLevelStrength
                                        when: autoLevelStrengthLoader.item && !settingsDialog.loaderProperty(autoLevelStrengthLoader, "pressed", false)
                                    }
                                }
                                CheckBox {
                                    id: autoLvlAuto
                                    text: "Auto"
                                    checked: settingsDialog.autoLevelStrengthAuto
                                    onCheckedChanged: settingsDialog.autoLevelStrengthAuto = checked
                                    contentItem: Text { text: autoLvlAuto.text; color: settingsDialog.textColor; leftPadding: autoLvlAuto.indicator.width + autoLvlAuto.spacing; verticalAlignment: Text.AlignVCenter }
                                    indicator: Rectangle {
                                        implicitWidth: 18; implicitHeight: 18
                                        x: autoLvlAuto.leftPadding; y: parent.height / 2 - height / 2
                                        radius: 3
                                        border.color: settingsDialog.accentColor
                                        color: autoLvlAuto.checked ? settingsDialog.accentColor : "transparent"
                                        Text { text: "✓"; color: "white"; anchors.centerIn: parent; visible: autoLvlAuto.checked; font.bold: true }
                                    }
                                }
                            }

                            Label {
                                text: "Auto Vibrance"
                                color: settingsDialog.textColor
                            }
                            CheckBox {
                                id: autoVibranceCheck
                                text: "Enabled"
                                checked: settingsDialog.autoVibranceEnabled
                                hoverEnabled: true
                                onCheckedChanged: settingsDialog.autoVibranceEnabled = checked
                                ToolTip.visible: hovered
                                ToolTip.delay: 500
                                ToolTip.text: settingsDialog.autoVibranceTooltip
                                contentItem: Text { text: autoVibranceCheck.text; color: settingsDialog.textColor; leftPadding: autoVibranceCheck.indicator.width + autoVibranceCheck.spacing; verticalAlignment: Text.AlignVCenter }
                                indicator: Rectangle {
                                    implicitWidth: 18; implicitHeight: 18
                                    x: autoVibranceCheck.leftPadding; y: parent.height / 2 - height / 2
                                    radius: 3
                                    border.color: settingsDialog.accentColor
                                    color: autoVibranceCheck.checked ? settingsDialog.accentColor : "transparent"
                                    Text { text: "✓"; color: "white"; anchors.centerIn: parent; visible: autoVibranceCheck.checked; font.bold: true }
                                }
                            }

                            Label {
                                text: "Midtone Correction"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: midtoneHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: midtoneHover.containsMouse
                                ToolTip.text: "When enabled, auto-levels also nudges brightness so a full-range but underexposed (or overexposed) image is corrected toward the midtone target instead of being left untouched. Default: on"
                            }
                            CheckBox {
                                id: midtoneCheck
                                text: "Enabled"
                                checked: settingsDialog.autoLevelMidtone
                                onCheckedChanged: settingsDialog.autoLevelMidtone = checked
                                contentItem: Text { text: midtoneCheck.text; color: settingsDialog.textColor; leftPadding: midtoneCheck.indicator.width + midtoneCheck.spacing; verticalAlignment: Text.AlignVCenter }
                                indicator: Rectangle {
                                    implicitWidth: 18; implicitHeight: 18
                                    x: midtoneCheck.leftPadding; y: parent.height / 2 - height / 2
                                    radius: 3
                                    border.color: settingsDialog.accentColor
                                    color: midtoneCheck.checked ? settingsDialog.accentColor : "transparent"
                                    Text { text: "✓"; color: "white"; anchors.centerIn: parent; visible: midtoneCheck.checked; font.bold: true }
                                }
                            }

                            Label {
                                text: "Midtone Target"
                                color: settingsDialog.textColor
                                opacity: settingsDialog.autoLevelMidtone ? 1.0 : 0.5

                                MouseArea {
                                    id: midtoneTargetHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: midtoneTargetHover.containsMouse
                                ToolTip.text: "Median brightness (0.2-0.6) that midtone correction aims for after the levels stretch. Images whose brightness is already within a dead band of this target are left alone; others are nudged only partway toward it, so well-exposed and intentionally dark/bright photos are preserved. Higher values produce brighter results. Default: 0.38"
                            }
                            Loader {
                                id: midtoneTargetLoader
                                sourceComponent: styledTextField
                                Layout.preferredWidth: 80
                                opacity: settingsDialog.autoLevelMidtone ? 1.0 : 0.5
                                enabled: settingsDialog.autoLevelMidtone
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(midtoneTargetLoader, "text", settingsDialog.autoLevelMidtoneTarget.toFixed(2))
                                    settingsDialog.connectLoaderSignal(midtoneTargetLoader, "editingFinished", function() {
                                        var value = parseFloat(settingsDialog.loaderProperty(midtoneTargetLoader, "text", settingsDialog.autoLevelMidtoneTarget.toFixed(2)))
                                        if (!isNaN(value) && value >= 0.2 && value <= 0.6) {
                                            settingsDialog.autoLevelMidtoneTarget = value
                                        }
                                        settingsDialog.setLoaderProperty(midtoneTargetLoader, "text", settingsDialog.autoLevelMidtoneTarget.toFixed(2))
                                    })
                                }
                                Binding {
                                    target: midtoneTargetLoader.item
                                    property: "text"
                                    value: settingsDialog.autoLevelMidtoneTarget.toFixed(2)
                                    when: midtoneTargetLoader.item && !settingsDialog.loaderProperty(midtoneTargetLoader, "activeFocus", false)
                                }
                            }

                            Label {
                                text: "Channel Clip Budget"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: channelBudgetHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: channelBudgetHover.containsMouse
                                ToolTip.text: "How much each individual color channel may clip relative to the overall clip threshold (1-10x). 1.0 never clips any channel beyond the threshold (most conservative, a single saturated channel like a blue sky can block the stretch). Higher values allow a stronger stretch with mild per-channel clipping, softened by the highlight rolloff. Default: 3.0"
                            }
                            Loader {
                                id: channelBudgetLoader
                                sourceComponent: styledTextField
                                Layout.preferredWidth: 80
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(channelBudgetLoader, "text", settingsDialog.autoLevelChannelBudget.toFixed(1))
                                    settingsDialog.connectLoaderSignal(channelBudgetLoader, "editingFinished", function() {
                                        var value = parseFloat(settingsDialog.loaderProperty(channelBudgetLoader, "text", settingsDialog.autoLevelChannelBudget.toFixed(1)))
                                        if (!isNaN(value) && value >= 1.0 && value <= 10.0) {
                                            settingsDialog.autoLevelChannelBudget = value
                                        }
                                        settingsDialog.setLoaderProperty(channelBudgetLoader, "text", settingsDialog.autoLevelChannelBudget.toFixed(1))
                                    })
                                }
                                Binding {
                                    target: channelBudgetLoader.item
                                    property: "text"
                                    value: settingsDialog.autoLevelChannelBudget.toFixed(1)
                                    when: channelBudgetLoader.item && !settingsDialog.loaderProperty(channelBudgetLoader, "activeFocus", false)
                                }
                            }

                            Label {
                                text: "Highlight Soft Rolloff"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: softKneeHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: softKneeHover.containsMouse
                                ToolTip.text: "Compress stretched highlights and shadows smoothly instead of hard-clipping them. Preserves tonal separation and color in bright saturated areas (e.g. sunset clouds) when the blacks/whites sliders or auto-levels are active. Default: on"
                            }
                            CheckBox {
                                id: softKneeCheck
                                text: "Enabled"
                                checked: settingsDialog.levelsSoftKnee
                                onCheckedChanged: settingsDialog.levelsSoftKnee = checked
                                contentItem: Text { text: softKneeCheck.text; color: settingsDialog.textColor; leftPadding: softKneeCheck.indicator.width + softKneeCheck.spacing; verticalAlignment: Text.AlignVCenter }
                                indicator: Rectangle {
                                    implicitWidth: 18; implicitHeight: 18
                                    x: softKneeCheck.leftPadding; y: parent.height / 2 - height / 2
                                    radius: 3
                                    border.color: settingsDialog.accentColor
                                    color: softKneeCheck.checked ? settingsDialog.accentColor : "transparent"
                                    Text { text: "✓"; color: "white"; anchors.centerIn: parent; visible: softKneeCheck.checked; font.bold: true }
                                }
                            }

                            Label {
                                text: "Export Dithering"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: exportDitherHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: exportDitherHover.containsMouse
                                ToolTip.text: "Add imperceptible noise when saving JPEGs with a strong levels stretch. Prevents visible banding in skies and smooth gradients caused by amplifying the source's 8-bit steps. Default: on"
                            }
                            CheckBox {
                                id: exportDitherCheck
                                text: "Enabled"
                                checked: settingsDialog.exportDither
                                onCheckedChanged: settingsDialog.exportDither = checked
                                contentItem: Text { text: exportDitherCheck.text; color: settingsDialog.textColor; leftPadding: exportDitherCheck.indicator.width + exportDitherCheck.spacing; verticalAlignment: Text.AlignVCenter }
                                indicator: Rectangle {
                                    implicitWidth: 18; implicitHeight: 18
                                    x: exportDitherCheck.leftPadding; y: parent.height / 2 - height / 2
                                    radius: 3
                                    border.color: settingsDialog.accentColor
                                    color: exportDitherCheck.checked ? settingsDialog.accentColor : "transparent"
                                    Text { text: "✓"; color: "white"; anchors.centerIn: parent; visible: exportDitherCheck.checked; font.bold: true }
                                }
                            }
                        }

                        Loader { sourceComponent: sectionSeparator }

                        // --- Auto White Balance ---
                        Loader { 
                            sourceComponent: sectionHeader
                            onLoaded: item.text = "Auto White Balance"
                        }

                        GridLayout {
                            columns: 2
                            columnSpacing: 20
                            rowSpacing: 15
                            Layout.fillWidth: true
                            
                            // AWB Mode
                            Label { 
                                text: "Algorithm"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: awbAlgorithmHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: awbAlgorithmHover.containsMouse
                                ToolTip.text: "Algorithm for auto white balance. 'lab' analyzes in LAB color space for perceptually uniform results. 'rgb' works directly in RGB space. Most users should use 'lab'."
                            }
                            ComboBox {
                                id: awbModeCombo
                                model: ["lab", "rgb"]
                                currentIndex: Math.max(0, model.indexOf(settingsDialog.awbMode))
                                onActivated: settingsDialog.awbMode = model[currentIndex]
                                Layout.preferredWidth: 150
                                delegate: ItemDelegate {
                                    id: awbModeOption
                                    required property string modelData
                                    width: awbModeCombo.width
                                    contentItem: Text { text: awbModeOption.modelData; color: settingsDialog.textColor; verticalAlignment: Text.AlignVCenter }
                                    background: Rectangle { color: awbModeOption.highlighted ? "#20ffffff" : "transparent" }
                                }
                                contentItem: Text { text: awbModeCombo.displayText; color: settingsDialog.textColor; verticalAlignment: Text.AlignVCenter; leftPadding: 10 }
                                background: Rectangle { color: "#10ffffff"; border.color: settingsDialog.controlBorder; radius: 4 }
                            }

                            // Strength
                            Label { 
                                text: "Strength (" + Math.round(settingsDialog.loaderProperty(awbStrSlider, "value", 0) * 100) + "%)"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: awbStrengthHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: awbStrengthHover.containsMouse
                                ToolTip.text: "How aggressively to apply the auto white balance correction. 100% applies full correction, lower values blend with original. Range: 30-100%. Recommended: 70%"
                            }
                            Loader {
                                id: awbStrSlider
                                sourceComponent: styledSlider
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(awbStrSlider, "from", 0.3)
                                    settingsDialog.setLoaderProperty(awbStrSlider, "to", 1.0)
                                    settingsDialog.setLoaderProperty(awbStrSlider, "value", settingsDialog.awbStrength)
                                    settingsDialog.connectLoaderSignal(awbStrSlider, "valueChanged", function() {
                                        settingsDialog.awbStrength = settingsDialog.loaderProperty(awbStrSlider, "value", settingsDialog.awbStrength)
                                    })
                                }
                                Binding {
                                    target: awbStrSlider.item
                                    property: "value"
                                    value: settingsDialog.awbStrength
                                    when: awbStrSlider.item && !settingsDialog.loaderProperty(awbStrSlider, "pressed", false)
                                }
                            }

                            // Tint Damping
                            Label {
                                text: "Tint Correction (" + Math.round(settingsDialog.loaderProperty(awbTintDampSlider, "value", 0) * 100) + "%)"
                                color: settingsDialog.textColor

                                MouseArea {
                                    id: awbTintDampHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }

                                ToolTip.visible: awbTintDampHover.containsMouse
                                ToolTip.text: "How much of the detected magenta/green (tint) cast to correct. Real light sources vary mostly along blue/yellow, so a large tint component is often subject color (foliage, flowers) rather than a cast. Lower values protect scenes without true neutrals; 100% applies the full tint correction. Default: 60%"
                            }
                            Loader {
                                id: awbTintDampSlider
                                sourceComponent: styledSlider
                                Layout.fillWidth: true
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(awbTintDampSlider, "from", 0.0)
                                    settingsDialog.setLoaderProperty(awbTintDampSlider, "to", 1.0)
                                    settingsDialog.setLoaderProperty(awbTintDampSlider, "stepSize", 0.05)
                                    settingsDialog.setLoaderProperty(awbTintDampSlider, "value", settingsDialog.awbTintDamp)
                                    settingsDialog.connectLoaderSignal(awbTintDampSlider, "valueChanged", function() {
                                        settingsDialog.awbTintDamp = settingsDialog.loaderProperty(awbTintDampSlider, "value", settingsDialog.awbTintDamp)
                                    })
                                }
                                Binding {
                                    target: awbTintDampSlider.item
                                    property: "value"
                                    value: settingsDialog.awbTintDamp
                                    when: awbTintDampSlider.item && !settingsDialog.loaderProperty(awbTintDampSlider, "pressed", false)
                                }
                            }

                            // Warm Bias
                            Label { 
                                text: "Warm Bias (Yel/Blu)"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: warmBiasHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: warmBiasHover.containsMouse
                                ToolTip.text: "Shifts the white balance warmer (yellow, positive values) or cooler (blue, negative values) after auto correction. Useful to compensate for systematic color casts. Range: -50 to +50. Default: +6"
                            }
                            Loader {
                                id: awbWarmBiasLoader
                                sourceComponent: styledSpinBox
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(awbWarmBiasLoader, "from", -50)
                                    settingsDialog.setLoaderProperty(awbWarmBiasLoader, "to", 50)
                                    settingsDialog.setLoaderProperty(awbWarmBiasLoader, "value", settingsDialog.awbWarmBias)
                                    settingsDialog.connectLoaderSignal(awbWarmBiasLoader, "valueChanged", function() {
                                        settingsDialog.awbWarmBias = settingsDialog.loaderProperty(awbWarmBiasLoader, "value", settingsDialog.awbWarmBias)
                                    })
                                }
                                Binding {
                                    target: awbWarmBiasLoader.item
                                    property: "value"
                                    value: settingsDialog.awbWarmBias
                                    when: awbWarmBiasLoader.item && !settingsDialog.loaderProperty(awbWarmBiasLoader, "activeFocus", false)
                                }
                            }

                            // Tint Bias
                            Label { 
                                text: "Tint Bias (Mag/Grn)"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: tintBiasHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: tintBiasHover.containsMouse
                                ToolTip.text: "Shifts the color tint toward magenta (positive values) or green (negative values) after auto correction. Compensates for tint issues in the white balance. Range: -50 to +50. Default: 0"
                            }
                            Loader {
                                id: awbTintBiasLoader
                                sourceComponent: styledSpinBox
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(awbTintBiasLoader, "from", -50)
                                    settingsDialog.setLoaderProperty(awbTintBiasLoader, "to", 50)
                                    settingsDialog.setLoaderProperty(awbTintBiasLoader, "value", settingsDialog.awbTintBias)
                                    settingsDialog.connectLoaderSignal(awbTintBiasLoader, "valueChanged", function() {
                                        settingsDialog.awbTintBias = settingsDialog.loaderProperty(awbTintBiasLoader, "value", settingsDialog.awbTintBias)
                                    })
                                }
                                Binding {
                                    target: awbTintBiasLoader.item
                                    property: "value"
                                    value: settingsDialog.awbTintBias
                                    when: awbTintBiasLoader.item
                                }
                            }
                        }
                        
                        Loader { sourceComponent: sectionSeparator }
                        
                        Loader { 
                            sourceComponent: sectionHeader
                            onLoaded: item.text = "Advanced Thresholds"
                        }

                        GridLayout {
                            columns: 2
                            columnSpacing: 20
                            rowSpacing: 10
                            Layout.fillWidth: true

                            Label { 
                                text: "Luma Lower"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: lumaLowerHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: lumaLowerHover.containsMouse
                                ToolTip.text: "Minimum luminance (brightness) threshold for pixels to be included in AWB gray-point calculation. Pixels darker than this are excluded. Range: 0-255. Default: 30. Increase to ignore very dark areas."
                            }
                            Loader {
                                id: awbLumaLowerLoader
                                sourceComponent: styledSpinBox
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(awbLumaLowerLoader, "from", 0)
                                    settingsDialog.setLoaderProperty(awbLumaLowerLoader, "to", 255)
                                    settingsDialog.setLoaderProperty(awbLumaLowerLoader, "value", settingsDialog.awbLumaLowerBound)
                                    settingsDialog.connectLoaderSignal(awbLumaLowerLoader, "valueChanged", function() {
                                        settingsDialog.awbLumaLowerBound = settingsDialog.loaderProperty(awbLumaLowerLoader, "value", settingsDialog.awbLumaLowerBound)
                                    })
                                }
                                Binding {
                                    target: awbLumaLowerLoader.item
                                    property: "value"
                                    value: settingsDialog.awbLumaLowerBound
                                    when: awbLumaLowerLoader.item
                                }
                            }

                            Label { 
                                text: "Luma Upper"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: lumaUpperHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: lumaUpperHover.containsMouse
                                ToolTip.text: "Maximum luminance (brightness) threshold for pixels to be included in AWB gray-point calculation. Pixels brighter than this are excluded. Range: 0-255. Default: 220. Decrease to ignore very bright areas."
                            }
                            Loader {
                                id: awbLumaUpperLoader
                                sourceComponent: styledSpinBox
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(awbLumaUpperLoader, "from", 0)
                                    settingsDialog.setLoaderProperty(awbLumaUpperLoader, "to", 255)
                                    settingsDialog.setLoaderProperty(awbLumaUpperLoader, "value", settingsDialog.awbLumaUpperBound)
                                    settingsDialog.connectLoaderSignal(awbLumaUpperLoader, "valueChanged", function() {
                                        settingsDialog.awbLumaUpperBound = settingsDialog.loaderProperty(awbLumaUpperLoader, "value", settingsDialog.awbLumaUpperBound)
                                    })
                                }
                                Binding {
                                    target: awbLumaUpperLoader.item
                                    property: "value"
                                    value: settingsDialog.awbLumaUpperBound
                                    when: awbLumaUpperLoader.item
                                }
                            }

                            Label { 
                                text: "RGB Lower"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: rgbLowerHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: rgbLowerHover.containsMouse
                                ToolTip.text: "Minimum RGB channel value for pixels to be included in AWB calculation. Pixels with any channel below this are excluded. Range: 0-255. Default: 5. Increase to ignore very saturated colors."
                            }
                            Loader {
                                id: awbRgbLowerLoader
                                sourceComponent: styledSpinBox
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(awbRgbLowerLoader, "from", 0)
                                    settingsDialog.setLoaderProperty(awbRgbLowerLoader, "to", 255)
                                    settingsDialog.setLoaderProperty(awbRgbLowerLoader, "value", settingsDialog.awbRgbLowerBound)
                                    settingsDialog.connectLoaderSignal(awbRgbLowerLoader, "valueChanged", function() {
                                        settingsDialog.awbRgbLowerBound = settingsDialog.loaderProperty(awbRgbLowerLoader, "value", settingsDialog.awbRgbLowerBound)
                                    })
                                }
                                Binding {
                                    target: awbRgbLowerLoader.item
                                    property: "value"
                                    value: settingsDialog.awbRgbLowerBound
                                    when: awbRgbLowerLoader.item
                                }
                            }

                            Label { 
                                text: "RGB Upper"
                                color: settingsDialog.textColor
                                
                                MouseArea {
                                    id: rgbUpperHover
                                    anchors.fill: parent
                                    hoverEnabled: true
                                }
                                
                                ToolTip.visible: rgbUpperHover.containsMouse
                                ToolTip.text: "Maximum RGB channel value for pixels to be included in AWB calculation. Pixels with any channel above this are excluded. Range: 0-255. Default: 250. Decrease to ignore near-white areas."
                            }
                            Loader {
                                id: awbRgbUpperLoader
                                sourceComponent: styledSpinBox
                                onLoaded: {
                                    settingsDialog.setLoaderProperty(awbRgbUpperLoader, "from", 0)
                                    settingsDialog.setLoaderProperty(awbRgbUpperLoader, "to", 255)
                                    settingsDialog.setLoaderProperty(awbRgbUpperLoader, "value", settingsDialog.awbRgbUpperBound)
                                    settingsDialog.connectLoaderSignal(awbRgbUpperLoader, "valueChanged", function() {
                                        settingsDialog.awbRgbUpperBound = settingsDialog.loaderProperty(awbRgbUpperLoader, "value", settingsDialog.awbRgbUpperBound)
                                    })
                                }
                                Binding {
                                    target: awbRgbUpperLoader.item
                                    property: "value"
                                    value: settingsDialog.awbRgbUpperBound
                                    when: awbRgbUpperLoader.item
                                }
                            }
                        }
                        
                        Item { Layout.fillHeight: true } // Spacer
                    }
                }
            }
        }
    }

    // Bottom Action Bar
    Rectangle {
        id: bottomBar
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        height: 70
        color: "#1e1e1e" // matches background
        // Gradient separator
        Rectangle { width: parent.width; height: 1; color: "#20ffffff"; anchors.top: parent.top }

        RowLayout {
            anchors.fill: parent
            anchors.margins: 20
            spacing: 15

            Item { Layout.fillWidth: true } // Spacer left

            Button {
                id: cancelButton
                text: "Cancel"
                Layout.preferredWidth: 100
                onClicked: settingsDialog.visible = false
                
                contentItem: Text {
                    text: cancelButton.text
                    font: cancelButton.font
                    color: settingsDialog.textColor
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    color: cancelButton.pressed ? "#40ffffff" : "#20ffffff"
                    radius: 4
                    border.color: cancelButton.hovered ? "#60ffffff" : "transparent"
                }
            }

            Button {
                id: saveButton
                text: "Save"
                Layout.preferredWidth: 100
                highlighted: true
                onClicked: settingsDialog.saveSettings()
                
                contentItem: Text {
                    text: saveButton.text
                    font: saveButton.font
                    color: "white"
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    color: saveButton.pressed ? Qt.darker(settingsDialog.accentColor, 1.1) : settingsDialog.accentColor
                    radius: 4
                }
            }
        }
    }

    Timer {
        id: cacheUsageTimer
        interval: 1000
        repeat: true
        running: false
        onTriggered: {
            if (settingsDialog.uiStateRef) settingsDialog.cacheUsage = settingsDialog.uiStateRef.get_cache_usage_gb()
        }
    }
}
