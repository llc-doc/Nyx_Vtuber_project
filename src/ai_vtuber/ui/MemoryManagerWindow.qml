import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Window {
    id: memoryWindow
    objectName: "memoryManagerWindow"
    width: 1120
    height: 760
    minimumWidth: 920
    minimumHeight: 640
    visible: false
    flags: Qt.Window
    title: "Nyx · 观众记忆管理"
    color: bg

    readonly property bool day: liveBackend.uiTheme === "day"
    readonly property color bg: day ? "#EEF5F7" : "#070B12"
    readonly property color panel: day ? "#FFFFFF" : "#0D131D"
    readonly property color panelAlt: day ? "#F4F8F9" : "#111A26"
    readonly property color field: day ? "#F6FAFB" : "#080E16"
    readonly property color stroke: day ? "#CADADD" : "#243243"
    readonly property color textMain: day ? "#173039" : "#E8F1F7"
    readonly property color textSoft: day ? "#617981" : "#8295A5"
    readonly property color cyan: day ? "#168D83" : "#53E4D0"
    readonly property color violet: day ? "#7054C8" : "#A788FF"
    readonly property color danger: day ? "#C53D5A" : "#FF6685"

    property int editingMemoryId: 0
    property string editingStatus: "confirmed"
    property int pendingDeleteId: 0
    readonly property var kindCodes: [
        "fact", "preference", "boundary", "event", "relationship"
    ]

    function statusLabel(status) {
        if (status === "confirmed") return "有效"
        if (status === "conflicted") return "冲突"
        if (status === "archived") return "已归档"
        if (status === "deleted") return "已删除"
        return status
    }

    function kindLabel(kind) {
        if (kind === "fact") return "事实"
        if (kind === "preference") return "偏好"
        if (kind === "boundary") return "边界"
        if (kind === "event") return "事件"
        if (kind === "relationship") return "关系"
        return kind
    }

    function refresh() {
        liveBackend.refreshMemoryManager(
            viewerSearch.text,
            showInactive.checked
        )
    }

    function openManager() {
        refresh()
        beginNew()
        show()
        raise()
        requestActivate()
    }

    function beginNew() {
        editingMemoryId = 0
        editingStatus = "confirmed"
        kindSelector.currentIndex = 0
        memoryContent.clear()
        importanceInput.value = 3
        confidenceInput.value = 100
        lockedInput.checked = true
    }

    function editMemory(item) {
        editingMemoryId = Number(item.id)
        editingStatus = String(item.status)
        kindSelector.currentIndex = Math.max(
            0,
            kindCodes.indexOf(String(item.kind))
        )
        memoryContent.text = String(item.content)
        importanceInput.value = Number(item.importance)
        confidenceInput.value = Math.round(Number(item.confidence) * 100)
        lockedInput.checked = Boolean(item.operator_locked)
    }

    component MText: Text {
        color: memoryWindow.textMain
        font.family: "Microsoft YaHei UI"
        font.pixelSize: 12
    }

    component FlatButton: Button {
        id: button
        property bool primary: false
        property bool destructive: false
        implicitHeight: 38
        font.family: "Microsoft YaHei UI"
        font.pixelSize: 11
        contentItem: Text {
            text: button.text
            color: button.primary ? "#061310"
                                  : (button.destructive
                                     ? memoryWindow.danger
                                     : memoryWindow.textMain)
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            font: button.font
        }
        background: Rectangle {
            radius: 9
            color: button.primary
                   ? memoryWindow.cyan
                   : (button.hovered
                      ? Qt.lighter(memoryWindow.field, 1.18)
                      : memoryWindow.field)
            border.color: button.destructive
                          ? memoryWindow.danger
                          : (button.primary ? "transparent" : memoryWindow.stroke)
            opacity: button.enabled ? 1 : 0.42
        }
    }

    component FieldBackground: Rectangle {
        radius: 9
        color: memoryWindow.field
        border.color: parent.activeFocus ? memoryWindow.cyan
                                         : memoryWindow.stroke
    }

    Rectangle {
        anchors.fill: parent
        anchors.margins: 14
        radius: 18
        color: panel
        border.color: stroke

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 20
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                ColumnLayout {
                    spacing: 2
                    MText {
                        text: "观众记忆管理"
                        font.pixelSize: 20
                        font.weight: Font.Bold
                    }
                    MText {
                        text: "真实 SQLite 数据 · 按角色和平台 UID 隔离"
                        color: memoryWindow.textSoft
                        font.pixelSize: 10
                    }
                }
                Item { Layout.fillWidth: true }
                Rectangle {
                    implicitWidth: editState.implicitWidth + 24
                    implicitHeight: 32
                    radius: 16
                    color: liveBackend.memoryEditingAllowed
                           ? "#102B29" : "#2A2020"
                    border.color: liveBackend.memoryEditingAllowed
                                  ? "#246A60" : "#6A3A45"
                    MText {
                        id: editState
                        anchors.centerIn: parent
                        text: liveBackend.memoryEditingAllowed
                              ? "可编辑"
                              : "直播 / 整理中 · 仅查看"
                        color: liveBackend.memoryEditingAllowed
                               ? memoryWindow.cyan : memoryWindow.danger
                        font.pixelSize: 10
                    }
                }
                FlatButton {
                    text: "刷新"
                    implicitWidth: 70
                    onClicked: memoryWindow.refresh()
                }
                FlatButton {
                    text: "关闭"
                    implicitWidth: 70
                    onClicked: memoryWindow.hide()
                }
            }

            MText {
                Layout.fillWidth: true
                text: liveBackend.isLive
                      ? "当前直播仍使用开播时的不可变记忆快照；结束直播后才可修改，修改会从下一场生效。"
                      : "手动新增或编辑默认锁定；锁定记忆不会被场后自动维护更新或删除。"
                color: liveBackend.isLive ? memoryWindow.danger
                                          : memoryWindow.textSoft
                font.pixelSize: 10
                wrapMode: Text.Wrap
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 12

                Rectangle {
                    Layout.preferredWidth: 290
                    Layout.fillHeight: true
                    radius: 14
                    color: panelAlt
                    border.color: stroke
                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 10
                        RowLayout {
                            Layout.fillWidth: true
                            TextField {
                                id: viewerSearch
                                objectName: "memoryViewerSearch"
                                Layout.fillWidth: true
                                implicitHeight: 38
                                color: memoryWindow.textMain
                                placeholderText: "搜索昵称或 UID"
                                placeholderTextColor: memoryWindow.textSoft
                                font.family: "Microsoft YaHei UI"
                                background: FieldBackground {}
                                onAccepted: memoryWindow.refresh()
                            }
                            FlatButton {
                                text: "搜索"
                                implicitWidth: 58
                                onClicked: memoryWindow.refresh()
                            }
                        }
                        MText {
                            text: "观众画像  " + liveBackend.memoryViewers.length
                            color: memoryWindow.textSoft
                            font.pixelSize: 10
                        }
                        ListView {
                            id: viewerList
                            objectName: "memoryViewerList"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            spacing: 7
                            clip: true
                            model: liveBackend.memoryViewers
                            ScrollBar.vertical: ScrollBar {}
                            delegate: Rectangle {
                                required property var modelData
                                width: viewerList.width
                                height: 72
                                radius: 10
                                color: String(modelData.owner_id)
                                       === liveBackend.selectedMemoryOwner
                                       ? "#18313A" : memoryWindow.field
                                border.color: String(modelData.owner_id)
                                              === liveBackend.selectedMemoryOwner
                                              ? memoryWindow.cyan : memoryWindow.stroke
                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 2
                                    RowLayout {
                                        Layout.fillWidth: true
                                        MText {
                                            text: String(modelData.nickname)
                                            font.weight: Font.DemiBold
                                            elide: Text.ElideRight
                                            Layout.fillWidth: true
                                        }
                                        MText {
                                            text: Number(modelData.memory_count) + " 条"
                                            color: memoryWindow.cyan
                                            font.pixelSize: 10
                                        }
                                    }
                                    MText {
                                        text: String(modelData.owner_id)
                                        color: memoryWindow.textSoft
                                        font.pixelSize: 9
                                        elide: Text.ElideMiddle
                                        Layout.fillWidth: true
                                    }
                                    MText {
                                        text: Number(modelData.message_count) + " 条历史消息"
                                        color: memoryWindow.textSoft
                                        font.pixelSize: 9
                                    }
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: {
                                        liveBackend.selectMemoryViewer(
                                            String(parent.modelData.owner_id)
                                        )
                                        memoryWindow.beginNew()
                                    }
                                }
                            }
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    radius: 14
                    color: panelAlt
                    border.color: stroke
                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                MText {
                                    text: liveBackend.selectedMemoryViewer.nickname
                                          || "尚未选择观众"
                                    font.pixelSize: 16
                                    font.weight: Font.DemiBold
                                }
                                MText {
                                    text: liveBackend.selectedMemoryOwner
                                    color: memoryWindow.textSoft
                                    font.pixelSize: 9
                                }
                            }
                            CheckBox {
                                id: showInactive
                                objectName: "memoryShowInactive"
                                text: "显示历史状态"
                                onToggled: memoryWindow.refresh()
                                contentItem: MText {
                                    text: parent.text
                                    leftPadding: parent.indicator.width + parent.spacing
                                    verticalAlignment: Text.AlignVCenter
                                    font.pixelSize: 10
                                }
                            }
                            FlatButton {
                                text: "新增记忆"
                                implicitWidth: 86
                                enabled: !!liveBackend.selectedMemoryOwner
                                         && liveBackend.memoryEditingAllowed
                                onClicked: memoryWindow.beginNew()
                            }
                        }

                        ListView {
                            id: memoryList
                            objectName: "viewerMemoryList"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            Layout.minimumHeight: 190
                            spacing: 7
                            clip: true
                            model: liveBackend.viewerMemories
                            ScrollBar.vertical: ScrollBar {}
                            delegate: Rectangle {
                                required property var modelData
                                width: memoryList.width
                                height: 78
                                radius: 10
                                color: Number(modelData.id) === memoryWindow.editingMemoryId
                                       ? "#1B2C3D" : memoryWindow.field
                                border.color: Number(modelData.id)
                                              === memoryWindow.editingMemoryId
                                              ? memoryWindow.violet : memoryWindow.stroke
                                RowLayout {
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 10
                                    Rectangle {
                                        width: 58
                                        height: 24
                                        radius: 12
                                        color: "#20283A"
                                        MText {
                                            anchors.centerIn: parent
                                            text: memoryWindow.kindLabel(
                                                String(modelData.kind)
                                            )
                                            color: memoryWindow.violet
                                            font.pixelSize: 9
                                        }
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 3
                                        MText {
                                            Layout.fillWidth: true
                                            text: String(modelData.content)
                                            wrapMode: Text.Wrap
                                            maximumLineCount: 2
                                            elide: Text.ElideRight
                                        }
                                        MText {
                                            text: memoryWindow.statusLabel(
                                                      String(modelData.status)
                                                  )
                                                  + " · 重要度 "
                                                  + Number(modelData.importance)
                                                  + " · 置信度 "
                                                  + Math.round(
                                                      Number(modelData.confidence) * 100
                                                  )
                                                  + "%"
                                                  + (modelData.operator_locked
                                                     ? " · 已锁定" : "")
                                            color: String(modelData.status) === "deleted"
                                                   ? memoryWindow.danger
                                                   : memoryWindow.textSoft
                                            font.pixelSize: 9
                                        }
                                    }
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: memoryWindow.editMemory(
                                        parent.modelData
                                    )
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 228
                            radius: 12
                            color: memoryWindow.field
                            border.color: memoryWindow.stroke
                            ColumnLayout {
                                anchors.fill: parent
                                anchors.margins: 12
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true
                                    MText {
                                        text: memoryWindow.editingMemoryId > 0
                                              ? "编辑记忆 #" + memoryWindow.editingMemoryId
                                              : "新增记忆"
                                        font.weight: Font.DemiBold
                                    }
                                    Item { Layout.fillWidth: true }
                                    MText {
                                        text: memoryWindow.editingMemoryId > 0
                                              ? memoryWindow.statusLabel(
                                                    memoryWindow.editingStatus
                                                ) : ""
                                        color: memoryWindow.textSoft
                                        font.pixelSize: 10
                                    }
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    ComboBox {
                                        id: kindSelector
                                        objectName: "memoryKind"
                                        implicitWidth: 120
                                        implicitHeight: 36
                                        model: ["事实", "偏好", "边界", "事件", "关系"]
                                    }
                                    MText { text: "重要度"; color: memoryWindow.textSoft }
                                    SpinBox {
                                        id: importanceInput
                                        objectName: "memoryImportance"
                                        from: 1
                                        to: 5
                                        value: 3
                                        editable: true
                                    }
                                    MText { text: "置信度"; color: memoryWindow.textSoft }
                                    SpinBox {
                                        id: confidenceInput
                                        objectName: "memoryConfidence"
                                        from: 0
                                        to: 100
                                        value: 100
                                        editable: true
                                        textFromValue: function(value) {
                                            return value + "%"
                                        }
                                        valueFromText: function(text) {
                                            return Math.max(
                                                0,
                                                Math.min(
                                                    100,
                                                    parseInt(text) || 0
                                                )
                                            )
                                        }
                                    }
                                    CheckBox {
                                        id: lockedInput
                                        objectName: "memoryOperatorLocked"
                                        checked: true
                                        text: "锁定，防止自动维护覆盖"
                                        contentItem: MText {
                                            text: parent.text
                                            leftPadding: parent.indicator.width
                                                         + parent.spacing
                                            verticalAlignment: Text.AlignVCenter
                                            font.pixelSize: 10
                                        }
                                    }
                                }
                                ScrollView {
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    TextArea {
                                        id: memoryContent
                                        objectName: "memoryContent"
                                        color: memoryWindow.textMain
                                        placeholderText: "输入对该观众有长期价值的事实、偏好、边界、事件或关系"
                                        placeholderTextColor: memoryWindow.textSoft
                                        wrapMode: TextEdit.Wrap
                                        font.family: "Microsoft YaHei UI"
                                        font.pixelSize: 11
                                        background: Rectangle {
                                            color: memoryWindow.panelAlt
                                            radius: 8
                                            border.color: memoryContent.activeFocus
                                                          ? memoryWindow.cyan
                                                          : memoryWindow.stroke
                                        }
                                    }
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    FlatButton {
                                        text: memoryWindow.editingStatus === "deleted"
                                              ? "恢复"
                                              : "删除"
                                        destructive: memoryWindow.editingStatus !== "deleted"
                                        implicitWidth: 72
                                        visible: memoryWindow.editingMemoryId > 0
                                        enabled: liveBackend.memoryEditingAllowed
                                        onClicked: {
                                            if (memoryWindow.editingStatus === "deleted") {
                                                if (liveBackend.restoreViewerMemory(
                                                        memoryWindow.editingMemoryId
                                                    )) {
                                                    memoryWindow.beginNew()
                                                }
                                            } else {
                                                memoryWindow.pendingDeleteId =
                                                    memoryWindow.editingMemoryId
                                                deleteConfirm.open()
                                            }
                                        }
                                    }
                                    Item { Layout.fillWidth: true }
                                    MText {
                                        text: memoryContent.length + " / 500"
                                        color: memoryContent.length > 500
                                               ? memoryWindow.danger
                                               : memoryWindow.textSoft
                                        font.pixelSize: 9
                                    }
                                    FlatButton {
                                        text: memoryWindow.editingMemoryId > 0
                                              ? "保存修改" : "保存新增"
                                        primary: true
                                        implicitWidth: 92
                                        enabled: liveBackend.memoryEditingAllowed
                                                 && !!liveBackend.selectedMemoryOwner
                                                 && memoryContent.text.trim().length > 0
                                                 && memoryContent.text.trim().length <= 500
                                        onClicked: {
                                            if (liveBackend.saveViewerMemory(
                                                    memoryWindow.editingMemoryId,
                                                    memoryWindow.kindCodes[
                                                        kindSelector.currentIndex
                                                    ],
                                                    memoryContent.text,
                                                    importanceInput.value,
                                                    confidenceInput.value / 100.0,
                                                    lockedInput.checked
                                                )) {
                                                memoryWindow.beginNew()
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            MText {
                Layout.fillWidth: true
                text: "数据库：" + liveBackend.memoryDatabasePath
                color: memoryWindow.textSoft
                font.pixelSize: 9
                elide: Text.ElideMiddle
            }
        }
    }

    Popup {
        id: deleteConfirm
        objectName: "memoryDeleteConfirm"
        anchors.centerIn: parent
        width: 390
        height: 170
        modal: true
        closePolicy: Popup.CloseOnEscape
        background: Rectangle {
            color: memoryWindow.panel
            radius: 16
            border.color: memoryWindow.danger
        }
        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 20
            MText {
                text: "删除这条观众记忆？"
                font.pixelSize: 16
                font.weight: Font.Bold
            }
            MText {
                Layout.fillWidth: true
                text: "删除后不会再被 LLM 召回。记录采用软删除，可通过“显示历史状态”恢复。"
                wrapMode: Text.Wrap
                color: memoryWindow.textSoft
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                FlatButton {
                    text: "取消"
                    onClicked: deleteConfirm.close()
                }
                FlatButton {
                    text: "确认删除"
                    destructive: true
                    onClicked: {
                        if (liveBackend.deleteViewerMemory(
                                memoryWindow.pendingDeleteId
                            )) {
                            memoryWindow.beginNew()
                        }
                        deleteConfirm.close()
                    }
                }
            }
        }
    }
}
