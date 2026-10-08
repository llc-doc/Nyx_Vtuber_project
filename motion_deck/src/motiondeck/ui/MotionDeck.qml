import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

ApplicationWindow {
    id: root
    width: 1220
    height: 780
    minimumWidth: 980
    minimumHeight: 650
    visible: true
    title: "Motion Deck · 无动捕动作编程"
    color: "#0b1020"

    property color panel: "#141b2f"
    property color panel2: "#1a2440"
    property color ink: "#e8edff"
    property color muted: "#91a0c5"
    property color accent: "#7c5cff"
    property color cyan: "#31d2c8"

    component DeckButton: Button {
        id: control
        implicitHeight: 38
        font.pixelSize: 13
        contentItem: Text { text: control.text; color: control.enabled ? root.ink : "#68718d"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 9; color: control.down ? "#342a70" : control.hovered ? "#283354" : root.panel2; border.color: control.highlighted ? root.accent : "#34405f" }
    }

    header: Rectangle {
        height: 64; color: "#10172a"
        RowLayout { anchors.fill: parent; anchors.margins: 16; spacing: 14
            Rectangle { width: 34; height: 34; radius: 10; color: root.accent
                Text { anchors.centerIn: parent; text: "M"; color: "white"; font.bold: true; font.pixelSize: 18 }
            }
            ColumnLayout { spacing: 1
                Text { text: "MOTION DECK"; color: root.ink; font.bold: true; font.pixelSize: 17; font.letterSpacing: 1.4 }
                Text { text: "手动表演 · 分轨覆录 · 可移植热键动作"; color: root.muted; font.pixelSize: 11 }
            }
            Item { Layout.fillWidth: true }
            Rectangle { width: 9; height: 9; radius: 5; color: motionDeck.connected ? "#52e38b" : "#f2ad4a" }
            Text { text: motionDeck.connected ? "VTS 已连接" : "VTS 未连接"; color: root.ink; font.pixelSize: 12 }
            DeckButton { text: "连接 VTube Studio"; onClicked: motionDeck.connectVTS() }
        }
    }

    RowLayout {
        anchors.fill: parent; anchors.margins: 16; spacing: 14

        Rectangle {
            Layout.preferredWidth: 268; Layout.fillHeight: true; radius: 14; color: root.panel
            ColumnLayout { anchors.fill: parent; anchors.margins: 14; spacing: 10
                Text { text: "动作库"; color: root.ink; font.bold: true; font.pixelSize: 16 }
                ListView {
                    id: assetList; Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                    model: motionDeck.assets
                    delegate: Rectangle {
                        required property string modelData; required property int index
                        width: ListView.view.width; height: 54; radius: 9
                        color: ListView.isCurrentItem ? "#292459" : mouse.containsMouse ? root.panel2 : "transparent"
                        border.color: ListView.isCurrentItem ? root.accent : "transparent"
                        Text { anchors.fill: parent; anchors.margins: 10; text: modelData; color: root.ink; elide: Text.ElideRight; verticalAlignment: Text.AlignVCenter; font.pixelSize: 12 }
                        MouseArea { id: mouse; anchors.fill: parent; hoverEnabled: true; onClicked: assetList.currentIndex = index; onDoubleClicked: motionDeck.playAsset(index) }
                    }
                }
                RowLayout { Layout.fillWidth: true
                    DeckButton { text: "播放"; Layout.fillWidth: true; onClicked: motionDeck.playAsset(assetList.currentIndex) }
                    DeckButton { text: "停止"; Layout.fillWidth: true; onClicked: motionDeck.stopAsset(assetList.currentIndex) }
                }
                DeckButton { text: "导入 .vtmotion"; Layout.fillWidth: true; onClicked: importDialog.open() }
                Rectangle { Layout.fillWidth: true; height: 1; color: "#2c3653" }
                Text { text: "全局热键"; color: root.ink; font.bold: true; font.pixelSize: 13 }
                TextField { id: hotkey; Layout.fillWidth: true; placeholderText: "例如 Ctrl+Alt+1"; color: root.ink
                    background: Rectangle { color: "#0f1629"; radius: 8; border.color: "#35405e" }
                }
                DeckButton { text: "绑定到选中动作"; Layout.fillWidth: true; onClicked: motionDeck.bindHotkey(hotkey.text, assetList.currentIndex) }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; spacing: 14
            Rectangle {
                Layout.fillWidth: true; Layout.preferredHeight: 446; radius: 14; color: root.panel
                ColumnLayout { anchors.fill: parent; anchors.margins: 16; spacing: 10
                    RowLayout { Layout.fillWidth: true
                        Text { text: "实时木偶控制台"; color: root.ink; font.bold: true; font.pixelSize: 16 }
                        Item { Layout.fillWidth: true }
                        ComboBox { id: mode; model: ["头部", "身体", "视线"]; currentIndex: 0; Layout.preferredWidth: 110 }
                        DeckButton { text: motionDeck.recording ? "结束录制" : "开始录制"; highlighted: motionDeck.recording
                            onClicked: motionDeck.recording ? motionDeck.stopRecording() : motionDeck.startRecording(mode.currentText)
                        }
                    }
                    Text { text: "拖动圆点完成左右/俯仰；选择不同轨道后再次录制即为覆录。未选择的轨道会原样保留。"; color: root.muted; font.pixelSize: 12 }
                    Rectangle {
                        id: pad; Layout.fillWidth: true; Layout.fillHeight: true; radius: 12
                        color: "#0d1427"; border.color: motionDeck.recording ? root.accent : "#2b3758"; border.width: motionDeck.recording ? 2 : 1
                        Canvas { anchors.fill: parent; onPaint: { var c=getContext("2d"); c.clearRect(0,0,width,height); c.strokeStyle="#263351"; c.lineWidth=1; for(var i=1;i<4;i++){c.beginPath();c.moveTo(width*i/4,0);c.lineTo(width*i/4,height);c.stroke();c.beginPath();c.moveTo(0,height*i/4);c.lineTo(width,height*i/4);c.stroke()} c.strokeStyle="#425174";c.beginPath();c.moveTo(width/2,0);c.lineTo(width/2,height);c.moveTo(0,height/2);c.lineTo(width,height/2);c.stroke(); } }
                        Rectangle { id: cursor; width: 24; height: 24; radius: 12; color: root.cyan; border.color: "white"; border.width: 2; x: pad.width/2-width/2; y: pad.height/2-height/2 }
                        MouseArea {
                            anchors.fill: parent
                            preventStealing: true
                            function update(mouse) { cursor.x=Math.max(-cursor.width/2,Math.min(pad.width-cursor.width/2,mouse.x-cursor.width/2)); cursor.y=Math.max(-cursor.height/2,Math.min(pad.height-cursor.height/2,mouse.y-cursor.height/2)); motionDeck.setPad((mouse.x/pad.width)*2-1, 1-(mouse.y/pad.height)*2, mode.currentText) }
                            function reset() { cursor.x=pad.width/2-cursor.width/2; cursor.y=pad.height/2-cursor.height/2; motionDeck.setPad(0,0,mode.currentText); motionDeck.releasePad() }
                            onPressed: mouse => update(mouse); onPositionChanged: mouse => { if (pressed) update(mouse) }
                            onReleased: reset()
                            onCanceled: reset()
                        }
                    }
                    RowLayout { Layout.fillWidth: true
                        Text { text: "Roll"; color: root.muted }
                        Slider {
                            id: rollSlider
                            Layout.fillWidth: true
                            from: -1; to: 1; value: 0
                            onMoved: motionDeck.setRoll(value)
                            onPressedChanged: if (!pressed) { value = 0; motionDeck.releaseRoll() }
                        }
                        DeckButton { text: "平滑 + 精简"; onClicked: motionDeck.smooth() }
                        DeckButton { text: "起止回中"; onClicked: motionDeck.neutralEnds() }
                        DeckButton { text: "撤销"; onClicked: motionDeck.undo() }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true; Layout.fillHeight: true; radius: 14; color: root.panel
                RowLayout { anchors.fill: parent; anchors.margins: 14; spacing: 14
                    ColumnLayout { Layout.fillWidth: true; Layout.fillHeight: true
                        Text { text: "Take 与发布版本"; color: root.ink; font.bold: true; font.pixelSize: 14 }
                        Rectangle {
                            Layout.fillWidth: true; Layout.preferredHeight: 86; radius: 8; color: "#0d1427"; border.color: "#2b3758"
                            Canvas {
                                id: curvePreview; anchors.fill: parent; anchors.margins: 6
                                property string data: motionDeck.curveData
                                onDataChanged: requestPaint()
                                onPaint: {
                                    var ctx = getContext("2d"); ctx.clearRect(0, 0, width, height)
                                    var points = JSON.parse(data); if (points.length < 2) return
                                    var keys = Object.keys(points[0]).filter(k => k !== "t").slice(0, 3)
                                    var colors = [root.cyan, root.accent, "#f2ad4a"]; var end = points[points.length - 1].t || 1
                                    ctx.strokeStyle = "#33405f"; ctx.beginPath(); ctx.moveTo(0, height/2); ctx.lineTo(width, height/2); ctx.stroke()
                                    for (var n=0; n<keys.length; n++) { ctx.strokeStyle=colors[n]; ctx.lineWidth=1.6; ctx.beginPath()
                                        for (var i=0; i<points.length; i++) { var x=points[i].t/end*width; var y=height/2-(points[i][keys[n]]||0)*(height*0.43); if(i===0)ctx.moveTo(x,y);else ctx.lineTo(x,y) }
                                        ctx.stroke()
                                    }
                                }
                            }
                        }
                        ListView { Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: motionDeck.takes
                            delegate: Text { required property string modelData; width: ListView.view.width; height: 26; text: modelData; color: root.muted; font.pixelSize: 11; elide: Text.ElideRight }
                        }
                    }
                    Rectangle { width: 1; Layout.fillHeight: true; color: "#2c3653" }
                    ColumnLayout { Layout.preferredWidth: 250; Layout.fillHeight: true
                        Text { text: "模型映射向导"; color: root.ink; font.bold: true; font.pixelSize: 14 }
                        Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Nyx 兼容模式复用 AIHeadX/Y/Z、AIBodyX/Y/Z 等现有输入；已配置 Nyx 的模型无需重新映射。"; color: root.muted; font.pixelSize: 11 }
                        RowLayout {
                            DeckButton { text: "快速模式"; onClicked: motionDeck.setProfileMode("quick") }
                            DeckButton { text: "Nyx 兼容模式"; onClicked: motionDeck.setProfileMode("isolated") }
                        }
                        ComboBox { id: testChannel; Layout.fillWidth: true; model: ["head.yaw", "head.pitch", "head.roll", "body.yaw", "gaze.x"] }
                        DeckButton { text: "测试正向脉冲并释放"; Layout.fillWidth: true; onClicked: motionDeck.testChannel(testChannel.currentText) }
                        Item { Layout.fillHeight: true }
                        DeckButton { text: "保存并发布动作包"; Layout.fillWidth: true; highlighted: true; onClicked: saveDialog.open() }
                    }
                }
            }
        }
    }

    footer: Rectangle { height: 36; color: "#10172a"
        RowLayout { anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 16
            Text { Layout.fillWidth: true; text: motionDeck.status; color: root.muted; font.pixelSize: 11; elide: Text.ElideRight }
            Text { text: "API token  " + motionDeck.apiToken.slice(0, 8) + "…"; color: "#697899"; font.pixelSize: 10 }
        }
    }

    Timer { interval: 16; running: motionDeck.recording; repeat: true; onTriggered: motionDeck.sampleCurrent() }
    FileDialog { id: importDialog; title: "导入动作包"; nameFilters: ["Motion Deck (*.vtmotion)"]; onAccepted: motionDeck.importMotion(selectedFile) }
    FileDialog {
        id: saveDialog; title: "保存动作包"; fileMode: FileDialog.SaveFile; defaultSuffix: "vtmotion"; nameFilters: ["Motion Deck (*.vtmotion)"]
        onAccepted: metadata.open()
    }
    Dialog {
        id: metadata; title: "动作包信息"; modal: true; anchors.centerIn: parent; width: 420
        standardButtons: Dialog.Save | Dialog.Cancel
        ColumnLayout { anchors.fill: parent
            TextField { id: assetId; Layout.fillWidth: true; placeholderText: "稳定 ID，例如 my-nod" }
            TextField { id: assetName; Layout.fillWidth: true; placeholderText: "动作名称" }
            TextField { id: author; Layout.fillWidth: true; placeholderText: "作者/艺名" }
        }
        onAccepted: motionDeck.saveMotion(saveDialog.selectedFile, assetId.text, assetName.text, author.text)
    }
}
