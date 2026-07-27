import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Window {
    id: welcomeWindow
    objectName: "welcomeSettingsWindow"
    width: 720
    height: 760
    minimumWidth: 620
    minimumHeight: 580
    visible: false
    flags: Qt.Window
    title: "Nyx · 进房欢迎"
    color: bg

    readonly property bool day: liveBackend.uiTheme === "day"
    readonly property color bg: day ? "#EEF5F7" : "#070B12"
    readonly property color panel: day ? "#FFFFFF" : "#0D131D"
    readonly property color field: day ? "#F6FAFB" : "#080E16"
    readonly property color stroke: day ? "#CADADD" : "#243243"
    readonly property color textMain: day ? "#173039" : "#E8F1F7"
    readonly property color textSoft: day ? "#617981" : "#8295A5"
    readonly property color cyan: day ? "#168D83" : "#53E4D0"
    readonly property color danger: day ? "#C53D5A" : "#FF6685"
    property bool dirty: false
    property bool syncing: false
    property bool closeConfirmed: false

    function markDirty() {
        if (!syncing)
            dirty = true
    }

    function syncFromBackend() {
        syncing = true
        welcomeEnabled.checked = liveBackend.welcomeEnabled
        batchSeconds.value = Math.round(liveBackend.welcomeBatchSeconds)
        maxPerMinute.value = liveBackend.welcomeMaxPerMinute
        var values = liveBackend.welcomeTemplates
        for (var index = 0; index < 5; ++index) {
            var editor = templateRepeater.itemAt(index)
            if (editor)
                editor.text = index < values.length ? values[index] : ""
        }
        syncing = false
        dirty = false
    }

    function openSettings() {
        syncFromBackend()
        show()
        raise()
        requestActivate()
    }

    function saveDraft() {
        var saved = liveBackend.saveWelcomeSettings(
            welcomeEnabled.checked,
            batchSeconds.value,
            maxPerMinute.value,
            templateRepeater.itemAt(0).text,
            templateRepeater.itemAt(1).text,
            templateRepeater.itemAt(2).text,
            templateRepeater.itemAt(3).text,
            templateRepeater.itemAt(4).text
        )
        if (saved)
            dirty = false
        return saved
    }

    function closeAfterDecision() {
        closeConfirmed = true
        close()
    }

    onClosing: function(closeEvent) {
        if (dirty && !closeConfirmed) {
            closeEvent.accepted = false
            unsavedClosePopup.open()
            return
        }
        closeConfirmed = false
    }

    component WText: Text {
        color: welcomeWindow.textMain
        font.family: "Microsoft YaHei UI"
        font.pixelSize: 12
    }

    component FlatButton: Button {
        id: button
        property bool primary: false
        implicitHeight: 38
        font.family: "Microsoft YaHei UI"
        font.pixelSize: 11
        contentItem: Text {
            text: button.text
            color: button.primary ? "#061310" : welcomeWindow.textMain
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            font: button.font
        }
        background: Rectangle {
            radius: 9
            color: button.primary
                   ? welcomeWindow.cyan
                   : (button.hovered ? Qt.lighter(welcomeWindow.field, 1.18)
                                     : welcomeWindow.field)
            border.color: button.primary ? "transparent" : welcomeWindow.stroke
            opacity: button.enabled ? 1 : 0.45
        }
    }

    Rectangle {
        anchors.fill: parent
        anchors.margins: 16
        radius: 18
        color: panel
        border.color: stroke

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 22
            spacing: 14

            RowLayout {
                Layout.fillWidth: true
                ColumnLayout {
                    spacing: 3
                    WText {
                        text: "进房欢迎"
                        font.pixelSize: 20
                        font.weight: Font.Bold
                    }
                    WText {
                        text: liveBackend.isLive
                              ? "直播中 · 保存后立即生效"
                              : "本地模板 · 不调用 LLM"
                        color: liveBackend.isLive ? welcomeWindow.cyan
                                                 : welcomeWindow.textSoft
                        font.pixelSize: 10
                    }
                }
                Item { Layout.fillWidth: true }
                Switch {
                    id: welcomeEnabled
                    objectName: "welcomeEnabled"
                    text: checked ? "已开启" : "已关闭"
                    onCheckedChanged: welcomeWindow.markDirty()
                    contentItem: WText {
                        text: parent.text
                        leftPadding: parent.indicator.width + parent.spacing
                        verticalAlignment: Text.AlignVCenter
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 72
                radius: 12
                color: field
                border.color: stroke

                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 10
                    WText { text: "合并等待"; color: welcomeWindow.textSoft }
                    SpinBox {
                        id: batchSeconds
                        objectName: "welcomeBatchSeconds"
                        from: 1
                        to: 15
                        editable: true
                        implicitWidth: 86
                        onValueModified: welcomeWindow.markDirty()
                    }
                    WText { text: "秒"; color: welcomeWindow.textSoft }
                    Rectangle {
                        Layout.preferredWidth: 1
                        Layout.fillHeight: true
                        color: stroke
                    }
                    WText { text: "每分钟最多"; color: welcomeWindow.textSoft }
                    SpinBox {
                        id: maxPerMinute
                        objectName: "welcomeMaxPerMinute"
                        from: 1
                        to: 20
                        editable: true
                        implicitWidth: 86
                        onValueModified: welcomeWindow.markDirty()
                    }
                    WText { text: "次"; color: welcomeWindow.textSoft }
                    Item { Layout.fillWidth: true }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                WText {
                    text: "欢迎语版本"
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }
                WText {
                    text: "非空版本随机播放，最多 5 条"
                    color: welcomeWindow.textSoft
                    font.pixelSize: 10
                }
                Item { Layout.fillWidth: true }
                WText {
                    text: "{name}  昵称    {greeting}  新客/回访    {count}  人数"
                    color: welcomeWindow.cyan
                    font.pixelSize: 9
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 9

                Repeater {
                    id: templateRepeater
                    model: 5
                    delegate: TextField {
                        required property int index
                        Layout.fillWidth: true
                        implicitHeight: 48
                        leftPadding: 48
                        rightPadding: 12
                        color: welcomeWindow.textMain
                        selectionColor: welcomeWindow.cyan
                        selectedTextColor: "#061310"
                        font.family: "Microsoft YaHei UI"
                        font.pixelSize: 12
                        placeholderText: index === 0
                                         ? "{name}，{greeting}呀～"
                                         : "留空则不参与随机"
                        onTextChanged: welcomeWindow.markDirty()
                        background: Rectangle {
                            radius: 10
                            color: welcomeWindow.field
                            border.color: parent.activeFocus
                                          ? welcomeWindow.cyan
                                          : welcomeWindow.stroke
                            WText {
                                anchors.left: parent.left
                                anchors.leftMargin: 14
                                anchors.verticalCenter: parent.verticalCenter
                                text: (index < 9 ? "0" : "") + (index + 1)
                                color: welcomeWindow.textSoft
                                font.pixelSize: 10
                            }
                        }
                    }
                }
            }

            WText {
                Layout.fillWidth: true
                text: "同一观众默认 30 分钟内只欢迎一次；多人同时进入会自动合并昵称。"
                color: welcomeWindow.textSoft
                font.pixelSize: 10
                wrapMode: Text.WordWrap
            }

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 70
                radius: 12
                color: field
                border.color: stroke

                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 10
                    TextField {
                        id: previewName
                        objectName: "welcomePreviewName"
                        implicitWidth: 170
                        placeholderText: "测试观众昵称"
                        text: "测试观众"
                        color: welcomeWindow.textMain
                        font.family: "Microsoft YaHei UI"
                        background: Rectangle {
                            radius: 8
                            color: welcomeWindow.bg
                            border.color: parent.activeFocus
                                          ? welcomeWindow.cyan
                                          : welcomeWindow.stroke
                        }
                    }
                    CheckBox {
                        id: previewReturning
                        text: "模拟回访"
                        contentItem: WText {
                            text: parent.text
                            leftPadding: parent.indicator.width + parent.spacing
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                    Item { Layout.fillWidth: true }
                    FlatButton {
                        objectName: "welcomePreviewButton"
                        text: liveBackend.welcomePreviewBusy ? "任务进行中…" : "实际试看"
                        primary: true
                        implicitWidth: 118
                        enabled: !liveBackend.isLive
                        onClicked: {
                            if (!welcomeWindow.dirty || welcomeWindow.saveDraft())
                                liveBackend.previewWelcome(
                                    previewName.text,
                                    previewReturning.checked
                                )
                        }
                    }
                }
            }

            Item { Layout.fillHeight: true }

            RowLayout {
                Layout.fillWidth: true
                ColumnLayout {
                    spacing: 2
                    WText {
                        text: dirty ? "有未保存修改" : "配置已同步"
                        color: dirty ? welcomeWindow.danger : welcomeWindow.textSoft
                        font.pixelSize: 10
                    }
                    WText {
                        text: liveBackend.welcomePreviewStatus
                        color: liveBackend.welcomePreviewBusy
                               ? welcomeWindow.cyan : welcomeWindow.textSoft
                        font.pixelSize: 9
                        elide: Text.ElideRight
                        Layout.maximumWidth: 310
                    }
                }
                Item { Layout.fillWidth: true }
                FlatButton {
                    text: "重新载入"
                    implicitWidth: 92
                    enabled: dirty
                    onClicked: welcomeWindow.syncFromBackend()
                }
                FlatButton {
                    text: liveBackend.isLive ? "应用到直播" : "保存"
                    primary: true
                    implicitWidth: 112
                    enabled: dirty
                    onClicked: welcomeWindow.saveDraft()
                }
            }
        }
    }

    Popup {
        id: unsavedClosePopup
        objectName: "welcomeUnsavedClosePopup"
        anchors.centerIn: Overlay.overlay
        width: 420
        height: 190
        modal: true
        focus: true
        closePolicy: Popup.NoAutoClose
        background: Rectangle {
            radius: 16
            color: welcomeWindow.panel
            border.color: welcomeWindow.cyan
        }
        contentItem: ColumnLayout {
            spacing: 12
            WText {
                text: "未保存的欢迎配置"
                font.pixelSize: 16
                font.weight: Font.Bold
            }
            WText {
                Layout.fillWidth: true
                text: "保存本次调整后关闭，还是放弃这些调整？"
                color: welcomeWindow.textSoft
                wrapMode: Text.WordWrap
            }
            Item { Layout.fillHeight: true }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                FlatButton {
                    text: "取消"
                    implicitWidth: 78
                    onClicked: unsavedClosePopup.close()
                }
                FlatButton {
                    text: "放弃"
                    implicitWidth: 78
                    onClicked: {
                        welcomeWindow.syncFromBackend()
                        unsavedClosePopup.close()
                        welcomeWindow.closeAfterDecision()
                    }
                }
                FlatButton {
                    text: "保存并关闭"
                    primary: true
                    implicitWidth: 112
                    onClicked: {
                        if (welcomeWindow.saveDraft()) {
                            unsavedClosePopup.close()
                            welcomeWindow.closeAfterDecision()
                        }
                    }
                }
            }
        }
    }
}
