pragma ComponentBehavior: Bound

import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Controls.Material 2.15
import QtQuick.Layouts 1.15
import QtQuick.Window 2.15
import QtCore
import "WindowPlacement.js" as WP
import "SliderCurve.js" as SliderCurve
import "SliderInput.js" as SliderInput

Window {
    id: compactEditor
    // Wide enough for the header on one line with the scrollbar showing; a
    // saved width replaces it, and it can be made much thinner (minimumWidth).
    width: 370
    height: Screen.desktopAvailableHeight * 0.85
    // Can be made about half its usual width. Below the usual width the
    // header's tool buttons wrap and the rows shrink their labels (see
    // narrowLayout), so only the rotate / expand / close buttons, which never
    // wrap, set a floor. Deliberately not measured from the content's
    // implicit width: that is its comfortable width, and it would hold the
    // window there.
    minimumWidth: Math.min(maximumWidth, Math.max(170, Math.ceil(windowButtons.implicitWidth)
                  + editorScroll.anchors.leftMargin + editorScroll.anchors.rightMargin
                  + editorScroll.leftPadding + editorScroll.rightPadding))
    maximumWidth: 400
    minimumHeight: 500
    title: "Image Editor"
    flags: Qt.Tool | Qt.WindowTitleHint | Qt.WindowCloseButtonHint

    property var uiStateRef: null
    property var controllerRef: null
    property bool windowGeometryReady: false
    property bool windowWasVisible: false

    visible: compactEditor.uiStateRef
             ? (compactEditor.uiStateRef.isEditorOpen && !compactEditor.uiStateRef.isEditorExpanded)
             : false

    Settings {
        id: compactSettings
        category: "compactEditor"
        property bool overlaidHistogram: true
        property real savedX: -1
        property real savedY: -1
        property real savedWidth: -1
        property real savedHeight: -1
    }

    Component.onCompleted: {
        compactEditor.controllerRef = controller
        if (compactEditor.controllerRef)
            compactEditor.controllerRef.register_auxiliary_navigation_window(compactEditor)
        compactEditor.restoreWindowPlacement()
        compactEditor.windowGeometryReady = true
        compactEditor.uiStateRef = uiState
        compactEditor.keyboardHandlerReady = true
        Qt.callLater(compactEditor.focusKeyboardHandler)
    }

    function hasSavedPosition() {
        return compactSettings.savedX !== -1 && compactSettings.savedY !== -1
    }

    function hasSavedSize() {
        return compactSettings.savedWidth > 0 && compactSettings.savedHeight > 0
    }

    function positionAtRightGutter() {
        var mainWin = compactEditor.transientParent
        if (mainWin) {
            compactEditor.x = mainWin.x + mainWin.width - compactEditor.width - 10
            compactEditor.y = mainWin.y + 40
        }
    }

    function clampWindowToVisibleScreen(force) {
        if (!force && !compactEditor.visible) return
        // Clamp against the monitor the coordinates fall on (not just the
        // current screen), so a window saved on a secondary monitor is not
        // dragged back to the primary before it has been mapped.
        var geometry = compactEditor.controllerRef
                     ? compactEditor.controllerRef.available_screen_geometry(
                           compactEditor.x, compactEditor.y)
                     : null
        WP.clampToScreen(compactEditor, geometry, {
            minWidth: compactEditor.minimumWidth,
            maxWidth: compactEditor.maximumWidth,
            minHeight: compactEditor.minimumHeight
        })
    }

    function restoreWindowPlacement() {
        // No suppress flag needed: this only runs from Component.onCompleted
        // before windowGeometryReady is set, and saveWindowPlacement bails out
        // until then.
        if (compactEditor.hasSavedSize()) {
            compactEditor.width = compactSettings.savedWidth
            compactEditor.height = compactSettings.savedHeight
        }

        if (compactEditor.hasSavedPosition()) {
            compactEditor.x = compactSettings.savedX
            compactEditor.y = compactSettings.savedY
        } else {
            compactEditor.positionAtRightGutter()
        }

        compactEditor.clampWindowToVisibleScreen(true)
    }

    function saveWindowPlacement(force) {
        if (!compactEditor.windowGeometryReady) return
        if (!compactEditor.windowWasVisible && !compactEditor.hasSavedPosition()) return
        if (!force && !compactEditor.visible) return
        if (compactEditor.visibility === Window.Minimized) return

        compactSettings.savedX = compactEditor.x
        compactSettings.savedY = compactEditor.y
        compactSettings.savedWidth = compactEditor.width
        compactSettings.savedHeight = compactEditor.height
    }

    // Debounce continuous geometry changes during drags/resizes.
    Timer {
        id: saveGeometryTimer
        interval: 400
        onTriggered: compactEditor.saveWindowPlacement()
    }

    onXChanged: saveGeometryTimer.restart()
    onYChanged: saveGeometryTimer.restart()
    onWidthChanged: saveGeometryTimer.restart()
    // A minimum that rises after the window is shown (fonts loaded, scrollbar
    // appeared) does not always resize it, so do it here.
    onMinimumWidthChanged: {
        if (compactEditor.width < compactEditor.minimumWidth) compactEditor.width = compactEditor.minimumWidth
    }
    onHeightChanged: saveGeometryTimer.restart()
    onActiveChanged: {
        if (active) {
            compactEditor.focusKeyboardHandler()
        } else if (compactEditor.controllerRef) {
            compactEditor.controllerRef.release_auxiliary_navigation_hold(compactEditor)
        }
    }
    Component.onDestruction: {
        if (compactEditor.controllerRef)
            compactEditor.controllerRef.unregister_auxiliary_navigation_window(compactEditor)
        compactEditor.saveWindowPlacement(true)
    }

    // --- Color Palette (matches full editor) ---
    readonly property color backgroundColor: "#1e1e1e"
    readonly property color textColor: "white"
    // Brush mode has three tools. Dodge & burn (recipeMode) tints the
    // sliders orange: they edit a local recipe instead of the global edit.
    // Stack paint (stackMode) paints a stack input frame and halo removal
    // (haloMode) paints over a stacking halo; for both the sliders stay global.
    readonly property bool brushMode: compactEditor.uiStateRef ? compactEditor.uiStateRef.isBrushMode : false
    readonly property bool stackMode: compactEditor.brushMode && !!compactEditor.uiStateRef && compactEditor.uiStateRef.brushTool === "stack"
    readonly property bool haloMode: compactEditor.brushMode && !!compactEditor.uiStateRef && compactEditor.uiStateRef.brushTool === "halo"
    readonly property bool recipeMode: compactEditor.brushMode && !compactEditor.stackMode && !compactEditor.haloMode
    // White balance picker ("Pick" next to COLOR's Auto): the next click on
    // the photo sets Temp and Tint from the spot under the ring.
    readonly property bool wbPicking: compactEditor.uiStateRef ? !!compactEditor.uiStateRef.isWbPicking : false
    // Halo removal: install prompt, download progress and work status.
    readonly property var haloState: compactEditor.uiStateRef ? compactEditor.uiStateRef.haloState : ({})
    readonly property color haloAccent: "#38bdf8"
    readonly property color haloAccentHover: "#7dd3fc"
    // Background selection by depth: install prompt, download progress, and
    // the Amount / Softness of the selected depth layer (a dodge & burn
    // layer whose mask is the background, so it lives in recipeMode).
    readonly property var depthState: compactEditor.uiStateRef ? compactEditor.uiStateRef.depthState : ({})
    readonly property bool depthLayerSelected: compactEditor.recipeMode && !!compactEditor.depthState.layerId
    // Stack paint needs an in-camera stacked JPG whose input JPGs were found.
    readonly property bool stackPaintAvailable: !!compactEditor.uiStateRef && compactEditor.uiStateRef.stackInputs.length > 0
    readonly property int stackInputIndex: {
        var inputs = compactEditor.uiStateRef ? compactEditor.uiStateRef.stackInputs : []
        var name = compactEditor.uiStateRef ? compactEditor.uiStateRef.stackInputName : ""
        for (var i = 0; i < inputs.length; ++i) {
            if (inputs[i].name === name) return i
        }
        return -1
    }
    readonly property string stackInputLabel: compactEditor.stackInputIndex >= 0 ? compactEditor.uiStateRef.stackInputs[compactEditor.stackInputIndex].label : ""
    readonly property color stackAccent: "#2dd4bf"
    readonly property color stackAccentHover: "#5eead4"
    readonly property color accentColor: compactEditor.recipeMode ? "#f59e0b" : "#6366f1"
    readonly property color accentColorHover: compactEditor.recipeMode ? "#fbbf24" : "#818cf8"
    // Accent of the brush panel (brush size, mask toggle, layer rows).
    readonly property color panelAccent: compactEditor.stackMode ? compactEditor.stackAccent
                                         : compactEditor.haloMode ? compactEditor.haloAccent : compactEditor.accentColor
    readonly property color panelAccentHover: compactEditor.stackMode ? compactEditor.stackAccentHover
                                              : compactEditor.haloMode ? compactEditor.haloAccentHover : compactEditor.accentColorHover
    readonly property color controlBg: "#10ffffff"
    readonly property color controlBorder: "#30ffffff"
    readonly property color separatorColor: "#20ffffff"
    readonly property color mutedText: "#6b6764"

    color: compactEditor.backgroundColor
    Material.theme: Material.Dark
    Material.accent: compactEditor.accentColor

    property int updatePulse: 0
    // A panel made thinner than usual: rows tighten their spacing and the
    // footer buttons share the width. Slider labels shrink with the panel
    // (elided) down to sliderLabelWidth's floor.
    readonly property bool narrowLayout: editorColumn.width < 240
    readonly property int sliderLabelWidth: Math.round(Math.max(44, Math.min(70, editorColumn.width * 0.3)))
    // Whether the per-hue COLOR MIX section is expanded (collapsed by default).
    property bool colorMixExpanded: false
    readonly property bool cropActive: compactEditor.uiStateRef ? compactEditor.uiStateRef.isCropping : false
    // Let the controller own plain Left/Right so presses and holds navigate
    // images with the same cadence as they do in the loupe window.
    readonly property bool plainArrowNavigationEnabled: visible
                                                        && controllerRef
                                                        && uiStateRef
                                                        && !cropActive
                                                        && !discardDialog.opened
    onPlainArrowNavigationEnabledChanged: {
        if (!plainArrowNavigationEnabled && compactEditor.controllerRef)
            compactEditor.controllerRef.release_auxiliary_navigation_hold(compactEditor)
    }
    property int lastLoadedIndex: -1
    property bool lastLoadWasFull: false
    property bool forceNextPreviewLoad: false
    property string closeTooltip: "Close editor"

    // Key of the slider that the Up/Down arrow keys will adjust. The matching
    // row is highlighted so the user can see which control is targeted.
    // Clicking a slider's label (or value) retargets it. Defaults to the first
    // slider so Up/Down work immediately when the editor opens.
    property string highlightedSliderKey: "exposure"
    property bool keyboardHandlerReady: false

    function focusKeyboardHandler() {
        if (compactEditor.visible && compactEditor.keyboardHandlerReady) keyScope.forceActiveFocus()
    }

    // Adjust the currently highlighted slider by `delta` slider-space steps
    // (the sliders all run -100..100). Driven by the Up/Down arrow keys.
    function adjustHighlightedSlider(delta) {
        if (compactEditor.cropActive) return
        if (!compactEditor.controllerRef || !compactEditor.highlightedSliderKey) return
        compactEditor.ensureEditorLoaded("slider-key")
        var key = compactEditor.highlightedSliderKey
        var scale = compactEditor.sliderEditScale(key)
        // Convert the stored edit-space value into slider space, step it, clamp,
        // then convert back to edit space the way the sliders do.
        var sliderVal = compactEditor.getBackendValue(key) / scale * 100
        // A value already past the slider's end (an extreme auto-levels
        // result) may step back toward the range but must not snap to it.
        var range = compactEditor.sliderRange(key)
        var lo = Math.min(range.min, sliderVal)
        var hi = Math.max(range.max, sliderVal)
        sliderVal = Math.max(lo, Math.min(hi, sliderVal + delta))
        compactEditor.setEditValue(key, sliderVal / 100 * scale)
        compactEditor.updatePulse++  // refreshes sliders + histogram
    }

    // Scroll the editor so `item` (a slider row) is fully visible.
    function ensureRowVisible(item) {
        var flick = editorScroll.contentItem
        if (!item || !flick || flick.contentY === undefined) return
        var top = item.mapToItem(flick.contentItem, 0, 0).y
        var bottom = top + item.height
        var maxY = Math.max(0, flick.contentHeight - flick.height)
        if (top < flick.contentY)
            flick.contentY = Math.max(0, top - 4)
        else if (bottom > flick.contentY + flick.height)
            flick.contentY = Math.min(maxY, bottom - flick.height + 4)
    }

    function refreshCloseTooltip() {
        if (compactEditor.controllerRef && compactEditor.controllerRef.has_unsaved_edits())
            compactEditor.closeTooltip = "Discard unsaved edits and close"
        else
            compactEditor.closeTooltip = "Close editor"
    }

    function requestClose() {
        if (compactEditor.cropActive) {
            if (compactEditor.controllerRef) compactEditor.controllerRef.cancel_crop_mode()
            return
        }
        if (compactEditor.controllerRef && compactEditor.controllerRef.has_unsaved_edits()) {
            if (!discardDialog.opened) discardDialog.open()
        } else {
            if (compactEditor.uiStateRef) compactEditor.uiStateRef.isEditorOpen = false
        }
    }

    function handleArrowKey(key, modifiers) {
        if (modifiers === undefined) modifiers = Qt.NoModifier
        if (compactEditor.cropActive || discardDialog.opened) return false
        if (key === Qt.Key_Left || key === Qt.Key_Right) {
            var step = key === Qt.Key_Right ? 1 : -1
            if (modifiers === Qt.NoModifier) {
                // Normally the controller's event filter handles physical
                // plain arrows. Keep this fallback for synthetic QML events.
                if (compactEditor.uiStateRef) {
                    if (step > 0) compactEditor.uiStateRef.nextImage()
                    else compactEditor.uiStateRef.prevImage()
                }
                return true
            }
            if (modifiers === Qt.ControlModifier) {
                // Ctrl+Left/Right: previous/next image while editing.
                if (compactEditor.uiStateRef) {
                    if (step > 0) compactEditor.uiStateRef.nextImage()
                    else compactEditor.uiStateRef.prevImage()
                }
                return true
            }
            // Other modifiers keep the main-window bindings. (Shift = jump 10
            // images normally stops at the controller's event filter.)
            if (compactEditor.controllerRef)
                compactEditor.controllerRef.handle_key_from_compact_editor(key, modifiers, "")
            return true
        }
        if (key === Qt.Key_Up) {
            compactEditor.adjustHighlightedSlider(1)
            return true
        }
        if (key === Qt.Key_Down) {
            compactEditor.adjustHighlightedSlider(-1)
            return true
        }
        return false
    }

    Timer {
        id: deferredLoadTimer
        interval: 250
        repeat: false
        onTriggered: {
            if (!compactEditor.visible || !compactEditor.controllerRef || !compactEditor.uiStateRef) return
            var idx = compactEditor.uiStateRef.currentIndex
            var forceLoad = compactEditor.forceNextPreviewLoad
            compactEditor.forceNextPreviewLoad = false
            if (!forceLoad && idx === compactEditor.lastLoadedIndex) {
                compactEditor.controllerRef.note_compact_editor_reload_skipped(idx, "already-loaded")
                return
            }
            // The result can be discarded without an editorPreviewLoaded
            // signal, so don't keep claiming the previous load is current.
            compactEditor.lastLoadedIndex = -1
            compactEditor.lastLoadWasFull = false
            var loaded = compactEditor.controllerRef.load_image_for_editing_preview()
            if (!loaded) {
                compactEditor.lastLoadedIndex = -1
                compactEditor.lastLoadWasFull = false
                return
            }
        }
    }

    function schedulePreviewLoad(reason, forceLoad) {
        if (!compactEditor.visible || !compactEditor.controllerRef || !compactEditor.uiStateRef) return
        var idx = compactEditor.uiStateRef.currentIndex
        var coalesced = deferredLoadTimer.running
        compactEditor.forceNextPreviewLoad = compactEditor.forceNextPreviewLoad || !!forceLoad
        if (idx !== compactEditor.lastLoadedIndex) compactEditor.lastLoadWasFull = false
        compactEditor.controllerRef.note_compact_editor_reload_scheduled(idx, coalesced, deferredLoadTimer.interval, reason)
        deferredLoadTimer.restart()
    }

    function ensureEditorLoaded(reason) {
        if (!compactEditor.controllerRef || !compactEditor.uiStateRef) return
        var idx = compactEditor.uiStateRef.currentIndex
        if (idx !== compactEditor.lastLoadedIndex || !compactEditor.lastLoadWasFull) {
            deferredLoadTimer.stop()
            compactEditor.controllerRef.note_compact_editor_full_load_required(idx, reason || "user-action")
            var loaded = compactEditor.controllerRef.load_image_for_editing()
            if (!loaded) {
                compactEditor.lastLoadedIndex = -1
                compactEditor.lastLoadWasFull = false
                return
            }
            compactEditor.lastLoadedIndex = idx
            compactEditor.lastLoadWasFull = true
            compactEditor.controllerRef.update_histogram()
            compactEditor.updatePulse++
        }
    }

    Connections {
        target: compactEditor.controllerRef
        function onEditorPreviewLoaded(index, loaded) {
            if (!compactEditor.visible || !compactEditor.uiStateRef || index !== compactEditor.uiStateRef.currentIndex) return
            compactEditor.lastLoadedIndex = loaded ? index : -1
            compactEditor.lastLoadWasFull = false
            if (loaded) {
                compactEditor.controllerRef.update_histogram()
                compactEditor.updatePulse++
            }
        }
    }

    Connections {
        target: compactEditor.uiStateRef
        function onCurrentIndexChanged() {
            compactEditor.schedulePreviewLoad("navigation")
        }
    }

    onVisibleChanged: {
        if (visible && compactEditor.controllerRef) {
            compactEditor.windowWasVisible = true
            compactEditor.schedulePreviewLoad("open", true)
            if (!compactEditor.hasSavedPosition()) positionAtRightGutter()
            compactEditor.clampWindowToVisibleScreen(true)
            Qt.callLater(compactEditor.focusKeyboardHandler)
        } else {
            if (compactEditor.controllerRef) {
                compactEditor.controllerRef.release_auxiliary_navigation_hold(compactEditor)
                compactEditor.controllerRef.set_editor_slider_drag_active(false)
                compactEditor.controllerRef.exit_local_brush_mode()
            }
            compactEditor.saveWindowPlacement(true)
            deferredLoadTimer.stop()
        }
    }

    onUpdatePulseChanged: {
        if (visible && compactEditor.controllerRef) {
            compactEditor.controllerRef.update_histogram()
        }
    }

    function getBackendValue(key) {
        var _dependency = updatePulse;
        if (compactEditor.recipeMode) {
            var recipe = compactEditor.uiStateRef.localRecipe
            return (recipe && recipe[key] !== undefined) ? recipe[key] : 0.0
        }
        if (compactEditor.uiStateRef && key in compactEditor.uiStateRef) return compactEditor.uiStateRef[key];
        return 0.0;
    }

    // Slider writes go to the global edit, or in dodge & burn to the local recipe.
    function setEditValue(key, value) {
        if (!compactEditor.controllerRef) return
        if (compactEditor.recipeMode) compactEditor.controllerRef.set_local_recipe_param(key, value)
        else compactEditor.controllerRef.set_edit_parameter(key, value)
    }

    // Slider units are always 100 per edit unit (x editScale). Whites and
    // Blacks reach past +/-100 because auto levels (L) routinely sets them
    // there; a +/-100 cap would show +100 while the edit is really stronger.
    // Keep in sync with the Whites/Blacks ListElements below.
    function sliderRange(key) {
        if (key === "whites") return { min: -100, max: 300 }
        if (key === "blacks") return { min: -300, max: 100 }
        return { min: -100, max: 100 }
    }

    function sliderEditScale(key) {
        if (key === "contrast") return 0.5
        return (key === "exposure" || key === "whites") ? 2.0 : 1.0
    }

    onClosing: (close) => {
        if (compactEditor.uiStateRef && compactEditor.controllerRef) {
            close.accepted = false
            compactEditor.requestClose()
        }
    }

    // Keyboard handling for the compact editor window.
    //
    // Arrow keys (see handleArrowKey): Left / Right switch images and
    // Shift+Left / Right jump 10 images, both with the main window's hold
    // behavior: the controller's event filter takes the physical presses and
    // releases. Up / Down adjust the highlighted slider, and Ctrl+Left / Right
    // also switch images.
    //
    // This focus scope handles the remaining compact-editor keys:
    //   - Esc / E / S / O  -> editor-local actions (close / save / crop)
    //   - everything else  -> forwarded to the main window key bindings so
    //                         keys like B (batch), F, D, I, etc. still work
    //                         while the editor is focused.
    FocusScope {
        id: keyScope
        anchors.fill: parent
        focus: compactEditor.visible && !discardDialog.opened

        Keys.onPressed: function(event) {
            if (compactEditor.cropActive) {
                if (event.key === Qt.Key_Escape) {
                    if (compactEditor.controllerRef) compactEditor.controllerRef.cancel_crop_mode()
                    event.accepted = true
                    return
                } else if (event.key === Qt.Key_Enter || event.key === Qt.Key_Return) {
                    if (compactEditor.controllerRef) compactEditor.controllerRef.execute_crop()
                    event.accepted = true
                    return
                } else if (event.key === Qt.Key_O) {
                    if (compactEditor.controllerRef) compactEditor.controllerRef.toggle_crop_mode()
                    event.accepted = true
                    return
                } else if (event.key === Qt.Key_S) {
                    if (compactEditor.uiStateRef) compactEditor.uiStateRef.statusMessage = "Apply or cancel the crop before saving"
                    event.accepted = true
                    return
                } else if (event.key === Qt.Key_Left || event.key === Qt.Key_Right || event.key === Qt.Key_Up || event.key === Qt.Key_Down) {
                    event.accepted = true
                    return
                }
            }

            if (compactEditor.handleArrowKey(event.key, event.modifiers)) {
                event.accepted = true
            } else if (event.key === Qt.Key_Escape) {
                if (compactEditor.brushMode) {
                    if (compactEditor.controllerRef) compactEditor.controllerRef.exit_local_brush_mode()
                } else if (compactEditor.wbPicking) {
                    if (compactEditor.controllerRef) compactEditor.controllerRef.cancel_white_balance_pick()
                } else {
                    compactEditor.requestClose()
                }
                event.accepted = true
            } else if (event.key === Qt.Key_E && !(event.modifiers & Qt.ControlModifier)) {
                compactEditor.requestClose()
                event.accepted = true
            } else if (event.key === Qt.Key_S) {
                // S or Ctrl+S both save the live edits from the compact editor.
                compactEditor.ensureEditorLoaded("save")
                if (compactEditor.uiStateRef && !compactEditor.uiStateRef.isSaving && compactEditor.controllerRef)
                    compactEditor.controllerRef.save_edited_image()
                event.accepted = true
            } else {
                // Forward every other key (B, F, D, I, G, etc.) to the main
                // window's key bindings.
                if (compactEditor.controllerRef)
                    compactEditor.controllerRef.handle_key_from_compact_editor(event.key, event.modifiers, event.text)
                event.accepted = true
            }
        }
    }

    readonly property string stackHelpText:
        "<b>Stack Paint</b><br>" +
        "Paint one of the stack's input frames over the stacked photo, e.g. to bring back a clean background or remove stacking halos.<br><br>" +
        "<b>Choosing the frame</b><br>" +
        "• The dropdown next to <i>Stack</i> lists the input frames, near focus (1) to far focus. It starts on the frame focused furthest back.<br>" +
        "• <i>S: Stack output</i> paints the stacked photo itself back over frames painted earlier.<br>" +
        "• Each frame is aligned to the stack automatically (takes a second the first time).<br>" +
        "• Painting from a different frame starts a new layer on top. Click a layer to pick its frame again.<br>" +
        "• ◉ hides/shows a layer, × deletes it.<br><br>" +
        "<b>Painting</b><br>" +
        "• Hover: the brush circle previews the frame (with your edits) before you click<br>" +
        "• Left-drag: paint the frame in<br>" +
        "• Right-drag or Alt+drag: restore the stack (erases all stack layers there)<br>" +
        "• Hardness: how soft the brush edge is<br><br>" +
        "<b>Keys</b><br>" +
        "• <b>[ ]</b> brush size &nbsp;·&nbsp; <b>Ctrl+Z</b>: undo last stroke<br>" +
        "• hold <b>Space</b>: show original &nbsp;·&nbsp; <b>Space</b>+drag or middle-drag: pan &nbsp;·&nbsp; scroll: zoom<br>" +
        "• <b>M</b>: toggle mask overlay &nbsp;·&nbsp; hold <b>Ctrl</b>: show it briefly<br>" +
        "• <b>Esc</b>: leave stack paint<br><br>" +
        "<b>Good to know</b><br>" +
        "• The sliders keep editing the whole photo, painted frame included, and dodge &amp; burn layers apply on top.<br>" +
        "• Layers are saved with the edit; reopening the photo re-aligns the frames."

    readonly property string haloHelpText:
        "<b>Remove Halo</b><br>" +
        "Paint over a focus-stacking halo — the dark ring, ghost edge or glow around a subject — and FastStack rebuilds the background there.<br><br>" +
        "<b>Painting</b><br>" +
        "• Paint over the halo, overlapping the subject's edge a little. Going round the whole subject works best: what the stroke encloses is taken as the subject and kept.<br>" +
        "• Paint as far out as the glow reaches; the glow is only removed where you paint.<br>" +
        "• Stems and twigs the stroke crosses are rebuilt along with the background.<br>" +
        "• Each stroke is processed in the background (about 10–30 s); the photo updates when it is done.<br>" +
        "• Right-drag or Alt+drag: erase (brings that part of the halo back)<br><br>" +
        "<b>Keys</b><br>" +
        "• <b>[ ]</b> brush size &nbsp;·&nbsp; <b>Ctrl+Z</b>: undo last stroke<br>" +
        "• hold <b>Space</b>: show original &nbsp;·&nbsp; <b>M</b>: toggle mask overlay &nbsp;·&nbsp; <b>Esc</b>: leave<br><br>" +
        "<b>Good to know</b><br>" +
        "• The rebuilt background is generated by the LaMa model from the surrounding pixels, not recorded by the camera.<br>" +
        "• Everything runs on this computer; nothing is uploaded.<br>" +
        "• The layer is saved with the edit and recomputed when the photo is reopened."

    // First use of an AI feature (halo removal, background selection): say
    // what would be downloaded, from where, how big, what it does and what
    // to keep in mind, before anything is fetched. Turns into the download's
    // progress once accepted. An inline component cannot see this file's
    // ids, so everything it shows comes in through properties.
    component AiInstallPopup: Popup {
        id: installPopup
        // The feature's state map: promptVisible, downloading, progress,
        // progressText, error, runtimeNeeded, modelNeeded, runtimeVersion,
        // downloadMB, diskMB, folder.
        property var st: ({})
        property string title
        property string whatYouGet
        property string modelIntro
        property string modelLine
        property string goodToKnow
        property color accent
        property color accentHover
        property real maxHeight: 400
        signal installRequested()
        signal installDeclined()
        signal dismissed()

        x: 8
        y: 40
        height: Math.min(installPopup.maxHeight, installColumn.implicitHeight + 24)
        padding: 12
        modal: true
        // Esc closes a popup only while it has the keyboard focus.
        focus: true
        closePolicy: Popup.CloseOnEscape
        // Driven by st.promptVisible (open()/close(), not a visible binding,
        // which Esc would break).
        onStChanged: {
            var want = !!installPopup.st.promptVisible
            if (want && !installPopup.opened) installPopup.open()
            else if (!want && installPopup.opened) installPopup.close()
        }
        onClosed: {
            if (installPopup.st.promptVisible) installPopup.installDeclined()
            installPopup.dismissed()
        }
        background: Rectangle {
            color: "#262626"
            radius: 6
            border.color: installPopup.accent
            border.width: 1
        }

        Flickable {
            anchors.fill: parent
            contentHeight: installColumn.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds

            ColumnLayout {
                id: installColumn
                width: parent.width
                spacing: 8

                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: installPopup.title
                    color: "#e8e6e3"
                    font.pixelSize: 13
                    font.weight: Font.DemiBold
                }

                Text {
                    Layout.fillWidth: true
                    // Wrap: a long folder path breaks mid-word in a thin window.
                    wrapMode: Text.Wrap
                    textFormat: Text.StyledText
                    color: "#e8e6e3"
                    font.pixelSize: 11
                    text: {
                        var st = installPopup.st
                        var parts = []
                        if (st.runtimeNeeded)
                            parts.push("• <b>ONNX Runtime " + st.runtimeVersion + "</b> — the engine that runs the model " +
                                       "(Microsoft, MIT licence), from PyPI")
                        if (st.modelNeeded)
                            parts.push(installPopup.modelLine)
                        return "<b>What you get</b><br>" +
                            installPopup.whatYouGet + "<br><br>" +
                            "<b>What gets downloaded</b><br>" +
                            installPopup.modelIntro + "<br>" +
                            parts.join("<br>") + "<br>" +
                            "Download: about " + st.downloadMB + " MB &nbsp;·&nbsp; disk space: about " + st.diskMB + " MB, in<br>" +
                            "<i>" + st.folder + "</i><br><br>" +
                            "<b>Good to know</b><br>" +
                            installPopup.goodToKnow
                    }
                }

                // Download progress.
                ColumnLayout {
                    visible: !!installPopup.st.downloading
                    Layout.fillWidth: true
                    spacing: 4

                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 6
                        radius: 3
                        color: "#18ffffff"
                        Rectangle {
                            width: parent.width * Math.max(0, Math.min(1, installPopup.st.progress || 0))
                            height: parent.height
                            radius: 3
                            color: installPopup.accent
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: installPopup.st.progressText || ""
                        color: "#9a9795"
                        font.pixelSize: 10
                        elide: Text.ElideRight
                    }
                }

                Text {
                    visible: !!installPopup.st.error
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: installPopup.st.error || ""
                    color: "#f87171"
                    font.pixelSize: 11
                }

                // Right-aligned; in a thin window the buttons wrap rather than
                // run off the edge. RightToLeft, so Download comes first here.
                Flow {
                    Layout.fillWidth: true
                    layoutDirection: Qt.RightToLeft
                    spacing: 6

                    Button {
                        id: installAcceptBtn
                        visible: !installPopup.st.downloading
                        implicitHeight: 26
                        leftPadding: 10; rightPadding: 10
                        flat: true
                        onClicked: installPopup.installRequested()
                        contentItem: Text {
                            text: (installPopup.st.error ? "Try again" : "Download") +
                                  " (" + installPopup.st.downloadMB + " MB)"
                            font.pixelSize: 11
                            font.weight: Font.DemiBold
                            color: "#1e1e1e"
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: installAcceptBtn.hovered ? installPopup.accentHover : installPopup.accent
                        }
                    }

                    Button {
                        id: installDeclineBtn
                        implicitHeight: 26
                        leftPadding: 10; rightPadding: 10
                        flat: true
                        onClicked: installPopup.installDeclined()
                        contentItem: Text {
                            text: installPopup.st.downloading ? "Cancel" : "Not now"
                            font.pixelSize: 11
                            color: installDeclineBtn.hovered ? "#e8e6e3" : "#9a9795"
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: installDeclineBtn.hovered ? "#30ffffff" : "#18ffffff"
                            border.color: "#3a3a3a"; border.width: 1
                        }
                    }
                }
            }
        }
    }

    AiInstallPopup {
        id: haloInstallPopup
        st: compactEditor.haloState
        width: compactEditor.width - 16
        maxHeight: compactEditor.height - 56
        accent: compactEditor.haloAccent
        accentHover: compactEditor.haloAccentHover
        title: "Download halo removal?"
        whatYouGet: "Paint over the halo around a focus-stacked subject — the dark ring, ghost edge and glow — " +
                    "and FastStack rebuilds the background there from its surroundings. " +
                    "The subject itself is kept as it is."
        modelIntro: "Halo removal uses an AI inpainting model that is not part of FastStack:"
        modelLine: "• <b>LaMa inpainting model</b> — fills in background " +
                   "(Samsung AI Center, Apache-2.0 licence), from Hugging Face"
        goodToKnow: "• It runs on this computer and works offline after the download. Your photos are never uploaded.<br>" +
                    "• Each brush stroke takes roughly 10–30 seconds to process, on the CPU.<br>" +
                    "• The rebuilt background is generated from the surrounding pixels, not recorded by the camera: " +
                    "right for a blurred background, not where the background itself is what the photo documents.<br>" +
                    "• Both files are checked against published checksums before use. Deleting the folder above removes them."
        onInstallRequested: if (compactEditor.controllerRef) compactEditor.controllerRef.halo_install_accept()
        onInstallDeclined: if (compactEditor.controllerRef) compactEditor.controllerRef.halo_install_decline()
        onDismissed: compactEditor.focusKeyboardHandler()
    }

    AiInstallPopup {
        id: depthInstallPopup
        st: compactEditor.depthState
        width: compactEditor.width - 16
        maxHeight: compactEditor.height - 56
        accent: "#f59e0b"
        accentHover: "#fbbf24"
        title: "Download background selection?"
        whatYouGet: "FastStack works out which parts of the photo are far from the camera and selects them as a " +
                    "dodge &amp; burn layer, so the sliders change only the background. " +
                    "An Amount slider sets how much of the scene, back to front, is selected."
        modelIntro: "Background selection uses an AI depth model that is not part of FastStack:"
        modelLine: "• <b>Depth Anything V2 Small</b> — estimates how far away each part of a photo is " +
                   "(Yang et al., Apache-2.0 licence), from Hugging Face"
        goodToKnow: "• It runs on this computer and works offline after the download. Your photos are never uploaded.<br>" +
                      "• Estimating a photo's depth takes a few seconds, on the CPU, once each time the photo is opened.<br>" +
                      "• Depth is estimated from the single photo, not measured: it separates a subject from a distant background " +
                      "well, but not from the ground it sits on, and fine hairs come out soft. The brush fixes what it gets wrong.<br>" +
                      "• The download is checked against published checksums before use. Deleting the folder above removes it."
        onInstallRequested: if (compactEditor.controllerRef) compactEditor.controllerRef.depth_install_accept()
        onInstallDeclined: if (compactEditor.controllerRef) compactEditor.controllerRef.depth_install_decline()
        onDismissed: compactEditor.focusKeyboardHandler()
    }

    // Brush quick reference (the ? button in brush mode).
    Popup {
        id: brushHelpPopup
        x: 8
        y: 40
        width: compactEditor.width - 16
        height: Math.min(compactEditor.height - 56, brushHelpText.implicitHeight + 24)
        padding: 12
        modal: false
        focus: true
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        onClosed: compactEditor.focusKeyboardHandler()
        // Leaving brush mode (Done, Esc, Shift+D) takes the help with it.
        Connections {
            target: compactEditor
            function onBrushModeChanged() { if (!compactEditor.brushMode) brushHelpPopup.close() }
        }
        background: Rectangle {
            color: "#262626"
            radius: 6
            border.color: compactEditor.panelAccent
            border.width: 1
        }

        Flickable {
            anchors.fill: parent
            contentHeight: brushHelpText.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds

            Text {
                id: brushHelpText
                width: parent.width
                wrapMode: Text.WordWrap
                textFormat: Text.StyledText
                color: "#e8e6e3"
                font.pixelSize: 11
                linkColor: compactEditor.panelAccentHover
                text: compactEditor.stackMode ? compactEditor.stackHelpText : compactEditor.haloMode ? compactEditor.haloHelpText : "<b>Dodge &amp; Burn</b><br>" +
                      "Paint any of the slider effects onto part of the photo.<br><br>" +
                      "<b>Choosing the effect</b><br>" +
                      "• With <i>New strokes</i> selected, the orange sliders set the recipe for the next stroke (e.g. Exposure −30 to burn, +30 to dodge; mix in any sliders).<br>" +
                      "• If you change the sliders after painting, the next stroke starts a new layer, so earlier strokes keep their look.<br>" +
                      "• Click a layer to change its sliders after painting; all of its strokes update. Click it again (or <i>New strokes</i>) to go back.<br>" +
                      "• ◉ hides/shows a layer, × deletes it.<br><br>" +
                      "<b>Selecting the background</b><br>" +
                      "• <i>Bkgd</i> adds a layer that covers the background instead of brush strokes: FastStack estimates how far away each part of the photo is and selects the far parts.<br>" +
                      "• <i>Amount</i> sets how much is selected, from the farthest background towards the camera; <i>Softness</i> how gradually it fades in; <i>Keep sharp</i> keeps in-focus detail (stems, hairs) out of it. The mask shows while you drag.<br>" +
                      "• While the layer is selected the sliders set what happens to the background (e.g. Exposure −40 to darken it), and painting adds to the selection, right-drag removes from it.<br>" +
                      "• <i>Brush dodge &amp; burn on top</i> (or <i>New strokes</i>) goes back to ordinary dodge &amp; burn; click the Background layer to change it again.<br><br>" +
                      "<b>Painting</b><br>" +
                      "• Left-drag: paint one coat<br>" +
                      "• Painting over the same spot again adds nothing: strokes fill to one coat. With <i>Build up</i> on, each stroke adds a coat (2 coats = twice the recipe)<br>" +
                      "• Right-drag or Alt+drag: erase from the selected / last-painted layer<br>" +
                      "• Hardness: how soft the brush edge is (inner ring on the cursor = full strength)<br><br>" +
                      "<b>Keys</b><br>" +
                      "• <b>[ ]</b> brush size<br>" +
                      "• hold <b>Space</b>: show original &nbsp;·&nbsp; <b>Space</b>+drag or middle-drag: pan &nbsp;·&nbsp; scroll: zoom<br>" +
                      "• <b>Ctrl+Z</b>: undo last stroke<br>" +
                      "• <b>M</b>: toggle mask overlay &nbsp;·&nbsp; hold <b>Ctrl</b>: show it briefly<br>" +
                      "• <b>Shift+D</b> or <b>Esc</b>: leave dodge &amp; burn<br><br>" +
                      "<b>Good to know</b><br>" +
                      "• Reset clears the global sliders and all layers.<br>" +
                      "• Layers are saved with the edit; come back to the photo to change them.<br>" +
                      "• Strokes follow crop and rotation."
            }
        }
    }

    // Discard confirmation dialog
    Dialog {
        id: discardDialog
        title: "Discard Edits?"
        modal: true
        anchors.centerIn: parent
        width: Math.min(260, compactEditor.width - 16)
        standardButtons: Dialog.Yes | Dialog.No

        onAboutToShow: {
            if (compactEditor.controllerRef)
                compactEditor.controllerRef.dialog_opened("qml-compact-discard")
            if (compactEditor.controllerRef)
                compactEditor.controllerRef.release_auxiliary_navigation_hold(compactEditor)
        }
        onClosed: if (compactEditor.controllerRef) compactEditor.controllerRef.dialog_closed("qml-compact-discard")
        Component.onDestruction: if (compactEditor.controllerRef) compactEditor.controllerRef.dialog_closed("qml-compact-discard")

        Label {
            text: "You have unsaved edits.\nDiscard and close?"
            wrapMode: Text.WordWrap
        }

        onAccepted: {
            if (compactEditor.controllerRef) compactEditor.controllerRef.discard_edit_parameters()
            if (compactEditor.uiStateRef) compactEditor.uiStateRef.isEditorOpen = false
        }
    }

    ScrollView {
        id: editorScroll
        anchors.fill: parent
        anchors.margins: 8
        // Room for the scrollbar only while there is something to scroll: an
        // AsNeeded bar stays "visible" (just faded out) when everything fits,
        // which left a lopsided gap on the right.
        rightPadding: editorScroll.canScroll ? editorScroll.ScrollBar.vertical.width + 4 : 0
        // With nothing to scroll the bar is faded out but still sits over the
        // right edge of the content and takes its clicks (the right third of
        // the Auto buttons, the slider readouts), so it is only there while
        // it has its own gap to sit in.
        readonly property bool canScroll: editorScroll.ScrollBar.vertical.size < 1.0
        clip: true
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical.policy: ScrollBar.AsNeeded
        ScrollBar.vertical.visible: editorScroll.canScroll
        contentWidth: editorScroll.availableWidth

        ColumnLayout {
            id: editorColumn
            width: editorScroll.availableWidth
            spacing: 6

            // --- Header ---
            // The brush tools wrap (a Flow) and drop below the window buttons
            // when the panel is too narrow for one line, so the header never
            // decides how thin the window can be.
            Item {
                id: headerBar
                Layout.fillWidth: true
                readonly property real toolsLineWidth: brushModeBtn.implicitWidth + stackModeBtn.implicitWidth
                                                       + stackInputCombo.implicitWidth + haloModeBtn.implicitWidth
                                                       + depthSelectBtn.implicitWidth + 4 * toolsFlow.spacing
                readonly property bool oneLine: headerBar.width >= headerBar.toolsLineWidth + 4 + windowButtons.implicitWidth
                implicitWidth: windowButtons.implicitWidth
                implicitHeight: headerBar.oneLine
                                ? Math.max(toolsFlow.implicitHeight, windowButtons.implicitHeight)
                                : windowButtons.implicitHeight + 4 + toolsFlow.implicitHeight

                // Brush tools: dodge & burn ("Burn", Shift+D) and stack paint
                // with its input-frame picker.
                Flow {
                    id: toolsFlow
                    y: headerBar.oneLine ? 0 : windowButtons.implicitHeight + 4
                    // +1: a line exactly as wide as its buttons can round onto two.
                    width: headerBar.oneLine ? headerBar.toolsLineWidth + 1 : headerBar.width
                    spacing: 2

                    Button {
                        id: brushModeBtn
                        implicitHeight: 26
                        enabled: !compactEditor.cropActive
                        padding: 0
                        leftPadding: 6; rightPadding: 6
                        flat: true
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: compactEditor.recipeMode ? "Leave dodge & burn (Shift+D)" : "Dodge & burn brush (Shift+D)"
                        onClicked: {
                            if (compactEditor.controllerRef) compactEditor.controllerRef.toggle_local_brush_mode()
                            compactEditor.focusKeyboardHandler()
                        }
                        contentItem: Text {
                            text: "◐ Burn"
                            font.pixelSize: 11
                            font.weight: compactEditor.recipeMode ? Font.DemiBold : Font.Normal
                            color: compactEditor.recipeMode ? "#1e1e1e"
                                   : (brushModeBtn.hovered ? compactEditor.accentColorHover : compactEditor.textColor)
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: compactEditor.recipeMode ? compactEditor.accentColor
                                   : (brushModeBtn.hovered ? "#30ffffff" : "transparent")
                            border.color: compactEditor.recipeMode ? "transparent" : compactEditor.controlBorder
                            border.width: 1
                        }
                    }

                    // Stack paint: grey unless this is an in-camera stacked JPG
                    // whose input JPGs were found.
                    Button {
                        id: stackModeBtn
                        implicitHeight: 26
                        enabled: !compactEditor.cropActive && compactEditor.stackPaintAvailable
                        padding: 0
                        leftPadding: 6; rightPadding: 6
                        flat: true
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: compactEditor.stackMode ? "Leave stack paint" : "Stack paint: paint an input frame over the stack"
                        onClicked: {
                            if (compactEditor.controllerRef) compactEditor.controllerRef.toggle_stack_brush_mode()
                            compactEditor.focusKeyboardHandler()
                        }
                        contentItem: Text {
                            text: "Stack"
                            font.pixelSize: 11
                            font.weight: compactEditor.stackMode ? Font.DemiBold : Font.Normal
                            color: !stackModeBtn.enabled ? "#55524f"
                                   : compactEditor.stackMode ? "#1e1e1e"
                                   : (stackModeBtn.hovered ? compactEditor.stackAccentHover : compactEditor.textColor)
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: compactEditor.stackMode ? compactEditor.stackAccent
                                   : (stackModeBtn.hovered ? "#30ffffff" : "transparent")
                            border.color: compactEditor.stackMode ? "transparent"
                                          : (stackModeBtn.enabled ? compactEditor.controlBorder : "#18ffffff")
                            border.width: 1
                        }
                    }

                    // Which input frame stack paint reveals (1 = nearest focus).
                    ComboBox {
                        id: stackInputCombo
                        implicitWidth: 34; implicitHeight: 26
                        enabled: !compactEditor.cropActive && compactEditor.stackPaintAvailable
                        focusPolicy: Qt.NoFocus
                        model: compactEditor.uiStateRef ? compactEditor.uiStateRef.stackInputs : []
                        textRole: "label"
                        currentIndex: compactEditor.stackInputIndex
                        onActivated: function(index) {
                            var inputs = compactEditor.uiStateRef ? compactEditor.uiStateRef.stackInputs : []
                            if (compactEditor.controllerRef && index >= 0 && index < inputs.length)
                                compactEditor.controllerRef.set_stack_input(inputs[index].name)
                            currentIndex = Qt.binding(function() { return compactEditor.stackInputIndex })
                            compactEditor.focusKeyboardHandler()
                        }
                        ToolTip.visible: hovered && !stackInputCombo.popup.visible
                        ToolTip.delay: 500
                        ToolTip.text: compactEditor.stackInputLabel !== ""
                                      ? "Stack input to paint: " + compactEditor.stackInputLabel
                                      : "Stack input to paint"
                        contentItem: Text {
                            leftPadding: 4
                            text: stackInputCombo.currentIndex >= 0 && compactEditor.uiStateRef
                                  ? compactEditor.uiStateRef.stackInputs[stackInputCombo.currentIndex].short
                                  : "–"
                            font.pixelSize: 10
                            color: stackInputCombo.enabled ? compactEditor.textColor : "#55524f"
                            verticalAlignment: Text.AlignVCenter
                        }
                        indicator: Text {
                            x: stackInputCombo.width - width - 4
                            y: (stackInputCombo.height - height) / 2
                            text: "▾"
                            font.pixelSize: 9
                            color: stackInputCombo.enabled ? "#9a9795" : "#55524f"
                        }
                        background: Rectangle {
                            radius: 4
                            color: stackInputCombo.hovered && stackInputCombo.enabled ? "#30ffffff" : "transparent"
                            border.color: stackInputCombo.enabled ? compactEditor.controlBorder : "#18ffffff"
                            border.width: 1
                        }
                        delegate: ItemDelegate {
                            id: stackInputDelegate
                            required property var modelData
                            required property int index
                            width: stackInputCombo.popup.width - 4
                            height: 22
                            topPadding: 0; bottomPadding: 0  // room for the (elided) label
                            highlighted: stackInputCombo.highlightedIndex === stackInputDelegate.index
                            contentItem: Text {
                                text: stackInputDelegate.modelData.label
                                elide: Text.ElideRight
                                font.pixelSize: 10
                                color: stackInputDelegate.index === stackInputCombo.currentIndex ? compactEditor.stackAccentHover : "#e8e6e3"
                                verticalAlignment: Text.AlignVCenter
                            }
                            background: Rectangle {
                                color: stackInputDelegate.highlighted ? "#30ffffff" : "transparent"
                            }
                        }
                        popup: Popup {
                            y: stackInputCombo.height
                            // No wider than the window: margins keeps it on
                            // screen, but cannot shrink it.
                            width: Math.min(180, compactEditor.width - 8)
                            margins: 4
                            padding: 2
                            implicitHeight: contentItem.implicitHeight + 4
                            contentItem: ListView {
                                clip: true
                                implicitHeight: Math.min(contentHeight, 360)
                                model: stackInputCombo.popup.visible ? stackInputCombo.delegateModel : null
                                currentIndex: stackInputCombo.highlightedIndex
                                ScrollIndicator.vertical: ScrollIndicator { }
                            }
                            background: Rectangle {
                                color: "#262626"
                                radius: 4
                                border.color: "#3a3a3a"
                                border.width: 1
                            }
                        }
                    }

                    // Halo removal (downloads its model the first time).
                    Button {
                        id: haloModeBtn
                        implicitHeight: 26
                        enabled: !compactEditor.cropActive
                        padding: 0
                        leftPadding: 6; rightPadding: 6
                        flat: true
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: compactEditor.haloMode ? "Leave halo removal"
                                      : (compactEditor.haloState.installed ? "Remove halo: paint over a stacking halo"
                                         : "Remove halo: paint over a stacking halo (downloads an AI model the first time)")
                        onClicked: {
                            if (compactEditor.controllerRef) compactEditor.controllerRef.toggle_halo_brush_mode()
                            // The first press opens the download prompt, which keeps
                            // the focus (for Esc) until it is dismissed.
                            if (!haloInstallPopup.visible) compactEditor.focusKeyboardHandler()
                        }
                        contentItem: Text {
                            text: "Halo"
                            font.pixelSize: 11
                            font.weight: compactEditor.haloMode ? Font.DemiBold : Font.Normal
                            color: !haloModeBtn.enabled ? "#55524f"
                                   : compactEditor.haloMode ? "#1e1e1e"
                                   : (haloModeBtn.hovered ? compactEditor.haloAccentHover : compactEditor.textColor)
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: compactEditor.haloMode ? compactEditor.haloAccent
                                   : (haloModeBtn.hovered ? "#30ffffff" : "transparent")
                            border.color: compactEditor.haloMode ? "transparent"
                                          : (haloModeBtn.enabled ? compactEditor.controlBorder : "#18ffffff")
                            border.width: 1
                        }
                    }

                    // Select the background by depth: adds a dodge & burn
                    // layer masked by the photo's estimated depth (downloads
                    // its model the first time).
                    Button {
                        id: depthSelectBtn
                        implicitHeight: 26
                        enabled: !compactEditor.cropActive
                        padding: 0
                        leftPadding: 6; rightPadding: 6
                        flat: true
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: compactEditor.depthState.installed
                                      ? "Select the background by depth, as a dodge & burn layer"
                                      : "Select the background by depth (downloads an AI model the first time)"
                        onClicked: {
                            if (compactEditor.controllerRef) compactEditor.controllerRef.select_background()
                            if (!depthInstallPopup.visible) compactEditor.focusKeyboardHandler()
                        }
                        contentItem: Text {
                            text: "Bkgd"
                            font.pixelSize: 11
                            font.weight: compactEditor.depthLayerSelected ? Font.DemiBold : Font.Normal
                            color: !depthSelectBtn.enabled ? "#55524f"
                                   : (depthSelectBtn.hovered ? "#fbbf24" : compactEditor.textColor)
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: depthSelectBtn.hovered ? "#30ffffff" : "transparent"
                            border.color: compactEditor.depthLayerSelected ? "#f59e0b"
                                          : (depthSelectBtn.enabled ? compactEditor.controlBorder : "#18ffffff")
                            border.width: 1
                        }
                    }
                }

                // Rotate, expand and close stay in the top-right corner.
                Row {
                    id: windowButtons
                    anchors.right: parent.right
                    spacing: 4

                    Button {
                        id: rotateCcwBtn
                        implicitWidth: 26; implicitHeight: 26
                        enabled: !compactEditor.cropActive
                        padding: 0
                        flat: true
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: "Rotate counter-clockwise"
                        onClicked: {
                            compactEditor.ensureEditorLoaded("rotate-ccw")
                            if (compactEditor.controllerRef) compactEditor.controllerRef.rotate_image_ccw()
                        }
                        contentItem: Text {
                            text: "↺"
                            font.pixelSize: 16
                            color: rotateCcwBtn.hovered ? compactEditor.accentColorHover : compactEditor.textColor
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: rotateCcwBtn.hovered ? "#30ffffff" : "transparent"
                        }
                    }

                    Button {
                        id: rotateCwBtn
                        implicitWidth: 26; implicitHeight: 26
                        enabled: !compactEditor.cropActive
                        padding: 0
                        flat: true
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: "Rotate clockwise"
                        onClicked: {
                            compactEditor.ensureEditorLoaded("rotate-cw")
                            if (compactEditor.controllerRef) compactEditor.controllerRef.rotate_image_cw()
                        }
                        contentItem: Text {
                            text: "↻"
                            font.pixelSize: 16
                            color: rotateCwBtn.hovered ? compactEditor.accentColorHover : compactEditor.textColor
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: rotateCwBtn.hovered ? "#30ffffff" : "transparent"
                        }
                    }

                    // Expand button
                    Button {
                        id: expandBtn
                        implicitWidth: 26; implicitHeight: 26
                        enabled: !compactEditor.cropActive
                        padding: 0
                        flat: true
                        onClicked: {
                            compactEditor.ensureEditorLoaded("expand")
                            if (compactEditor.uiStateRef) compactEditor.uiStateRef.isEditorExpanded = true
                        }
                        contentItem: Text {
                            text: "⤢"
                            font.pixelSize: 16
                            color: compactEditor.textColor
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: expandBtn.hovered ? "#30ffffff" : "transparent"
                        }
                    }

                    // Close/discard button
                    Button {
                        id: discardBtn
                        implicitWidth: 26; implicitHeight: 26
                        padding: 0
                        flat: true
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: compactEditor.closeTooltip
                        onHoveredChanged: if (hovered) compactEditor.refreshCloseTooltip()
                        onClicked: compactEditor.requestClose()
                        contentItem: Text {
                            text: "✕"
                            font.pixelSize: 13
                            color: discardBtn.hovered ? "#ff6060" : compactEditor.mutedText
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 4
                            color: discardBtn.hovered ? "#40ff4040" : "transparent"
                        }
                    }
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: compactEditor.separatorColor }

            // --- Histogram Section ---
            RowLayout {
                Layout.fillWidth: true
                spacing: 4

                // Takes the row's spare width and elides in a thin panel.
                Text {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 0
                    text: "HISTOGRAM"
                    elide: Text.ElideRight
                    font.pixelSize: 9
                    font.weight: Font.DemiBold
                    font.letterSpacing: 1.0
                    color: "#9a9795"
                }

                // Tiny toggle for histogram mode
                Row {
                    spacing: 0

                    Rectangle {
                        width: 52; height: 16
                        radius: 2
                        color: compactSettings.overlaidHistogram ? "#2c2c2c" : "transparent"
                        border.color: "#3a3a3a"; border.width: 1

                        Text {
                            anchors.centerIn: parent
                            text: "Overlay"
                            font.pixelSize: 8
                            color: compactSettings.overlaidHistogram ? "#e8e6e3" : "#6b6764"
                        }

                        MouseArea {
                            anchors.fill: parent
                            onClicked: compactSettings.overlaidHistogram = true
                        }
                    }

                    Rectangle {
                        width: 48; height: 16
                        radius: 2
                        color: !compactSettings.overlaidHistogram ? "#2c2c2c" : "transparent"
                        border.color: "#3a3a3a"; border.width: 1

                        Text {
                            anchors.centerIn: parent
                            text: "R G B"
                            font.pixelSize: 8
                            color: !compactSettings.overlaidHistogram ? "#e8e6e3" : "#6b6764"
                        }

                        MouseArea {
                            anchors.fill: parent
                            onClicked: compactSettings.overlaidHistogram = false
                        }
                    }
                }
            }

            // Overlaid histogram
            Item {
                Layout.fillWidth: true
                Layout.preferredHeight: compactSettings.overlaidHistogram ? 100 : 0
                visible: compactSettings.overlaidHistogram

                OverlaidHistogram {
                    anchors.fill: parent
                    rData: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["r"] || []) : []
                    gData: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["g"] || []) : []
                    bData: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["b"] || []) : []
                    rClip: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["r_clip"] || 0) : 0
                    gClip: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["g_clip"] || 0) : 0
                    bClip: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["b_clip"] || 0) : 0
                    rPreClip: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["r_preclip"] || 0) : 0
                    gPreClip: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["g_preclip"] || 0) : 0
                    bPreClip: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["b_preclip"] || 0) : 0
                    gridLineColor: compactEditor.controlBorder
                }
            }

            // Stacked channel histograms (vertical stack for narrow panel)
            ColumnLayout {
                Layout.fillWidth: true
                visible: !compactSettings.overlaidHistogram
                spacing: 2

                SingleChannelHistogram {
                    Layout.fillWidth: true; Layout.preferredHeight: 50
                    channelName: "Red"; channelColor: "#e15050"
                    gridLineColor: compactEditor.controlBorder
                    dangerColor: "#40ff0000"; textColor: compactEditor.textColor; minimal: true
                    histogramData: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["r"] || []) : []
                    clipCount: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["r_clip"] || 0) : 0
                    preClipCount: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["r_preclip"] || 0) : 0
                }
                SingleChannelHistogram {
                    Layout.fillWidth: true; Layout.preferredHeight: 50
                    channelName: "Green"; channelColor: "#50e150"
                    gridLineColor: compactEditor.controlBorder
                    dangerColor: "#40ff0000"; textColor: compactEditor.textColor; minimal: true
                    histogramData: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["g"] || []) : []
                    clipCount: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["g_clip"] || 0) : 0
                    preClipCount: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["g_preclip"] || 0) : 0
                }
                SingleChannelHistogram {
                    Layout.fillWidth: true; Layout.preferredHeight: 50
                    channelName: "Blue"; channelColor: "#5050e1"
                    gridLineColor: compactEditor.controlBorder
                    dangerColor: "#40ff0000"; textColor: compactEditor.textColor; minimal: true
                    histogramData: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["b"] || []) : []
                    clipCount: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["b_clip"] || 0) : 0
                    preClipCount: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData["b_preclip"] || 0) : 0
                }
            }

            // Clip stats (only in channel mode; overlay mode has built-in stats)
            RowLayout {
                Layout.fillWidth: true
                spacing: 4
                visible: !compactSettings.overlaidHistogram

                Repeater {
                    model: [
                        { label: "R", preKey: "r_preclip", clipKey: "r_clip", dimColor: "#804040", hotColor: "#ff6060" },
                        { label: "G", preKey: "g_preclip", clipKey: "g_clip", dimColor: "#407040", hotColor: "#60ff60" },
                        { label: "B", preKey: "b_preclip", clipKey: "b_clip", dimColor: "#404080", hotColor: "#8080ff" },
                    ]

                    // Equal thirds whatever the counts; a thin panel elides them.
                    delegate: Column {
                        id: clipStat
                        required property var modelData
                        Layout.fillWidth: true
                        Layout.preferredWidth: 0
                        spacing: 0

                        Text {
                            width: clipStat.width
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                            text: modelData.label + " pre:" + (compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData[modelData.preKey] || 0) : 0)
                            font.pixelSize: 8; font.family: "IBM Plex Mono"
                            color: modelData.dimColor
                        }
                        Text {
                            property int clipVal: compactEditor.uiStateRef && compactEditor.uiStateRef.histogramData ? (compactEditor.uiStateRef.histogramData[modelData.clipKey] || 0) : 0
                            width: clipStat.width
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                            text: "clip:" + clipVal
                            font.pixelSize: 8; font.family: "IBM Plex Mono"
                            font.bold: clipVal > 0
                            color: clipVal > 0 ? modelData.hotColor : modelData.dimColor
                        }
                    }
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: compactEditor.separatorColor; Layout.topMargin: 2 }

            // --- DODGE & BURN (brush mode, Shift+D) ---
            // While this is shown, the LIGHT / COLOR sliders edit a local
            // recipe: the selected layer's, or the one new strokes get.
            ColumnLayout {
                id: brushPanel
                visible: compactEditor.brushMode
                Layout.fillWidth: true
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 4

                    // Takes the row's spare width and elides in a thin panel.
                    Text {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 0
                        text: compactEditor.stackMode ? "STACK PAINT" : compactEditor.haloMode ? "REMOVE HALO" : "DODGE & BURN"
                        elide: Text.ElideRight
                        font.pixelSize: 9
                        font.weight: Font.DemiBold
                        font.letterSpacing: 1.0
                        color: compactEditor.panelAccentHover
                    }

                    // Show-mask toggle (same as M).
                    CheckBox {
                        id: brushMaskToggle
                        text: "Mask"
                        padding: 0
                        checked: compactEditor.uiStateRef ? compactEditor.uiStateRef.localOverlayVisible : false
                        onToggled: {
                            if (compactEditor.controllerRef) compactEditor.controllerRef.toggle_local_overlay()
                            checked = Qt.binding(function() { return compactEditor.uiStateRef ? compactEditor.uiStateRef.localOverlayVisible : false })
                        }
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: "Show mask overlay (M)"
                        indicator: Rectangle {
                            implicitWidth: 12; implicitHeight: 12
                            x: 0; y: (brushMaskToggle.height - height) / 2
                            radius: 2
                            color: brushMaskToggle.checked ? compactEditor.panelAccent : "transparent"
                            border.color: brushMaskToggle.checked ? compactEditor.panelAccent : "#6a6866"
                            border.width: 1
                        }
                        contentItem: Text {
                            text: brushMaskToggle.text
                            leftPadding: 16
                            font.pixelSize: 9
                            color: brushMaskToggle.checked ? "#e8e6e3" : "#9a9795"
                            verticalAlignment: Text.AlignVCenter
                        }
                    }

                    Button {
                        id: brushHelpBtn
                        implicitWidth: 18; implicitHeight: 18
                        Layout.minimumWidth: 18; Layout.preferredWidth: 18; Layout.maximumWidth: 18
                        Layout.minimumHeight: 18; Layout.preferredHeight: 18; Layout.maximumHeight: 18
                        padding: 0
                        flat: true
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: compactEditor.stackMode ? "How stack paint works"
                                      : compactEditor.haloMode ? "How halo removal works" : "How dodge & burn works"
                        onClicked: brushHelpPopup.opened ? brushHelpPopup.close() : brushHelpPopup.open()
                        contentItem: Text {
                            text: "?"
                            font.pixelSize: 10
                            font.weight: Font.DemiBold
                            color: brushHelpBtn.hovered || brushHelpPopup.opened ? "#e8e6e3" : "#9a9795"
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 9
                            color: brushHelpBtn.hovered || brushHelpPopup.opened ? "#30ffffff" : "#18ffffff"
                            border.color: "#3a3a3a"; border.width: 1
                        }
                    }

                    Button {
                        id: brushDoneBtn
                        implicitWidth: 40; implicitHeight: 18
                        Layout.minimumWidth: 40; Layout.preferredWidth: 40; Layout.maximumWidth: 40
                        Layout.minimumHeight: 18; Layout.preferredHeight: 18; Layout.maximumHeight: 18
                        padding: 0
                        flat: true
                        ToolTip.visible: hovered
                        ToolTip.delay: 500
                        ToolTip.text: "Leave brush mode (Shift+D / Esc)"
                        onClicked: if (compactEditor.controllerRef) compactEditor.controllerRef.exit_local_brush_mode()
                        contentItem: Text {
                            text: "Done"
                            font.pixelSize: 9
                            color: brushDoneBtn.hovered ? "#e8e6e3" : "#9a9795"
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 2
                            color: brushDoneBtn.hovered ? "#30ffffff" : "#18ffffff"
                            border.color: "#3a3a3a"; border.width: 1
                        }
                    }
                }

                // Stack paint: the input frame new strokes reveal.
                Rectangle {
                    visible: compactEditor.stackMode
                    Layout.fillWidth: true
                    implicitHeight: 22
                    radius: 3
                    color: "#332dd4bf"
                    border.color: compactEditor.stackAccent
                    border.width: 1

                    Text {
                        anchors.fill: parent
                        anchors.leftMargin: 6
                        anchors.rightMargin: 6
                        verticalAlignment: Text.AlignVCenter
                        text: "Painting from: " + compactEditor.stackInputLabel
                        color: compactEditor.textColor
                        font.pixelSize: 10
                        elide: Text.ElideRight
                    }
                }

                // Halo removal: what to do, or that a stroke is being worked on.
                Rectangle {
                    visible: compactEditor.haloMode
                    Layout.fillWidth: true
                    implicitHeight: haloStatusText.implicitHeight + 8
                    radius: 3
                    color: "#3338bdf8"
                    border.color: compactEditor.haloAccent
                    border.width: 1

                    Text {
                        id: haloStatusText
                        anchors.fill: parent
                        anchors.margins: 4
                        anchors.leftMargin: 6
                        verticalAlignment: Text.AlignVCenter
                        wrapMode: Text.WordWrap
                        text: compactEditor.haloState.busy
                              ? "Removing halo… the photo updates when it is done."
                              : "Paint over the halo, a little onto the subject's edge."
                        color: compactEditor.textColor
                        font.pixelSize: 10
                    }
                }

                // The recipe the next new layer gets. Selected whenever no
                // layer is being edited.
                Rectangle {
                    id: newStrokesRow
                    visible: !compactEditor.stackMode && !compactEditor.haloMode
                    readonly property bool selected: !compactEditor.uiStateRef || compactEditor.uiStateRef.localEditingLayerId === ""
                    Layout.fillWidth: true
                    implicitHeight: 22
                    radius: 3
                    color: newStrokesRow.selected ? "#33f59e0b" : "transparent"
                    border.color: newStrokesRow.selected ? compactEditor.panelAccent : "#30ffffff"
                    border.width: 1

                    Text {
                        anchors.fill: parent
                        anchors.leftMargin: 6
                        anchors.rightMargin: 6
                        verticalAlignment: Text.AlignVCenter
                        text: compactEditor.depthLayerSelected
                              ? "New strokes: click here to brush dodge & burn"
                              : "New strokes: " + (compactEditor.uiStateRef ? compactEditor.uiStateRef.localBrushSummary : "")
                        color: compactEditor.textColor
                        font.pixelSize: 10
                        elide: Text.ElideRight
                    }

                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            if (compactEditor.controllerRef) compactEditor.controllerRef.select_local_layer("")
                            compactEditor.focusKeyboardHandler()
                        }
                    }
                }

                Repeater {
                    model: compactEditor.uiStateRef ? compactEditor.uiStateRef.localLayers : []

                    delegate: Rectangle {
                        id: layerRow
                        required property var modelData
                        readonly property bool isStack: layerRow.modelData.kind === "stack"
                        readonly property bool isHalo: layerRow.modelData.kind === "halo"
                        // Each tool lists only its own layers.
                        visible: compactEditor.stackMode ? layerRow.isStack
                                 : compactEditor.haloMode ? layerRow.isHalo
                                 : (!layerRow.isStack && !layerRow.isHalo)
                        Layout.fillWidth: true
                        implicitHeight: 22
                        radius: 3
                        color: layerRow.modelData.editing ? "#33f59e0b" : (layerMouse.containsMouse ? "#14ffffff" : "transparent")
                        border.color: layerRow.modelData.editing ? compactEditor.panelAccent
                                      : (layerRow.modelData.active ? "#60f59e0b" : "#30ffffff")
                        border.width: 1

                        MouseArea {
                            id: layerMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (compactEditor.controllerRef) {
                                    // A stack layer has no recipe: clicking it
                                    // picks its frame for the next strokes.
                                    if (layerRow.isStack) compactEditor.controllerRef.set_stack_input(layerRow.modelData.source)
                                    else if (!layerRow.isHalo) compactEditor.controllerRef.select_local_layer(layerRow.modelData.id)
                                }
                                compactEditor.focusKeyboardHandler()
                            }
                        }

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 2
                            anchors.rightMargin: 2
                            spacing: 4

                            Text {
                                Layout.preferredWidth: 18
                                horizontalAlignment: Text.AlignHCenter
                                text: layerRow.modelData.visible ? "◉" : "○"
                                color: layerRow.modelData.visible ? "#e8e6e3" : compactEditor.mutedText
                                font.pixelSize: 11
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (compactEditor.controllerRef) compactEditor.controllerRef.set_local_layer_visible(layerRow.modelData.id, !layerRow.modelData.visible)
                                }
                            }

                            Text {
                                text: layerRow.modelData.name
                                color: layerRow.modelData.visible ? compactEditor.textColor : compactEditor.mutedText
                                font.pixelSize: 10
                                font.weight: Font.DemiBold
                            }

                            Text {
                                Layout.fillWidth: true
                                text: layerRow.modelData.summary
                                color: "#9a9795"
                                font.pixelSize: 9
                                elide: Text.ElideRight
                            }

                            Text {
                                Layout.preferredWidth: 16
                                horizontalAlignment: Text.AlignHCenter
                                text: "×"
                                color: deleteMouse.containsMouse ? "#ff8080" : "#9a9795"
                                font.pixelSize: 13
                                MouseArea {
                                    id: deleteMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (compactEditor.controllerRef) compactEditor.controllerRef.delete_local_layer(layerRow.modelData.id)
                                }
                            }
                        }
                    }
                }

                // Background selection: how much of the scene the selected
                // depth layer covers. Outside the layer Repeater, whose
                // delegates are rebuilt on every change (it would drop a drag).
                Rectangle {
                    visible: compactEditor.depthLayerSelected
                    Layout.fillWidth: true
                    implicitHeight: depthPanelColumn.implicitHeight + 10
                    radius: 3
                    color: "#1af59e0b"
                    border.color: "#60f59e0b"
                    border.width: 1

                    ColumnLayout {
                        id: depthPanelColumn
                        anchors.fill: parent
                        anchors.margins: 5
                        anchors.leftMargin: 6
                        anchors.rightMargin: 6
                        spacing: 2

                        Text {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            color: compactEditor.textColor
                            font.pixelSize: 10
                            text: compactEditor.depthState.busy ? "Background: estimating depth…"
                                  : compactEditor.depthState.failed ? "Background: " + compactEditor.depthState.failed
                                  : !compactEditor.depthState.ready ? "Background: waiting for the depth map…"
                                  : "Background: the sliders above change what is selected."
                        }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: compactEditor.narrowLayout ? 3 : 6

                        Text {
                            Layout.preferredWidth: Math.min(64, compactEditor.sliderLabelWidth)
                            elide: Text.ElideRight
                            text: "Amount"
                            color: compactEditor.textColor
                            font.pixelSize: 11
                        }

                        Slider {
                            id: depthAmountSlider
                            Layout.preferredHeight: 20
                            Layout.fillWidth: true
                            focusPolicy: Qt.NoFocus
                            from: 0; to: 100
                            ToolTip.visible: hovered && !pressed
                            ToolTip.delay: 500
                            ToolTip.text: "How much of the scene is selected, from the farthest background (low) towards the camera (high)"
                            background: Rectangle {
                                x: depthAmountSlider.leftPadding
                                y: depthAmountSlider.topPadding + depthAmountSlider.availableHeight / 2 - height / 2
                                width: depthAmountSlider.availableWidth
                                height: 4; radius: 2
                                color: "#2e2e2e"; border.color: "#383838"; border.width: 1
                                Rectangle {
                                    width: depthAmountSlider.visualPosition * parent.width
                                    height: parent.height; radius: 2
                                    color: compactEditor.panelAccent; opacity: 0.6
                                }
                            }
                            handle: Rectangle {
                                x: depthAmountSlider.leftPadding + depthAmountSlider.visualPosition * (depthAmountSlider.availableWidth - width)
                                y: depthAmountSlider.topPadding + depthAmountSlider.availableHeight / 2 - height / 2
                                width: 10; height: 10; radius: 5
                                color: "#e8e6e3"
                                border.color: depthAmountSlider.pressed ? compactEditor.panelAccent : "#5a5755"
                                border.width: 1
                            }
                            Binding {
                                target: depthAmountSlider
                                property: "value"
                                when: !depthAmountSlider.pressed
                                value: (compactEditor.depthState.amount || 0) * 100
                            }
                            onMoved: if (compactEditor.controllerRef) compactEditor.controllerRef.set_depth_param("amount", value / 100)
                            // The mask shows while dragging: a layer whose
                            // sliders are all at zero changes nothing itself.
                            onPressedChanged: {
                                if (compactEditor.controllerRef) compactEditor.controllerRef.set_depth_slider_active(pressed)
                                if (!pressed) compactEditor.focusKeyboardHandler()
                            }
                        }

                        Text {
                            Layout.preferredWidth: compactEditor.narrowLayout ? 26 : 32
                            horizontalAlignment: Text.AlignRight
                            text: Math.round(depthAmountSlider.value)
                            font.family: "IBM Plex Mono"
                            font.pixelSize: 10
                            color: "#e8e6e3"
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: compactEditor.narrowLayout ? 3 : 6

                        Text {
                            Layout.preferredWidth: Math.min(64, compactEditor.sliderLabelWidth)
                            elide: Text.ElideRight
                            text: "Softness"
                            color: compactEditor.textColor
                            font.pixelSize: 11
                        }

                        Slider {
                            id: depthFeatherSlider
                            Layout.preferredHeight: 20
                            Layout.fillWidth: true
                            focusPolicy: Qt.NoFocus
                            from: 0; to: 100
                            ToolTip.visible: hovered && !pressed
                            ToolTip.delay: 500
                            ToolTip.text: "How gradually the selection fades in across its near edge"
                            background: Rectangle {
                                x: depthFeatherSlider.leftPadding
                                y: depthFeatherSlider.topPadding + depthFeatherSlider.availableHeight / 2 - height / 2
                                width: depthFeatherSlider.availableWidth
                                height: 4; radius: 2
                                color: "#2e2e2e"; border.color: "#383838"; border.width: 1
                                Rectangle {
                                    width: depthFeatherSlider.visualPosition * parent.width
                                    height: parent.height; radius: 2
                                    color: compactEditor.panelAccent; opacity: 0.6
                                }
                            }
                            handle: Rectangle {
                                x: depthFeatherSlider.leftPadding + depthFeatherSlider.visualPosition * (depthFeatherSlider.availableWidth - width)
                                y: depthFeatherSlider.topPadding + depthFeatherSlider.availableHeight / 2 - height / 2
                                width: 10; height: 10; radius: 5
                                color: "#e8e6e3"
                                border.color: depthFeatherSlider.pressed ? compactEditor.panelAccent : "#5a5755"
                                border.width: 1
                            }
                            Binding {
                                target: depthFeatherSlider
                                property: "value"
                                when: !depthFeatherSlider.pressed
                                value: (compactEditor.depthState.feather || 0) * 100
                            }
                            onMoved: if (compactEditor.controllerRef) compactEditor.controllerRef.set_depth_param("feather", value / 100)
                            // The mask shows while dragging: a layer whose
                            // sliders are all at zero changes nothing itself.
                            onPressedChanged: {
                                if (compactEditor.controllerRef) compactEditor.controllerRef.set_depth_slider_active(pressed)
                                if (!pressed) compactEditor.focusKeyboardHandler()
                            }
                        }

                        Text {
                            Layout.preferredWidth: compactEditor.narrowLayout ? 26 : 32
                            horizontalAlignment: Text.AlignRight
                            text: Math.round(depthFeatherSlider.value)
                            font.family: "IBM Plex Mono"
                            font.pixelSize: 10
                            color: "#e8e6e3"
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: compactEditor.narrowLayout ? 3 : 6

                        Text {
                            Layout.preferredWidth: Math.min(64, compactEditor.sliderLabelWidth)
                            elide: Text.ElideRight
                            text: "Keep sharp"
                            color: compactEditor.textColor
                            font.pixelSize: 11
                        }

                        Slider {
                            id: depthKeepSharpSlider
                            Layout.preferredHeight: 20
                            Layout.fillWidth: true
                            focusPolicy: Qt.NoFocus
                            from: 0; to: 100
                            ToolTip.visible: hovered && !pressed
                            ToolTip.delay: 500
                            ToolTip.text: "How much in-focus detail (stems, hairs, bark) is kept out of the selection, whatever its depth"
                            background: Rectangle {
                                x: depthKeepSharpSlider.leftPadding
                                y: depthKeepSharpSlider.topPadding + depthKeepSharpSlider.availableHeight / 2 - height / 2
                                width: depthKeepSharpSlider.availableWidth
                                height: 4; radius: 2
                                color: "#2e2e2e"; border.color: "#383838"; border.width: 1
                                Rectangle {
                                    width: depthKeepSharpSlider.visualPosition * parent.width
                                    height: parent.height; radius: 2
                                    color: compactEditor.panelAccent; opacity: 0.6
                                }
                            }
                            handle: Rectangle {
                                x: depthKeepSharpSlider.leftPadding + depthKeepSharpSlider.visualPosition * (depthKeepSharpSlider.availableWidth - width)
                                y: depthKeepSharpSlider.topPadding + depthKeepSharpSlider.availableHeight / 2 - height / 2
                                width: 10; height: 10; radius: 5
                                color: "#e8e6e3"
                                border.color: depthKeepSharpSlider.pressed ? compactEditor.panelAccent : "#5a5755"
                                border.width: 1
                            }
                            Binding {
                                target: depthKeepSharpSlider
                                property: "value"
                                when: !depthKeepSharpSlider.pressed
                                value: (compactEditor.depthState.keep_sharp || 0) * 100
                            }
                            onMoved: if (compactEditor.controllerRef) compactEditor.controllerRef.set_depth_param("keep_sharp", value / 100)
                            // The mask shows while dragging: a layer whose
                            // sliders are all at zero changes nothing itself.
                            onPressedChanged: {
                                if (compactEditor.controllerRef) compactEditor.controllerRef.set_depth_slider_active(pressed)
                                if (!pressed) compactEditor.focusKeyboardHandler()
                            }
                        }

                        Text {
                            Layout.preferredWidth: compactEditor.narrowLayout ? 26 : 32
                            horizontalAlignment: Text.AlignRight
                            text: Math.round(depthKeepSharpSlider.value)
                            font.family: "IBM Plex Mono"
                            font.pixelSize: 10
                            color: "#e8e6e3"
                        }
                    }

                        // Back to ordinary dodge & burn: the sliders set new
                        // brush strokes again, painted on their own layers.
                        Button {
                            id: depthDoneBtn
                            Layout.fillWidth: true
                            Layout.topMargin: 2
                            implicitHeight: 22
                            verticalPadding: 0  // room for the (elided) label
                            flat: true
                            focusPolicy: Qt.NoFocus
                            ToolTip.visible: hovered
                            ToolTip.delay: 500
                            ToolTip.text: "Leave the background layer: the sliders set new brush strokes again, painted on top"
                            onClicked: {
                                if (compactEditor.controllerRef) compactEditor.controllerRef.paint_dodge_burn()
                                compactEditor.focusKeyboardHandler()
                            }
                            contentItem: Text {
                                text: "Brush dodge & burn on top  →"
                                elide: Text.ElideRight
                                font.pixelSize: 10
                                color: depthDoneBtn.hovered ? "#1e1e1e" : "#fbbf24"
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                            }
                            background: Rectangle {
                                radius: 3
                                color: depthDoneBtn.hovered ? "#f59e0b" : "transparent"
                                border.color: "#f59e0b"
                                border.width: 1
                            }
                        }
                    }
                }

                // Brush size (log scale: 0.2% .. 25% of the image diagonal)
                // and hardness.
                RowLayout {
                    Layout.fillWidth: true
                    spacing: compactEditor.narrowLayout ? 3 : 6

                    Text {
                        Layout.preferredWidth: compactEditor.sliderLabelWidth
                        elide: Text.ElideRight
                        text: "Size  [ ]"
                        color: compactEditor.textColor
                        font.pixelSize: 11
                    }

                    Slider {
                        id: brushSizeSlider
                        Layout.preferredHeight: 20
                        background: Rectangle {
                            x: brushSizeSlider.leftPadding
                            y: brushSizeSlider.topPadding + brushSizeSlider.availableHeight / 2 - height / 2
                            width: brushSizeSlider.availableWidth
                            height: 4; radius: 2
                            color: "#2e2e2e"; border.color: "#383838"; border.width: 1
                            Rectangle {
                                width: brushSizeSlider.visualPosition * parent.width
                                height: parent.height; radius: 2
                                color: compactEditor.panelAccent; opacity: 0.6
                            }
                        }
                        handle: Rectangle {
                            x: brushSizeSlider.leftPadding + brushSizeSlider.visualPosition * (brushSizeSlider.availableWidth - width)
                            y: brushSizeSlider.topPadding + brushSizeSlider.availableHeight / 2 - height / 2
                            width: 10; height: 10; radius: 5
                            color: "#e8e6e3"
                            border.color: brushSizeSlider.pressed ? compactEditor.panelAccent : "#5a5755"
                            border.width: 1
                        }
                        readonly property real minRadius: 0.002
                        readonly property real maxRadius: 0.25
                        Layout.fillWidth: true
                        focusPolicy: Qt.NoFocus
                        from: 0; to: 100
                        function radiusFromValue(v) { return minRadius * Math.pow(maxRadius / minRadius, v / 100) }
                        Binding {
                            target: brushSizeSlider
                            property: "value"
                            when: !brushSizeSlider.pressed
                            value: compactEditor.uiStateRef
                                   ? 100 * Math.log(compactEditor.uiStateRef.brushRadius / brushSizeSlider.minRadius) / Math.log(brushSizeSlider.maxRadius / brushSizeSlider.minRadius)
                                   : 50
                        }
                        onMoved: if (compactEditor.controllerRef) compactEditor.controllerRef.set_brush_radius(radiusFromValue(value))
                    }

                    Text {
                        Layout.preferredWidth: compactEditor.narrowLayout ? 26 : 32
                        horizontalAlignment: Text.AlignRight
                        text: compactEditor.uiStateRef ? (compactEditor.uiStateRef.brushRadius * 100).toFixed(1) : ""
                        font.family: "IBM Plex Mono"
                        font.pixelSize: 10
                        color: "#e8e6e3"
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: compactEditor.narrowLayout ? 3 : 6

                    Text {
                        Layout.preferredWidth: compactEditor.sliderLabelWidth
                        elide: Text.ElideRight
                        text: "Hardness"
                        color: compactEditor.textColor
                        font.pixelSize: 11
                    }

                    Slider {
                        id: brushHardnessSlider
                        Layout.preferredHeight: 20
                        background: Rectangle {
                            x: brushHardnessSlider.leftPadding
                            y: brushHardnessSlider.topPadding + brushHardnessSlider.availableHeight / 2 - height / 2
                            width: brushHardnessSlider.availableWidth
                            height: 4; radius: 2
                            color: "#2e2e2e"; border.color: "#383838"; border.width: 1
                            Rectangle {
                                width: brushHardnessSlider.visualPosition * parent.width
                                height: parent.height; radius: 2
                                color: compactEditor.panelAccent; opacity: 0.6
                            }
                        }
                        handle: Rectangle {
                            x: brushHardnessSlider.leftPadding + brushHardnessSlider.visualPosition * (brushHardnessSlider.availableWidth - width)
                            y: brushHardnessSlider.topPadding + brushHardnessSlider.availableHeight / 2 - height / 2
                            width: 10; height: 10; radius: 5
                            color: "#e8e6e3"
                            border.color: brushHardnessSlider.pressed ? compactEditor.panelAccent : "#5a5755"
                            border.width: 1
                        }
                        Layout.fillWidth: true
                        focusPolicy: Qt.NoFocus
                        from: 0; to: 100
                        Binding {
                            target: brushHardnessSlider
                            property: "value"
                            when: !brushHardnessSlider.pressed
                            value: compactEditor.uiStateRef ? compactEditor.uiStateRef.brushHardness * 100 : 50
                        }
                        onMoved: if (compactEditor.controllerRef) compactEditor.controllerRef.set_brush_hardness(value / 100)
                    }

                    Text {
                        Layout.preferredWidth: compactEditor.narrowLayout ? 26 : 32
                        horizontalAlignment: Text.AlignRight
                        text: compactEditor.uiStateRef ? Math.round(compactEditor.uiStateRef.brushHardness * 100) : ""
                        font.family: "IBM Plex Mono"
                        font.pixelSize: 10
                        color: "#e8e6e3"
                    }
                }

                // Dodge & burn only: overlapping strokes add coats, or fill to one coat.
                CheckBox {
                    id: brushBuildUpToggle
                    visible: !compactEditor.stackMode && !compactEditor.haloMode
                    Layout.fillWidth: true
                    text: "Build up"
                    padding: 0
                    focusPolicy: Qt.NoFocus
                    checked: compactEditor.uiStateRef ? compactEditor.uiStateRef.brushBuildUp : false
                    onToggled: {
                        if (compactEditor.controllerRef) compactEditor.controllerRef.set_brush_build_up(checked)
                        checked = Qt.binding(function() { return compactEditor.uiStateRef ? compactEditor.uiStateRef.brushBuildUp : false })
                    }
                    ToolTip.visible: hovered
                    ToolTip.delay: 500
                    ToolTip.text: "On: each stroke adds another coat, so painting over a spot again strengthens it.\nOff: strokes fill up to one coat, so you can touch up a mask's edge without strengthening what is already painted."
                    indicator: Rectangle {
                        implicitWidth: 12; implicitHeight: 12
                        x: 0; y: (brushBuildUpToggle.height - height) / 2
                        radius: 2
                        color: brushBuildUpToggle.checked ? compactEditor.panelAccent : "transparent"
                        border.color: brushBuildUpToggle.checked ? compactEditor.panelAccent : "#6a6866"
                        border.width: 1
                    }
                    contentItem: Text {
                        text: brushBuildUpToggle.text
                        leftPadding: 16
                        elide: Text.ElideRight
                        font.pixelSize: 10
                        color: brushBuildUpToggle.checked ? "#e8e6e3" : "#9a9795"
                        verticalAlignment: Text.AlignVCenter
                    }
                }

                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: "Drag to paint, right-drag to erase. Press ? for all controls."
                    color: compactEditor.mutedText
                    font.pixelSize: 9
                }

                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 1; color: compactEditor.separatorColor; Layout.topMargin: 2 }
            }

            // --- LIGHT Section ---
            RowLayout {
                Layout.fillWidth: true
                Layout.topMargin: 2
                spacing: 4

                Text {
                    text: "LIGHT"
                    font.pixelSize: 9
                    font.weight: Font.DemiBold
                    font.letterSpacing: 1.0
                    color: "#9a9795"
                }

                Item { Layout.fillWidth: true }

                Button {
                    id: autoLevelsBtn
                    visible: !compactEditor.recipeMode  // auto tools act on the global edit
                    implicitWidth: 36; implicitHeight: 16
                    // Draw the box over the whole clickable area (Material insets
                    // it 6px top and bottom, leaving a 4px sliver) and centre the
                    // label in it (Material's verticalPadding outranks padding).
                    topInset: 0; bottomInset: 0
                    verticalPadding: 0
                    Layout.minimumWidth: 36; Layout.preferredWidth: 36; Layout.maximumWidth: 36
                    Layout.minimumHeight: 16; Layout.preferredHeight: 16; Layout.maximumHeight: 16
                    enabled: !compactEditor.cropActive
                    padding: 0
                    flat: true
                    onClicked: {
                        compactEditor.ensureEditorLoaded("auto-levels")
                        if (compactEditor.controllerRef) compactEditor.controllerRef.auto_levels()
                        compactEditor.updatePulse++
                    }
                    contentItem: Text {
                        text: "Auto"
                        font.pixelSize: 8
                        color: autoLevelsBtn.hovered ? "#e8e6e3" : "#9a9795"
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: 2
                        color: autoLevelsBtn.hovered ? "#30ffffff" : "#18ffffff"
                        border.color: "#3a3a3a"; border.width: 1
                    }
                }
            }

            ListModel {
                id: lightModel
                ListElement { name: "Exposure"; key: "exposure"; min: -100; max: 100 }
                ListElement { name: "Brightness"; key: "brightness"; min: -100; max: 100 }
                ListElement { name: "Contrast"; key: "contrast"; min: -100; max: 100 }
                ListElement { name: "Highlights"; key: "highlights"; min: -100; max: 100 }
                ListElement { name: "Whites"; key: "whites"; min: -100; max: 300 }
                ListElement { name: "Shadows"; key: "shadows"; min: -100; max: 100 }
                ListElement { name: "Blacks"; key: "blacks"; min: -300; max: 100 }
            }
            Repeater { model: lightModel; delegate: compactSlider }

            Rectangle { Layout.fillWidth: true; height: 1; color: compactEditor.separatorColor; Layout.topMargin: 4 }

            // --- COLOR Section ---
            RowLayout {
                id: colorHeader
                // Three buttons beside the title: slimmer when space is short.
                readonly property int buttonWidth: compactEditor.narrowLayout ? 26 : 36
                Layout.fillWidth: true
                Layout.topMargin: 2
                spacing: compactEditor.narrowLayout ? 3 : 4

                Text {
                    text: "COLOR"
                    font.pixelSize: 9
                    font.weight: Font.DemiBold
                    font.letterSpacing: 1.0
                    color: "#9a9795"
                    // Shortened when a wide font leaves no room beside the
                    // buttons (Windows, with the scroll bar showing).
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                }

                Button {
                    id: autoWbBtn
                    visible: !compactEditor.recipeMode  // auto tools act on the global edit
                    implicitWidth: colorHeader.buttonWidth; implicitHeight: 16
                    // Draw the box over the whole clickable area (Material insets
                    // it 6px top and bottom, leaving a 4px sliver) and centre the
                    // label in it (Material's verticalPadding outranks padding).
                    topInset: 0; bottomInset: 0
                    verticalPadding: 0
                    Layout.minimumWidth: colorHeader.buttonWidth; Layout.preferredWidth: colorHeader.buttonWidth; Layout.maximumWidth: colorHeader.buttonWidth
                    Layout.minimumHeight: 16; Layout.preferredHeight: 16; Layout.maximumHeight: 16
                    enabled: !compactEditor.cropActive
                    padding: 0
                    flat: true
                    onClicked: {
                        compactEditor.ensureEditorLoaded("auto-white-balance")
                        if (compactEditor.controllerRef) compactEditor.controllerRef.auto_white_balance()
                        compactEditor.updatePulse++
                    }
                    contentItem: Text {
                        text: "Auto"
                        font.pixelSize: 8
                        color: autoWbBtn.hovered ? "#e8e6e3" : "#9a9795"
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: 2
                        color: autoWbBtn.hovered ? "#30ffffff" : "#18ffffff"
                        border.color: "#3a3a3a"; border.width: 1
                    }
                }

                // Targeted white balance: click a white or grey spot.
                Button {
                    id: pickWbBtn
                    visible: !compactEditor.recipeMode  // sets the global edit, like Auto
                    implicitWidth: colorHeader.buttonWidth; implicitHeight: 16
                    // Same box as Auto (see autoLevelsBtn for the insets).
                    topInset: 0; bottomInset: 0
                    verticalPadding: 0
                    Layout.minimumWidth: colorHeader.buttonWidth; Layout.preferredWidth: colorHeader.buttonWidth; Layout.maximumWidth: colorHeader.buttonWidth
                    Layout.minimumHeight: 16; Layout.preferredHeight: 16; Layout.maximumHeight: 16
                    enabled: !compactEditor.cropActive
                    padding: 0
                    flat: true
                    ToolTip.visible: hovered
                    ToolTip.delay: 500
                    ToolTip.text: compactEditor.wbPicking
                                  ? "Stop picking white balance (Esc)"
                                  : "Pick white balance: click a white or grey spot in the photo to make it neutral. [ ] sets the spot size"
                    onClicked: {
                        compactEditor.ensureEditorLoaded("pick-white-balance")
                        if (compactEditor.controllerRef) compactEditor.controllerRef.toggle_white_balance_pick()
                        compactEditor.focusKeyboardHandler()
                    }
                    contentItem: Text {
                        text: "Pick"
                        font.pixelSize: 8
                        font.weight: compactEditor.wbPicking ? Font.DemiBold : Font.Normal
                        color: compactEditor.wbPicking ? "#ffffff"
                               : (pickWbBtn.hovered ? "#e8e6e3" : "#9a9795")
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: 2
                        color: compactEditor.wbPicking ? compactEditor.accentColor
                               : (pickWbBtn.hovered ? "#30ffffff" : "#18ffffff")
                        border.color: compactEditor.wbPicking ? "transparent" : "#3a3a3a"
                        border.width: 1
                    }
                }

                // White balance from a ColorChecker in the photo.
                Button {
                    id: chartWbBtn
                    visible: !compactEditor.recipeMode  // sets the global edit, like Auto
                    implicitWidth: colorHeader.buttonWidth; implicitHeight: 16
                    // Same box as Auto (see autoLevelsBtn for the insets).
                    topInset: 0; bottomInset: 0
                    verticalPadding: 0
                    Layout.minimumWidth: colorHeader.buttonWidth; Layout.preferredWidth: colorHeader.buttonWidth; Layout.maximumWidth: colorHeader.buttonWidth
                    Layout.minimumHeight: 16; Layout.preferredHeight: 16; Layout.maximumHeight: 16
                    enabled: !compactEditor.cropActive
                    padding: 0
                    flat: true
                    ToolTip.visible: hovered
                    ToolTip.delay: 500
                    ToolTip.text: "Find the color chart (ColorChecker) in this photo and set white balance from its greys. "
                                  + "Then Actions > Apply Color Chart to Batch corrects photos taken in the same light"
                    onClicked: {
                        compactEditor.ensureEditorLoaded("color-chart")
                        if (compactEditor.controllerRef) compactEditor.controllerRef.use_color_chart()
                        compactEditor.focusKeyboardHandler()
                    }
                    contentItem: Text {
                        text: "Chart"
                        font.pixelSize: 8
                        color: chartWbBtn.hovered ? "#e8e6e3" : "#9a9795"
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        radius: 2
                        color: chartWbBtn.hovered ? "#30ffffff" : "#18ffffff"
                        border.color: "#3a3a3a"; border.width: 1
                    }
                }
            }

            ListModel {
                id: colorModel
                ListElement { name: "Temp (B/Y)"; key: "white_balance_by"; min: -100; max: 100 }
                ListElement { name: "Tint (G/M)"; key: "white_balance_mg"; min: -100; max: 100 }
                ListElement { name: "Vibrance"; key: "vibrance"; min: -100; max: 100 }
            }
            Repeater { model: colorModel; delegate: compactSlider }

            // --- COLOR MIX Section (per-hue saturation) ---
            // Eight hue bands; collapsed by default to keep the narrow panel tidy.
            MouseArea {
                Layout.fillWidth: true
                Layout.topMargin: 4
                implicitHeight: 16
                cursorShape: Qt.PointingHandCursor
                onClicked: compactEditor.colorMixExpanded = !compactEditor.colorMixExpanded

                Text {
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    text: (compactEditor.colorMixExpanded ? "▾ " : "▸ ") + "COLOR MIX"
                    font.pixelSize: 9
                    font.weight: Font.DemiBold
                    font.letterSpacing: 1.0
                    color: "#9a9795"
                }
            }

            ListModel {
                id: colorMixModel
                ListElement { name: "Red"; key: "color_sat_red"; min: -100; max: 100 }
                ListElement { name: "Orange"; key: "color_sat_orange"; min: -100; max: 100 }
                ListElement { name: "Yellow"; key: "color_sat_yellow"; min: -100; max: 100 }
                ListElement { name: "Green"; key: "color_sat_green"; min: -100; max: 100 }
                ListElement { name: "Aqua"; key: "color_sat_aqua"; min: -100; max: 100 }
                ListElement { name: "Blue"; key: "color_sat_blue"; min: -100; max: 100 }
                ListElement { name: "Purple"; key: "color_sat_purple"; min: -100; max: 100 }
                ListElement { name: "Magenta"; key: "color_sat_magenta"; min: -100; max: 100 }
            }
            Repeater {
                model: compactEditor.colorMixExpanded ? colorMixModel : 0
                delegate: compactSlider
            }

            // --- Footer Buttons ---
            Item { Layout.fillHeight: true; Layout.minimumHeight: 10 }

            // In a thin panel the three buttons share the row equally.
            RowLayout {
                Layout.fillWidth: true
                spacing: compactEditor.narrowLayout ? 4 : 8

                Button {
                    text: "Reset"
                    flat: true
                    Layout.fillWidth: compactEditor.narrowLayout
                    Layout.preferredWidth: compactEditor.narrowLayout ? 0 : 60
                    Layout.preferredHeight: 28
                    leftPadding: 4; rightPadding: 4
                    // Here and on Close / Save: Material's 14px vertical
                    // padding leaves a 28px button's label a zero-height box,
                    // where an elided Text (Save) draws nothing.
                    verticalPadding: 0
                    enabled: !compactEditor.cropActive
                    font.pixelSize: 11
                    Material.foreground: compactEditor.mutedText
                    onClicked: {
                        compactEditor.ensureEditorLoaded("reset")
                        if (compactEditor.controllerRef) compactEditor.controllerRef.reset_edit_parameters()
                        compactEditor.updatePulse++
                    }
                    background: Rectangle {
                        color: "transparent"; radius: 4
                    }
                }

                Item { visible: !compactEditor.narrowLayout; Layout.fillWidth: true }

                Button {
                    id: closeBtn
                    text: "Close"
                    Layout.fillWidth: compactEditor.narrowLayout
                    Layout.preferredWidth: compactEditor.narrowLayout ? 0 : 60
                    Layout.preferredHeight: 28
                    leftPadding: 4; rightPadding: 4; verticalPadding: 0
                    font.pixelSize: 11
                    ToolTip.visible: hovered
                    ToolTip.delay: 500
                    ToolTip.text: compactEditor.closeTooltip
                    onHoveredChanged: if (hovered) compactEditor.refreshCloseTooltip()
                    onClicked: compactEditor.requestClose()
                    contentItem: Text {
                        text: closeBtn.text
                        font: closeBtn.font
                        color: compactEditor.textColor
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                    }
                    background: Rectangle {
                        color: closeBtn.down ? "#20ffffff" : "transparent"
                        radius: 4
                        border.color: closeBtn.hovered ? "#60ffffff" : compactEditor.controlBorder
                        border.width: 1
                    }
                }

                Button {
                    id: saveBtn
                    text: compactEditor.uiStateRef && compactEditor.uiStateRef.isSaving ? "Saving..." : "Save"
                    Layout.fillWidth: compactEditor.narrowLayout
                    Layout.preferredWidth: compactEditor.narrowLayout ? 0 : 80
                    Layout.preferredHeight: 28
                    leftPadding: 4; rightPadding: 4; verticalPadding: 0
                    font.pixelSize: 11
                    enabled: compactEditor.uiStateRef ? (!compactEditor.uiStateRef.isSaving && !compactEditor.cropActive) : true
                    onClicked: {
                        compactEditor.ensureEditorLoaded("save")
                        if (compactEditor.controllerRef) compactEditor.controllerRef.save_edited_image()
                    }
                    contentItem: Text {
                        text: saveBtn.text
                        elide: Text.ElideRight
                        font: saveBtn.font
                        color: "white"
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        opacity: saveBtn.enabled ? 1.0 : 0.5
                    }
                    background: Rectangle {
                        color: saveBtn.enabled
                            ? (saveBtn.down ? Qt.darker(compactEditor.accentColor, 1.1) : compactEditor.accentColor)
                            : Qt.darker(compactEditor.accentColor, 1.5)
                        radius: 4
                    }
                }
            }
        }
    }

    // --- Compact Slider Component ---
    Component {
        id: compactSlider
        RowLayout {
            id: sliderRow
            required property string name
            required property string key
            required property real min
            required property real max

            Layout.fillWidth: true
            spacing: compactEditor.narrowLayout ? 3 : 6

            readonly property bool isHighlighted: compactEditor.highlightedSliderKey === sliderRow.key
            onIsHighlightedChanged: {
                if (sliderRow.isHighlighted) Qt.callLater(compactEditor.ensureRowVisible, sliderRow)
            }

            // Clickable label. Clicking it makes this the slider that the
            // Up/Down arrow keys adjust; the highlighted row is tinted.
            Rectangle {
                Layout.preferredWidth: compactEditor.sliderLabelWidth
                Layout.preferredHeight: 18
                Layout.alignment: Qt.AlignVCenter
                radius: 3
                property bool isActive: compactEditor.highlightedSliderKey === sliderRow.key
                color: isActive ? "#332f6df0" : "transparent"
                border.color: isActive ? compactEditor.accentColor : "transparent"
                border.width: 1

                Text {
                    anchors.fill: parent
                    anchors.leftMargin: 4
                    verticalAlignment: Text.AlignVCenter
                    text: sliderRow.name
                    color: parent.isActive ? compactEditor.accentColorHover : compactEditor.textColor
                    font.pixelSize: 11
                    font.weight: parent.isActive ? Font.DemiBold : Font.Medium
                    elide: Text.ElideRight
                }

                MouseArea {
                    anchors.fill: parent
                    enabled: !compactEditor.cropActive
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        compactEditor.highlightedSliderKey = sliderRow.key
                        compactEditor.focusKeyboardHandler()
                    }
                }
            }

            Slider {
                id: slider
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignVCenter
                enabled: !compactEditor.cropActive
                focusPolicy: Qt.NoFocus
                // slider.value is the handle position (-100..+100, 0 in the
                // middle); sliderRow.min/max are the value range, which can
                // reach further on one side (see SliderCurve.js).
                from: sliderRow.min < 0 ? -100 : 0
                to: sliderRow.max > 0 ? 100 : 0
                stepSize: 1
                property real editScale: compactEditor.sliderEditScale(sliderRow.key)

                // The edit in display units (100 per edit unit x editScale).
                property real backendValue: compactEditor.getBackendValue(sliderRow.key) / slider.editScale * 100
                property real backendPosition: SliderCurve.positionForValue(slider.backendValue, sliderRow.min, sliderRow.max)

                function displayValueForPosition(pos) {
                    return SliderCurve.valueForPosition(pos, sliderRow.min, sliderRow.max)
                }

                function editValueFromSliderValue(pos) {
                    return slider.displayValueForPosition(pos) / 100 * slider.editScale
                }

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
                    interval: 16
                    repeat: true
                    onTriggered: {
                        if (Math.abs(slider._pendingValue - slider._lastSentValue) > 0.001) {
                            compactEditor.setEditValue(sliderRow.key, slider.editValueFromSliderValue(slider._pendingValue))
                            slider._lastSentValue = slider._pendingValue
                        }
                    }
                }

                TapHandler {
                    acceptedButtons: Qt.LeftButton
                    gesturePolicy: TapHandler.DragThreshold
                    onDoubleTapped: {
                        if (!slider.isResetting) slider.triggerReset()
                    }
                }

                property bool isResetting: false
                Timer {
                    id: resetTimer
                    interval: 100
                    repeat: false
                    onTriggered: slider.isResetting = false
                }

                function triggerReset() {
                    compactEditor.ensureEditorLoaded("slider-reset")
                    compactEditor.highlightedSliderKey = sliderRow.key
                    slider.isResetting = true
                    sendTimer.stop()
                    compactEditor.setEditValue(sliderRow.key, 0.0)
                    slider.value = 0.0
                    _pendingValue = 0.0
                    slider._lastSentValue = 0.0
                    compactEditor.updatePulse++
                    resetTimer.restart()
                }

                // A press beside the handle jumps there; a press on the handle
                // only grabs it until the pointer moves (SliderInput.js). A
                // click selects the row and leaves the edit as it is, even one
                // past the slider's end.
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
                        if (compactEditor.controllerRef) compactEditor.controllerRef.set_editor_slider_drag_active(true)
                        compactEditor.ensureEditorLoaded("slider-change")
                        compactEditor.highlightedSliderKey = sliderRow.key
                        compactEditor.focusKeyboardHandler()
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
                            compactEditor.setEditValue(sliderRow.key, 0.0)
                        } else if (dragged) {
                            compactEditor.setEditValue(sliderRow.key, slider.editValueFromSliderValue(value))
                        }
                        if (compactEditor.controllerRef) compactEditor.controllerRef.update_histogram()
                        if (compactEditor.controllerRef) compactEditor.controllerRef.set_editor_slider_drag_active(false)
                    }
                }

                onMoved: {
                    if (slider.isResetting) return
                    compactEditor.highlightedSliderKey = sliderRow.key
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

                Behavior on value {
                    enabled: !slider.pressed && !slider.isResetting
                    NumberAnimation { duration: 200; easing.type: Easing.OutQuad }
                }

                background: Item {
                    x: slider.leftPadding
                    y: slider.topPadding + slider.availableHeight / 2 - height / 2
                    width: slider.availableWidth
                    height: 4

                    Rectangle {
                        anchors.fill: parent; radius: 2
                        color: "#2e2e2e"; border.color: "#383838"; border.width: 1
                    }

                    Rectangle {
                        property real range: slider.to - slider.from
                        property real anchorVal: Math.max(slider.from, Math.min(slider.to, 0))
                        property real anchorPos: (anchorVal - slider.from) / range
                        x: Math.min(slider.visualPosition, anchorPos) * parent.width
                        width: Math.abs(slider.visualPosition - anchorPos) * parent.width
                        height: parent.height; radius: 2
                        color: compactEditor.accentColor; opacity: 0.6
                        Behavior on width { NumberAnimation { duration: 100 } }
                        Behavior on x { NumberAnimation { duration: 100 } }
                    }
                }

                handle: Rectangle {
                    x: slider.leftPadding + slider.visualPosition * (slider.availableWidth - width)
                    y: slider.topPadding + slider.availableHeight / 2 - height / 2
                    width: 10; height: 10; radius: 5
                    color: "#e8e6e3"
                    border.color: slider.pressed ? compactEditor.accentColor : "#5a5755"
                    border.width: 1
                    scale: handleHover.hovered || slider.pressed ? 1.3 : 1.0
                    Behavior on scale { NumberAnimation { duration: 150; easing.type: Easing.OutBack } }

                    HoverHandler { id: handleHover }
                }
            }

            Text {
                id: valueReadout
                // Read the edit itself when idle so a value past the slider's
                // end shows its real number instead of the pinned endpoint.
                property int displayValue: Math.round(slider.pressed ? slider.displayValueForPosition(slider.value) : slider.backendValue)
                text: displayValue === 0 ? "0" : (displayValue > 0 ? "+" + displayValue : "−" + Math.abs(displayValue))
                Layout.preferredWidth: compactEditor.narrowLayout ? 26 : 32
                Layout.alignment: Qt.AlignVCenter
                horizontalAlignment: Text.AlignRight
                font.family: "IBM Plex Mono"
                font.pixelSize: 10
                color: displayValue === 0 ? compactEditor.mutedText : "#e8e6e3"

                MouseArea {
                    anchors.fill: parent
                    enabled: !compactEditor.cropActive
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        compactEditor.highlightedSliderKey = sliderRow.key
                        compactEditor.focusKeyboardHandler()
                        if (!slider.isResetting) slider.triggerReset()
                    }
                }
            }
        }
    }
}
