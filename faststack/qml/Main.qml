pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Window
import QtQuick.Controls 2.15
import QtQuick.Controls.Material 2.15
import QtQuick.Layouts 1.15
import QtCore
import "."
import "WindowPlacement.js" as WP

ApplicationWindow {
    id: root
    visible: false
    width: 1200
    height: 800
    minimumWidth: 800
    minimumHeight: 500
    flags: Qt.FramelessWindowHint | Qt.Window | Qt.WindowMinMaxButtonsHint
    title: "FastStack"

    property var uiStateRef: null
    property var controllerRef: null
    property bool allowCloseWithRecycleBins: false
    property bool fullScreenLoupe: false
    property var savedWindowGeometry: ({})
    property bool windowGeometryReady: false
    property bool suppressWindowGeometrySave: false
    property bool histogramOverlaidMode: true

    Settings {
        id: mainWindowSettings
        category: "mainWindow"
        // Startup marker. NOTE: measured 2026-08-13 -- this fires at the same
        // instant as the last-declared child, because QML creates every object
        // first and then runs componentComplete() across the tree in a batch.
        // These marks bracket "tree finished"; they CANNOT attribute cost to
        // individual subtrees. Use elimination for that.
        Component.onCompleted: controller.markStartup("mainWindowSettings (first child)")
        property real savedX: 0
        property real savedY: 0
        property real savedWidth: -1
        property real savedHeight: -1
        property bool savedMaximized: false
    }

    // One live owner for both histogram views. Separate Settings objects that
    // target the same key do not receive each other's changes.
    Settings {
        category: "histogram"
        property alias overlaidMode: root.histogramOverlaidMode
    }

    function enterFullScreenLoupe() {
        if (!root.uiStateRef || root.uiStateRef.isGridViewActive) return

        // Record the derived state, not the raw visibility: a frameless
        // maximized window reports FullScreen on Windows (see isMaximized),
        // and restoring from that value would un-maximize it.
        savedWindowGeometry = {
            x: root.x,
            y: root.y,
            width: root.width,
            height: root.height,
            maximized: root.isMaximized,
            windowed: root.visibility === Window.Windowed
        }

        fullScreenLoupe = true
        root.showFullScreen()
    }

    function exitFullScreenLoupe() {
        if (!fullScreenLoupe) return

        root.suppressWindowGeometrySave = true
        fullScreenLoupe = false

        if (savedWindowGeometry.maximized) {
            root.showMaximized()
        } else {
            root.showNormal()
            if (savedWindowGeometry.windowed) {
                root.x = savedWindowGeometry.x
                root.y = savedWindowGeometry.y
                root.width = savedWindowGeometry.width
                root.height = savedWindowGeometry.height
            }
        }
        root.suppressWindowGeometrySave = false
        // showNormal()/showMaximized() above are async; let the window settle
        // before persisting so we don't capture the transient FullScreen state.
        saveGeometryTimer.restart()
        root.requestActivate()
    }

    function toggleFullScreenLoupe() {
        if (fullScreenLoupe) {
            exitFullScreenLoupe()
        } else {
            enterFullScreenLoupe()
        }
    }

    function hasSavedMainWindowGeometry() {
        return mainWindowSettings.savedWidth > 0 && mainWindowSettings.savedHeight > 0
    }

    function clampWindowToVisibleScreen(force) {
        if (!force && root.visibility !== Window.Windowed) return
        // Clamp against the monitor the window's coordinates actually fall on
        // (falling back to the current screen). Using root.screen alone would
        // pull a window restored onto a secondary monitor back to the primary,
        // because root.screen is the primary until the window is mapped.
        var geometry = root.controllerRef
                     ? root.controllerRef.available_screen_geometry(root.x, root.y)
                     : null
        WP.clampToScreen(root, geometry, {
            minWidth: root.minimumWidth,
            minHeight: root.minimumHeight
        })
    }

    function restoreWindowPlacement() {
        root.suppressWindowGeometrySave = true

        if (root.hasSavedMainWindowGeometry()) {
            root.width = mainWindowSettings.savedWidth
            root.height = mainWindowSettings.savedHeight
            root.x = mainWindowSettings.savedX
            root.y = mainWindowSettings.savedY
            // Clamp against the saved monitor before showing, so a window saved
            // on a secondary screen comes back there instead of the primary.
            root.clampWindowToVisibleScreen(true)
            root.visible = true
            if (mainWindowSettings.savedMaximized) {
                root.showMaximized()
            }
        } else {
            // First run: center on the active screen rather than pinning the
            // window to (0, 0). Retry after showing in case no screen was
            // available yet.
            var geometry = root.controllerRef
                         ? root.controllerRef.available_screen_geometry(root.x, root.y)
                         : null
            var centered = WP.centerOnScreen(root, geometry)
            root.visible = true
            if (!centered && root.controllerRef) {
                geometry = root.controllerRef.available_screen_geometry(root.x, root.y)
                WP.centerOnScreen(root, geometry)
            }
            root.clampWindowToVisibleScreen(true)
            // Persist the initial centered placement so the next launch
            // restores it instead of treating geometry as unsaved.
            mainWindowSettings.savedX = root.x
            mainWindowSettings.savedY = root.y
            mainWindowSettings.savedWidth = root.width
            mainWindowSettings.savedHeight = root.height
            mainWindowSettings.savedMaximized = false
        }

        root.suppressWindowGeometrySave = false
    }

    function saveWindowPlacement(force) {
        if (!root.windowGeometryReady || root.suppressWindowGeometrySave) return
        if (!force && !root.visible) return
        if (root.fullScreenLoupe || root.visibility === Window.Minimized) return
        // Don't capture state while the window is hidden / mid-teardown:
        // visibility is unreliable there and isMaximized would read false,
        // clobbering the real value saved on close (Component.onDestruction).
        if (root.visibility === Window.Hidden) return

        mainWindowSettings.savedMaximized = root.isMaximized
        if (root.visibility === Window.Windowed) {
            mainWindowSettings.savedX = root.x
            mainWindowSettings.savedY = root.y
            mainWindowSettings.savedWidth = root.width
            mainWindowSettings.savedHeight = root.height
        }
    }

    function queueWindowPlacementSave() {
        if (!root.windowGeometryReady || root.suppressWindowGeometrySave) return
        saveGeometryTimer.restart()
    }

    function openDialogSafely(dialog) {
        root.clampWindowToVisibleScreen()
        dialog.open()
    }

    function openSettingsDialog() {
        settingsDialogLoader.openWhenLoaded = true
        settingsDialogLoader.loadedOnce = true
        if (settingsDialogLoader.item && settingsDialogLoader.openWhenLoaded) {
            root.openDialogSafely(settingsDialogLoader.item)
            settingsDialogLoader.openWhenLoaded = false
        }
    }

    // Debounce continuous geometry changes (drags/resizes) and let the window
    // settle after maximize/un-maximize transitions before persisting, so we
    // never store a transient size/visibility. Authoritative saves on close go
    // through saveWindowPlacement(true) directly.
    Timer {
        id: saveGeometryTimer
        interval: 400
        onTriggered: root.saveWindowPlacement()
    }

    onXChanged: root.queueWindowPlacementSave()
    onYChanged: root.queueWindowPlacementSave()
    onWidthChanged: root.queueWindowPlacementSave()
    onHeightChanged: root.queueWindowPlacementSave()
    onVisibilityChanged: root.queueWindowPlacementSave()

    onClosing: function(close) {
        if (!root.allowCloseWithRecycleBins
                && root.uiStateRef
                && root.uiStateRef.hasRecycleBinItems) {
            close.accepted = false
            root.uiStateRef.refreshRecycleBinStats()
            root.openDialogSafely(recycleBinCleanupDialog)
            return
        }

        if (root.controllerRef && !root.controllerRef.prepare_for_app_close()) {
            // A failed save vetoes this close attempt. The recycle-bin choice
            // only applied to that attempt; ask again on the next quit.
            root.allowCloseWithRecycleBins = false
            close.accepted = false
            // Offer a way out so a persistent save failure cannot trap the
            // user in the app.
            root.openDialogSafely(unsavedCloseDialog)
            return
        }

        root.saveWindowPlacement(true)
        close.accepted = true
    }

    Component.onCompleted: {
        controller.markStartup("root complete (all children built)")
        root.uiStateRef = uiState
        root.controllerRef = controller
        root.restoreWindowPlacement()
        controller.markStartup("after restoreWindowPlacement")
        root.windowGeometryReady = true
        // No forced save here: restoreWindowPlacement already persisted the
        // first-run placement, and saving now would read a transient
        // visibility while showMaximized() is still in flight.
    }

    Component.onDestruction: root.saveWindowPlacement(true)

    Material.theme: (root.uiStateRef && root.uiStateRef.theme === 0) ? Material.Dark : Material.Light
    Material.accent: "#4fb360"

    // Frameless windows on Windows report FullScreen instead of Maximized
    // after showMaximized(). Treat both as "maximized" unless we are in the
    // app's own fullscreen loupe mode (which is the real FullScreen).
    property bool isMaximized: root.visibility === Window.Maximized
                               || (root.visibility === Window.FullScreen
                                   && !root.fullScreenLoupe)
    property bool isDarkTheme: root.uiStateRef ? root.uiStateRef.theme === 0 : true
    property color currentBackgroundColor: isDarkTheme ? "#000000" : "#ffffff"
    property color currentTextColor: isDarkTheme ? "white" : "black"
    property color hoverColor: isDarkTheme ? Qt.lighter(currentBackgroundColor, 1.5) : Qt.darker(currentBackgroundColor, 1.1)
    property color menuHoverColor: isDarkTheme ? "#555555" : "#e0e0e0"
    property color menuSelectedColor: isDarkTheme ? "#505050" : "#d0ffd0"


    background: Rectangle { color: root.currentBackgroundColor }

    function toggleTheme() {
        if (root.uiStateRef && root.controllerRef) {
            root.controllerRef.set_theme(root.uiStateRef.theme === 0 ? 1 : 0)
        }
    }

    function openExifDialog(data) {
        exifDialog.summaryData = data.summary
        exifDialog.fullData = data.full
        root.openDialogSafely(exifDialog)
    }

    function openColorInfoDialog(text) {
        colorInfoDialog.infoText = text
        root.openDialogSafely(colorInfoDialog)
    }

    function openUpdateDialog(info) {
        updateDialog.updateInfo = info
        root.openDialogSafely(updateDialog)
    }

    function openReadmeDialog() {
        if (root.uiStateRef) {
            readmeDialog.readmeText = root.uiStateRef.get_readme_text()
        }
        root.openDialogSafely(readmeDialog)
    }

    function setGridPrefetch(item, enabled) {
        var methodName = "set" + "PrefetchEnabled"
        var setter = item ? item[methodName] : null
        if (typeof setter === "function") {
            setter.call(item, enabled)
        }
    }

    function toArray(value) {
        if (value === null || value === undefined) {
            return []
        }

        if (Array.isArray(value)) {
            return value
        }

        var valueType = typeof value
        if (valueType === "string" || valueType === "number"
                || valueType === "boolean" || valueType === "function") {
            return []
        }

        if (typeof value.length === "number") {
            var result = []
            for (var i = 0; i < value.length; ++i) {
                result.push(value[i])
            }
            return result
        }

        return []
    }

    function stringOrEmpty(value) {
        if (typeof value === "string") {
            return value
        }

        if (value === null || value === undefined) {
            return ""
        }

        if (typeof value === "number" || typeof value === "boolean") {
            return String(value)
        }

        // Avoid rendering unexpected objects as "[object Object]".
        return ""
    }

    // The EXIF brief shown in the status bar may end with a GPS-derived
    // distance segment formatted as "<n> m" (see metadata._format_distance_meters).
    // These helpers let the status bar render the distance as its own label so a
    // tooltip can explain what it means.
    function exifBriefDistanceRegExp() {
        return /^\d+ m$/
    }

    function exifBriefWithoutDistance(brief) {
        var s = root.stringOrEmpty(brief)
        if (s === "") return ""
        var re = root.exifBriefDistanceRegExp()
        var kept = []
        var parts = s.split(" | ")
        for (var i = 0; i < parts.length; i++) {
            if (!re.test(parts[i])) kept.push(parts[i])
        }
        return kept.join(" | ")
    }

    function exifBriefDistance(brief) {
        var s = root.stringOrEmpty(brief)
        if (s === "") return ""
        var re = root.exifBriefDistanceRegExp()
        var parts = s.split(" | ")
        for (var i = 0; i < parts.length; i++) {
            if (re.test(parts[i])) return parts[i]
        }
        return ""
    }

    function itemsWithStatus(items, status) {
        var source = root.toArray(items)
        var result = []

        for (var i = 0; i < source.length; ++i) {
            var item = source[i]
            if (item && item.status === status) {
                result.push(item)
            }
        }

        return result
    }


    // -------- CUSTOM TITLE BAR --------
    property int titleBarHeight: 36

    Rectangle {
        id: customTitleBar
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: root.titleBarHeight
        color: root.isDarkTheme ? "#1a1a1a" : "#f5f5f5"
        z: 200
        visible: !root.fullScreenLoupe

        // Subtle bottom separator
        Rectangle {
            anchors.bottom: parent.bottom
            anchors.left: parent.left
            anchors.right: parent.right
            height: 1
            color: root.isDarkTheme ? "#333333" : "#dddddd"
        }

        // Menu-active flag: hovered over title bar or any menu is open
        property bool titleBarHovered: titleBarHoverArea.containsMouse
        property bool anyMenuOpen: fileMenu.visible || viewMenu.visible
                                   || actionsMenu.visible || helpMenu.visible
        property bool menuActive: titleBarHovered
                                  || fileMouseArea.containsMouse
                                  || viewMouseArea.containsMouse
                                  || actionsMouseArea.containsMouse
                                  || helpMouseArea.containsMouse
                                  || anyMenuOpen

        // Hover detection for the entire title bar
        MouseArea {
            id: titleBarHoverArea
            anchors.fill: parent
            hoverEnabled: true
            acceptedButtons: Qt.NoButton
        }

        // -- Left: App icon and title --
        Image {
            id: appIcon
            anchors.left: parent.left
            anchors.leftMargin: 10
            anchors.verticalCenter: parent.verticalCenter
            width: 20
            height: 20
            mipmap: true
            source: {
                var wanted = width * Screen.devicePixelRatio
                var sizes = [20, 24, 32, 40, 48, 64, 128]
                for (var i = 0; i < sizes.length - 1 && sizes[i] < wanted; i++) {}
                return "../icons/faststack-" + sizes[i] + ".png"
            }
        }

        Text {
            id: appTitleLabel
            anchors.left: appIcon.right
            anchors.leftMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            text: "FastStack"
            color: root.currentTextColor
            font.pixelSize: 13
            font.weight: Font.DemiBold
            font.family: "Segoe UI Variable"
        }

        // -- Left-center: hover-revealed menu buttons --
        Row {
            id: menuButtonRow
            anchors.left: appTitleLabel.right
            anchors.leftMargin: 16
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2
            opacity: customTitleBar.menuActive ? 1.0 : 0.0
            visible: opacity > 0

            Behavior on opacity {
                NumberAnimation { duration: 150 }
            }

            // FILE MENU BUTTON
            Rectangle {
                id: fileBtn
                width: fileLabel.width + 16
                height: 26
                color: fileMouseArea.containsMouse ? root.hoverColor : "transparent"
                radius: 4

                Text {
                    id: fileLabel
                    anchors.centerIn: parent
                    text: "File"
                    color: root.currentTextColor
                    font.pixelSize: 12
                    font.family: "Segoe UI Variable"
                }

                MouseArea {
                    id: fileMouseArea
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: {
                        var pos = fileBtn.mapToItem(null, 0, fileBtn.height)
                        fileMenu.popup(pos.x, pos.y)
                    }
                }
            }

            // VIEW MENU BUTTON
            Rectangle {
                id: viewBtn
                width: viewLabel.width + 16
                height: 26
                color: viewMouseArea.containsMouse ? root.hoverColor : "transparent"
                radius: 4

                Text {
                    id: viewLabel
                    anchors.centerIn: parent
                    text: "View"
                    color: root.currentTextColor
                    font.pixelSize: 12
                    font.family: "Segoe UI Variable"
                }

                MouseArea {
                    id: viewMouseArea
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: {
                        var pos = viewBtn.mapToItem(null, 0, viewBtn.height)
                        viewMenu.popup(pos.x, pos.y)
                    }
                }
            }

            // ACTIONS MENU BUTTON
            Rectangle {
                id: actionsBtn
                width: actionsLabel.width + 16
                height: 26
                color: actionsMouseArea.containsMouse ? root.hoverColor : "transparent"
                radius: 4

                Text {
                    id: actionsLabel
                    anchors.centerIn: parent
                    text: "Actions"
                    color: root.currentTextColor
                    font.pixelSize: 12
                    font.family: "Segoe UI Variable"
                }

                MouseArea {
                    id: actionsMouseArea
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: {
                        var pos = actionsBtn.mapToItem(null, 0, actionsBtn.height)
                        actionsMenu.popup(pos.x, pos.y)
                    }
                }
            }

            // HELP MENU BUTTON
            Rectangle {
                id: helpBtn
                width: helpLabel.width + 16
                height: 26
                color: helpMouseArea.containsMouse ? root.hoverColor : "transparent"
                radius: 4

                Text {
                    id: helpLabel
                    anchors.centerIn: parent
                    text: "Help"
                    color: root.currentTextColor
                    font.pixelSize: 12
                    font.family: "Segoe UI Variable"
                }

                MouseArea {
                    id: helpMouseArea
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: {
                        var pos = helpBtn.mapToItem(null, 0, helpBtn.height)
                        helpMenu.popup(pos.x, pos.y)
                    }
                }
            }
        }

        // -- Center: draggable space --
        // Uses separate TapHandler (double-click) and DragHandler (window move)
        // so that startSystemMove() never interferes with double-click recognition.
        Item {
            id: titleBarDragArea
            anchors.left: menuButtonRow.right
            anchors.leftMargin: 8
            anchors.right: zoomLabel.left
            anchors.rightMargin: 8
            anchors.top: parent.top
            anchors.bottom: parent.bottom

            TapHandler {
                onDoubleTapped: {
                    if (root.uiStateRef && root.uiStateRef.debugMode)
                        console.log("[TitleBar] double-tap: visibility =", root.visibility,
                                    "isMaximized =", root.isMaximized,
                                    "fullScreenLoupe =", root.fullScreenLoupe)
                    if (root.isMaximized) {
                        root.showNormal()
                    } else {
                        root.showMaximized()
                    }
                    if (root.uiStateRef && root.uiStateRef.debugMode)
                        console.log("[TitleBar] double-tap: after visibility =", root.visibility,
                                    "isMaximized =", root.isMaximized)
                }
            }

            DragHandler {
                id: titleBarDragHandler
                target: null  // we move the window, not this item
                onActiveChanged: {
                    if (active) {
                        if (root.uiStateRef && root.uiStateRef.debugMode)
                            console.log("[TitleBar] drag-start: starting system move")
                        root.startSystemMove()
                    }
                }
            }
        }

        // -- Right-center: subtle zoom label --
        Text {
            id: zoomLabel
            anchors.right: windowControls.left
            anchors.rightMargin: 16
            anchors.verticalCenter: parent.verticalCenter
            color: root.isDarkTheme ? "#777777" : "#999999"
            font.pixelSize: 11
            font.family: "Segoe UI Variable"
            visible: text !== ""

            property var loupe: mainViewLoader.item
            property real zs: loupe ? loupe.currentZoomScale : 0
            property real fs: loupe ? loupe.currentFitScale : 0
            property real ps: loupe ? loupe.currentPixelZoomScale : 0

            text: {
                if (!loupe || fs <= 0 || zs <= 0 || ps <= 0) return ""
                if (root.uiStateRef && root.uiStateRef.isGridViewActive) return ""
                var ratio = zs / fs
                if (Math.abs(ratio - 1.0) < 0.03) return "Zoom: Fit to window (" + Math.round(ps * 100) + "%)"
                return "Zoom: " + Math.round(ps * 100) + "%"
            }
        }

        // -- Far right: window controls --
        Row {
            id: windowControls
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: parent.bottom

            // Minimize
            Rectangle {
                width: 46
                height: parent.height
                color: minimizeArea.containsMouse
                       ? (root.isDarkTheme ? "#333333" : "#e0e0e0") : "transparent"

                Text {
                    anchors.centerIn: parent
                    text: "\u2013"  // en-dash as minimize icon
                    color: root.currentTextColor
                    font.pixelSize: 14
                    font.family: "Segoe UI Variable"
                }

                MouseArea {
                    id: minimizeArea
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: root.showMinimized()
                }
            }

            // Maximize / Restore
            Rectangle {
                width: 46
                height: parent.height
                color: maximizeArea.containsMouse
                       ? (root.isDarkTheme ? "#333333" : "#e0e0e0") : "transparent"

                Text {
                    anchors.centerIn: parent
                    text: root.isMaximized ? "\u2752" : "\u25A1"
                    color: root.currentTextColor
                    font.pixelSize: root.isMaximized ? 12 : 14
                    font.family: "Segoe UI Variable"
                }

                MouseArea {
                    id: maximizeArea
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: {
                        if (root.isMaximized)
                            root.showNormal()
                        else
                            root.showMaximized()
                    }
                }
            }

            // Close
            Rectangle {
                width: 46
                height: parent.height
                color: closeArea.containsMouse ? "#c42b1c" : "transparent"

                Text {
                    anchors.centerIn: parent
                    text: "\u2715"
                    color: closeArea.containsMouse ? "white" : root.currentTextColor
                    font.pixelSize: 13
                    font.family: "Segoe UI Variable"
                }

                MouseArea {
                    id: closeArea
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: root.close()
                }
            }
        }
    }

    // -------- RESIZE HANDLES (frameless window) --------
    // Only active when not maximized/fullscreen
    property int resizeMargin: 5
    property bool resizeHandlesEnabled: root.visibility === Window.Windowed

    // Top edge
    MouseArea {
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: root.resizeMargin
        cursorShape: Qt.SizeVerCursor
        visible: root.resizeHandlesEnabled
        z: 300
        onPressed: root.startSystemResize(Qt.TopEdge)
    }
    // Bottom edge
    MouseArea {
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        height: root.resizeMargin
        cursorShape: Qt.SizeVerCursor
        visible: root.resizeHandlesEnabled
        z: 300
        onPressed: root.startSystemResize(Qt.BottomEdge)
    }
    // Left edge
    MouseArea {
        anchors.left: parent.left
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        width: root.resizeMargin
        cursorShape: Qt.SizeHorCursor
        visible: root.resizeHandlesEnabled
        z: 300
        onPressed: root.startSystemResize(Qt.LeftEdge)
    }
    // Right edge
    MouseArea {
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        width: root.resizeMargin
        cursorShape: Qt.SizeHorCursor
        visible: root.resizeHandlesEnabled
        z: 300
        onPressed: root.startSystemResize(Qt.RightEdge)
    }
    // Top-left corner
    MouseArea {
        anchors.top: parent.top
        anchors.left: parent.left
        width: root.resizeMargin * 2
        height: root.resizeMargin * 2
        cursorShape: Qt.SizeFDiagCursor
        visible: root.resizeHandlesEnabled
        z: 301
        onPressed: root.startSystemResize(Qt.TopEdge | Qt.LeftEdge)
    }
    // Top-right corner
    MouseArea {
        anchors.top: parent.top
        anchors.right: parent.right
        width: root.resizeMargin * 2
        height: root.resizeMargin * 2
        cursorShape: Qt.SizeBDiagCursor
        visible: root.resizeHandlesEnabled
        z: 301
        onPressed: root.startSystemResize(Qt.TopEdge | Qt.RightEdge)
    }
    // Bottom-left corner
    MouseArea {
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        width: root.resizeMargin * 2
        height: root.resizeMargin * 2
        cursorShape: Qt.SizeBDiagCursor
        visible: root.resizeHandlesEnabled
        z: 301
        onPressed: root.startSystemResize(Qt.BottomEdge | Qt.LeftEdge)
    }
    // Bottom-right corner
    MouseArea {
        anchors.bottom: parent.bottom
        anchors.right: parent.right
        width: root.resizeMargin * 2
        height: root.resizeMargin * 2
        cursorShape: Qt.SizeFDiagCursor
        visible: root.resizeHandlesEnabled
        z: 301
        onPressed: root.startSystemResize(Qt.BottomEdge | Qt.RightEdge)
    }

    // -------- MENU POPUPS --------
    Menu {
        id: fileMenu
        parent: Overlay.overlay
        implicitWidth: 200

        background: Rectangle {
            implicitWidth: 200
            implicitHeight: fileMenuColumn.implicitHeight
            color: root.currentBackgroundColor
            border.color: root.isDarkTheme ? "#666666" : "#cccccc"
            radius: 4
        }

        contentItem: Column {
            id: fileMenuColumn

            MenuActionItem {
                width: 200
                text: "Open Folder..."
                hoverFillColor: root.hoverColor
                onClicked: {
                    if (root.uiStateRef) {
                        root.uiStateRef.open_folder()
                    }
                    fileMenu.close()
                }
                defaultTextColor: root.currentTextColor
            }
            MenuActionItem {
                width: 200
                text: "Settings..."
                hoverFillColor: root.menuHoverColor
                onClicked: {
                    root.openSettingsDialog()
                    fileMenu.close()
                }
                defaultTextColor: root.currentTextColor
            }
            Rectangle {
                width: 200
                height: 1
                color: root.isDarkTheme ? "#666666" : "#cccccc"
            }
            MenuActionItem {
                width: 200
                text: "Exit"
                hoverFillColor: root.menuHoverColor
                // root.close() (not Qt.quit()) so onClosing runs: the recycle
                // bin prompt and controller.prepare_for_app_close() must be
                // able to veto the exit. See FS-P1-001.
                onClicked: root.close()
                defaultTextColor: root.currentTextColor
            }
        }
    }

    Menu {
        id: viewMenu
        parent: Overlay.overlay
        implicitWidth: 220

        background: Rectangle {
            implicitWidth: 220
            implicitHeight: viewMenuColumn.implicitHeight
            color: root.currentBackgroundColor
            border.color: root.isDarkTheme ? "#666666" : "#cccccc"
            radius: 4
        }

        contentItem: Column {
            id: viewMenuColumn

            // Toggle theme
            MenuActionItem {
                width: 220
                text: "Toggle Light/Dark Mode"
                hoverFillColor: root.menuHoverColor
                onClicked: {
                    root.toggleTheme()
                    viewMenu.close()
                }
                defaultTextColor: root.currentTextColor
            }

            // Separator
            Rectangle {
                width: 220
                height: 1
                color: root.isDarkTheme ? "#666666" : "#cccccc"
            }

            // Color: None (Original)
            MenuActionItem {
                width: 220
                text: "Color: None (Original)"
                hoverFillColor: root.menuHoverColor
                selectedFillColor: root.menuSelectedColor
                selected: root.uiStateRef && root.uiStateRef.colorMode === "none"
                defaultTextColor: root.currentTextColor
                onClicked: {
                    if (root.controllerRef) root.controllerRef.set_color_mode("none")
                    viewMenu.close()
                }
            }

            // Color: Saturation Compensation
            MenuActionItem {
                width: 220
                text: "Color: Saturation Compensation"
                hoverFillColor: root.menuHoverColor
                selectedFillColor: root.menuSelectedColor
                selected: root.uiStateRef && root.uiStateRef.colorMode === "saturation"
                defaultTextColor: root.currentTextColor
                onClicked: {
                    if (root.controllerRef) root.controllerRef.set_color_mode("saturation")
                    viewMenu.close()
                }
            }

            // Color: Full ICC Profile
            MenuActionItem {
                width: 220
                text: "Color: Full ICC Profile"
                hoverFillColor: root.menuHoverColor
                selectedFillColor: root.menuSelectedColor
                selected: root.uiStateRef && root.uiStateRef.colorMode === "icc"
                defaultTextColor: root.currentTextColor
                onClicked: {
                    if (root.controllerRef) root.controllerRef.set_color_mode("icc")
                    viewMenu.close()
                }
            }

            MenuActionItem {
                width: 220
                text: "Color Information..."
                enabled: root.uiStateRef ? !root.uiStateRef.isGridViewActive : false
                hoverFillColor: root.menuHoverColor
                defaultTextColor: root.currentTextColor
                disabledTextColor: root.isDarkTheme ? "#666666" : "#999999"
                onClicked: {
                    if (root.controllerRef) root.controllerRef.show_color_information_dialog()
                    viewMenu.close()
                }
            }
        }
    }

    Menu {
        id: actionsMenu
        parent: Overlay.overlay
        implicitWidth: 220
        onAboutToShow: actionsMenuView.contentY = 0
        onClosed: { sortSubMenu.close(); showOnlySubMenu.close() }

        background: Rectangle {
            implicitWidth: 220
            implicitHeight: actionsMenuColumn.implicitHeight
            color: root.currentBackgroundColor
            border.color: root.isDarkTheme ? "#666666" : "#cccccc"
            radius: 4
        }

        // Taller than a small window: Qt shrinks the menu to fit, so the items
        // have to scroll.
        contentItem: Flickable {
            id: actionsMenuView
            implicitWidth: 220
            implicitHeight: actionsMenuColumn.implicitHeight
            contentHeight: actionsMenuColumn.implicitHeight
            readonly property bool overflows: contentHeight > height + 0.5
            interactive: overflows
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            // The submenus do not move with the item that opened them.
            onContentYChanged: { sortSubMenu.close(); showOnlySubMenu.close() }
            // The Flickable's own wheel scrolling counts as moving for half a
            // second after it stops, and swallows a click made in that time.
            WheelHandler {
                acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                onWheel: (event) => {
                    var step = event.pixelDelta.y !== 0 ? event.pixelDelta.y : event.angleDelta.y * 0.6
                    var end = Math.max(0, actionsMenuView.contentHeight - actionsMenuView.height)
                    actionsMenuView.contentY = Math.max(0, Math.min(end, actionsMenuView.contentY - step))
                }
            }
            // Slim, and in a color that shows on the menu: it is the only sign
            // that there are more items.
            ScrollBar.vertical: ScrollBar {
                policy: actionsMenuView.overflows ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                width: 8
                padding: 2
                background: Item {}
                contentItem: Rectangle {
                    radius: 2
                    color: root.isDarkTheme ? "#888888" : "#999999"
                }
            }

            Column {
                id: actionsMenuColumn

                // Develop RAW / Edit RAW / Edit JPG: which file the editor works on
                MenuActionItem {
                    width: 220
                    readonly property bool rawEditable: root.uiStateRef ? root.uiStateRef.hasRawDevelop : false
                    readonly property bool leavesRaw: root.uiStateRef ? (root.uiStateRef.isRawActive && root.uiStateRef.hasJpeg && rawEditable) : false
                    text: (root.uiStateRef && root.uiStateRef.isRawDeveloping) ? "Developing RAW..." : (leavesRaw ? "Edit JPG" : (rawEditable ? "Edit RAW" : "Develop RAW"))
                    enabled: root.uiStateRef ? (root.uiStateRef.hasRaw && !root.uiStateRef.isRawDeveloping && !(root.uiStateRef.isRawActive && rawEditable && !leavesRaw)) : false
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    disabledTextColor: root.isDarkTheme ? "#666666" : "#999999"
                    onClicked: {
                        if (root.uiStateRef) {
                            if (leavesRaw) root.uiStateRef.editJpeg()
                            else root.uiStateRef.enableRawEditing()
                        }
                        actionsMenu.close()
                    }
                }

                // Re-develop RAW: only after changing RawTherapee or its settings
                MenuActionItem {
                    width: 220
                    visible: root.uiStateRef ? (root.uiStateRef.hasRawFile && root.uiStateRef.hasRawDevelop) : false
                    text: "Re-develop RAW"
                    enabled: root.uiStateRef ? !root.uiStateRef.isRawDeveloping : false
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    disabledTextColor: root.isDarkTheme ? "#666666" : "#999999"
                    onClicked: {
                        if (root.uiStateRef) root.uiStateRef.developRaw()
                        actionsMenu.close()
                    }
                }

                // Edit Image (from old Main.qml)
                MenuActionItem {
                    width: 220
                    text: "Edit Image"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        if (root.uiStateRef) {
                            if (root.uiStateRef.isCropping) {
                                root.uiStateRef.statusMessage = "Apply or cancel the crop before editing"
                                actionsMenu.close()
                                return
                            }
                            if (root.uiStateRef.isEditorOpen) {
                                root.uiStateRef.isEditorOpen = false
                            } else {
                                root.uiStateRef.isEditorExpanded = false
                                root.uiStateRef.isEditorOpen = true
                                if (root.controllerRef) root.controllerRef.open_image_for_editing()
                            }
                        }
                        actionsMenu.close()
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "Crop Image"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        if (root.controllerRef) {
                            root.controllerRef.toggle_crop_mode()
                        }
                        actionsMenu.close()
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "Duplicate Image"
                    enabled: root.uiStateRef ? root.uiStateRef.imageCount > 0 : false
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    disabledTextColor: root.isDarkTheme ? "#666666" : "#999999"
                    onClicked: {
                        if (root.controllerRef) root.controllerRef.duplicate_current_image()
                        actionsMenu.close()
                    }
                }

                MenuActionItem {
                    width: 220
                    text: "Run Stacks (raw)"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: { if (root.uiStateRef) root.uiStateRef.launch_helicon(true); actionsMenu.close() }
                }
                MenuActionItem {
                    width: 220
                    text: "Run Stacks (jpg)"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: { if (root.uiStateRef) root.uiStateRef.launch_helicon(false); actionsMenu.close() }
                }
                MenuActionItem {
                    width: 220
                    text: "Stack and Edit (Shift+Enter)"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: { if (root.controllerRef) root.controllerRef.stack_and_edit(); actionsMenu.close() }
                }
                // Send the stack this photo was part of to the stacker again
                MenuActionItem {
                    width: 220
                    text: "Restack Current Stack"
                    enabled: root.uiStateRef ? (!root.uiStateRef.isGridViewActive && root.uiStateRef.isStacked) : false
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    disabledTextColor: root.isDarkTheme ? "#666666" : "#999999"
                    onClicked: {
                        if (root.controllerRef) root.controllerRef.restack_current_stack()
                        actionsMenu.close()
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "iNaturalist upload"
                    enabled: root.uiStateRef ? root.uiStateRef.imageCount > 0 : false
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    disabledTextColor: root.isDarkTheme ? "#666666" : "#999999"
                    onClicked: {
                        actionsMenu.close()
                        root.openINatUploadDialog()
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "Clear Stacks"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: { if (root.uiStateRef) root.uiStateRef.clear_all_stacks(); actionsMenu.close() }
                }
                MenuActionItem {
                    width: 220
                    text: "Show Stacks"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: { root.openDialogSafely(showStacksDialog); actionsMenu.close() }
                }
                MenuActionItem {
                    width: 220
                    text: "Preload All Images"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: { if (root.uiStateRef) root.uiStateRef.preloadAllImages(); actionsMenu.close() }
                }
                MenuActionItem {
                    width: 220
                    text: "Filter Images..."
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: { root.openDialogSafely(filterDialog); actionsMenu.close() }
                }
                ItemDelegate {
                    id: showOnlyLauncher
                    width: 220
                    height: 36
                    hoverEnabled: true
                    background: Rectangle {
                        color: showOnlyLauncher.hovered ? root.menuHoverColor : "transparent"
                    }
                    contentItem: Item {
                        Text {
                            anchors.left: parent.left
                            anchors.leftMargin: 10
                            anchors.verticalCenter: parent.verticalCenter
                            text: "Show Only"
                            color: root.currentTextColor
                            verticalAlignment: Text.AlignVCenter
                        }
                        Text {
                            anchors.right: parent.right
                            anchors.rightMargin: 10
                            anchors.verticalCenter: parent.verticalCenter
                            text: "▶" // Right-pointing triangle
                            font.pixelSize: 10
                            color: root.currentTextColor
                            opacity: 0.6
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                    onHoveredChanged: {
                        if (hovered) {
                            sortSubMenu.close()
                            showOnlySubMenu.popupAt(showOnlyLauncher, showOnlyLauncher.width - 4, 0)
                        }
                    }
                    onClicked: {
                        sortSubMenu.close()
                        showOnlySubMenu.popupAt(showOnlyLauncher, showOnlyLauncher.width - 4, 0)
                    }
                    // Ensure keyboard activation works reliably
                    Keys.onReturnPressed: clicked()
                    Keys.onEnterPressed: clicked()
                    Keys.onSpacePressed: clicked()
                }

                // Separator before Sort options
                Rectangle {
                    width: 220
                    height: 1
                    color: root.isDarkTheme ? "#666666" : "#cccccc"
                }

                ItemDelegate {
                    id: sortPhotosLauncher
                    width: 220
                    height: 36
                    hoverEnabled: true
                    background: Rectangle {
                        color: sortPhotosLauncher.hovered ? root.menuHoverColor : "transparent"
                    }
                    contentItem: Item {
                        Text {
                            anchors.left: parent.left
                            anchors.leftMargin: 10
                            anchors.verticalCenter: parent.verticalCenter
                            text: "Sort Photos"
                            color: root.currentTextColor
                            verticalAlignment: Text.AlignVCenter
                        }
                        Text {
                            anchors.right: parent.right
                            anchors.rightMargin: 10
                            anchors.verticalCenter: parent.verticalCenter
                            text: "\u25B6" // Right-pointing triangle
                            font.pixelSize: 10
                            color: root.currentTextColor
                            opacity: 0.6
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                    onHoveredChanged: {
                        if (hovered) {
                            showOnlySubMenu.close()
                            sortSubMenu.popupAt(sortPhotosLauncher, sortPhotosLauncher.width - 4, 0)
                        }
                    }
                    onClicked: {
                        showOnlySubMenu.close()
                        sortSubMenu.popupAt(sortPhotosLauncher, sortPhotosLauncher.width - 4, 0)
                    }
                    // Ensure keyboard activation works reliably
                    Keys.onReturnPressed: clicked()
                    Keys.onEnterPressed: clicked()
                    Keys.onSpacePressed: clicked()
                }

                // Clear Filename Filter (from old Main.qml)
                MenuActionItem {
                    width: 220
                    text: "Clear Filename Filter"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        if (root.controllerRef) root.controllerRef.clear_filter()
                        actionsMenu.close()
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "Add Favorites to Batch"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        if (root.uiStateRef) root.uiStateRef.addFavoritesToBatch()
                        actionsMenu.close()
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "Add Uploaded to Batch"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        if (root.uiStateRef) root.uiStateRef.addUploadedToBatch()
                        actionsMenu.close()
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "Add Edited to Batch"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        if (root.uiStateRef) root.uiStateRef.addEditedToBatch()
                        actionsMenu.close()
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "Clear Batches..."
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        root.openDialogSafely(clearBatchesDialog)
                        actionsMenu.close()
                    }
                }

                MenuActionItem {
                    width: 220
                    text: "Automatically add edited photos to batch"
                    showCheckbox: true
                    checkboxChecked: root.uiStateRef ? root.uiStateRef.autoAddEditedToBatch : true
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        if (root.uiStateRef) {
                            root.uiStateRef.autoAddEditedToBatch = !root.uiStateRef.autoAddEditedToBatch
                        }
                        actionsMenu.close()
                    }
                }

                MenuActionItem {
                    width: 220
                    text: "Jump to Last Uploaded"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        sortSubMenu.close()
                        actionsMenu.close()
                        Qt.callLater(function() {
                            if (root.uiStateRef) root.uiStateRef.jumpToLastUploaded()
                        })
                    }
                }
                MenuActionItem {
                    width: 220
                    visible: root.uiStateRef ? root.uiStateRef.stackDirectorySwitchVisible : false
                    text: (root.uiStateRef && root.uiStateRef.isInStackInputDirectory)
                        ? "Switch to Main Photo Directory"
                        : "Switch to Stack Input Directory"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        sortSubMenu.close()
                        actionsMenu.close()
                        Qt.callLater(function() {
                            if (root.uiStateRef) root.uiStateRef.switchStackInputDirectory()
                        })
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "Auto-Level Batch"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        if (root.uiStateRef) root.uiStateRef.batchAutoLevels()
                        actionsMenu.close()
                    }
                }
                // For photos taken in the light of the ColorChecker that the
                // compact editor's Chart read last (controller/color_chart.py)
                MenuActionItem {
                    width: 220
                    visible: root.uiStateRef ? root.uiStateRef.hasColorChart : false
                    text: "Apply Color Chart to Batch"
                    enabled: root.uiStateRef ? root.uiStateRef.hasBatch : false
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    disabledTextColor: root.isDarkTheme ? "#666666" : "#999999"
                    onClicked: {
                        actionsMenu.close()
                        if (root.controllerRef) root.controllerRef.apply_color_chart_to_batch()
                    }
                }
                // W on every photo of the batch
                MenuActionItem {
                    id: rawRebuildItem
                    readonly property bool running: root.uiStateRef ? root.uiStateRef.rawRebuildActive : false
                    width: 220
                    visible: running || (root.uiStateRef ? root.uiStateRef.hasBatch : false)
                    text: running ? "Stop Rebuilding From RAW" : "Rebuild Batch From RAW..."
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        actionsMenu.close()
                        var question = root.controllerRef ? root.controllerRef.raw_rebuild_question() : ""
                        if (question) {
                            rawRebuildDialog.question = question
                            root.openDialogSafely(rawRebuildDialog)
                        }
                    }
                }
                MenuActionItem {
                    width: 220
                    text: "Restack Source RAWs"
                    enabled: root.uiStateRef ? root.uiStateRef.isStackedJpg : false
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    disabledTextColor: root.isDarkTheme ? "#666666" : "#999999"
                    onClicked: {
                        if (root.uiStateRef) root.uiStateRef.stack_source_raws();
                        actionsMenu.close()
                    }
                }
                // Stack the current in-camera stack, or those in the batch, again
                MenuActionItem {
                    width: 220
                    text: "Improve Stack"
                    enabled: root.uiStateRef ? (root.uiStateRef.isStackedJpg || root.uiStateRef.hasBatch) : false
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    disabledTextColor: root.isDarkTheme ? "#666666" : "#999999"
                    onClicked: {
                        if (root.controllerRef) root.controllerRef.improve_stacks()
                        actionsMenu.close()
                    }
                }
                MenuActionItem {
                    width: 220
                    visible: root.uiStateRef ? root.uiStateRef.stackVersionsWaiting > 0 : false
                    text: root.uiStateRef ? `Next Improved Stack (${root.uiStateRef.stackVersionsWaiting})` : ""
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        actionsMenu.close()
                        if (root.controllerRef) root.controllerRef.next_improved_stack()
                    }
                }

                // Separator before grid view toggle
                Rectangle {
                    width: 220
                    height: 1
                    color: root.isDarkTheme ? "#666666" : "#cccccc"
                }

                // Toggle Grid/Loupe View
                MenuActionItem {
                    width: 220
                    text: root.uiStateRef && root.uiStateRef.isGridViewActive ? "Single Image View" : "Thumbnail View"
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    onClicked: {
                        if (root.uiStateRef) root.uiStateRef.toggleGridView();
                        actionsMenu.close()
                    }
                }
            }
        }
    }

    // A Popup, not a Menu: opening a sibling Menu would auto-close
    // actionsMenu (Qt menu mutual-exclusion). Popups don't exclude.
    Popup {
        id: sortSubMenu
        parent: Overlay.overlay
        implicitWidth: 180
        padding: 0
        margins: 0  // Stay inside the window
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        // Position relative to a source item, mapped into the overlay.
        function popupAt(item, dx, dy) {
            var p = item.mapToItem(Overlay.overlay, dx, dy)
            x = p.x
            y = p.y
            open()
        }

        background: Rectangle {
            implicitWidth: 180
            implicitHeight: sortSubMenuColumn.implicitHeight
            color: root.currentBackgroundColor
            border.color: root.isDarkTheme ? "#666666" : "#cccccc"
            radius: 4
        }

        contentItem: Column {
            id: sortSubMenuColumn

            MenuActionItem {
                width: 180
                text: "Default"
                hoverFillColor: root.menuHoverColor
                selectedFillColor: root.menuSelectedColor
                selected: root.uiStateRef && root.uiStateRef.sortMode === "default"
                defaultTextColor: root.currentTextColor
                onClicked: {
                    if (root.controllerRef) root.controllerRef.set_sort_mode("default")
                    sortSubMenu.close()
                    actionsMenu.close()
                }
            }
            MenuActionItem {
                width: 180
                text: "By Filename"
                hoverFillColor: root.menuHoverColor
                selectedFillColor: root.menuSelectedColor
                selected: root.uiStateRef && root.uiStateRef.sortMode === "filename"
                defaultTextColor: root.currentTextColor
                onClicked: {
                    if (root.controllerRef) root.controllerRef.set_sort_mode("filename")
                    sortSubMenu.close()
                    actionsMenu.close()
                }
            }
            MenuActionItem {
                width: 180
                text: "By Date"
                hoverFillColor: root.menuHoverColor
                selectedFillColor: root.menuSelectedColor
                selected: root.uiStateRef && root.uiStateRef.sortMode === "date"
                defaultTextColor: root.currentTextColor
                onClicked: {
                    if (root.controllerRef) root.controllerRef.set_sort_mode("date")
                    sortSubMenu.close()
                    actionsMenu.close()
                }
            }
            MenuActionItem {
                width: 180
                text: "By Date (reverse)"
                hoverFillColor: root.menuHoverColor
                selectedFillColor: root.menuSelectedColor
                selected: root.uiStateRef && root.uiStateRef.sortMode === "date_reverse"
                defaultTextColor: root.currentTextColor
                onClicked: {
                    if (root.controllerRef) root.controllerRef.set_sort_mode("date_reverse")
                    sortSubMenu.close()
                    actionsMenu.close()
                }
            }
        }
    }

    // "Show Only" submenu: checkboxes for each metadata state stored in the
    // sidecar json. Toggling a checkbox adds/removes that flag from the active
    // view filter (AND logic). A Popup, not a Menu — see sortSubMenu above.
    Popup {
        id: showOnlySubMenu
        parent: Overlay.overlay
        implicitWidth: 180
        padding: 0
        margins: 0  // Stay inside the window
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside

        // Position relative to a source item, mapped into the overlay.
        function popupAt(item, dx, dy) {
            var p = item.mapToItem(Overlay.overlay, dx, dy)
            x = p.x
            y = p.y
            open()
        }

        // Label -> metadata flag name (attributes on EntryMetadata).
        readonly property var flagItems: [
            { label: "Favorites", flag: "favorite" },
            { label: "Batch",     flag: "batch" },
            { label: "Uploaded",  flag: "uploaded" },
            { label: "Uploaded to iNat", flag: "uploaded_inat" },
            { label: "Stacked",   flag: "stacked" },
            { label: "Restacked", flag: "restacked" },
            { label: "Edited",    flag: "edited" },
            { label: "Todo",      flag: "todo" }
        ]

        background: Rectangle {
            implicitWidth: 180
            implicitHeight: showOnlySubMenuColumn.implicitHeight
            color: root.currentBackgroundColor
            border.color: root.isDarkTheme ? "#666666" : "#cccccc"
            radius: 4
        }

        contentItem: Column {
            id: showOnlySubMenuColumn

            Repeater {
                model: showOnlySubMenu.flagItems
                delegate: MenuActionItem {
                    id: showOnlyFlagItem
                    required property var modelData

                    width: 180
                    text: showOnlyFlagItem.modelData.label
                    showCheckbox: true
                    checkboxChecked: root.uiStateRef
                        ? root.uiStateRef.filterFlags.indexOf(showOnlyFlagItem.modelData.flag) >= 0
                        : false
                    hoverFillColor: root.menuHoverColor
                    defaultTextColor: root.currentTextColor
                    // Keep the submenu open so multiple states can be toggled.
                    onClicked: {
                        if (root.uiStateRef) root.uiStateRef.toggleFilterFlag(showOnlyFlagItem.modelData.flag)
                    }
                }
            }
        }
    }

    Menu {
        id: helpMenu
        parent: Overlay.overlay
        implicitWidth: 200

        background: Rectangle {
            implicitWidth: 200
            implicitHeight: helpMenuColumn.implicitHeight
            color: root.currentBackgroundColor
            border.color: root.isDarkTheme ? "#666666" : "#cccccc"
            radius: 4
        }

        contentItem: Column {
            id: helpMenuColumn

            MenuActionItem {
                width: 200
                text: "Key Bindings"
                hoverFillColor: root.menuHoverColor
                defaultTextColor: root.currentTextColor
                onClicked: { root.openDialogSafely(aboutDialog); helpMenu.close() }
            }
            MenuActionItem {
                width: 200
                text: "Take the Tour"
                hoverFillColor: root.menuHoverColor
                defaultTextColor: root.currentTextColor
                onClicked: {
                    if (root.uiStateRef) root.uiStateRef.startTour()
                    helpMenu.close()
                }
            }
            MenuActionItem {
                width: 200
                text: "View Readme"
                hoverFillColor: root.menuHoverColor
                defaultTextColor: root.currentTextColor
                onClicked: { root.openReadmeDialog(); helpMenu.close() }
            }
            MenuActionItem {
                width: 200
                text: "Check for Updates"
                hoverFillColor: root.menuHoverColor
                defaultTextColor: root.currentTextColor
                onClicked: {
                    if (root.controllerRef) root.controllerRef.check_for_updates(true)
                    helpMenu.close()
                }
            }
        }
    }

    property int footerHeight: 60
    property int effectiveFooterHeight: fullScreenLoupe ? 0 : footerHeight

    Shortcut {
        sequence: "F11"
        context: Qt.ApplicationShortcut
        enabled: root.uiStateRef ? !root.uiStateRef.isGridViewActive && !root.uiStateRef.isDialogOpen : false
        onActivated: root.toggleFullScreenLoupe()
    }

    Shortcut {
        sequence: "Escape"
        context: Qt.ApplicationShortcut
        // While picking white balance, Esc cancels the picker first (the
        // controller's key handler); the next Esc leaves full screen.
        enabled: root.fullScreenLoupe
                 && (!root.uiStateRef
                     || (!root.uiStateRef.isCropping && !root.uiStateRef.isDialogOpen
                         && !root.uiStateRef.isWbPicking))
        onActivated: root.exitFullScreenLoupe()
    }

    Shortcut {
        sequence: "Escape"
        context: Qt.ApplicationShortcut
        enabled: root.uiStateRef ? root.uiStateRef.isCropping && !root.uiStateRef.isCropRotating && !root.uiStateRef.isDialogOpen : false
        onActivated: {
            if (root.controllerRef) root.controllerRef.cancel_crop_mode()
        }
    }

    Shortcut {
        sequence: "E"
        context: Qt.WindowShortcut
        enabled: root.uiStateRef ? !root.uiStateRef.isDialogOpen : true
        onActivated: {
            if (!root.uiStateRef) return

            if (root.uiStateRef.isCropping) {
                root.uiStateRef.statusMessage = "Apply or cancel the crop before editing"
                return
            }

            if (root.uiStateRef.isEditorOpen) {
                root.uiStateRef.isEditorOpen = false
            } else {
                root.uiStateRef.isEditorExpanded = false
                root.uiStateRef.isEditorOpen = true
                if (root.controllerRef) {
                    root.controllerRef.open_image_for_editing()
                }
            }
        }
    }

    // Grid View Toggle (T for Thumbnails)
    Shortcut {
        sequence: "T"
        context: Qt.ApplicationShortcut
        enabled: root.uiStateRef ? !root.uiStateRef.isDialogOpen : true
        onActivated: {
            if (root.uiStateRef) root.uiStateRef.toggleGridView()
        }
    }

    Connections {
        target: root.uiStateRef
        function onSettingsDialogRequested() {
            root.openSettingsDialog()
        }
        function onImageEditorUnsavedPromptRequested(message, canSave) {
            imageEditorUnsavedDialog.message = message
            imageEditorUnsavedDialog.canSave = canSave
            imageEditorUnsavedDialog.choice = "cancel"
            root.openDialogSafely(imageEditorUnsavedDialog)
        }
    }

    // Handle View Switching and Prefetch Gating
    Connections {
        target: root.uiStateRef
        function onIsGridViewActiveChanged() {
            if (root.uiStateRef.isGridViewActive && root.fullScreenLoupe) {
                root.exitFullScreenLoupe()
            }

            var gridItem = gridViewLoader.item
            if (!gridItem) return

            if (root.uiStateRef.isGridViewActive) {
                // Switching TO grid:
                // 1. Immediately disable prefetch to block transient top-of-list requests
                //    that happen before the view layout/scroll is restored.
                root.setGridPrefetch(gridItem, false)

                // 2. Re-enable on next event loop tick.
                //    This allows the GridView to restore its currentIndex/contentY position.
                Qt.callLater(function() {
                    var it = gridViewLoader.item
                    if (root.uiStateRef.isGridViewActive && it) {
                        root.setGridPrefetch(it, true)
                    }
                })
            } else {
                // Switching AWAY from grid:
                // Disable immediately to stop background work.
                root.setGridPrefetch(gridItem, false)
            }
        }
    }

    // -------- MAIN VIEW --------
    // StackLayout to switch between loupe and grid view
    StackLayout {
        id: contentArea
        // Startup marker -- see the note on mainWindowSettings: completion
        // callbacks batch, so gaps between these marks are not per-item cost.
        Component.onCompleted: controller.markStartup("contentArea (StackLayout)")
        anchors.top: customTitleBar.visible ? customTitleBar.bottom : parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        currentIndex: root.uiStateRef && root.uiStateRef.isGridViewActive ? 1 : 0

        // Index 0: Loupe View (single image)
        Item {
            id: loupeViewContainer
            Layout.fillWidth: true
            Layout.fillHeight: true

            Loader {
                id: mainViewLoader
                anchors.fill: parent
                source: "Components.qml"
                focus: !root.uiStateRef || !root.uiStateRef.isGridViewActive
                onLoaded: {
                    item.footerHeight = Qt.binding(function() { return root.effectiveFooterHeight })
                    item.isDarkTheme = Qt.binding(function() { return root.isDarkTheme })
                }

                // Key bindings implemented in old Main.qml
                Keys.onPressed: function(event) {
                    if (!root.uiStateRef || !root.controllerRef) {
                        return
                    }

                    // Global Key for saving edited image (Ctrl+S) when editor is open
                    if (event.key === Qt.Key_S && (event.modifiers & Qt.ControlModifier)) {
                        if (root.uiStateRef.isEditorOpen && root.uiStateRef.isCropping) {
                            root.uiStateRef.statusMessage = "Apply or cancel the crop before saving"
                            event.accepted = true
                        } else if (root.uiStateRef.isEditorOpen) {
                            root.controllerRef.save_edited_image()
                            event.accepted = true
                        }
                    }
                }
            }

            // The loupe keeps the previous image on screen while the current
            // one decodes; after a short delay, say so. Fast decodes never
            // show it.
            BusyIndicator {
                id: loupePendingIndicator
                readonly property bool pending: !!root.uiStateRef && root.uiStateRef.isLoupeImagePending
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 12
                width: 28
                height: 28
                z: 10
                running: visible
                visible: pending && loupePendingDelay.elapsed
                onPendingChanged: {
                    loupePendingDelay.elapsed = false
                    if (pending) loupePendingDelay.restart()
                    else loupePendingDelay.stop()
                }

                Timer {
                    id: loupePendingDelay
                    property bool elapsed: false
                    interval: 250
                    onTriggered: elapsed = true
                }
            }
        }

        // Index 1: Grid View (thumbnail browser)
        Item {
            id: gridViewContainer
            Layout.fillWidth: true
            Layout.fillHeight: true

            Loader {
                id: gridViewLoader
                anchors.fill: parent
                source: "ThumbnailGridView.qml"
                active: true  // Keep loaded to preserve state during view toggle
                visible: root.uiStateRef && root.uiStateRef.isGridViewActive
                focus: root.uiStateRef && root.uiStateRef.isGridViewActive

                onLoaded: {
                    // Enable prefetch on startup if grid is active (single owner)
                    var loadedItem = item
                    if (root.uiStateRef && root.uiStateRef.isGridViewActive && loadedItem) {
                        // Delay to match the toggle behavior (allow layout to settle)
                        Qt.callLater(function() {
                            if (gridViewLoader.item === loadedItem && root.uiStateRef.isGridViewActive) {
                                root.setGridPrefetch(loadedItem, true)
                            }
                        })
                    }
                }

                // Bind theme property to loaded item
                Binding {
                    target: gridViewLoader.item
                    property: "isDarkTheme"
                    value: root.isDarkTheme
                    when: gridViewLoader.item
                }
            }
        }
    }

    // -------- UPDATE NOTICE (unobtrusive, sits above the status bar) --------
    // Automatic update checks land here instead of throwing a modal dialog at
    // the user seconds after launch. Manual checks still open the dialog.
    Rectangle {
        id: updateNoticeBanner
        z: 101
        readonly property string pendingVersion: root.uiStateRef ? root.uiStateRef.updateNoticeVersion : ""

        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: footerRect.top
        height: visible ? 36 : 0
        visible: !root.fullScreenLoupe && updateNoticeBanner.pendingVersion !== ""
        color: root.isDarkTheme ? "#1f2c1f" : "#eaf5ea"
        border.color: root.isDarkTheme ? "#3a5a3a" : "#bcd9bc"
        border.width: 1

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 12
            anchors.rightMargin: 8
            spacing: 10

            Label {
                Layout.fillWidth: true
                elide: Text.ElideRight
                color: root.currentTextColor
                font.pixelSize: 13
                text: "FastStack " + updateNoticeBanner.pendingVersion + " is available"
            }

            Button {
                id: updateNoticeDetailsButton
                text: "What's New"
                flat: true
                implicitHeight: 26
                onClicked: {
                    if (root.controllerRef) root.controllerRef.show_pending_update()
                }
                background: Rectangle {
                    color: updateNoticeDetailsButton.pressed ? "#30000000" : "transparent"
                    border.color: root.isDarkTheme ? "#4c7a4c" : "#9cc49c"
                    border.width: 1
                    radius: 4
                }
                contentItem: Text {
                    text: updateNoticeDetailsButton.text
                    color: root.currentTextColor
                    font.pixelSize: 12
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
            }

            Button {
                id: updateNoticeDismissButton
                text: "\u2715"
                flat: true
                implicitWidth: 26
                implicitHeight: 26
                ToolTip.visible: updateNoticeDismissButton.hovered
                ToolTip.delay: 600
                ToolTip.text: "Dismiss until the next check"
                onClicked: {
                    if (root.controllerRef) root.controllerRef.dismiss_pending_update()
                }
                background: Rectangle {
                    color: updateNoticeDismissButton.pressed ? "#30000000" : "transparent"
                    radius: 4
                }
                contentItem: Text {
                    text: updateNoticeDismissButton.text
                    color: root.currentTextColor
                    font.pixelSize: 12
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
            }
        }
    }

    // -------- NEW-USER TOUR --------
    TourCropDemo {
        z: 101
        anchors.top: root.fullScreenLoupe ? parent.top : customTitleBar.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: footerRect.top
        visible: tourCard.showsCropping && !tourCard.gridActive
                 && !root.uiStateRef.isCropping
        leftButton: tourCard.cropButton === "left"
        reservedRight: tourCard.width + 16
    }

    TourCard {
        id: tourCard
        z: 102
        uiStateRef: root.uiStateRef
        isDarkTheme: root.isDarkTheme
        visible: root.uiStateRef ? root.uiStateRef.tourVisible : false
        anchors.right: parent.right
        anchors.bottom: footerRect.top
        anchors.margins: 16
    }

    // -------- STACK VERSION PICKER (Improve Stack) --------
    Rectangle {
        id: stackVersionBar
        property var entries: root.toArray(root.uiStateRef ? root.uiStateRef.stackVersions : null)
        readonly property bool versionShown: entries.length > 1 && !entries[0].active

        z: 101
        anchors.bottom: footerRect.top
        anchors.bottomMargin: 10
        anchors.horizontalCenter: parent.horizontalCenter
        visible: entries.length > 1
                 && root.uiStateRef
                 && !root.uiStateRef.isGridViewActive
                 && !root.uiStateRef.isCropping
        width: stackVersionRow.implicitWidth + 20
        height: 40
        radius: 6
        color: "#e0202020"
        border.color: "#666666"

        component BarButton: Rectangle {
            id: barButton
            property string label: ""
            property bool active: false
            property color fill: "#555555"
            signal clicked()
            width: barButtonText.implicitWidth + 16
            height: 26
            radius: 4
            opacity: enabled ? 1 : 0.4
            color: active ? "white" : (barButtonArea.containsMouse ? Qt.lighter(fill, 1.3) : fill)
            Text {
                id: barButtonText
                anchors.centerIn: parent
                text: barButton.label
                font.pixelSize: 12
                font.bold: true
                color: barButton.active ? "black" : "white"
            }
            MouseArea {
                id: barButtonArea
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: barButton.clicked()
            }
        }

        Row {
            id: stackVersionRow
            anchors.centerIn: parent
            spacing: 6

            Text {
                anchors.verticalCenter: parent.verticalCenter
                text: "Compare (V)"
                color: "#cccccc"
                font.pixelSize: 12
            }
            Repeater {
                model: stackVersionBar.entries
                delegate: BarButton {
                    required property var modelData
                    label: modelData.label
                    active: modelData.active
                    onClicked: if (root.controllerRef) root.controllerRef.show_stack_version(modelData.id)
                }
            }
            Item { width: 8; height: 1 }
            BarButton {
                label: "Keep this (Ctrl+Enter)"
                fill: "#2e7d32"
                enabled: stackVersionBar.versionShown
                onClicked: if (root.controllerRef) root.controllerRef.keep_stack_version()
            }
            BarButton {
                label: "Discard all"
                fill: "#7a3030"
                onClicked: if (root.controllerRef) root.controllerRef.discard_stack_versions()
            }
        }
    }

    // -------- STATUS BAR OVERLAY --------
    Rectangle {
        z: 100
        anchors.bottom: parent.bottom
        id: footerRect
        Component.onCompleted: controller.markStartup("footerRect")
        // Keep footer height fixed so the main image area doesn't change size when
        // stack/batch labels appear or disappear (prevents cache invalidations).
        height: root.effectiveFooterHeight
        implicitHeight: root.effectiveFooterHeight
        anchors.left: parent.left
        anchors.right: parent.right
        color: Qt.rgba(root.currentBackgroundColor.r, root.currentBackgroundColor.g, root.currentBackgroundColor.b, 0.8)
        clip: true
        visible: !root.fullScreenLoupe

        RowLayout {
            id: footerRow
            spacing: 10
            anchors.verticalCenter: parent.verticalCenter
            anchors.left: parent.left
            anchors.right: parent.right

            Label {
                Layout.leftMargin: 10
                text: root.uiStateRef ? `Image: ${root.uiStateRef.currentIndex + 1} / ${root.uiStateRef.imageCount}` : "Image: - / -"
                color: root.currentTextColor
            }
            Label {
                text: (root.uiStateRef && root.uiStateRef.imageCount > 0)
                      ? (root.uiStateRef.currentFilename || "N/A")
                      : "N/A"
                color: root.currentTextColor
            }
            // EXIF brief: ISO, aperture, shutter speed, capture time.
            Label {
                id: exifBriefLabel
                visible: root.uiStateRef
                         && root.uiStateRef.imageCount > 0
                         && root.exifBriefWithoutDistance(root.uiStateRef.exifBrief).length > 0
                text: root.uiStateRef ? root.exifBriefWithoutDistance(root.uiStateRef.exifBrief) : ""
                color: root.currentTextColor
            }
            // GPS distance from the previous image, in meters. Shown as its own
            // label so a tooltip can explain it on hover.
            Label {
                id: exifDistanceLabel
                property string distanceText: root.uiStateRef ? root.exifBriefDistance(root.uiStateRef.exifBrief) : ""
                visible: root.uiStateRef
                         && root.uiStateRef.imageCount > 0
                         && exifDistanceLabel.distanceText.length > 0
                text: exifBriefLabel.visible
                      ? ("| " + exifDistanceLabel.distanceText)
                      : exifDistanceLabel.distanceText
                color: root.currentTextColor

                ToolTip.visible: exifDistanceMouse.containsMouse && exifDistanceLabel.visible
                ToolTip.text: "Distance in meters between this image and the previous one (calculated from GPS EXIF data)"
                ToolTip.delay: 500

                MouseArea {
                    id: exifDistanceMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    acceptedButtons: Qt.NoButton
                }
            }
            Label {
                id: directoryPathLabel
                visible: root.uiStateRef && root.uiStateRef.currentDirectory !== ""
                text: root.uiStateRef ? root.uiStateRef.currentDirectory : ""
                color: root.isDarkTheme ? "#888888" : "#777777"
                font.pixelSize: 11
                elide: Text.ElideMiddle
                Layout.maximumWidth: 300

                ToolTip.visible: directoryPathMouse.containsMouse && text !== ""
                ToolTip.text: root.uiStateRef ? root.uiStateRef.currentDirectory : ""
                ToolTip.delay: 500

                MouseArea {
                    id: directoryPathMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    acceptedButtons: Qt.NoButton
                }
            }
            Item { Layout.fillWidth: true }
            Label {
                text: root.uiStateRef ? ` Stacked: ${root.uiStateRef.stackedDate}` : ""
                color: "lightgreen"
                visible: root.uiStateRef ? (root.uiStateRef.imageCount > 0 && root.uiStateRef.isStacked) : false
            }
            Label {
                // "Uploaded": dragged out or marked with U, so probably uploaded.
                text: !root.uiStateRef ? ""
                      : root.uiStateRef.isUploadedInat ? ` Uploaded to iNat on ${root.uiStateRef.uploadedInatDate}`
                      : ` Uploaded on ${root.uiStateRef.uploadedDate}`
                color: "lightgreen"
                visible: root.uiStateRef ? (root.uiStateRef.imageCount > 0 && root.uiStateRef.isUploaded) : false
            }
            Label {
                text: root.uiStateRef ? (root.uiStateRef.todoDate ? ` Todo since ${root.uiStateRef.todoDate}` : " Todo") : ""
                color: "#64B5F6"
                visible: root.uiStateRef ? (root.uiStateRef.imageCount > 0 && root.uiStateRef.isTodo) : false
            }
            Label {
                text: root.uiStateRef ? ` Edited on ${root.uiStateRef.editedDate}` : ""
                color: "lightgreen"
                visible: root.uiStateRef ? (root.uiStateRef.imageCount > 0 && root.uiStateRef.isEdited) : false
            }
            Label {
                text: root.uiStateRef ? ` Restacked on ${root.uiStateRef.restackedDate}` : ""
                color: "cyan"
                visible: root.uiStateRef ? (root.uiStateRef.imageCount > 0 && root.uiStateRef.isRestacked) : false
            }
            Label {
                text: " Favorite"
                color: "gold"
                visible: root.uiStateRef ? (root.uiStateRef.imageCount > 0 && root.uiStateRef.isFavorite) : false
            }
            Label {
                text: root.uiStateRef ? ` Filter: "${root.uiStateRef.filterString}"` : ""
                color: "yellow"
                font.bold: true
                visible: root.uiStateRef ? (root.uiStateRef.filterString !== "") : false
            }
            Rectangle {
                visible: root.uiStateRef ? root.uiStateRef.isPreloading : false
                Layout.preferredWidth: 200
                Layout.preferredHeight: 10
                color: "gray"
                border.color: "red"
                border.width: 1

                Rectangle {
                    color: "lightblue"
                    width: parent.width * (root.uiStateRef ? root.uiStateRef.preloadProgress / 100 : 0)
                    height: parent.height
                }
            }
            Rectangle {
                color: (root.uiStateRef && root.uiStateRef.imageCount > 0 && root.uiStateRef.stackInfoText) ? "orange" : "transparent"
                radius: 3
                implicitWidth: stackInfoLabel.implicitWidth + 10
                implicitHeight: stackInfoLabel.implicitHeight + 5
                visible: root.uiStateRef ? (root.uiStateRef.imageCount > 0 && root.uiStateRef.stackInfoText) : false

                Label {
                    id: stackInfoLabel
                    anchors.centerIn: parent
                    text: root.uiStateRef ? `Stack: ${root.uiStateRef.stackInfoText}` : ""
                    color: "black"
                    font.bold: true
                    font.pixelSize: 16
                }
            }
            Rectangle {
                color: (root.uiStateRef && root.uiStateRef.imageCount > 0 && root.uiStateRef.batchInfoText) ? "#4fb360" : "transparent"
                radius: 3
                implicitWidth: batchInfoLabel.implicitWidth + 10
                implicitHeight: batchInfoLabel.implicitHeight + 5
                visible: root.uiStateRef ? (root.uiStateRef.imageCount > 0 && root.uiStateRef.batchInfoText) : false

                Label {
                    id: batchInfoLabel
                    anchors.centerIn: parent
                    text: root.uiStateRef ? `Batch: ${root.uiStateRef.batchInfoText}` : ""
                    color: "white"
                    font.bold: true
                    font.pixelSize: 16
                }
            }
            // Variant badges (loupe view only, when multiple variants exist)
            Row {
                id: variantBadgeRow
                property var badgeItems: root.toArray(root.uiStateRef ? root.uiStateRef.variantBadges : null)

                spacing: 4
                visible: root.uiStateRef
                         && !root.uiStateRef.isGridViewActive
                         && variantBadgeRow.badgeItems.length > 1

                Repeater {
                    model: variantBadgeRow.badgeItems

                    delegate: Rectangle {
                        id: variantBadge
                        required property var modelData

                        width: badgeLabel.implicitWidth + 12
                        height: 22
                        radius: 3
                        color: modelData.active ? "white" : "#555"
                        border.color: modelData.active ? "#333" : "transparent"
                        border.width: modelData.active ? 1 : 0

                        Text {
                            id: badgeLabel
                            anchors.centerIn: parent
                            text: variantBadge.modelData.label
                            font.pixelSize: 11
                            font.bold: true
                            color: variantBadge.modelData.active ? "black" : "white"
                        }

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.uiStateRef) root.uiStateRef.setVariantOverride(variantBadge.modelData.path)
                            }
                        }
                    }
                }

                Label {
                    text: root.uiStateRef ? root.uiStateRef.variantSaveHint : ""
                    color: root.isDarkTheme ? "#aaa" : "#666"
                    font.pixelSize: 11
                    font.italic: true
                    visible: text !== ""
                    anchors.verticalCenter: parent.verticalCenter
                }
            }

            Rectangle {
                Layout.fillWidth: true
                color: "transparent"
            }

            Label {
                text: root.uiStateRef ? root.uiStateRef.cacheStats : ""
                color: "#00FFFF" // Cyan
                font.family: "Monospace"
                visible: root.uiStateRef ? root.uiStateRef.debugCache : false
                Layout.rightMargin: 10
            }

            Label {
                text: "Automatic folder monitoring unavailable — use Refresh"
                color: "#FFD54F"
                font.pixelSize: 12
                font.bold: true
                visible: root.uiStateRef
                         ? !root.uiStateRef.automaticMonitoringAvailable
                         : false
                Layout.rightMargin: 10
            }


            // Saturation slider (only visible in saturation mode)
            Row {
                visible: root.uiStateRef && root.uiStateRef.colorMode === "saturation"
                spacing: 5
                Layout.rightMargin: 10

                Label {
                    text: "Saturation:"
                    color: root.currentTextColor
                    anchors.verticalCenter: parent.verticalCenter
                }

                Slider {
                    id: saturationSlider
                    from: 0.0
                    to: 1.0
                    value: root.uiStateRef ? root.uiStateRef.saturationFactor : 1.0
                    stepSize: 0.01
                    width: 150

                    onMoved: {
                        if (root.controllerRef) root.controllerRef.set_saturation_factor(value)
                    }
                }

                Label {
                    text: Math.round(saturationSlider.value * 100) + "%"
                    color: root.currentTextColor
                    anchors.verticalCenter: parent.verticalCenter
                    Layout.preferredWidth: 40
                }
            }

            // Improve Stack progress, with a button to stop it.
            Row {
                visible: root.uiStateRef ? root.uiStateRef.stackVersionsStatus !== "" : false
                spacing: 6
                Layout.rightMargin: 10

                Label {
                    text: root.uiStateRef ? root.uiStateRef.stackVersionsStatus : ""
                    color: "#4FC3F7"
                    font.pixelSize: 12
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: "✕"
                    color: root.currentTextColor
                    font.pixelSize: 14
                    anchors.verticalCenter: parent.verticalCenter
                    MouseArea {
                        id: stopImproveArea
                        anchors.fill: parent
                        anchors.margins: -5
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.controllerRef) root.controllerRef.cancel_improve_stacks()
                    }
                    ToolTip.visible: stopImproveArea.containsMouse
                    ToolTip.text: "Stop improving stacks"
                }
            }

            // Shift+Enter's stacking, with a button to stop it.
            Row {
                visible: root.uiStateRef ? root.uiStateRef.quickStackStatus !== "" : false
                spacing: 6
                Layout.rightMargin: 10

                Label {
                    text: root.uiStateRef ? root.uiStateRef.quickStackStatus : ""
                    color: "#4FC3F7"
                    font.pixelSize: 12
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: "✕"
                    color: root.currentTextColor
                    font.pixelSize: 14
                    anchors.verticalCenter: parent.verticalCenter
                    MouseArea {
                        id: stopQuickStackArea
                        anchors.fill: parent
                        anchors.margins: -5
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.controllerRef) root.controllerRef.cancel_quick_stacks()
                    }
                    ToolTip.visible: stopQuickStackArea.containsMouse
                    ToolTip.text: "Stop stacking"
                }
            }

            Label {
                id: statusMessageLabel
                text: root.uiStateRef ? root.uiStateRef.statusMessage : ""
                color: (root.uiStateRef && root.uiStateRef.isSaving)
                    ? "#4CAF50"
                    : ((root.uiStateRef && root.uiStateRef.statusMessageColor !== "")
                        ? root.uiStateRef.statusMessageColor
                        : root.currentTextColor)
                font.bold: (root.uiStateRef && root.uiStateRef.isSaving) ? true : false
                font.pixelSize: (root.uiStateRef && root.uiStateRef.isSaving) ? 14 : 12
                visible: root.uiStateRef ? (root.uiStateRef.statusMessage !== "") : false
                Layout.rightMargin: 10
                // Shrink with "…" instead of running off the window; hover
                // shows the whole message.
                // Rounded up: a layout width a fraction short of the text
                // would elide even a short message.
                Layout.fillWidth: true
                Layout.preferredWidth: Math.ceil(implicitWidth) + 1
                Layout.maximumWidth: Math.ceil(implicitWidth) + 1
                Layout.minimumWidth: Math.min(Math.ceil(implicitWidth) + 1, 200)
                elide: Text.ElideRight

                MouseArea {
                    id: statusMessageHover
                    anchors.fill: parent
                    hoverEnabled: true
                    acceptedButtons: Qt.NoButton
                }
                ToolTip.visible: statusMessageLabel.truncated && statusMessageHover.containsMouse
                ToolTip.text: statusMessageLabel.text
                ToolTip.delay: 300
            }

            // W (RAW white balance) progress meter.
            RawAwbMeter {
                info: root.uiStateRef ? root.uiStateRef.rawAwbProgress : ({ active: false })
                Layout.preferredWidth: implicitWidth
                Layout.preferredHeight: implicitHeight
                Layout.rightMargin: 10
                Layout.alignment: Qt.AlignVCenter
            }

            // Grid view controls (visible when in grid view) - right side
            Row {
                visible: root.uiStateRef && root.uiStateRef.isGridViewActive
                spacing: 10
                Layout.rightMargin: 15

                // Selection info (uses efficient count property, not full list)
                Label {
                    property int selCount: root.uiStateRef ? root.uiStateRef.gridSelectedCount : 0
                    text: selCount > 0 ? selCount + " selected" : ""
                    color: "#4CAF50"
                    font.bold: true
                    visible: selCount > 0
                    anchors.verticalCenter: parent.verticalCenter
                }

                // Clear selection button
                Rectangle {
                    visible: root.uiStateRef ? root.uiStateRef.gridSelectedCount > 0 : false
                    width: clearLabel.implicitWidth + 16
                    height: 26
                    radius: 4
                    color: clearMouseArea.containsMouse ? "#d32f2f" : "#c62828"
                    anchors.verticalCenter: parent.verticalCenter

                    Label {
                        id: clearLabel
                        anchors.centerIn: parent
                        text: "Clear Selection"
                        color: "white"
                        font.pixelSize: 12
                    }

                    MouseArea {
                        id: clearMouseArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: { if (root.uiStateRef) root.uiStateRef.gridClearSelection() }
                    }
                }

                // Back button (only shown when there's history)
                Rectangle {
                    visible: root.uiStateRef && root.uiStateRef.gridCanGoBack
                    width: backLabel.implicitWidth + 16
                    height: 26
                    radius: 4
                    color: backMouseArea.containsMouse ? "#616161" : "#424242"
                    anchors.verticalCenter: parent.verticalCenter

                    Label {
                        id: backLabel
                        anchors.centerIn: parent
                        text: "← Back"
                        color: "white"
                        font.pixelSize: 12
                    }

                    MouseArea {
                        id: backMouseArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: { if (root.uiStateRef) root.uiStateRef.gridGoBack() }
                    }
                }

                // Refresh button
                Rectangle {
                    width: refreshLabel.implicitWidth + 16
                    height: 26
                    radius: 4
                    color: refreshMouseArea.containsMouse ? "#1976D2" : "#1565C0"
                    anchors.verticalCenter: parent.verticalCenter

                    Label {
                        id: refreshLabel
                        anchors.centerIn: parent
                        text: "Refresh"
                        color: "white"
                        font.pixelSize: 12
                    }

                    MouseArea {
                        id: refreshMouseArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: { if (root.uiStateRef) root.uiStateRef.gridRefresh() }
                    }
                }

                // Single Image View button
                Rectangle {
                    width: singleViewLabel.implicitWidth + 16
                    height: 26
                    radius: 4
                    color: singleViewMouseArea.containsMouse ? "#388E3C" : "#2E7D32"
                    anchors.verticalCenter: parent.verticalCenter

                    Label {
                        id: singleViewLabel
                        anchors.centerIn: parent
                        text: "Single View"
                        color: "white"
                        font.pixelSize: 12
                    }

                    MouseArea {
                        id: singleViewMouseArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: { if (root.uiStateRef) root.uiStateRef.toggleGridView() }
                    }
                }
            }
        }
    }

    // -------- DIALOGS --------

    // Old, more robust About dialog
    Dialog {
        id: aboutDialog
        Component.onCompleted: controller.markStartup("aboutDialog")
        Component.onDestruction: if (root.controllerRef) root.controllerRef.dialog_closed("qml-about")
        title: "Key Bindings"
        standardButtons: Dialog.Ok
        modal: true
        closePolicy: Popup.CloseOnEscape
        focus: true
        width: 1000
        height: 750

        // Dialogs register in aboutToShow, not opened: opened() fires only
        // once the enter transition has finished, and until a dialog is
        // registered the keys typed in that gap ran as global shortcuts.
        onAboutToShow: if (root.controllerRef) root.controllerRef.dialog_opened("qml-about")
        onClosed: if (root.controllerRef) root.controllerRef.dialog_closed("qml-about")

        background: Rectangle {
            color: root.currentBackgroundColor
        }

        contentItem: ScrollView {
            clip: true
            
            Row {
                spacing: 20
                
                // Column 1
                Text {
                    width: 450
                    text: "<b>FastStack " + (root.uiStateRef ? root.uiStateRef.get_current_version() : "") + "</b><br>" +
                          "<b>Keyboard and Mouse Commands</b><br><br>" +
                          "<b>Navigation:</b><br>" +
                          "&nbsp;&nbsp;Right Arrow: Next Image<br>" +
                          "&nbsp;&nbsp;Left Arrow: Previous Image<br>" +
                          "&nbsp;&nbsp;Shift+Left / Right: Jump 10 images (hold to scroll quickly)<br>" +
                          "&nbsp;&nbsp;G: Jump to Image Number<br>" +
                          "&nbsp;&nbsp;Alt+U: Jump to Last Uploaded<br>" +
                          "&nbsp;&nbsp;I: Show EXIF Data<br>" +
                          "&nbsp;&nbsp;T: Toggle Thumbnail Grid / Single Image View<br>" +
                          "&nbsp;&nbsp;F11: Toggle Fullscreen (Loupe View)<br><br>" +
                          "<b>Thumbnail Grid View:</b><br>" +
                          "&nbsp;&nbsp;Arrow Keys: Navigate between images<br>" +
                          "&nbsp;&nbsp;Enter: Open current image in single view<br>" +
                          "&nbsp;&nbsp;Space: Toggle selection on current image<br>" +
                          "&nbsp;&nbsp;Click: Open image in single view<br>" +
                          "&nbsp;&nbsp;Right-click / Ctrl+Click: Toggle selection<br>" +
                          "&nbsp;&nbsp;Right-click empty folder: Delete empty folder<br>" +
                          "&nbsp;&nbsp;Shift+Click: Select range<br>" +
                          "&nbsp;&nbsp;B: Add selected images to batch<br>" +
                          "&nbsp;&nbsp;Delete/Backspace: Delete selected or cursor image<br>" +
                          "&nbsp;&nbsp;Esc: Clear selection or switch to single view<br><br>" +
                          "<b>Viewing:</b><br>" +
                          "&nbsp;&nbsp;Mouse Wheel: Zoom in/out<br>" +
                          "&nbsp;&nbsp;Left-click + Drag: Pan image<br>" +
                          "&nbsp;&nbsp;Hold Space: Show original with current crop<br>" +
                          "&nbsp;&nbsp;Ctrl+0: Reset zoom and pan to fit window<br>" +
                          "&nbsp;&nbsp;Ctrl+1/2/3/4: Zoom to 100%/200%/300%/400%<br><br>" +
                          "<b>Stacking:</b><br>" +
                          "&nbsp;&nbsp;[: Mark stack start<br>" +
                          "&nbsp;&nbsp;]: Mark stack end<br>" +
                          "&nbsp;&nbsp;C: Clear all stacks<br>" +
                          "&nbsp;&nbsp;S: Toggle current image in/out of stack<br>" +
                          "&nbsp;&nbsp;V / Shift+V: Compare the versions made by Actions > Improve Stack<br>" +
                          "&nbsp;&nbsp;Ctrl+Enter: Keep the version shown<br>" +
                          "&nbsp;&nbsp;X: Remove current image from batch/stack"
                    padding: 10
                    wrapMode: Text.WordWrap
                    color: root.currentTextColor
                }

                // Column 2
                Text {
                    width: 450
                    text: "<br><br>" + // Spacer to align with first section under title
                          "<b>Batch Selection (for drag-and-drop):</b><br>" +
                          "&nbsp;&nbsp;{: Begin new batch<br>" +
                          "&nbsp;&nbsp;B: Toggle current image in/out of batch<br>" +
                          "&nbsp;&nbsp;}: End current batch<br>" +
                          "&nbsp;&nbsp;Actions > Clear Batches: Clear all batches<br><br>" +
                          "<b>Flag Toggles:</b><br>" +
                          "&nbsp;&nbsp;D: Toggle todo flag<br>" +
                          "&nbsp;&nbsp;F: Toggle favorite flag<br>" +
                          "&nbsp;&nbsp;U: Toggle uploaded flag (uploads to iNaturalist from FastStack are marked by themselves)<br>" +
                          "&nbsp;&nbsp;Ctrl+E: Toggle edited flag<br>" +
                          "&nbsp;&nbsp;Ctrl+S: Toggle stacked flag<br><br>" +
                          "<b>File Management:</b><br>" +
                          "&nbsp;&nbsp;Delete/Backspace: Move current image to recycle bin<br>" +
                          "&nbsp;&nbsp;Ctrl+Z: Undo (discards unsaved live edits first, then the last saved action or clear)<br><br>" +
                          "<b>Image Editing:</b><br>" +
                          "&nbsp;&nbsp;E: Toggle Image Editor<br>" +
                          "&nbsp;&nbsp;Ctrl+S (in editor): Save current live edits<br>" +
                          "<b>&nbsp;&nbsp;Compact Editor (when focused):</b><br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;Left / Right: Previous / Next image<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;Up / Down: Raise / lower the highlighted slider<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;Click a slider label: Highlight it for Up/Down<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;S: Save&nbsp;&nbsp;E / Esc: Close&nbsp;&nbsp;O: Crop<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;B, F, D, I, etc. work as in the main view<br>" +
                          "&nbsp;&nbsp;A: Quick auto white balance (live)<br>" +
                          "&nbsp;&nbsp;W: Redo the JPG from its RAW with RawTherapee auto white balance and highlight recovery (for flash shots; Ctrl+Z restores). On a photo the color chart was applied to, W uses the chart<br>" +
                          "&nbsp;&nbsp;l: Quick auto levels + vibrance (live)<br>" +
                          "&nbsp;&nbsp;L: Quick auto white balance + auto levels + vibrance (live)<br>" +
                          "&nbsp;&nbsp;-: Darken current auto-adjust highlights/whites (live)<br>" +
                          "&nbsp;&nbsp;_: Raise current auto-adjust whites (live)<br>" +
                          "&nbsp;&nbsp;+: Raise current auto-adjust shadows/blacks (live)<br>" +
                          "&nbsp;&nbsp;=: Deepen current auto-adjust shadows/background (live)<br>" +
                          "&nbsp;&nbsp;Shift+D: Dodge &amp; burn brush (in the compact editor)<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;Sliders set the brush recipe; left-drag paints, right/Alt-drag erases<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;Strokes fill to one coat; with Build up on, each stroke adds another<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;[ / ]: Brush size&nbsp;&nbsp;Space+drag: Pan&nbsp;&nbsp;Ctrl+Z: Undo stroke<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;M: Toggle mask overlay&nbsp;&nbsp;Hold Ctrl: Show overlay&nbsp;&nbsp;Esc: Leave brush<br>" +
                          "&nbsp;&nbsp;Pick (compact editor, COLOR): Click a white or grey spot to set white balance<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;[ / ]: Spot size&nbsp;&nbsp;Space+drag: Pan&nbsp;&nbsp;Esc or right-click: Cancel<br>" +
                          "&nbsp;&nbsp;Chart (compact editor, COLOR): Find the ColorChecker in the photo and set white balance from it<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;Actions menu: apply it to the batch, or rebuild the batch from RAW<br>" +
                          "&nbsp;&nbsp;O (or right-click): Toggle crop mode<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;Aspect Ratio panel: pick a ratio, toggle the grid, or Rotate<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;Enter: Apply crop to live session<br>" +
                          "&nbsp;&nbsp;&nbsp;&nbsp;Esc: Cancel crop<br><br>" +
                          "<b>Other Actions:</b><br>" +
                          "&nbsp;&nbsp;Enter: Launch Focus Stacker<br>" +
                          "&nbsp;&nbsp;Shift+Enter: Stack in the background with OpenFocus, then open the result in the image editor<br>" +
                          "&nbsp;&nbsp;P: Edit in image editor (Photoshop/GIMP)<br>" +
                          "&nbsp;&nbsp;R: Open the paired RAW in RawTherapee<br>" +
                          "&nbsp;&nbsp;H: Toggle histogram window<br>" +
                          "&nbsp;&nbsp;Ctrl+C: Copy image path to clipboard<br>" +
                          "&nbsp;&nbsp;Ctrl+Shift+C: Copy the image itself, to paste into other programs<br>" +
                          "&nbsp;&nbsp;Esc: Close dialog/editor, switch to grid view, or exit fullscreen"
                    padding: 10
                    wrapMode: Text.WordWrap
                    color: root.currentTextColor
                }
            }
        }
    }

    Dialog {
        id: readmeDialog
        Component.onCompleted: controller.markStartup("readmeDialog")
        Component.onDestruction: if (root.controllerRef) root.controllerRef.dialog_closed("qml-readme")
        title: "FastStack Readme"
        standardButtons: Dialog.Ok
        modal: true
        closePolicy: Popup.CloseOnEscape
        focus: true
        width: Math.min(900, root.width - 100)
        height: Math.min(820, root.height - 100)

        property string readmeText: ""

        onAboutToShow: if (root.controllerRef) root.controllerRef.dialog_opened("qml-readme")
        onClosed: if (root.controllerRef) root.controllerRef.dialog_closed("qml-readme")

        background: Rectangle {
            color: root.currentBackgroundColor
            border.color: root.isDarkTheme ? "#444444" : "#cccccc"
            radius: 4
        }

        contentItem: ScrollView {
            id: readmeScroll
            clip: true
            ScrollBar.vertical.policy: ScrollBar.AlwaysOn
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

            TextEdit {
                width: readmeScroll.availableWidth
                text: readmeDialog.readmeText
                textFormat: TextEdit.MarkdownText
                wrapMode: TextEdit.WordWrap
                readOnly: true
                selectByMouse: true
                persistentSelection: true
                padding: 16
                color: root.currentTextColor
                font.family: "Segoe UI Variable"
                font.pixelSize: 14
                onLinkActivated: function(link) { Qt.openUrlExternally(link) }
            }
        }
    }

    Dialog {
        id: showStacksDialog
        Component.onCompleted: controller.markStartup("showStacksDialog")
        Component.onDestruction: if (root.controllerRef) root.controllerRef.dialog_closed("qml-stack-info")
        title: "Stack Information"
        standardButtons: Dialog.Ok
        modal: true
        closePolicy: Popup.CloseOnEscape
        focus: true
        width: 400
        height: 300

        onAboutToShow: if (root.controllerRef) root.controllerRef.dialog_opened("qml-stack-info")
        onClosed: if (root.controllerRef) root.controllerRef.dialog_closed("qml-stack-info")

        background: Rectangle {
            color: root.currentBackgroundColor
        }

        contentItem: Text {
            text: (root.uiStateRef && root.uiStateRef.stackSummary) ? root.uiStateRef.stackSummary : "No stacks defined."
            padding: 10
            wrapMode: Text.WordWrap
            color: root.currentTextColor
        }
    }

    Loader {
        id: settingsDialogLoader
        property bool loadedOnce: false
        property bool openWhenLoaded: false
        active: loadedOnce
        source: "SettingsDialog.qml"
        onLoaded: {
            if (openWhenLoaded) {
                root.openDialogSafely(item)
                openWhenLoaded = false
            }
        }
    }

    // Actions -> iNaturalist upload. Loaded on first use; the controller
    // collects the batch (or the current image) before the window opens.
    Loader {
        id: inatUploadLoader
        property bool loadedOnce: false
        property bool openWhenLoaded: false
        active: loadedOnce
        source: "INatUploadDialog.qml"
        onLoaded: {
            if (openWhenLoaded) {
                item.show()
                item.raise()
                openWhenLoaded = false
            }
        }
    }

    function openINatUploadDialog() {
        if (!root.controllerRef || !root.controllerRef.open_inat_upload())
            return
        inatUploadLoader.openWhenLoaded = true
        inatUploadLoader.loadedOnce = true
        if (inatUploadLoader.item && inatUploadLoader.openWhenLoaded) {
            inatUploadLoader.item.show()
            inatUploadLoader.item.raise()
            inatUploadLoader.openWhenLoaded = false
        }
    }

    FilterDialog {
        id: filterDialog
        backgroundColor: root.currentBackgroundColor
        textColor: root.currentTextColor
        onAccepted: {
            if (root.uiStateRef) root.uiStateRef.applyFilter(filterString, filterFlags)
        }
    }

    JumpToImageDialog {
        id: jumpToImageDialog
        backgroundColor: root.currentBackgroundColor
        textColor: root.currentTextColor
        maxImageCount: root.uiStateRef ? root.uiStateRef.imageCount : 0
        controllerRef: root.controllerRef
    }

    DeleteBatchDialog {
        id: deleteBatchDialog
        backgroundColor: root.currentBackgroundColor
        textColor: root.currentTextColor
    }

    HistogramWindow {
        id: histogramWindow
        histogramModeOwner: root
        windowBackgroundColor: root.currentBackgroundColor
        primaryTextColor: root.currentTextColor
        gridLineColor: root.isDarkTheme ? "#454545" : "#dcdcdc"
    }

    Loader {
        id: compactEditorLoader
        property bool loadedOnce: false
        active: loadedOnce || (root.uiStateRef
                               && root.uiStateRef.isEditorOpen
                               && !root.uiStateRef.isEditorExpanded)
        source: "CompactEditorWindow.qml"
        onLoaded: Qt.callLater(function() { compactEditorLoader.loadedOnce = true })
    }

    Connections {
        target: compactEditorLoader.item
        function onVisibleChanged() {
            if (!compactEditorLoader.item["visible"]) {
                mainViewLoader.forceActiveFocus()
            }
        }
    }

    Loader {
        id: imageEditorLoader
        property bool loadedOnce: false
        active: loadedOnce || (root.uiStateRef
                               && root.uiStateRef.isEditorOpen
                               && root.uiStateRef.isEditorExpanded)
        source: "ImageEditorDialog.qml"
        onLoaded: {
            item.backgroundColor = Qt.binding(function() { return root.currentBackgroundColor })
            item.textColor = Qt.binding(function() { return root.currentTextColor })
            item.histogramModeOwner = root
            Qt.callLater(function() { imageEditorLoader.loadedOnce = true })
        }
    }

    Connections {
        target: imageEditorLoader.item
        function onVisibleChanged() {
            if (!imageEditorLoader.item["visible"]) {
                mainViewLoader.forceActiveFocus()
            }
        }
    }

    function show_jump_to_image_dialog() {
        root.openDialogSafely(jumpToImageDialog)
    }

    function show_delete_batch_dialog(count) {
        deleteBatchDialog.batchCount = count
        root.openDialogSafely(deleteBatchDialog)
    }

    ExifDialog {
        id: exifDialog
        backgroundColor: root.currentBackgroundColor
        textColor: root.currentTextColor
    }

    ColorInfoDialog {
        id: colorInfoDialog
        backgroundColor: root.currentBackgroundColor
        textColor: root.currentTextColor
    }

    BatchProgressDialog {
        id: batchProgressDialog
        backgroundColor: root.currentBackgroundColor
        textColor: root.currentTextColor
    }

    Dialog {
        id: updateDialog
        title: "Update Available"
        modal: true
        standardButtons: Dialog.NoButton
        closePolicy: Popup.CloseOnEscape
        width: Math.min(640, parent ? parent.width * 0.9 : 640)
        height: Math.min(520, parent ? parent.height * 0.86 : 520)
        x: parent ? (parent.width - width) / 2 : 0
        y: parent ? (parent.height - height) / 2 : 0
        padding: 18

        property var updateInfo: ({})
        readonly property string latestVersion: updateInfo && updateInfo.latestVersion ? updateInfo.latestVersion : ""
        readonly property string currentVersion: updateInfo && updateInfo.currentVersion ? updateInfo.currentVersion : ""
        readonly property string releaseUrl: updateInfo && updateInfo.releaseUrl ? updateInfo.releaseUrl : ""
        // What is new since the installed version (Markdown); the start of the
        // release page's text when that could not be fetched.
        readonly property string highlights: updateInfo && updateInfo.highlights ? updateInfo.highlights : ""
        readonly property string releaseSummary: updateInfo && updateInfo.summary ? updateInfo.summary : "Open the release page for details."
        readonly property string tagName: updateInfo && updateInfo.tagName ? updateInfo.tagName : ""

        onAboutToShow: {
            if (root.controllerRef) root.controllerRef.dialog_opened("qml-update")
        }
        onClosed: {
            if (root.controllerRef) root.controllerRef.dialog_closed("qml-update")
        }
        Component.onDestruction: if (root.controllerRef) root.controllerRef.dialog_closed("qml-update")

        background: Rectangle {
            color: root.isDarkTheme ? "#1e1e1e" : "#fdfdfd"
            border.color: root.isDarkTheme ? "#444444" : "#dddddd"
            border.width: 1
            radius: 8
        }

        contentItem: ColumnLayout {
            spacing: 14

            Label {
                Layout.fillWidth: true
                text: "FastStack " + updateDialog.latestVersion + " is available"
                color: root.currentTextColor
                font.pixelSize: 20
                font.bold: true
                wrapMode: Text.WordWrap
            }

            Label {
                Layout.fillWidth: true
                text: "You have " + updateDialog.currentVersion + (updateDialog.highlights !== "" ? ". New since then:" : ".")
                color: root.isDarkTheme ? "#bbbbbb" : "#555555"
                font.pixelSize: 13
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                color: root.isDarkTheme ? "#151515" : "#f4f4f4"
                border.color: root.isDarkTheme ? "#333333" : "#dddddd"
                border.width: 1
                radius: 6

                ScrollView {
                    anchors.fill: parent
                    anchors.margins: 10
                    clip: true

                    TextArea {
                        textFormat: updateDialog.highlights !== "" ? TextEdit.MarkdownText : TextEdit.PlainText
                        text: updateDialog.highlights !== "" ? updateDialog.highlights : updateDialog.releaseSummary
                        color: root.currentTextColor
                        readOnly: true
                        selectByMouse: true
                        wrapMode: Text.WordWrap
                        font.pixelSize: 13
                        background: Rectangle { color: "transparent" }
                    }
                }
            }

            Label {
                Layout.fillWidth: true
                text: "Open Release shows the download page. FastStack does not install updates by itself."
                color: root.isDarkTheme ? "#bbbbbb" : "#555555"
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                Button {
                    text: "Skip This Version"
                    leftPadding: 12
                    rightPadding: 12
                    onClicked: {
                        if (root.controllerRef) root.controllerRef.skip_update_version(updateDialog.latestVersion)
                        updateDialog.close()
                    }
                }

                Item { Layout.fillWidth: true }

                Button {
                    text: "Remind Me Later"
                    leftPadding: 12
                    rightPadding: 12
                    onClicked: updateDialog.close()
                }

                Button {
                    text: "Full Changelog"
                    leftPadding: 12
                    rightPadding: 12
                    onClicked: {
                        if (root.controllerRef) root.controllerRef.open_update_changelog(updateDialog.tagName)
                    }
                }

                Button {
                    text: "Open Release"
                    highlighted: true
                    // The release URL is dropped when it fails the GitHub
                    // release allowlist, so there may be nothing to open.
                    enabled: updateDialog.releaseUrl !== ""
                    leftPadding: 12
                    rightPadding: 12
                    onClicked: {
                        if (root.controllerRef) root.controllerRef.open_update_release(updateDialog.releaseUrl)
                        updateDialog.close()
                    }
                }
            }
        }
    }

    // Debug Cache Indicator (Yellow Square)
    Rectangle {
        id: debugIndicator
        width: 30
        height: 30
        color: "yellow"
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: 20
        z: 9999 // Ensure it is on top of everything, including footer
        visible: root.uiStateRef ? (root.uiStateRef.debugCache && root.uiStateRef.isDecoding) : false
        
        Text {
            anchors.centerIn: parent
            text: "D"
            font.bold: true
            color: "black"
        }
    }

    Dialog {
        id: unsavedCloseDialog
        title: "Edits Not Saved"
        modal: true
        x: (parent.width - width) / 2
        y: (parent.height - height) / 2
        width: Math.min(420, parent.width * 0.9)
        standardButtons: Dialog.Yes | Dialog.No

        onAboutToShow: if (root.controllerRef) root.controllerRef.dialog_opened("qml-unsaved-close")
        onClosed: if (root.controllerRef) root.controllerRef.dialog_closed("qml-unsaved-close")
        Component.onDestruction: if (root.controllerRef) root.controllerRef.dialog_closed("qml-unsaved-close")

        // A layout, not a bare Label with width: parent.width. The Dialog
        // sizes itself from its content, so a wrapped Label sized from the
        // Dialog is a binding loop on implicitHeight (Qt logs it, and picks
        // the height from whichever pass ran last).
        ColumnLayout {
            width: parent.width
            Label {
                Layout.fillWidth: true
                text: "Your current edits could not be saved (see the status bar).\n\nQuit anyway and discard them?"
                wrapMode: Text.WordWrap
            }
        }

        onAccepted: {
            if (root.controllerRef) root.controllerRef.discard_unsaved_edits_for_close()
            Qt.callLater(root.close)
        }
    }

    Dialog {
        id: clearBatchesDialog
        title: "Clear Batches"
        modal: true
        x: (parent.width - width) / 2
        y: (parent.height - height) / 2
        width: Math.min(420, parent.width * 0.9)
        standardButtons: Dialog.Yes | Dialog.No

        onAboutToShow: if (root.controllerRef) root.controllerRef.dialog_opened("qml-clear-batches")
        onClosed: if (root.controllerRef) root.controllerRef.dialog_closed("qml-clear-batches")
        Component.onDestruction: if (root.controllerRef) root.controllerRef.dialog_closed("qml-clear-batches")

        // See unsavedCloseDialog for why this is a layout.
        ColumnLayout {
            width: parent.width
            Label {
                Layout.fillWidth: true
                text: "Remove every image in this folder from the drag & drop batch?\n\nCtrl+Z restores it."
                wrapMode: Text.WordWrap
            }
        }

        onAccepted: if (root.uiStateRef) root.uiStateRef.clear_all_batches()
    }

    Dialog {
        id: rawRebuildDialog
        title: "Rebuild Batch From RAW"
        modal: true
        x: (parent.width - width) / 2
        y: (parent.height - height) / 2
        width: Math.min(480, parent.width * 0.9)
        standardButtons: Dialog.Yes | Dialog.No

        property string question: ""

        onAboutToShow: if (root.controllerRef) root.controllerRef.dialog_opened("qml-raw-rebuild")
        onClosed: if (root.controllerRef) root.controllerRef.dialog_closed("qml-raw-rebuild")
        Component.onDestruction: if (root.controllerRef) root.controllerRef.dialog_closed("qml-raw-rebuild")

        // See unsavedCloseDialog for why this is a layout.
        ColumnLayout {
            width: parent.width
            Label {
                Layout.fillWidth: true
                text: rawRebuildDialog.question
                wrapMode: Text.WordWrap
            }
        }

        onAccepted: if (root.controllerRef) root.controllerRef.rebuild_batch_from_raw()
    }

    Dialog {
        id: imageEditorUnsavedDialog
        title: "Unsaved FastStack Edits"
        modal: true
        closePolicy: Popup.CloseOnEscape
        x: (parent.width - width) / 2
        y: (parent.height - height) / 2
        width: Math.min(480, parent.width * 0.9)
        standardButtons: Dialog.NoButton

        property string message: ""
        property bool canSave: false
        // Set by the buttons; Escape or closing any other way cancels.
        property string choice: "cancel"

        onAboutToShow: if (root.controllerRef) root.controllerRef.dialog_opened("qml-image-editor-unsaved")
        onClosed: {
            if (root.controllerRef) {
                root.controllerRef.dialog_closed("qml-image-editor-unsaved")
                root.controllerRef.resolve_image_editor_unsaved_prompt(imageEditorUnsavedDialog.choice)
            }
            imageEditorUnsavedDialog.choice = "cancel"
        }
        Component.onDestruction: if (root.controllerRef) root.controllerRef.dialog_closed("qml-image-editor-unsaved")

        ColumnLayout {
            width: parent.width
            spacing: 16

            Label {
                Layout.fillWidth: true
                text: imageEditorUnsavedDialog.message
                wrapMode: Text.WordWrap
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                Item { Layout.fillWidth: true }

                Button {
                    text: "Cancel"
                    onClicked: {
                        imageEditorUnsavedDialog.choice = "cancel"
                        imageEditorUnsavedDialog.close()
                    }
                }

                Button {
                    text: "Discard Edits"
                    onClicked: {
                        imageEditorUnsavedDialog.choice = "discard"
                        imageEditorUnsavedDialog.close()
                    }
                }

                Button {
                    text: "Save First"
                    highlighted: true
                    visible: imageEditorUnsavedDialog.canSave
                    onClicked: {
                        imageEditorUnsavedDialog.choice = "save"
                        imageEditorUnsavedDialog.close()
                    }
                }
            }
        }
    }

    Dialog {
        id: recycleBinCleanupDialog
        title: recycleBinCleanupDialog.cleanupTitle
        x: (parent.width - width) / 2
        y: (parent.height - height) / 2
        width: Math.min(600, parent.width * 0.9)
        modal: true
        standardButtons: Dialog.NoButton

        // Single source of truth for per-bin restore info.
        // Populated on open and after each restore action.
        property var binInfo: []
        property var binInfoItems: root.toArray(binInfo)
        property var restorableBins: root.itemsWithStatus(binInfoItems, "restorable")
        property var unavailableBins: root.itemsWithStatus(binInfoItems, "unavailable")
        // Treat a single recycle-bin directory as just "Recycle Bin" (singular).
        // Plural "Recycle Bins" only when files were deleted across multiple dirs.
        property bool singleBin: binInfoItems.length === 1
        readonly property string cleanupTitle: recycleBinCleanupDialog.singleBin
            ? "Clean up Recycle Bin?" : "Clean up Recycle Bins?"

        function refreshBinInfo() {
            if (root.uiStateRef) {
                binInfo = root.uiStateRef.getPerBinRestoreInfo()
            }
        }

        onAboutToShow: if (root.controllerRef) root.controllerRef.dialog_opened("qml-recycle-cleanup")
        onOpened: refreshBinInfo()
        onClosed: if (root.controllerRef) root.controllerRef.dialog_closed("qml-recycle-cleanup")
        Component.onDestruction: if (root.controllerRef) root.controllerRef.dialog_closed("qml-recycle-cleanup")

        // Ensure the dialog is fully opaque and has a solid background
        background: Rectangle {
            color: root.isDarkTheme ? "#1e1e1e" : "#fdfdfd"
            border.color: root.isDarkTheme ? "#444444" : "#dddddd"
            border.width: 1
            radius: 12
        }

        header: Rectangle {
            implicitHeight: 60
            color: root.isDarkTheme ? "#252525" : "#f2f2f2"
            radius: 12
            // Bottom corners should not be rounded to merge with body
            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width
                height: 12
                color: parent.color
            }
            Text {
                anchors.centerIn: parent
                text: recycleBinCleanupDialog.cleanupTitle
                color: root.currentTextColor
                font.bold: true
                font.pixelSize: 20
            }
        }

        contentItem: Column {
            id: dialogContent
            width: recycleBinCleanupDialog.width
            spacing: 16
            topPadding: 10
            bottomPadding: 10
            leftPadding: 20
            rightPadding: 20

            // Summary line
            Label {
                width: dialogContent.width - 40
                text: root.uiStateRef ? root.uiStateRef.recycleBinStatsText : "Loading..."
                color: root.isDarkTheme ? "#efefef" : "#333333"
                wrapMode: Text.WordWrap
                font.pixelSize: 15
                lineHeight: 1.3
            }

            // ---- Per-bin restore rows (restorable bins only) ----
            Repeater {
                id: restorableRepeater
                model: recycleBinCleanupDialog.restorableBins

                delegate: Rectangle {
                    id: restorableBin
                    required property var modelData

                    width: dialogContent.width - 40
                    height: binRowLayout.implicitHeight + 20
                    radius: 8
                    color: root.isDarkTheme ? "#252525" : "#f2f2f2"
                    border.color: root.isDarkTheme ? "#333333" : "#e0e0e0"
                    border.width: 1

                    RowLayout {
                        id: binRowLayout
                        anchors.verticalCenter: parent.verticalCenter
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.margins: 12
                        spacing: 12

                        Column {
                            Layout.fillWidth: true
                            spacing: 2

                            Label {
                                text: restorableBin.modelData.label
                                color: root.isDarkTheme ? "#efefef" : "#333333"
                                font.pixelSize: 14
                                font.bold: true
                                elide: Text.ElideMiddle
                                width: parent.width
                            }
                            Label {
                                text: restorableBin.modelData.dest_dir
                                color: root.isDarkTheme ? "#888888" : "#999999"
                                font.pixelSize: 11
                                elide: Text.ElideMiddle
                                width: parent.width
                            }
                            Label {
                                text: {
                                    var parts = []
                                    if (restorableBin.modelData.jpg_count > 0) parts.push(restorableBin.modelData.jpg_count + " JPG")
                                    if (restorableBin.modelData.raw_count > 0) parts.push(restorableBin.modelData.raw_count + " RAW")
                                    if (restorableBin.modelData.other_count > 0) parts.push(restorableBin.modelData.other_count + " other")
                                    var s = parts.join(", ")
                                    if (restorableBin.modelData.legacy_count > 0)
                                        s += " + " + restorableBin.modelData.legacy_count + " legacy"
                                    return s + " \u2014 " + restorableBin.modelData.total_restorable + " restorable"
                                }
                                color: root.isDarkTheme ? "#aaaaaa" : "#666666"
                                font.pixelSize: 13
                            }
                        }

                        // Per-bin Restore button
                        Rectangle {
                            Layout.preferredWidth: restoreBinBtnText.implicitWidth + 30
                            Layout.preferredHeight: 34
                            radius: 17
                            color: "#4fb360"
                            Layout.alignment: Qt.AlignVCenter

                            Text {
                                id: restoreBinBtnText
                                anchors.centerIn: parent
                                text: "Restore"
                                color: "white"
                                font.pixelSize: 13
                                font.bold: true
                            }
                            MouseArea {
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (root.uiStateRef) {
                                        root.uiStateRef.restoreSingleBin(restorableBin.modelData.bin_path)
                                        recycleBinCleanupDialog.refreshBinInfo()
                                        // Auto-close if nothing left
                                        if (recycleBinCleanupDialog.binInfoItems.length === 0) {
                                            recycleBinCleanupDialog.close()
                                        }
                                    }
                                }
                                onEntered: parent.color = "#5cc46d"
                                onExited: parent.color = "#4fb360"
                            }
                        }
                    }
                }
            }

            // ---- Unavailable bins section ----
            Column {
                width: dialogContent.width - 40
                spacing: 6
                visible: recycleBinCleanupDialog.unavailableBins.length > 0

                Label {
                    text: "Not auto-restorable (legacy format)"
                    color: root.isDarkTheme ? "#ff8a65" : "#bf360c"
                    font.pixelSize: 14
                    font.bold: true
                }
                Label {
                    width: parent.width
                    text: "These bins contain files from an older version without restore metadata. They can only be deleted."
                    color: root.isDarkTheme ? "#999999" : "#777777"
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }

                Repeater {
                    model: recycleBinCleanupDialog.unavailableBins

                    delegate: Label {
                        id: unavailableBin
                        required property var modelData

                        width: dialogContent.width - 40
                        text: unavailableBin.modelData.dest_dir + " \u2014 " + unavailableBin.modelData.total_files + " file" + (unavailableBin.modelData.total_files !== 1 ? "s" : "")
                        color: root.isDarkTheme ? "#aaaaaa" : "#666666"
                        font.pixelSize: 13
                        elide: Text.ElideMiddle
                        topPadding: 2
                    }
                }
            }

            // ---- Expandable details section ----
            property bool detailsExpanded: false

            Row {
                width: dialogContent.width - 40
                spacing: 12

                Label {
                    text: recycleBinCleanupDialog.singleBin ? "All files in recycle bin:" : "All files in recycle bins:"
                    color: "#81C784"
                    font.pixelSize: 15
                    font.bold: true
                    anchors.verticalCenter: parent.verticalCenter
                }

                Rectangle {
                    width: detailsToggleText.implicitWidth + 20
                    height: 28
                    radius: 14
                    color: toggleMouseArea.containsMouse ? (root.isDarkTheme ? "#333333" : "#e0e0e0") : "transparent"
                    border.color: root.isDarkTheme ? "#555555" : "#cccccc"
                    border.width: 1
                    anchors.verticalCenter: parent.verticalCenter

                    Text {
                        id: detailsToggleText
                        anchors.centerIn: parent
                        text: dialogContent.detailsExpanded ? "Hide Details" : "Show Details"
                        color: root.currentTextColor
                        font.pixelSize: 12
                    }

                    MouseArea {
                        id: toggleMouseArea
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: dialogContent.detailsExpanded = !dialogContent.detailsExpanded
                    }
                }
            }

            Rectangle {
                id: detailedSection
                width: dialogContent.width - 40
                height: dialogContent.detailsExpanded ? Math.min(250, root.height * 0.4) : 0
                visible: height > 0
                color: root.isDarkTheme ? "#121212" : "#f9f9f9"
                border.color: root.isDarkTheme ? "#333333" : "#eeeeee"
                border.width: 1
                radius: 8
                clip: true

                Behavior on height { NumberAnimation { duration: 250; easing.type: Easing.OutCubic } }

                ScrollView {
                    id: detailsScrollView
                    anchors.fill: parent
                    anchors.margins: 8

                    TextArea {
                        id: detailsText
                        width: detailsScrollView.availableWidth
                        text: root.uiStateRef ? root.uiStateRef.recycleBinDetailedText : ""
                        color: root.isDarkTheme ? "#efefef" : "#333333"
                        font.family: "Consolas, 'Courier New', monospace"
                        font.pixelSize: 13
                        padding: 10
                        wrapMode: Text.WrapAnywhere
                        readOnly: true
                        selectByMouse: true
                        background: Rectangle {
                            color: "transparent"
                        }
                    }
                }
            }

            // ---- Action buttons ----
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 15
                topPadding: 10

                // Cancel Button
                Rectangle {
                    width: cancelBtnText.implicitWidth + 40
                    height: 44
                    radius: 22
                    color: "transparent"
                    border.color: root.isDarkTheme ? "#555555" : "#cccccc"
                    border.width: 1

                    Text {
                        id: cancelBtnText
                        anchors.centerIn: parent
                        text: "Cancel"
                        color: root.currentTextColor
                        font.pixelSize: 15
                        font.bold: true
                    }
                    MouseArea {
                        anchors.fill: parent
                        hoverEnabled: true
                        onClicked: {
                            recycleBinCleanupDialog.close()
                        }
                        cursorShape: Qt.PointingHandCursor
                        onEntered: parent.color = root.isDarkTheme ? "#2a2a2a" : "#eeeeee"
                        onExited: parent.color = "transparent"
                    }
                }

                // Keep and Quit Button
                Rectangle {
                    width: keepBtnText.implicitWidth + 40
                    height: 44
                    radius: 22
                    color: root.isDarkTheme ? "#333333" : "#e0e0e0"

                    Text {
                        id: keepBtnText
                        anchors.centerIn: parent
                        text: "Keep and Quit"
                        color: root.currentTextColor
                        font.pixelSize: 15
                        font.bold: true
                    }
                    MouseArea {
                        anchors.fill: parent
                        hoverEnabled: true
                        onClicked: {
                            root.allowCloseWithRecycleBins = true
                            recycleBinCleanupDialog.close()
                            // Re-enter onClosing: allowCloseWithRecycleBins
                            // skips the bin prompt but prepare_for_app_close()
                            // still gets to veto on a failed save (FS-P1-001).
                            root.close()
                        }
                        cursorShape: Qt.PointingHandCursor
                        onEntered: parent.color = root.isDarkTheme ? "#444444" : "#d0d0d0"
                        onExited: parent.color = root.isDarkTheme ? "#333333" : "#e0e0e0"
                    }
                }

                // Delete and Quit Button (Primary Action)
                Rectangle {
                    width: deleteBtnText.implicitWidth + 40
                    height: 44
                    radius: 22
                    color: "#ef5350"

                    Text {
                        id: deleteBtnText
                        anchors.centerIn: parent
                        text: "Delete and Quit"
                        color: "white"
                        font.pixelSize: 15
                        font.bold: true
                    }
                    MouseArea {
                        anchors.fill: parent
                        hoverEnabled: true
                        onClicked: {
                            if (root.uiStateRef) root.uiStateRef.cleanupRecycleBins()
                            root.allowCloseWithRecycleBins = true
                            recycleBinCleanupDialog.close()
                            // See "Keep and Quit" above (FS-P1-001).
                            root.close()
                        }
                        cursorShape: Qt.PointingHandCursor
                        onEntered: parent.color = "#f44336"
                        onExited: parent.color = "#ef5350"
                    }
                }
            }
        }
    }
}
