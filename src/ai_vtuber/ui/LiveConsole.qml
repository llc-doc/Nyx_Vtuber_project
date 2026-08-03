import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

ApplicationWindow {
    id: window
    objectName: "liveConsoleWindow"
    width: 1420
    height: 900
    minimumWidth: 1120
    minimumHeight: 720
    visible: true
    title: "Nyx Live 0.5"
    color: bg

    property string themeName: liveBackend.uiTheme
    readonly property bool dayTheme: themeName === "day"
    readonly property bool nightTheme: themeName === "night"
    readonly property color bg: dayTheme ? "#EEF5F7" : (nightTheme ? "#05070D" : "#071018")
    readonly property color bgEnd: dayTheme ? "#DDEBED" : (nightTheme ? "#080B13" : "#090D18")
    readonly property color panel: dayTheme ? "#FFFFFF" : (nightTheme ? "#0A0D14" : "#0D1924")
    readonly property color panelAlt: dayTheme ? "#F4F8F9" : (nightTheme ? "#10141E" : "#101E2B")
    readonly property color inputBg: dayTheme ? "#F7FAFB" : (nightTheme ? "#070A10" : "#09151F")
    readonly property color stroke: dayTheme ? "#C8D8DC" : (nightTheme ? "#222936" : "#1D3040")
    readonly property color textPrimary: dayTheme ? "#173039" : "#E8F1F7"
    readonly property color textSecondary: dayTheme ? "#607780" : (nightTheme ? "#8994A3" : "#8195A5")
    readonly property color cyan: dayTheme ? "#168D83" : (nightTheme ? "#5AF0D8" : "#53E4D0")
    readonly property color violet: dayTheme ? "#7054C8" : "#A788FF"
    readonly property color danger: dayTheme ? "#C53D5A" : "#FF6685"

    property var currentProfile: liveBackend.selectedProfile
    property string toastText: ""
    property string toastKind: "success"

    Timer {
        interval: 2000
        repeat: true
        running: liveBackend.status === "live"
        triggeredOnStart: true
        onTriggered: liveBackend.refreshStageStatus()
    }

    component AppText: Text {
        color: window.textPrimary
        font.family: "Microsoft YaHei UI"
        renderType: Text.NativeRendering
    }

    component SectionLabel: AppText {
        font.pixelSize: 11
        font.weight: Font.DemiBold
        font.letterSpacing: 1.5
        color: window.textSecondary
    }

    component Card: Rectangle {
        color: window.panel
        radius: 18
        border.color: window.stroke
        border.width: 1
    }

    component GlowButton: Button {
        id: control
        property color accent: window.cyan
        property bool quiet: false
        implicitHeight: 46
        Layout.maximumHeight: implicitHeight
        font.family: "Microsoft YaHei UI"
        font.pixelSize: 13
        font.weight: Font.DemiBold
        contentItem: Text {
            text: control.text
            font: control.font
            color: control.quiet ? window.textPrimary : "#061310"
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 12
            color: control.quiet
                   ? (control.hovered ? window.panelAlt : window.inputBg)
                   : (control.pressed ? Qt.darker(control.accent, 1.18) : control.accent)
            border.color: control.quiet ? window.stroke : "transparent"
            opacity: control.enabled ? 1 : 0.45
            Behavior on color { ColorAnimation { duration: 120 } }
        }
    }

    component ModernCombo: ComboBox {
        id: combo
        implicitHeight: 44
        Layout.maximumHeight: implicitHeight
        leftPadding: 14
        rightPadding: 36
        font.family: "Microsoft YaHei UI"
        font.pixelSize: 13
        contentItem: Text {
            leftPadding: 0
            text: combo.displayText
            color: window.textPrimary
            font: combo.font
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        indicator: Canvas {
            x: combo.width - width - 14
            y: combo.topPadding + (combo.availableHeight - height) / 2
            width: 10; height: 6
            onPaint: {
                var ctx = getContext("2d")
                ctx.reset()
                ctx.moveTo(0, 0); ctx.lineTo(width, 0); ctx.lineTo(width / 2, height)
                ctx.closePath(); ctx.fillStyle = window.textSecondary; ctx.fill()
            }
        }
        background: Rectangle {
            radius: 11
            color: window.inputBg
            border.color: combo.activeFocus ? window.cyan : window.stroke
            Behavior on border.color { ColorAnimation { duration: 120 } }
        }
        popup: Popup {
            y: combo.height + 6
            width: combo.width
            implicitHeight: Math.min(contentItem.implicitHeight + 12, 280)
            padding: 6
            contentItem: ListView {
                clip: true
                implicitHeight: contentHeight
                model: combo.popup.visible ? combo.delegateModel : null
                currentIndex: combo.highlightedIndex
                ScrollIndicator.vertical: ScrollIndicator {}
            }
            background: Rectangle {
                color: window.panelAlt; radius: 12
                border.color: window.stroke
            }
        }
        delegate: ItemDelegate {
            width: combo.width - 12
            height: 40
            contentItem: Text {
                text: modelData
                color: highlighted ? window.cyan : window.textPrimary
                font: combo.font
                verticalAlignment: Text.AlignVCenter
                leftPadding: 8
            }
            background: Rectangle {
                radius: 8
                color: highlighted ? window.panelAlt : "transparent"
            }
        }
    }

    component ModernField: TextField {
        implicitHeight: 44
        Layout.maximumHeight: implicitHeight
        leftPadding: 14
        rightPadding: 14
        color: window.textPrimary
        selectionColor: window.violet
        selectedTextColor: "#071018"
        placeholderTextColor: "#526574"
        font.family: "Microsoft YaHei UI"
        font.pixelSize: 13
        background: Rectangle {
            color: window.inputBg
            radius: 11
            border.color: parent.activeFocus ? window.cyan : window.stroke
        }
    }

    component StatusDot: Rectangle {
        property bool ready: false
        width: 7; height: 7; radius: 4
        color: ready ? window.cyan : "#536675"
    }

    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0.0; color: window.panelAlt }
            GradientStop { position: 0.55; color: window.bg }
            GradientStop { position: 1.0; color: window.bgEnd }
        }
    }

    Rectangle {
        width: 460; height: 460; radius: 230
        x: window.width - 260; y: -260
        color: "#2C8278"; opacity: 0.10
    }
    Rectangle {
        width: 360; height: 360; radius: 180
        x: 150; y: window.height - 180
        color: "#6046A9"; opacity: 0.08
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 22
        spacing: 16

        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 58
            spacing: 14

            Rectangle {
                width: 42; height: 42; radius: 13
                gradient: Gradient {
                    GradientStop { position: 0; color: window.cyan }
                    GradientStop { position: 1; color: window.violet }
                }
                AppText {
                    anchors.centerIn: parent
                    text: "N"
                    color: "#071018"
                    font.pixelSize: 20
                    font.bold: true
                }
            }
            ColumnLayout {
                spacing: 1
                AppText { text: "NYX LIVE 0.5"; font.pixelSize: 18; font.weight: Font.Bold; font.letterSpacing: 1.2 }
                AppText { text: "AI VTUBER CONTROL SYSTEM"; font.pixelSize: 9; color: window.textSecondary; font.letterSpacing: 1.5 }
            }
            Item { Layout.fillWidth: true }
            ModernCombo {
                id: themeSelector
                implicitWidth: 92
                model: ["默认", "白天", "夜晚"]
                Component.onCompleted: currentIndex = liveBackend.uiTheme === "day" ? 1 :
                                                    (liveBackend.uiTheme === "night" ? 2 : 0)
                onActivated: {
                    window.themeName = currentIndex === 1 ? "day" :
                                       (currentIndex === 2 ? "night" : "default")
                    liveBackend.setUiTheme(window.themeName)
                }
            }
            GlowButton {
                text: "记忆透视"
                implicitWidth: 98
                quiet: true
                onClicked: {
                    liveBackend.refreshDiagnostics()
                    diagnosticsPopup.open()
                }
            }
            GlowButton {
                text: "动作配置"
                implicitWidth: 98
                quiet: true
                enabled: !!currentProfile.configPath
                onClicked: actionTunerWindow.openForProfile(
                    currentProfile.configPath,
                    currentProfile.modelDir || ""
                )
            }
            GlowButton {
                text: "欢迎配置"
                implicitWidth: 98
                quiet: true
                onClicked: welcomeSettingsWindow.openSettings()
            }
            GlowButton {
                text: liveBackend.apiSetupComplete ? "API 设置  ✓" : "API 设置  !"
                implicitWidth: 112
                quiet: true
                enabled: liveBackend.canStartLive
                onClicked: liveBackend.openApiSettings()
            }
            Rectangle {
                implicitWidth: statusRow.implicitWidth + 28
                implicitHeight: 36
                radius: 18
                color: liveBackend.status === "live" ? "#102B29" :
                       liveBackend.status === "maintaining" ? "#241D38" :
                       liveBackend.status === "error" ? "#321923" : "#111F2A"
                border.color: liveBackend.status === "live" ? "#246A60" :
                              liveBackend.status === "maintaining" ? "#554080" :
                              liveBackend.status === "error" ? "#6A2A3E" : window.stroke
                RowLayout {
                    id: statusRow
                    anchors.centerIn: parent
                    spacing: 9
                    Rectangle {
                        width: 8; height: 8; radius: 4
                        color: liveBackend.status === "live" ? window.cyan :
                               liveBackend.status === "maintaining" ? window.violet :
                               liveBackend.status === "error" ? window.danger : "#7990A0"
                        SequentialAnimation on opacity {
                            running: liveBackend.status === "live"
                                     || liveBackend.status === "maintaining"
                            loops: Animation.Infinite
                            NumberAnimation { to: 0.35; duration: 900 }
                            NumberAnimation { to: 1; duration: 900 }
                        }
                    }
                    AppText {
                        text: liveBackend.status === "live" ? "LIVE" :
                              liveBackend.status === "maintaining" ? "MEMORY" :
                              liveBackend.status === "starting" || liveBackend.status === "warming"
                              || liveBackend.status === "connecting" ? "STARTING" :
                              liveBackend.status === "error" ? "ERROR" : "STANDBY"
                        font.pixelSize: 11; font.weight: Font.Bold; font.letterSpacing: 1.0
                    }
                }
            }
            GlowButton {
                text: liveBackend.isLive ? "结束直播" :
                      liveBackend.isMaintaining ? "记忆整理中" : "一键开播"
                implicitWidth: 126
                accent: liveBackend.isLive ? window.danger : window.cyan
                enabled: liveBackend.isLive || liveBackend.canStartLive
                onClicked: {
                    if (liveBackend.isLive) {
                        liveBackend.stopLive()
                    } else {
                        liveBackend.setLlm(llmProvider.currentText, llmModel.text)
                        liveBackend.setTts(ttsProvider.currentText, ttsModel.text, ttsVoice.text)
                        liveBackend.setChat(chatProvider.currentText, roomField.text)
                        liveBackend.startLive()
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 16

            Card {
                Layout.preferredWidth: 310
                Layout.fillHeight: true

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 20
                    spacing: 14

                    SectionLabel { text: "角色与 LIVE2D" }
                    ModernCombo {
                        id: profileCombo
                        Layout.fillWidth: true
                        enabled: liveBackend.canStartLive
                        model: liveBackend.modelProfiles.map(function(item) { return item.name })
                        Component.onCompleted: {
                            for (var i = 0; i < liveBackend.modelProfiles.length; ++i)
                                if (liveBackend.modelProfiles[i].id === currentProfile.id) currentIndex = i
                        }
                        onActivated: liveBackend.selectProfile(liveBackend.modelProfiles[currentIndex].id)
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 116
                        radius: 14; color: window.panelAlt
                        border.color: window.stroke
                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 14; spacing: 7
                            AppText {
                                text: currentProfile.name || "未配置"
                                font.pixelSize: 17; font.weight: Font.DemiBold
                            }
                            AppText {
                                Layout.fillWidth: true
                                text: currentProfile.description || "选择一个角色模型"
                                color: window.textSecondary; font.pixelSize: 11
                                wrapMode: Text.WordWrap; maximumLineCount: 3; elide: Text.ElideRight
                            }
                            RowLayout {
                                spacing: 7
                                StatusDot { ready: !!currentProfile.modelReady }
                                AppText { text: currentProfile.modelReady ? "模型目录已就绪" : "模型目录未找到"; color: window.textSecondary; font.pixelSize: 10 }
                            }
                        }
                    }

                    SectionLabel { text: "上下文载荷"; Layout.topMargin: 4 }
                    Repeater {
                        model: [
                            { label: "角色人设", ready: !!currentProfile.personaReady,
                              value: currentProfile.personaReady ? "已绑定" : "未配置" },
                            { label: "长期记忆", ready: !!currentProfile.memoryReady,
                              value: currentProfile.memoryReady ? "独立库" : "首次创建" },
                            { label: "动作注册", ready: !!currentProfile.registryReady,
                              value: (currentProfile.actionCount || 0) + " 项" },
                            { label: "表情通道", ready: (currentProfile.expressionCount || 0) > 0,
                              value: (currentProfile.expressionCount || 0) + " 项" }
                        ]
                        delegate: RowLayout {
                            Layout.fillWidth: true
                            spacing: 9
                            StatusDot { ready: modelData.ready }
                            AppText { text: modelData.label; color: window.textSecondary; font.pixelSize: 12 }
                            Item { Layout.fillWidth: true }
                            AppText { text: modelData.value; font.pixelSize: 12; font.weight: Font.DemiBold }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            AppText {
                                text: "24 小时跨场次对话"
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                            AppText {
                                text: "同一角色、同一 UID；开播时锁定"
                                color: window.textSecondary
                                font.pixelSize: 9
                            }
                        }
                        GlowButton {
                            text: "−"
                            quiet: true
                            implicitWidth: 34
                            implicitHeight: 32
                            enabled: liveBackend.canStartLive
                                     && liveBackend.recentDialogueTurns > 2
                            onClicked: liveBackend.setRecentDialogueTurns(
                                           liveBackend.recentDialogueTurns - 1)
                        }
                        AppText {
                            text: liveBackend.recentDialogueTurns + " 组"
                            color: window.cyan
                            font.pixelSize: 12
                            font.weight: Font.Bold
                            Layout.minimumWidth: 42
                            horizontalAlignment: Text.AlignHCenter
                        }
                        GlowButton {
                            text: "+"
                            quiet: true
                            implicitWidth: 34
                            implicitHeight: 32
                            enabled: liveBackend.canStartLive
                                     && liveBackend.recentDialogueTurns < 10
                            onClicked: liveBackend.setRecentDialogueTurns(
                                           liveBackend.recentDialogueTurns + 1)
                        }
                    }

                    GlowButton {
                        Layout.fillWidth: true
                        text: "首次开播 / 重置上下文"
                        quiet: true
                        enabled: liveBackend.canStartLive
                        onClicked: liveBackend.prepareContext()
                    }
                    AppText {
                        Layout.fillWidth: true
                        text: "重新绑定人设、动作表和关键记忆；不删除 SQLite 长期记忆。"
                        color: window.textSecondary; font.pixelSize: 10
                        wrapMode: Text.WordWrap
                    }

                    Rectangle { Layout.fillWidth: true; height: 1; color: window.stroke }
                    SectionLabel { text: "场次后记忆维护" }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 9
                        StatusDot {
                            ready: liveBackend.memoryState === "completed"
                                   || liveBackend.memoryState === "never"
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            AppText {
                                text: "Doubao 2.0 Mini"
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                            AppText {
                                Layout.fillWidth: true
                                text: liveBackend.memoryDetail
                                color: window.textSecondary
                                font.pixelSize: 10
                                elide: Text.ElideRight
                            }
                        }
                    }
                    GlowButton {
                        Layout.fillWidth: true
                        text: liveBackend.memoryState === "pending_retry"
                              ? "重试记忆整理" : "手动整理未完成场次"
                        quiet: true
                        enabled: liveBackend.canStartLive
                        onClicked: liveBackend.maintainMemory()
                    }
                    GlowButton {
                        Layout.fillWidth: true
                        text: "查看与编辑观众记忆"
                        quiet: true
                        onClicked: memoryManagerWindow.openManager()
                    }
                    AppText {
                        Layout.fillWidth: true
                        text: "防重复提交；失败时保留原始弹幕，不写入半套记忆。"
                        color: window.textSecondary
                        font.pixelSize: 10
                        wrapMode: Text.WordWrap
                    }
                    Item { Layout.fillHeight: true }
                    Rectangle { Layout.fillWidth: true; height: 1; color: window.stroke }
                    RowLayout {
                        Layout.fillWidth: true
                        AppText { text: "会话状态"; color: window.textSecondary; font.pixelSize: 11 }
                        Item { Layout.fillWidth: true }
                        AppText { text: liveBackend.statusDetail; font.pixelSize: 11; color: window.cyan; Layout.maximumWidth: 180; elide: Text.ElideRight }
                    }
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 16

                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 220
                    Layout.minimumHeight: 220
                    Layout.maximumHeight: 220
                    spacing: 16

                    Card {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 20; spacing: 11
                            RowLayout {
                                Layout.fillWidth: true
                                Rectangle { width: 34; height: 34; radius: 10; color: "#172B37"
                                    AppText { anchors.centerIn: parent; text: "LLM"; font.pixelSize: 9; font.bold: true; color: window.cyan }
                                }
                                ColumnLayout {
                                    spacing: 0
                                    AppText { text: "语言模型"; font.pixelSize: 15; font.weight: Font.DemiBold }
                                    AppText { text: "流式回复与语义动作"; font.pixelSize: 10; color: window.textSecondary }
                                }
                                Item { Layout.fillWidth: true }
                            }
                            SectionLabel { text: "服务提供方" }
                            ModernCombo {
                                id: llmProvider
                                Layout.fillWidth: true
                                enabled: liveBackend.canStartLive
                                model: ["doubao", "simulated"]
                                Component.onCompleted: currentIndex = Math.max(0, model.indexOf(liveBackend.llmProvider))
                            }
                            SectionLabel { text: "模型" }
                            ModernField {
                                id: llmModel
                                Layout.fillWidth: true
                                enabled: liveBackend.canStartLive
                                text: liveBackend.llmModel
                                onEditingFinished: liveBackend.setLlm(llmProvider.currentText, text)
                            }
                        }
                    }

                    Card {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 20; spacing: 11
                            RowLayout {
                                Layout.fillWidth: true
                                Rectangle { width: 34; height: 34; radius: 10; color: "#29213D"
                                    AppText { anchors.centerIn: parent; text: "TTS"; font.pixelSize: 9; font.bold: true; color: window.violet }
                                }
                                ColumnLayout {
                                    spacing: 0
                                    AppText { text: "语音合成"; font.pixelSize: 15; font.weight: Font.DemiBold }
                                    AppText { text: "模型与主播音色"; font.pixelSize: 10; color: window.textSecondary }
                                }
                                Item { Layout.fillWidth: true }
                            }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 10
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 6
                                    SectionLabel { text: "提供方" }
                                    ModernCombo {
                                        id: ttsProvider
                                        Layout.fillWidth: true
                                        enabled: liveBackend.canStartLive
                                        model: ["simulated", "aliyun_dashscope", "cosyvoice_service", "cosyvoice", "kokoro", "elevenlabs"]
                                        Component.onCompleted: currentIndex = Math.max(0, model.indexOf(liveBackend.ttsProvider))
                                        onActivated: {
                                            if (currentText === "simulated") {
                                                ttsModel.text = "built-in tone"
                                                ttsVoice.text = ""
                                            } else if (currentText === "aliyun_dashscope") {
                                                ttsModel.text = "cosyvoice-v3-flash"
                                                if (!ttsVoice.text) ttsVoice.text = "longfeifei_v3"
                                            } else if (currentText === "kokoro") {
                                                ttsModel.text = "kokoro-v1.1-zh.onnx"
                                                ttsVoice.text = "zf_001"
                                            } else if (currentText === "cosyvoice") {
                                                ttsModel.text = "pretrained_models/Fun-CosyVoice3-0.5B"
                                            } else if (currentText === "elevenlabs") {
                                                ttsModel.text = "eleven_multilingual_v2"
                                                ttsVoice.text = "JBFqnCBsd6RMkjVDRZzb"
                                            } else {
                                                ttsModel.text = "127.0.0.1:8765"
                                            }
                                        }
                                    }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 6
                                    SectionLabel { text: "音色" }
                                    ModernField {
                                        id: ttsVoice
                                        Layout.fillWidth: true
                                        enabled: liveBackend.canStartLive
                                        text: liveBackend.ttsVoice
                                    }
                                }
                            }
                            SectionLabel { text: "模型 / 服务端点" }
                            ModernField {
                                id: ttsModel
                                Layout.fillWidth: true
                                enabled: liveBackend.canStartLive
                                text: liveBackend.ttsModel
                                onEditingFinished: liveBackend.setTts(ttsProvider.currentText, text, ttsVoice.text)
                            }
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 190
                    Layout.minimumHeight: 190
                    Layout.maximumHeight: 190
                    spacing: 16
                    Card {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 20; spacing: 12
                            RowLayout {
                                Layout.fillWidth: true
                                AppText { text: "直播混音"; font.pixelSize: 15; font.weight: Font.DemiBold }
                                AppText { text: "运行时实时生效"; font.pixelSize: 10; color: window.cyan }
                                Item { Layout.fillWidth: true }
                                AppText { text: "独立主音量"; font.pixelSize: 10; color: window.textSecondary }
                            }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 24
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 6
                                    RowLayout {
                                        Layout.fillWidth: true
                                        AppText { text: "TTS 输出"; font.pixelSize: 12 }
                                        Item { Layout.fillWidth: true }
                                        AppText { text: Math.round(ttsSlider.value * 100) + "%"; color: window.cyan; font.pixelSize: 12; font.weight: Font.Bold }
                                    }
                                    Slider {
                                        id: ttsSlider
                                        Layout.fillWidth: true
                                        from: 0; to: 1; value: liveBackend.ttsVolume
                                        onMoved: liveBackend.setTtsVolume(value)
                                        background: Rectangle {
                                            x: parent.leftPadding; y: parent.topPadding + parent.availableHeight / 2 - height / 2
                                            width: parent.availableWidth; height: 5; radius: 3; color: "#1B2A35"
                                            Rectangle { width: parent.width * ttsSlider.visualPosition; height: parent.height; radius: 3; color: window.cyan }
                                        }
                                        handle: Rectangle {
                                            x: ttsSlider.leftPadding + ttsSlider.visualPosition * (ttsSlider.availableWidth - width)
                                            y: ttsSlider.topPadding + ttsSlider.availableHeight / 2 - height / 2
                                            width: 18; height: 18; radius: 9; color: window.textPrimary
                                            border.color: window.cyan; border.width: 4
                                        }
                                    }
                                    AppText { text: "AI 说话、系统播报"; color: window.textSecondary; font.pixelSize: 10 }
                                }
                                Rectangle { width: 1; Layout.fillHeight: true; color: window.stroke }
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 6
                                    RowLayout {
                                        Layout.fillWidth: true
                                        AppText { text: "点唱输出"; font.pixelSize: 12 }
                                        Item { Layout.fillWidth: true }
                                        AppText { text: Math.round(songSlider.value * 100) + "%"; color: window.violet; font.pixelSize: 12; font.weight: Font.Bold }
                                    }
                                    Slider {
                                        id: songSlider
                                        Layout.fillWidth: true
                                        from: 0; to: 1; value: liveBackend.songVolume
                                        onMoved: liveBackend.setSongVolume(value)
                                        background: Rectangle {
                                            x: parent.leftPadding; y: parent.topPadding + parent.availableHeight / 2 - height / 2
                                            width: parent.availableWidth; height: 5; radius: 3; color: "#1B2A35"
                                            Rectangle { width: parent.width * songSlider.visualPosition; height: parent.height; radius: 3; color: window.violet }
                                        }
                                        handle: Rectangle {
                                            x: songSlider.leftPadding + songSlider.visualPosition * (songSlider.availableWidth - width)
                                            y: songSlider.topPadding + songSlider.availableHeight / 2 - height / 2
                                            width: 18; height: 18; radius: 9; color: window.textPrimary
                                            border.color: window.violet; border.width: 4
                                        }
                                    }
                                    AppText { text: "本地点唱；说话时仍自动压低"; color: window.textSecondary; font.pixelSize: 10 }
                                }
                            }
                        }
                    }

                    Card {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 14
                        spacing: 6
                        RowLayout {
                            Layout.fillWidth: true
                            AppText {
                                text: "Nyx 自主性与安全接管"
                                font.pixelSize: 15
                                font.weight: Font.DemiBold
                            }
                            AppText {
                                Layout.maximumWidth: 320
                                elide: Text.ElideRight
                                text: liveBackend.nyxActiveTopic.length > 0
                                      ? ("当前关注：" + liveBackend.nyxActiveTopic)
                                      : directorMode.currentText === "建议"
                                      ? "外部灵感，不是节目单；Nyx 可以忽略"
                                      : directorMode.currentText === "复述"
                                      ? "不经过 LLM，仅合成原文"
                                      : directorMode.currentText === "对话"
                                        ? "作为匿名观众消息公开回应"
                                        : "作为私有表演指令自然执行"
                                font.pixelSize: 10
                                color: window.textSecondary
                            }
                            Item { Layout.fillWidth: true }
                            AppText {
                                text: liveBackend.status === "live"
                                      ? ("舞台：" + liveBackend.stageFloor
                                         + " · 自主："
                                         + (liveBackend.nyxAutonomyEnabled ? "开启" : "暂停"))
                                      : "开播后可用"
                                font.pixelSize: 10
                                color: liveBackend.status === "live" ? window.cyan : window.textSecondary
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 7
                            GlowButton {
                                text: liveBackend.nyxAutonomyEnabled ? "暂停自主开口" : "开启自主开口"
                                quiet: true
                                implicitHeight: 32
                                Layout.fillWidth: true
                                enabled: liveBackend.status === "live"
                                onClicked: liveBackend.setNyxAutonomy(!liveBackend.nyxAutonomyEnabled)
                            }
                            GlowButton {
                                text: "冻结新节拍"
                                quiet: true
                                implicitHeight: 32
                                Layout.fillWidth: true
                                enabled: liveBackend.status === "live"
                                onClicked: liveBackend.holdNyxAutonomy()
                            }
                            GlowButton {
                                text: "交还 Nyx"
                                quiet: true
                                implicitHeight: 32
                                Layout.fillWidth: true
                                enabled: liveBackend.status === "live"
                                onClicked: liveBackend.resumeNyxAutonomy()
                            }
                            GlowButton {
                                text: "紧急停止"
                                accent: window.danger
                                implicitHeight: 32
                                Layout.fillWidth: true
                                enabled: liveBackend.status === "live"
                                onClicked: liveBackend.emergencyStopNyx()
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            ModernCombo {
                                id: directorMode
                                objectName: "directorMode"
                                implicitWidth: 112
                                enabled: liveBackend.status === "live"
                                model: ["建议", "复述", "对话", "提示"]
                            }
                            ModernField {
                                id: directorInput
                                objectName: "directorInput"
                                Layout.fillWidth: true
                                enabled: liveBackend.status === "live"
                                maximumLength: 500
                                placeholderText: directorMode.currentText === "建议"
                                                 ? "提供一个可被接受、改写或忽略的灵感"
                                                 : directorMode.currentText === "复述"
                                                 ? "输入要让 VTuber 原样说出的内容"
                                                 : directorMode.currentText === "对话"
                                                   ? "输入一条不会暴露本地身份的模拟弹幕"
                                                   : "输入希望 VTuber 自然完成的表演要求"
                                onAccepted: directorSendButton.send()
                            }
                            GlowButton {
                                id: directorSendButton
                                objectName: "directorSendButton"
                                text: "发送"
                                implicitWidth: 88
                                enabled: liveBackend.status === "live"
                                         && directorInput.text.trim().length > 0
                                function send() {
                                    if (directorMode.currentText === "建议") {
                                        if (liveBackend.suggestNyxTopic(directorInput.text))
                                            directorInput.clear()
                                    } else {
                                        var codes = ["repeat", "dialogue", "instruction"]
                                        liveBackend.sendDirectorCommand(
                                                codes[directorMode.currentIndex - 1],
                                                directorInput.text
                                            )
                                    }
                                }
                                onClicked: send()
                            }
                        }
                        AppText {
                            Layout.fillWidth: true
                            visible: liveBackend.nyxShowSegmentSummary.length > 0
                            elide: Text.ElideRight
                            text: "节目段落：" + liveBackend.nyxShowSegmentSummary
                            font.pixelSize: 10
                            color: window.cyan
                        }
                        AppText {
                            Layout.fillWidth: true
                            visible: liveBackend.nyxEntrySummary.length > 0
                                     || liveBackend.nyxShowPromise.length > 0
                            elide: Text.ElideRight
                            text: liveBackend.nyxEntrySummary.length > 0
                                  ? ("随机进入提示：" + liveBackend.nyxEntrySummary)
                                  : ("本段承诺：" + liveBackend.nyxShowPromise)
                            font.pixelSize: 10
                            color: window.textSecondary
                        }
                        AppText {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            text: liveBackend.nyxInnerDrive.length > 0
                                  ? ("Nyx 的动机：" + liveBackend.nyxInnerDrive)
                                  : directorMode.currentText === "建议"
                                  ? "建议会独立审计，但不会替 Nyx 决定话题；其余模式均不写入观众记忆。"
                                  : "人工文本是显式覆盖并独立审计；不会伪装成 Nyx 的自主决定。"
                            font.pixelSize: 10
                            color: window.textSecondary
                        }
                        }
                    }
                }

                Card {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 18; spacing: 10
                        RowLayout {
                            Layout.fillWidth: true
                            AppText { text: "运行日志"; font.pixelSize: 14; font.weight: Font.DemiBold }
                            Item { Layout.fillWidth: true }
                            ModernCombo {
                                id: chatProvider
                                implicitWidth: 130
                                enabled: liveBackend.canStartLive
                                model: ["bilibili", "terminal"]
                                Component.onCompleted: currentIndex = Math.max(0, model.indexOf(liveBackend.chatProvider))
                                onActivated: liveBackend.setChat(currentText, roomField.text)
                            }
                            ModernField {
                                id: roomField
                                implicitWidth: 120
                                enabled: liveBackend.canStartLive && chatProvider.currentText === "bilibili"
                                text: liveBackend.roomId
                                placeholderText: "直播间 ID"
                                onEditingFinished: liveBackend.setChat(chatProvider.currentText, text)
                            }
                            GlowButton {
                                text: "保存配置"; quiet: true; implicitWidth: 96; implicitHeight: 40
                                onClicked: {
                                    liveBackend.setLlm(llmProvider.currentText, llmModel.text)
                                    liveBackend.setTts(ttsProvider.currentText, ttsModel.text, ttsVoice.text)
                                    liveBackend.setChat(chatProvider.currentText, roomField.text)
                                    liveBackend.saveSettings()
                                }
                            }
                        }
                        Rectangle {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            radius: 12; color: window.inputBg; border.color: window.stroke
                            ScrollView {
                                anchors.fill: parent; anchors.margins: 10
                                TextArea {
                                    id: logArea
                                    readOnly: true
                                    color: "#9CB0BD"
                                    font.family: "Microsoft YaHei UI"
                                    font.pixelSize: 10
                                    wrapMode: TextEdit.WrapAnywhere
                                    background: null
                                    placeholderText: "开播后将在这里显示连接与运行状态…"
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    Connections {
        target: liveBackend
        function onLogLine(line) {
            logArea.append(line)
            logArea.cursorPosition = logArea.length
        }
        function onToast(message, kind) {
            window.toastText = message
            window.toastKind = kind
            toast.open()
        }
        function onApiSettingsRequested() {
            apiSettingsPopup.open()
        }
        function onDirectorCommandAccepted() {
            directorInput.clear()
            directorInput.forceActiveFocus()
        }
    }

    Connections {
        target: actionTunerBackend
        function onToast(message, kind) {
            window.toastText = message
            window.toastKind = kind
            toast.open()
        }
    }

    ActionTunerWindow {
        id: actionTunerWindow
        objectName: "actionTunerWindow"
    }

    WelcomeSettingsWindow {
        id: welcomeSettingsWindow
    }

    MemoryManagerWindow {
        id: memoryManagerWindow
    }

    Popup {
        id: diagnosticsPopup
        objectName: "diagnosticsPopup"
        property bool showRaw: false
        x: Math.round((window.width - width) / 2)
        y: Math.round((window.height - height) / 2)
        width: Math.min(980, window.width - 70)
        height: Math.min(760, window.height - 70)
        padding: 0
        modal: false
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        onOpened: showRaw = false

        background: Rectangle {
            color: window.panel
            radius: 22
            border.color: window.cyan
            border.width: 1
        }

        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 22
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                ColumnLayout {
                    spacing: 2
                    AppText {
                        text: "缓存、记忆与 LLM 请求透视"
                        font.pixelSize: 20
                        font.weight: Font.Bold
                    }
                    AppText {
                        text: "默认显示可读结论；收到弹幕后自动更新缓存命中和当前 UID 上下文"
                        color: window.textSecondary
                        font.pixelSize: 11
                    }
                }
                Item { Layout.fillWidth: true }
                Rectangle {
                    implicitWidth: cacheLabel.implicitWidth + 26
                    implicitHeight: 34
                    radius: 17
                    color: window.inputBg
                    border.color: window.stroke
                    AppText {
                        id: cacheLabel
                        anchors.centerIn: parent
                        text: "临时缓存：" + liveBackend.temporaryCacheStatus
                        color: window.cyan
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }
                }
                GlowButton {
                    text: "刷新"
                    quiet: true
                    implicitWidth: 76
                    implicitHeight: 36
                    onClicked: liveBackend.refreshDiagnostics()
                }
                GlowButton {
                    text: "关闭"
                    quiet: true
                    implicitWidth: 76
                    implicitHeight: 36
                    onClicked: diagnosticsPopup.close()
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                GlowButton {
                    text: "可读摘要"
                    quiet: diagnosticsPopup.showRaw
                    implicitWidth: 92
                    implicitHeight: 34
                    onClicked: diagnosticsPopup.showRaw = false
                }
                GlowButton {
                    text: "原始 JSON"
                    quiet: !diagnosticsPopup.showRaw
                    implicitWidth: 92
                    implicitHeight: 34
                    onClicked: diagnosticsPopup.showRaw = true
                }
                AppText {
                    Layout.fillWidth: true
                    text: diagnosticsPopup.showRaw
                          ? "高级排错视图：完整保留服务端事件和请求体"
                          : "直接区分角色前缀缓存与每条弹幕新增的动态内容"
                    color: window.textSecondary
                    font.pixelSize: 10
                    horizontalAlignment: Text.AlignRight
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 14
                color: window.inputBg
                border.color: window.stroke
                ScrollView {
                    anchors.fill: parent
                    anchors.margins: 10
                    TextArea {
                        readOnly: true
                        text: diagnosticsPopup.showRaw
                              ? liveBackend.diagnosticsText
                              : liveBackend.diagnosticsSummaryText
                        color: window.textPrimary
                        selectionColor: window.violet
                        selectedTextColor: window.bg
                        font.family: diagnosticsPopup.showRaw
                                     ? "Consolas"
                                     : "Microsoft YaHei UI"
                        font.pixelSize: diagnosticsPopup.showRaw ? 11 : 12
                        wrapMode: diagnosticsPopup.showRaw
                                  ? TextEdit.WrapAnywhere
                                  : TextEdit.WordWrap
                        background: null
                    }
                }
            }
        }
    }

    Popup {
        id: apiSettingsPopup
        objectName: "apiSettingsPopup"
        x: Math.round((window.width - width) / 2)
        y: Math.round((window.height - height) / 2)
        width: 650
        height: 650
        padding: 0
        modal: true
        dim: true
        closePolicy: Popup.CloseOnEscape

        background: Rectangle {
            color: window.panel
            radius: 22
            border.color: window.violet
            border.width: 1
        }

        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 26
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                ColumnLayout {
                    spacing: 2
                    AppText {
                        text: "API 与云服务"
                        font.pixelSize: 22
                        font.weight: Font.Bold
                    }
                    AppText {
                        text: "密钥仅保存到本机 .env，不会写入运行日志"
                        color: window.textSecondary
                        font.pixelSize: 11
                    }
                }
                Item { Layout.fillWidth: true }
                CheckBox {
                    id: showApiKeys
                    text: "显示密钥"
                    font.family: "Microsoft YaHei UI"
                    palette.text: window.textSecondary
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: window.stroke }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                StatusDot { ready: liveBackend.arkApiConfigured }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    AppText { text: "火山方舟 · 主回复 LLM"; font.pixelSize: 13; font.weight: Font.DemiBold }
                    AppText { text: "豆包回复模型及默认记忆模型共用"; color: window.textSecondary; font.pixelSize: 10 }
                }
                AppText {
                    text: liveBackend.arkApiConfigured ? "已配置" : "必填"
                    color: liveBackend.arkApiConfigured ? window.cyan : window.danger
                    font.pixelSize: 11
                }
            }
            ModernField {
                id: arkApiKeyField
                Layout.fillWidth: true
                echoMode: showApiKeys.checked ? TextInput.Normal : TextInput.Password
                placeholderText: liveBackend.arkApiConfigured
                                 ? "已保存；留空保持原值，输入新 Key 可替换"
                                 : "输入 ARK_API_KEY"
                selectByMouse: true
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                StatusDot { ready: liveBackend.dashscopeApiConfigured }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    AppText { text: "阿里云 DashScope · TTS"; font.pixelSize: 13; font.weight: Font.DemiBold }
                    AppText { text: "使用 CosyVoice 云端语音时必填"; color: window.textSecondary; font.pixelSize: 10 }
                }
                AppText {
                    text: liveBackend.dashscopeApiConfigured ? "已配置" : "按当前 TTS 必填"
                    color: liveBackend.dashscopeApiConfigured ? window.cyan : window.danger
                    font.pixelSize: 11
                }
            }
            ModernField {
                id: dashscopeApiKeyField
                Layout.fillWidth: true
                echoMode: showApiKeys.checked ? TextInput.Normal : TextInput.Password
                placeholderText: liveBackend.dashscopeApiConfigured
                                 ? "已保存；留空保持原值，输入新 Key 可替换"
                                 : "输入 DASHSCOPE_API_KEY"
                selectByMouse: true
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                StatusDot { ready: liveBackend.memoryApiConfigured }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 1
                    AppText { text: "场次记忆 LLM"; font.pixelSize: 13; font.weight: Font.DemiBold }
                    AppText { text: "可使用独立 Key；留空则自动使用上面的方舟 Key"; color: window.textSecondary; font.pixelSize: 10 }
                }
                AppText {
                    text: liveBackend.memoryApiConfigured ? "可用" : "未配置"
                    color: liveBackend.memoryApiConfigured ? window.cyan : window.danger
                    font.pixelSize: 11
                }
            }
            ModernField {
                id: memoryApiKeyField
                Layout.fillWidth: true
                echoMode: showApiKeys.checked ? TextInput.Normal : TextInput.Password
                placeholderText: "可选：输入 MEMORY_LLM_API_KEY"
                selectByMouse: true
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 5
                    SectionLabel { text: "方舟 API 地址" }
                    ModernField {
                        id: arkBaseUrlField
                        Layout.fillWidth: true
                        text: liveBackend.arkBaseUrl
                        selectByMouse: true
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 5
                    RowLayout {
                        Layout.fillWidth: true
                        SectionLabel { text: "记忆模型 ID（需在账号中开通）" }
                        Item { Layout.fillWidth: true }
                        Button {
                            id: useMainModelButton
                            text: "使用主回复模型"
                            flat: true
                            padding: 0
                            font.family: "Microsoft YaHei UI"
                            font.pixelSize: 10
                            contentItem: Text {
                                text: useMainModelButton.text
                                color: window.cyan
                                font: useMainModelButton.font
                                horizontalAlignment: Text.AlignRight
                                verticalAlignment: Text.AlignVCenter
                            }
                            background: Item {}
                            onClicked: memoryModelField.text = liveBackend.llmModel
                        }
                    }
                    ModernField {
                        id: memoryModelField
                        Layout.fillWidth: true
                        text: liveBackend.memoryModel
                        selectByMouse: true
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 50
                radius: 11
                color: window.panelAlt
                border.color: "#3C3159"
                AppText {
                    anchors.fill: parent
                    anchors.margins: 11
                    text: "提示：ModelNotOpen 或 AccessDenied 表示当前账号无权使用所选模型。可先点击“使用主回复模型”，或在方舟控制台开通目标模型。"
                    color: "#B9A8EC"
                    font.pixelSize: 10
                    wrapMode: Text.WordWrap
                    verticalAlignment: Text.AlignVCenter
                }
            }

            Item { Layout.fillHeight: true }
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                GlowButton {
                    Layout.fillWidth: true
                    text: "取消"
                    quiet: true
                    onClicked: apiSettingsPopup.close()
                }
                GlowButton {
                    Layout.fillWidth: true
                    text: "保存 API 设置"
                    accent: window.violet
                    onClicked: {
                        var complete = liveBackend.saveApiSettings(
                            arkApiKeyField.text,
                            dashscopeApiKeyField.text,
                            memoryApiKeyField.text,
                            arkBaseUrlField.text,
                            memoryModelField.text
                        )
                        arkApiKeyField.clear()
                        dashscopeApiKeyField.clear()
                        memoryApiKeyField.clear()
                        if (complete)
                            apiSettingsPopup.close()
                    }
                }
            }
        }
    }

    Popup {
        id: bilibiliLoginPopup
        x: Math.round((window.width - width) / 2)
        y: Math.round((window.height - height) / 2)
        width: 430
        height: 560
        padding: 0
        modal: true
        dim: true
        visible: liveBackend.bilibiliLoginPending
        closePolicy: Popup.NoAutoClose

        background: Rectangle {
            color: window.panel
            radius: 22
            border.color: window.cyan
            border.width: 1
        }

        contentItem: ColumnLayout {
            anchors.fill: parent
            anchors.margins: 26
            spacing: 14

            AppText {
                Layout.fillWidth: true
                text: "登录 Bilibili"
                font.pixelSize: 22
                font.weight: Font.Bold
                horizontalAlignment: Text.AlignHCenter
            }
            AppText {
                Layout.fillWidth: true
                text: "当前登录缺失或已失效。请使用 Bilibili 手机客户端扫描二维码，并在手机上确认。"
                color: window.textSecondary
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                horizontalAlignment: Text.AlignHCenter
            }
            Rectangle {
                Layout.alignment: Qt.AlignHCenter
                Layout.preferredWidth: 322
                Layout.preferredHeight: 322
                radius: 16
                color: "#FFFFFF"
                border.color: "#CDE5E1"
                border.width: 8

                Image {
                    anchors.fill: parent
                    anchors.margins: 12
                    source: liveBackend.bilibiliLoginQrUrl
                    fillMode: Image.PreserveAspectFit
                    cache: false
                    asynchronous: true
                }
            }
            RowLayout {
                Layout.alignment: Qt.AlignHCenter
                spacing: 9
                BusyIndicator {
                    running: liveBackend.bilibiliLoginPending
                    implicitWidth: 22
                    implicitHeight: 22
                }
                AppText {
                    text: "等待扫码确认…"
                    color: window.cyan
                    font.pixelSize: 12
                }
            }
            Item { Layout.fillHeight: true }
            GlowButton {
                Layout.fillWidth: true
                text: "取消本次开播"
                quiet: true
                onClicked: liveBackend.stopLive()
            }
        }
    }

    Popup {
        id: toast
        x: window.width - width - 28
        y: 82
        width: Math.min(380, toastLabel.implicitWidth + 44)
        height: 48
        padding: 0
        closePolicy: Popup.NoAutoClose
        onOpened: toastTimer.restart()
        background: Rectangle {
            radius: 13
            color: window.toastKind === "error" ? "#351722" :
                   window.toastKind === "warning" ? "#332A16" : "#102A28"
            border.color: window.toastKind === "error" ? "#713047" :
                          window.toastKind === "warning" ? "#725C26" : "#28675F"
        }
        contentItem: AppText {
            id: toastLabel
            text: window.toastText
            leftPadding: 18; rightPadding: 18
            verticalAlignment: Text.AlignVCenter
            font.pixelSize: 12
        }
        enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: 160 } }
        exit: Transition { NumberAnimation { property: "opacity"; from: 1; to: 0; duration: 160 } }
        Timer { id: toastTimer; interval: 2600; onTriggered: toast.close() }
    }
}
