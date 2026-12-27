import QtQuick

// The new-user tour: a card in the corner with one step at a time. It is not
// a dialog and never takes the keyboard, so the keys a step describes can be
// tried on the photos behind it.
Rectangle {
    id: card

    property var uiStateRef: null
    property bool isDarkTheme: true
    property int step: 0
    readonly property bool gridActive: !!uiStateRef && uiStateRef.isGridViewActive
    // Settings > Swap Mouse Buttons moves cropping to the left button.
    readonly property string cropButton: uiStateRef && uiStateRef.swapMouseButtons ? "left" : "right"
    // The step TourCropDemo.qml illustrates on the photo.
    readonly property bool showsCropping: visible && current.cropping === true

    readonly property var steps: [
        {
            title: "Welcome to FastStack",
            text: "Go through a day of photos, pick the good ones, edit them, stack them and upload them. This tour takes about two minutes, and you can try each key while it is open.",
            keys: []
        },
        {
            title: "Look through your photos",
            text: "Click a thumbnail to open the photo. The mouse wheel zooms, and dragging moves around.",
            keys: [["←  →", "previous / next photo; hold to scroll quickly"], ["T or Esc", "back to the thumbnails"], ["Ctrl+0", "fit the photo to the window"]]
        },
        {
            title: "Pick the good ones",
            text: "The batch is your selection: the photos you will upload, drag out or delete together. Editing a photo adds it for you.",
            keys: [["B", "put this photo in the batch, or take it out"], ["{  }", "start and end a run of photos"], ["F", "favorite"], ["Delete", "move to the recycle bin"], ["Ctrl+Z", "undo"]]
        },
        {
            title: "Make them look good",
            text: "One key is often enough. For more, open the editor and move the sliders. Edits are saved when you go to the next photo, and the original is kept as a backup.",
            keys: [["Shift+L", "fix white balance and levels"], ["-  =", "darken highlights / deepen shadows"], ["E", "open or close the editor"], ["Hold Space", "see the original"]]
        },
        {
            title: "Crop in one move",
            cropping: true,
            text: (gridActive ? "Click a thumbnail to open a photo first. " : "")
                  + "Hold the " + cropButton + " mouse button on the photo and drag: that starts the crop and draws its box. Then drag an edge or corner to resize the box, inside it to move it, or outside it to draw a new one. The Aspect Ratio panel at the top left locks the shape or rotates.",
            keys: [["Enter", "apply the crop"], ["Esc", "cancel it"], ["O", "start or cancel a crop from the keyboard"], ["Ctrl+Z", "undo unsaved edits, the crop included"]]
        },
        {
            title: "Stack focus brackets",
            text: "Mark the photos of a bracket, then send them to your focus stacker (File > Settings sets which one). If your camera stacks by itself, Actions > Improve Stack stacks its frames again in several ways, for you to pick the best.",
            keys: [["[  ]", "first and last photo of a stack"], ["Enter", "stack them"], ["V", "compare the versions of an improved stack"], ["Ctrl+Enter", "keep the version shown"]]
        },
        {
            title: "Upload",
            text: "Drag from the photo into a web page or a folder to hand over the whole batch. For nature photos, Actions > iNaturalist upload groups the batch into observations, suggests names and uploads them.",
            keys: [["U", "mark as uploaded by hand"]]
        },
        {
            title: "That's it",
            text: "Help > Key Bindings lists every key, and Help > Take the Tour opens this again.",
            keys: []
        }
    ]
    readonly property var current: steps[step]
    readonly property bool lastStep: step === steps.length - 1

    function close() {
        if (uiStateRef) uiStateRef.endTour()
        step = 0
    }

    width: 400
    height: content.implicitHeight + 32
    radius: 8
    color: isDarkTheme ? "#f0262626" : "#f8ffffff"
    border.color: "#4FC3F7"

    // Clicks on the card stay on the card.
    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        acceptedButtons: Qt.AllButtons
        onWheel: function(wheel) { wheel.accepted = true }
    }

    component TourButton: Rectangle {
        id: button
        property string label: ""
        property bool primary: false
        signal clicked()
        width: buttonText.implicitWidth + 24
        height: 30
        radius: 4
        color: primary ? (buttonArea.containsMouse ? "#29a9e0" : "#0288D1")
                       : (buttonArea.containsMouse ? "#40808080" : "transparent")
        Text {
            id: buttonText
            anchors.centerIn: parent
            text: button.label
            font.pixelSize: 13
            font.bold: button.primary
            color: button.primary || card.isDarkTheme ? "white" : "#222222"
        }
        MouseArea {
            id: buttonArea
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: button.clicked()
        }
    }

    Column {
        id: content
        x: 16
        y: 16
        width: parent.width - 32
        spacing: 12

        Text {
            width: parent.width
            text: card.current.title
            font.pixelSize: 18
            font.bold: true
            color: card.isDarkTheme ? "white" : "#111111"
        }
        Text {
            width: parent.width
            text: card.current.text
            wrapMode: Text.WordWrap
            font.pixelSize: 14
            color: card.isDarkTheme ? "#dddddd" : "#333333"
        }
        Column {
            width: parent.width
            spacing: 6
            visible: card.current.keys.length > 0

            Repeater {
                model: card.current.keys
                delegate: Row {
                    id: keyRow
                    required property var modelData
                    width: parent.width
                    spacing: 10

                    Rectangle {
                        width: 92
                        height: 22
                        radius: 4
                        color: "transparent"
                        border.color: "#4FC3F7"
                        Text {
                            anchors.centerIn: parent
                            text: keyRow.modelData[0]
                            textFormat: Text.PlainText
                            font.pixelSize: 12
                            font.bold: true
                            color: card.isDarkTheme ? "#4FC3F7" : "#01579B"
                        }
                    }
                    Text {
                        width: keyRow.width - 102
                        anchors.verticalCenter: parent.verticalCenter
                        text: keyRow.modelData[1]
                        wrapMode: Text.WordWrap
                        font.pixelSize: 13
                        color: card.isDarkTheme ? "#dddddd" : "#333333"
                    }
                }
            }
        }
        Item {
            width: parent.width
            height: 30

            TourButton {
                anchors.left: parent.left
                visible: !card.lastStep
                label: "Skip tour"
                onClicked: card.close()
            }
            Text {
                anchors.centerIn: parent
                text: (card.step + 1) + " / " + card.steps.length
                font.pixelSize: 12
                color: "#888888"
            }
            Row {
                anchors.right: parent.right
                spacing: 6
                TourButton {
                    visible: card.step > 0
                    label: "Back"
                    onClicked: card.step -= 1
                }
                TourButton {
                    primary: true
                    label: card.lastStep ? "Done" : "Next"
                    onClicked: {
                        if (card.lastStep) card.close()
                        else card.step += 1
                    }
                }
            }
        }
    }
}
