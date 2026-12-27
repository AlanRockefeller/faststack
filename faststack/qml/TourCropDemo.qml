import QtQuick

// The cropping step of the tour, acted out over the photo: a mouse presses the
// crop button, drags out a box, and Enter applies it, again and again. It takes
// no mouse or keyboard input, so the gesture can be tried right through it, and
// it steps aside as soon as a crop is under way.
Item {
    id: demo

    property bool leftButton: false
    // Width the tour card covers at the right.
    property real reservedRight: 0

    // The box the mouse draws, clear of the card and of the crop panel.
    readonly property real boxX: Math.max(24, width * 0.12)
    readonly property real boxY: height * 0.22
    readonly property real boxWidth: Math.min(width * 0.45, width - reservedRight - boxX - 90)
    readonly property real boxHeight: Math.min(height * 0.42, boxWidth * 0.75)
    readonly property bool fits: boxWidth >= 90 && boxHeight >= 70

    property real dragged: 0 // 0 to 1: how much of the box is drawn
    property bool pressed: false
    property bool applied: false

    Rectangle {
        anchors.fill: parent
        color: "transparent"
        border.color: "#4FC3F7"
        border.width: 3
    }

    Item {
        anchors.fill: parent
        visible: demo.fits

        Rectangle {
            x: demo.boxX
            y: demo.boxY
            width: demo.boxWidth * demo.dragged
            height: demo.boxHeight * demo.dragged
            visible: demo.dragged > 0
            color: "#304FC3F7"
            border.color: "white"
            border.width: 2
        }

        // The mouse. Its pointer tip is where the button went down.
        Item {
            id: mouse
            x: demo.boxX + demo.boxWidth * demo.dragged
            y: demo.boxY + demo.boxHeight * demo.dragged

            Canvas {
                width: 18
                height: 26
                onPaint: {
                    var c = getContext("2d")
                    c.reset()
                    c.beginPath()
                    c.moveTo(1, 1)
                    c.lineTo(1, 21)
                    c.lineTo(6, 16)
                    c.lineTo(10, 25)
                    c.lineTo(13, 23)
                    c.lineTo(9, 15)
                    c.lineTo(16, 15)
                    c.closePath()
                    c.fillStyle = "white"
                    c.strokeStyle = "black"
                    c.lineWidth = 1.5
                    c.fill()
                    c.stroke()
                }
            }
            Rectangle {
                x: 22
                y: 10
                width: 40
                height: 58
                radius: 20
                color: "#f0262626"
                border.color: "white"
                border.width: 2
                clip: true

                Rectangle {
                    x: demo.leftButton ? 5 : 21
                    y: 6
                    width: 14
                    height: 18
                    radius: 5
                    color: demo.pressed ? "#FFB300" : "#606060"
                }
                Rectangle {
                    x: demo.leftButton ? 21 : 5
                    y: 6
                    width: 14
                    height: 18
                    radius: 5
                    color: "#606060"
                }
            }
        }

        Rectangle {
            x: demo.boxX
            y: Math.max(8, demo.boxY - height - 14)
            width: caption.implicitWidth + 24
            height: 32
            radius: 6
            color: "#f0262626"
            border.color: "#4FC3F7"
            Text {
                id: caption
                anchors.centerIn: parent
                color: "white"
                font.pixelSize: 14
                font.bold: true
                text: demo.applied ? "Press Enter to apply"
                                   : "Hold the " + (demo.leftButton ? "left" : "right") + " button and drag"
            }
        }
    }

    SequentialAnimation {
        running: demo.visible && demo.fits
        loops: Animation.Infinite

        ScriptAction {
            script: {
                demo.dragged = 0
                demo.pressed = false
                demo.applied = false
            }
        }
        PauseAnimation { duration: 700 }
        PropertyAction { target: demo; property: "pressed"; value: true }
        PauseAnimation { duration: 500 }
        NumberAnimation {
            target: demo
            property: "dragged"
            to: 1
            duration: 1400
            easing.type: Easing.InOutQuad
        }
        PauseAnimation { duration: 400 }
        PropertyAction { target: demo; property: "pressed"; value: false }
        PropertyAction { target: demo; property: "applied"; value: true }
        PauseAnimation { duration: 1800 }
    }
}
