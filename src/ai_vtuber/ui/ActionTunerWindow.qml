import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Window {
    id: tuner
    width: 1280
    height: 790
    minimumWidth: 1060
    minimumHeight: 680
    visible: false
    flags: Qt.Window
    title: "Nyx · 动作配置"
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
    property string searchText: ""
    property string groupFilter: "全部"
    property string loadedProfilePath: ""
    property string loadedModelDir: ""
    property bool closeConfirmed: false

    function openForProfile(path, modelDir) {
        if (path !== loadedProfilePath || modelDir !== loadedModelDir) {
            actionTunerBackend.loadProfile(path, modelDir || "")
            loadedProfilePath = path
            loadedModelDir = modelDir || ""
        }
        show()
        raise()
        requestActivate()
    }

    function applyIdleSettings() {
        if (actionTunerBackend.selected.kind !== "idle_performance")
            return
        actionTunerBackend.updateIdlePerformance(
            idleEnabled.checked,
            idleAfter.value,
            idleIntervalMin.value,
            idleIntervalMax.value,
            idleExpressionChance.value,
            idleMotionChance.value,
            idleCombinationChance.value,
            idleAmplitudeMin.value,
            idleAmplitudeMax.value,
            idleHoldMin.value,
            idleHoldMax.value,
            idleExpressionRepeats.value,
            idleMotionRepeats.value,
            idleRecent.value
        )
    }

    function applyExpressionSettings() {
        if (actionTunerBackend.selected.kind !== "expression")
            return
        actionTunerBackend.updateExpression(
            expressionStrength.value,
            expressionMin.value,
            expressionMax.value,
            expressionFade.value,
            expressionRepeats.value,
            expressionHold.value,
            expressionCooldown.value,
            expressionPriority.value
        )
        expressionEnvelope.requestPaint()
    }

    function closeAfterDecision() {
        closeConfirmed = true
        close()
    }

    onClosing: function(closeEvent) {
        if (actionTunerBackend.dirty && !closeConfirmed) {
            closeEvent.accepted = false
            unsavedClosePopup.open()
            return
        }
        closeConfirmed = false
    }

    component TText: Text {
        color: tuner.textMain
        font.family: "Microsoft YaHei UI"
        renderType: Text.NativeRendering
    }

    component FlatButton: Button {
        id: button
        property bool primary: false
        property color accent: tuner.cyan
        implicitHeight: 38
        font.family: "Microsoft YaHei UI"
        font.pixelSize: 12
        font.weight: Font.DemiBold
        contentItem: Text {
            text: button.text
            color: button.primary ? "#061310" : tuner.textMain
            font: button.font
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 10
            color: button.primary ? button.accent :
                   (button.hovered ? tuner.panelAlt : tuner.field)
            border.color: button.primary ? "transparent" : tuner.stroke
            opacity: button.enabled ? 1 : 0.42
        }
    }

    component CompactCombo: ComboBox {
        id: combo
        implicitHeight: 38
        leftPadding: 11
        rightPadding: 28
        textRole: "label"
        valueRole: "id"
        font.family: "Microsoft YaHei UI"
        font.pixelSize: 12
        contentItem: Text {
            text: combo.displayText
            color: tuner.textMain
            font: combo.font
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle {
            color: tuner.field
            radius: 9
            border.color: combo.activeFocus ? tuner.cyan : tuner.stroke
        }
        popup: Popup {
            y: combo.height + 4
            width: combo.width
            implicitHeight: Math.min(contentItem.implicitHeight + 8, 300)
            padding: 4
            contentItem: ListView {
                clip: true
                implicitHeight: contentHeight
                model: combo.popup.visible ? combo.delegateModel : null
                currentIndex: combo.highlightedIndex
                ScrollIndicator.vertical: ScrollIndicator {}
            }
            background: Rectangle {
                color: tuner.panelAlt
                radius: 10
                border.color: tuner.stroke
            }
        }
        delegate: ItemDelegate {
            width: combo.width - 8
            height: 36
            contentItem: Text {
                text: modelData.label
                color: highlighted ? tuner.cyan : tuner.textMain
                font: combo.font
                verticalAlignment: Text.AlignVCenter
                leftPadding: 6
            }
            background: Rectangle {
                radius: 7
                color: highlighted ? tuner.field : "transparent"
            }
        }
    }

    component ValueSlider: ColumnLayout {
        id: valueControl
        property string label: ""
        property real value: 0
        property real from: 0
        property real to: 1
        property int decimals: 2
        property real step: 0.01
        signal edited(real value)
        spacing: 3
        RowLayout {
            Layout.fillWidth: true
            TText { text: valueControl.label; font.pixelSize: 11; color: tuner.textSoft }
            Item { Layout.fillWidth: true }
            TText {
                text: Number(valueControl.value).toFixed(valueControl.decimals)
                font.pixelSize: 11
                font.weight: Font.DemiBold
                color: tuner.cyan
            }
        }
        Slider {
            Layout.fillWidth: true
            from: valueControl.from
            to: valueControl.to
            value: valueControl.value
            stepSize: valueControl.step
            onMoved: valueControl.edited(value)
            background: Rectangle {
                x: parent.leftPadding
                y: parent.topPadding + parent.availableHeight / 2 - 2
                width: parent.availableWidth
                height: 4
                radius: 2
                color: tuner.stroke
                Rectangle {
                    width: parent.width * ((parent.parent.value - parent.parent.from) /
                                           (parent.parent.to - parent.parent.from))
                    height: parent.height
                    radius: 2
                    color: tuner.cyan
                }
            }
            handle: Rectangle {
                x: parent.leftPadding + parent.visualPosition * (parent.availableWidth - width)
                y: parent.topPadding + parent.availableHeight / 2 - height / 2
                width: 15
                height: 15
                radius: 8
                color: tuner.panel
                border.color: tuner.cyan
                border.width: 2
            }
        }
    }

    Rectangle {
        anchors.fill: parent
        gradient: Gradient {
            GradientStop { position: 0; color: tuner.panelAlt }
            GradientStop { position: 0.48; color: tuner.bg }
            GradientStop { position: 1; color: day ? "#E0ECEF" : "#090E18" }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 12

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 106
            radius: 16
            color: tuner.panel
            border.color: tuner.stroke

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 14
                spacing: 9
                RowLayout {
                    Layout.fillWidth: true
                    TText {
                        text: "ACT + MOTION"
                        font.pixelSize: 12
                        font.weight: Font.Bold
                        font.letterSpacing: 1.3
                        color: tuner.violet
                    }
                    TText {
                        text: "组合试演"
                        font.pixelSize: 11
                        color: tuner.textSoft
                    }
                    Item { Layout.fillWidth: true }
                    Rectangle {
                        width: 8; height: 8; radius: 4
                        color: actionTunerBackend.previewBusy ? tuner.violet : tuner.cyan
                        SequentialAnimation on opacity {
                            running: actionTunerBackend.previewBusy
                            loops: Animation.Infinite
                            NumberAnimation { to: 0.25; duration: 500 }
                            NumberAnimation { to: 1; duration: 500 }
                        }
                    }
                    TText {
                        text: actionTunerBackend.previewStatus
                        font.pixelSize: 11
                        color: tuner.textSoft
                        elide: Text.ElideRight
                        Layout.maximumWidth: 360
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    CompactCombo { id: emotionCombo; Layout.preferredWidth: 112; model: actionTunerBackend.emotionOptions; currentIndex: 1 }
                    CompactCombo { id: intentCombo; Layout.preferredWidth: 112; model: actionTunerBackend.intentOptions; currentIndex: 16 }
                    CompactCombo { id: intensityCombo; Layout.preferredWidth: 86; model: actionTunerBackend.intensityOptions; currentIndex: 1 }
                    CompactCombo { id: styleCombo; Layout.preferredWidth: 100; model: actionTunerBackend.styleOptions; currentIndex: 0 }
                    Rectangle { width: 1; height: 24; color: tuner.stroke }
                    CompactCombo { id: motionCombo; Layout.preferredWidth: 120; model: actionTunerBackend.motionOptions; currentIndex: 0 }
                    CompactCombo { id: motionIntensityCombo; Layout.preferredWidth: 86; model: actionTunerBackend.intensityOptions; currentIndex: 1; enabled: motionCombo.currentValue !== "" }
                    Item { Layout.fillWidth: true }
                    FlatButton {
                        text: "▶ 组合演示"
                        primary: true
                        implicitWidth: 122
                        enabled: !actionTunerBackend.previewBusy
                        onClicked: actionTunerBackend.previewSemantic(
                            emotionCombo.currentValue, intentCombo.currentValue,
                            intensityCombo.currentValue, styleCombo.currentValue,
                            motionCombo.currentValue, motionIntensityCombo.currentValue
                        )
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 12

            Rectangle {
                Layout.preferredWidth: 292
                Layout.fillHeight: true
                radius: 16
                color: tuner.panel
                border.color: tuner.stroke

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 9
                    TextField {
                        Layout.fillWidth: true
                        implicitHeight: 40
                        leftPadding: 12
                        color: tuner.textMain
                        placeholderText: "搜索动作"
                        placeholderTextColor: tuner.textSoft
                        font.family: "Microsoft YaHei UI"
                        font.pixelSize: 12
                        onTextChanged: tuner.searchText = text.toLowerCase()
                        background: Rectangle {
                            color: tuner.field
                            radius: 10
                            border.color: parent.activeFocus ? tuner.cyan : tuner.stroke
                        }
                    }
                    Flickable {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 36
                        contentWidth: filterRow.implicitWidth
                        contentHeight: height
                        clip: true
                        Row {
                            id: filterRow
                            spacing: 5
                            Repeater {
                                model: ["全部", "表情", "身体动作", "情绪层", "意图层", "语义动作", "固定组合", "自然摆动", "道具"]
                                delegate: Button {
                                    required property string modelData
                                    width: Math.max(48, label.implicitWidth + 18)
                                    height: 30
                                    contentItem: TText {
                                        id: label
                                        text: modelData
                                        font.pixelSize: 10
                                        color: tuner.groupFilter === modelData ? "#061310" : tuner.textSoft
                                        horizontalAlignment: Text.AlignHCenter
                                        verticalAlignment: Text.AlignVCenter
                                    }
                                    background: Rectangle {
                                        radius: 8
                                        color: tuner.groupFilter === modelData ? tuner.cyan : tuner.field
                                        border.color: tuner.groupFilter === modelData ? "transparent" : tuner.stroke
                                    }
                                    onClicked: tuner.groupFilter = modelData
                                }
                            }
                        }
                    }
                    ListView {
                        id: actionList
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        spacing: 5
                        model: actionTunerBackend.catalog.filter(function(item) {
                            var groupOk = tuner.groupFilter === "全部" || item.group === tuner.groupFilter
                            var searchOk = !tuner.searchText || item.search.indexOf(tuner.searchText) >= 0
                            return groupOk && searchOk
                        })
                        ScrollIndicator.vertical: ScrollIndicator {}
                        delegate: ItemDelegate {
                            required property var modelData
                            width: actionList.width
                            height: 52
                            highlighted: actionTunerBackend.selectedKey === modelData.key
                            onClicked: actionTunerBackend.selectItem(modelData.key)
                            contentItem: RowLayout {
                                spacing: 10
                                Rectangle {
                                    width: 30; height: 30; radius: 9
                                    color: highlighted ? tuner.cyan : tuner.panelAlt
                                    TText {
                                        anchors.centerIn: parent
                                        text: modelData.icon
                                        font.pixelSize: 13
                                        color: highlighted ? "#061310" : tuner.violet
                                    }
                                }
                                ColumnLayout {
                                    spacing: 1
                                    TText { text: modelData.title; font.pixelSize: 12; font.weight: Font.DemiBold; elide: Text.ElideRight; Layout.fillWidth: true }
                                    TText { text: modelData.group + " · " + modelData.subtitle; font.pixelSize: 9; color: tuner.textSoft; elide: Text.ElideRight; Layout.fillWidth: true }
                                }
                            }
                            background: Rectangle {
                                radius: 10
                                color: highlighted ? (day ? "#D5F0EC" : "#12312F") :
                                       (parent.hovered ? tuner.panelAlt : "transparent")
                                border.color: highlighted ? tuner.cyan : "transparent"
                            }
                        }
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 16
                color: tuner.panel
                border.color: tuner.stroke

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 16
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        TText {
                            text: actionTunerBackend.selected.title || "选择一项"
                            font.pixelSize: 17
                            font.weight: Font.Bold
                        }
                        TText {
                            text: actionTunerBackend.selected.id || ""
                            font.pixelSize: 10
                            color: tuner.textSoft
                        }
                        Item { Layout.fillWidth: true }
                        FlatButton {
                            text: actionTunerBackend.previewBusy ? "演示中…" : "▶ 演示"
                            primary: true
                            implicitWidth: 92
                            enabled: !actionTunerBackend.previewBusy && !!actionTunerBackend.selected.kind
                            onClicked: actionTunerBackend.previewSelected()
                        }
                    }

                    StackLayout {
                        id: editorStack
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        currentIndex: actionTunerBackend.selected.kind === "curve" ? 0 :
                                      actionTunerBackend.selected.kind === "natural" ? 1 :
                                      actionTunerBackend.selected.kind === "idle_performance" ? 2 :
                                      actionTunerBackend.selected.kind === "expression" ? 3 :
                                      actionTunerBackend.selected.kind === "atom" ? 4 :
                                      actionTunerBackend.selected.kind === "layer" ||
                                      actionTunerBackend.selected.kind === "macro" ? 5 : 6

                        Item {
                            ColumnLayout {
                                anchors.fill: parent
                                spacing: 10
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 12
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        TText { text: "曲线"; font.pixelSize: 10; color: tuner.textSoft }
                                        CompactCombo {
                                            id: axisCombo
                                            Layout.fillWidth: true
                                            model: actionTunerBackend.selected.axes || []
                                            onCurrentValueChanged: curveCanvas.requestPaint()
                                        }
                                    }
                                    ColumnLayout {
                                        Layout.preferredWidth: 135
                                        TText { text: "缓动"; font.pixelSize: 10; color: tuner.textSoft }
                                        CompactCombo {
                                            id: easingCombo
                                            Layout.fillWidth: true
                                            model: [
                                                {id: "linear", label: "线性"},
                                                {id: "smoothstep", label: "柔滑"},
                                                {id: "ease_in", label: "渐入"},
                                                {id: "ease_out", label: "渐出"}
                                            ]
                                            Component.onCompleted: sync()
                                            function sync() {
                                                var value = actionTunerBackend.selected.easing || "linear"
                                                for (var i = 0; i < model.length; ++i)
                                                    if (model[i].id === value) currentIndex = i
                                            }
                                            Connections {
                                                target: actionTunerBackend
                                                function onDataChanged() { easingCombo.sync() }
                                            }
                                            onActivated: actionTunerBackend.updateCurve(
                                                durationSlider.value, scaleSlider.value,
                                                minSlider.value, maxSlider.value,
                                                currentValue, prioritySlider.value)
                                        }
                                    }
                                    ValueSlider {
                                        id: durationSlider
                                        Layout.preferredWidth: 150
                                        label: "时长 / 秒"
                                        from: 0.1; to: 8; step: 0.05
                                        value: actionTunerBackend.selected.duration || 1
                                        onEdited: actionTunerBackend.updateCurve(
                                            value, scaleSlider.value, minSlider.value,
                                            maxSlider.value, easingCombo.currentValue, prioritySlider.value)
                                    }
                                    ValueSlider {
                                        id: prioritySlider
                                        Layout.preferredWidth: 130
                                        label: "优先级"
                                        from: 0; to: 100; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.priority || 0
                                        onEdited: actionTunerBackend.updateCurve(
                                            durationSlider.value, scaleSlider.value, minSlider.value,
                                            maxSlider.value, easingCombo.currentValue, value)
                                    }
                                }

                                Rectangle {
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    Layout.minimumHeight: 245
                                    radius: 12
                                    color: tuner.field
                                    border.color: tuner.stroke
                                    Canvas {
                                        id: curveCanvas
                                        objectName: "curveCanvas"
                                        anchors.fill: parent
                                        anchors.margins: 14
                                        property string axis: axisCombo.currentValue || ""
                                        function easeRatio(ratio) {
                                            var easing = actionTunerBackend.selected.easing || "linear"
                                            if (easing === "smoothstep")
                                                return ratio * ratio * (3 - 2 * ratio)
                                            if (easing === "ease_in")
                                                return ratio * ratio
                                            if (easing === "ease_out")
                                                return 1 - (1 - ratio) * (1 - ratio)
                                            return ratio
                                        }
                                        function effectiveValue(rawValue) {
                                            var scale = actionTunerBackend.selected.scale === undefined
                                                        ? 1 : Number(actionTunerBackend.selected.scale)
                                            var minimum = actionTunerBackend.selected.inputMin === undefined
                                                          ? -1 : Number(actionTunerBackend.selected.inputMin)
                                            var maximum = actionTunerBackend.selected.inputMax === undefined
                                                          ? 1 : Number(actionTunerBackend.selected.inputMax)
                                            return Math.max(minimum, Math.min(maximum, Number(rawValue) * scale))
                                        }
                                        function pointX(timeValue, duration, canvasWidth) {
                                            return Number(timeValue) / duration * canvasWidth
                                        }
                                        function pointY(rawValue, canvasHeight) {
                                            var value = effectiveValue(rawValue)
                                            return (1 - (value + 1) / 2) * canvasHeight
                                        }
                                        onAxisChanged: requestPaint()
                                        Connections {
                                            target: actionTunerBackend
                                            function onDataChanged() { curveCanvas.requestPaint() }
                                        }
                                        onPaint: {
                                            var ctx = getContext("2d")
                                            ctx.reset()
                                            var w = width, h = height
                                            ctx.strokeStyle = tuner.stroke
                                            ctx.lineWidth = 1
                                            for (var i = 0; i <= 4; ++i) {
                                                var gy = i * h / 4
                                                ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(w, gy); ctx.stroke()
                                            }
                                            ctx.beginPath(); ctx.moveTo(0, h / 2); ctx.lineTo(w, h / 2)
                                            ctx.strokeStyle = tuner.textSoft; ctx.stroke()
                                            var frames = actionTunerBackend.selected.keyframes || []
                                            var duration = actionTunerBackend.selected.duration || 1
                                            if (!frames.length || !axis) return
                                            ctx.strokeStyle = tuner.cyan
                                            ctx.lineWidth = 3
                                            ctx.beginPath()
                                            var firstX = pointX(frames[0].time, duration, w)
                                            var firstY = pointY(frames[0].values[axis] || 0, h)
                                            ctx.moveTo(firstX, firstY)
                                            for (var segment = 0; segment < frames.length - 1; ++segment) {
                                                var before = frames[segment]
                                                var after = frames[segment + 1]
                                                var startTime = Number(before.time)
                                                var endTime = Number(after.time)
                                                var startValue = Number(before.values[axis] || 0)
                                                var endValue = Number(after.values[axis] || 0)
                                                var samples = 28
                                                for (var sample = 1; sample <= samples; ++sample) {
                                                    var linearRatio = sample / samples
                                                    var eased = easeRatio(linearRatio)
                                                    var sampleTime = startTime + (endTime - startTime) * linearRatio
                                                    var sampleValue = startValue + (endValue - startValue) * eased
                                                    ctx.lineTo(
                                                        pointX(sampleTime, duration, w),
                                                        pointY(sampleValue, h)
                                                    )
                                                }
                                            }
                                            ctx.stroke()
                                            for (var k = 0; k < frames.length; ++k) {
                                                var x = pointX(frames[k].time, duration, w)
                                                var y = pointY(frames[k].values[axis] || 0, h)
                                                ctx.beginPath(); ctx.arc(x, y, 6, 0, Math.PI * 2)
                                                ctx.fillStyle = tuner.panel; ctx.fill()
                                                ctx.strokeStyle = tuner.violet; ctx.lineWidth = 2; ctx.stroke()
                                            }
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            property int dragIndex: -1
                                            onPressed: function(mouse) {
                                                var frames = actionTunerBackend.selected.keyframes || []
                                                var duration = actionTunerBackend.selected.duration || 1
                                                var best = 18
                                                dragIndex = -1
                                                for (var i = 0; i < frames.length; ++i) {
                                                    var x = curveCanvas.pointX(frames[i].time, duration, width)
                                                    var y = curveCanvas.pointY(frames[i].values[curveCanvas.axis] || 0, height)
                                                    var d = Math.sqrt((mouse.x-x)*(mouse.x-x) + (mouse.y-y)*(mouse.y-y))
                                                    if (d < best) { best = d; dragIndex = i }
                                                }
                                            }
                                            onPositionChanged: function(mouse) {
                                                if (!pressed || dragIndex < 0) return
                                                var duration = actionTunerBackend.selected.duration || 1
                                                var time = Math.max(0, Math.min(duration, mouse.x / width * duration))
                                                var outputValue = Math.max(-1, Math.min(1, 1 - mouse.y / height * 2))
                                                var scale = actionTunerBackend.selected.scale === undefined
                                                            ? 1 : Number(actionTunerBackend.selected.scale)
                                                var rawValue = scale > 0.0001 ? outputValue / scale : 0
                                                rawValue = Math.max(-1, Math.min(1, rawValue))
                                                actionTunerBackend.updateKeyframe(
                                                    dragIndex, time, curveCanvas.axis, rawValue)
                                            }
                                            onReleased: dragIndex = -1
                                        }
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 14
                                    ValueSlider {
                                        id: scaleSlider
                                        Layout.fillWidth: true
                                        label: "动作大小"
                                        from: 0; to: 2; step: 0.05
                                        value: actionTunerBackend.selected.scale === undefined ? 1 : actionTunerBackend.selected.scale
                                        onEdited: actionTunerBackend.updateCurve(
                                            durationSlider.value, value, minSlider.value,
                                            maxSlider.value, easingCombo.currentValue, prioritySlider.value)
                                    }
                                    ValueSlider {
                                        id: minSlider
                                        Layout.fillWidth: true
                                        label: "输入下限"
                                        from: -1; to: 1; step: 0.05
                                        value: actionTunerBackend.selected.inputMin === undefined ? -1 : actionTunerBackend.selected.inputMin
                                        onEdited: actionTunerBackend.updateCurve(
                                            durationSlider.value, scaleSlider.value, value,
                                            maxSlider.value, easingCombo.currentValue, prioritySlider.value)
                                    }
                                    ValueSlider {
                                        id: maxSlider
                                        Layout.fillWidth: true
                                        label: "输入上限"
                                        from: -1; to: 1; step: 0.05
                                        value: actionTunerBackend.selected.inputMax === undefined ? 1 : actionTunerBackend.selected.inputMax
                                        onEdited: actionTunerBackend.updateCurve(
                                            durationSlider.value, scaleSlider.value, minSlider.value,
                                            value, easingCombo.currentValue, prioritySlider.value)
                                    }
                                }

                                Flickable {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 92
                                    contentWidth: keyframeRow.implicitWidth
                                    contentHeight: height
                                    clip: true
                                    Row {
                                        id: keyframeRow
                                        spacing: 7
                                        Repeater {
                                            model: actionTunerBackend.selected.keyframes || []
                                            delegate: Rectangle {
                                                required property var modelData
                                                required property int index
                                                width: 94; height: 82; radius: 10
                                                color: tuner.panelAlt; border.color: tuner.stroke
                                                Column {
                                                    anchors.centerIn: parent
                                                    spacing: 4
                                                    TText { text: Number(modelData.time).toFixed(2) + "s"; font.pixelSize: 10; color: tuner.textSoft; anchors.horizontalCenter: parent.horizontalCenter }
                                                    TText { text: Number(modelData.values[curveCanvas.axis] || 0).toFixed(2); font.pixelSize: 15; font.weight: Font.Bold; color: tuner.cyan; anchors.horizontalCenter: parent.horizontalCenter }
                                                    Button {
                                                        text: "×"
                                                        width: 28; height: 22
                                                        anchors.horizontalCenter: parent.horizontalCenter
                                                        enabled: index > 0 && index < (actionTunerBackend.selected.keyframes.length - 1)
                                                        onClicked: actionTunerBackend.removeKeyframe(index)
                                                        background: Rectangle { radius: 7; color: tuner.field; border.color: tuner.stroke }
                                                        contentItem: TText { text: parent.text; color: parent.enabled ? tuner.danger : tuner.textSoft; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                                                    }
                                                }
                                            }
                                        }
                                        FlatButton {
                                            text: "+"
                                            width: 54; height: 82
                                            onClicked: actionTunerBackend.addKeyframe(
                                                (actionTunerBackend.selected.duration || 1) / 2,
                                                curveCanvas.axis, 0)
                                        }
                                    }
                                }
                            }
                        }

                        Item {
                            Flickable {
                                anchors.fill: parent
                                contentHeight: naturalColumn.implicitHeight
                                clip: true
                                ColumnLayout {
                                    id: naturalColumn
                                    width: parent.width
                                    spacing: 12
                                    TText { text: "基础"; font.pixelSize: 11; color: tuner.violet; font.weight: Font.Bold }
                                    CheckBox {
                                        text: "启用自然摆动"
                                        checked: !!actionTunerBackend.selected.enabled
                                        onToggled: actionTunerBackend.setNaturalEnabled(checked)
                                        contentItem: TText {
                                            text: parent.text
                                            color: tuner.textMain
                                            font.pixelSize: 11
                                            leftPadding: parent.indicator.width + parent.spacing
                                            verticalAlignment: Text.AlignVCenter
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 14
                                        ValueSlider { Layout.fillWidth: true; label: "刷新率"; from: 1; to: 60; step: 1; decimals: 0; value: actionTunerBackend.selected.rate || 15; onEdited: actionTunerBackend.updateNatural("rate_hz", value) }
                                        ValueSlider { Layout.fillWidth: true; label: "动作权重"; value: actionTunerBackend.selected.gestureWeight === undefined ? 1 : actionTunerBackend.selected.gestureWeight; onEdited: actionTunerBackend.updateNatural("gesture_weight", value) }
                                        ValueSlider { Layout.fillWidth: true; label: "微笑"; value: actionTunerBackend.selected.smile || 0; onEdited: actionTunerBackend.updateNatural("smile_value", value) }
                                        ValueSlider { Layout.fillWidth: true; label: "微笑摆幅"; value: actionTunerBackend.selected.smileAmplitude || 0; onEdited: actionTunerBackend.updateNatural("smile_amplitude", value) }
                                    }
                                    TText { text: "摆幅"; font.pixelSize: 11; color: tuner.violet; font.weight: Font.Bold }
                                    GridLayout {
                                        Layout.fillWidth: true
                                        columns: 4
                                        columnSpacing: 14
                                        rowSpacing: 10
                                        Repeater {
                                            model: [
                                                {id:"head_x", label:"转头"}, {id:"head_y", label:"抬低头"},
                                                {id:"head_z", label:"歪头"}, {id:"body_x", label:"身体横移"},
                                                {id:"body_y", label:"身体升降"}, {id:"body_z", label:"身体旋转"},
                                                {id:"breath", label:"呼吸"}, {id:"forward", label:"前后"}
                                            ]
                                            delegate: ValueSlider {
                                                required property var modelData
                                                Layout.fillWidth: true
                                                label: modelData.label
                                                value: Number((actionTunerBackend.selected.amplitudes || {})[modelData.id] || 0)
                                                onEdited: actionTunerBackend.updateNatural("amplitudes." + modelData.id, value)
                                            }
                                        }
                                    }
                                    TText { text: "混合"; font.pixelSize: 11; color: tuner.violet; font.weight: Font.Bold }
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 14
                                        Repeater {
                                            model: [{id:"head", label:"头部"}, {id:"body", label:"身体"}, {id:"breath", label:"呼吸"}]
                                            delegate: ValueSlider {
                                                required property var modelData
                                                Layout.fillWidth: true
                                                label: modelData.label
                                                value: Number((actionTunerBackend.selected.weights || {})[modelData.id] || 0)
                                                onEdited: actionTunerBackend.updateNatural("weights." + modelData.id, value)
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        Item {
                            ColumnLayout {
                                anchors.fill: parent
                                spacing: 10

                                RowLayout {
                                    Layout.fillWidth: true
                                    CheckBox {
                                        id: idleEnabled
                                        text: "启用"
                                        checked: !!actionTunerBackend.selected.enabled
                                        onToggled: tuner.applyIdleSettings()
                                        contentItem: TText {
                                            text: parent.text
                                            color: tuner.textMain
                                            font.pixelSize: 11
                                            leftPadding: parent.indicator.width + parent.spacing
                                            verticalAlignment: Text.AlignVCenter
                                        }
                                    }
                                    ValueSlider {
                                        id: idleAfter
                                        Layout.fillWidth: true
                                        label: "静默后启动 / 秒"
                                        from: 1; to: 60; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.idleAfter || 6
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleIntervalMin
                                        Layout.fillWidth: true
                                        label: "间隔下限 / 秒"
                                        from: 1; to: 60; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.intervalMin || 8
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleIntervalMax
                                        Layout.fillWidth: true
                                        label: "间隔上限 / 秒"
                                        from: 1; to: 90; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.intervalMax || 15
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleExpressionRepeats
                                        Layout.fillWidth: true
                                        label: "表情次数"
                                        from: 1; to: 4; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.expressionRepeats || 1
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleMotionRepeats
                                        Layout.fillWidth: true
                                        label: "动作次数"
                                        from: 1; to: 6; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.motionRepeats || 1
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleRecent
                                        Layout.fillWidth: true
                                        label: "去重窗口"
                                        from: 1; to: 12; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.recentWindow || 4
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 12
                                    ValueSlider {
                                        id: idleExpressionChance
                                        Layout.fillWidth: true
                                        label: "表情概率"
                                        value: actionTunerBackend.selected.expressionChance === undefined ? 0.72 : actionTunerBackend.selected.expressionChance
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleMotionChance
                                        Layout.fillWidth: true
                                        label: "动作概率"
                                        value: actionTunerBackend.selected.motionChance === undefined ? 0.88 : actionTunerBackend.selected.motionChance
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleCombinationChance
                                        Layout.fillWidth: true
                                        label: "同台概率"
                                        value: actionTunerBackend.selected.combinationChance === undefined ? 0.58 : actionTunerBackend.selected.combinationChance
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleAmplitudeMin
                                        Layout.fillWidth: true
                                        label: "幅度下限"
                                        from: 0.1; to: 2; step: 0.05
                                        value: actionTunerBackend.selected.amplitudeMin || 0.85
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleAmplitudeMax
                                        Layout.fillWidth: true
                                        label: "幅度上限"
                                        from: 0.1; to: 2; step: 0.05
                                        value: actionTunerBackend.selected.amplitudeMax || 1.35
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleHoldMin
                                        Layout.fillWidth: true
                                        label: "表情最短"
                                        from: 0.2; to: 8; step: 0.1
                                        value: actionTunerBackend.selected.holdMin || 1.6
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                    ValueSlider {
                                        id: idleHoldMax
                                        Layout.fillWidth: true
                                        label: "表情最长"
                                        from: 0.2; to: 8; step: 0.1
                                        value: actionTunerBackend.selected.holdMax || 3.4
                                        onEdited: tuner.applyIdleSettings()
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    spacing: 10

                                    Rectangle {
                                        Layout.fillWidth: true
                                        Layout.fillHeight: true
                                        radius: 12
                                        color: tuner.field
                                        border.color: tuner.stroke
                                        ColumnLayout {
                                            anchors.fill: parent
                                            anchors.margins: 10
                                            spacing: 6
                                            RowLayout {
                                                Layout.fillWidth: true
                                                TText { text: "表情池"; font.pixelSize: 11; font.weight: Font.Bold; color: tuner.violet }
                                                Item { Layout.fillWidth: true }
                                                TText {
                                                    text: (actionTunerBackend.selected.expressionPool || []).filter(function(item) { return item.enabled }).length + " 项"
                                                    font.pixelSize: 10; color: tuner.textSoft
                                                }
                                            }
                                            ListView {
                                                id: idleExpressionList
                                                Layout.fillWidth: true
                                                Layout.fillHeight: true
                                                clip: true
                                                spacing: 4
                                                model: actionTunerBackend.selected.expressionPool || []
                                                ScrollIndicator.vertical: ScrollIndicator {}
                                                delegate: Rectangle {
                                                    required property var modelData
                                                    width: idleExpressionList.width
                                                    height: 42
                                                    radius: 8
                                                    color: modelData.enabled ? tuner.panelAlt : "transparent"
                                                    border.color: modelData.enabled ? tuner.violet : tuner.stroke
                                                    RowLayout {
                                                        anchors.fill: parent
                                                        anchors.leftMargin: 8
                                                        anchors.rightMargin: 8
                                                        CheckBox {
                                                            checked: !!modelData.enabled
                                                            onToggled: actionTunerBackend.setIdlePoolEntry(
                                                                "expressions", modelData.id, checked, modelData.weight)
                                                        }
                                                        TText {
                                                            text: modelData.title
                                                            Layout.preferredWidth: 110
                                                            elide: Text.ElideRight
                                                            font.pixelSize: 11
                                                        }
                                                        Slider {
                                                            Layout.fillWidth: true
                                                            from: 0.1; to: 5; stepSize: 0.1
                                                            value: Number(modelData.weight)
                                                            enabled: !!modelData.enabled
                                                            onMoved: actionTunerBackend.setIdlePoolEntry(
                                                                "expressions", modelData.id, true, value)
                                                        }
                                                        TText {
                                                            text: Number(modelData.weight).toFixed(1)
                                                            color: tuner.cyan; font.pixelSize: 10
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    Rectangle {
                                        Layout.fillWidth: true
                                        Layout.fillHeight: true
                                        radius: 12
                                        color: tuner.field
                                        border.color: tuner.stroke
                                        ColumnLayout {
                                            anchors.fill: parent
                                            anchors.margins: 10
                                            spacing: 6
                                            RowLayout {
                                                Layout.fillWidth: true
                                                TText { text: "身体动作池"; font.pixelSize: 11; font.weight: Font.Bold; color: tuner.cyan }
                                                Item { Layout.fillWidth: true }
                                                TText {
                                                    text: (actionTunerBackend.selected.motionPool || []).filter(function(item) { return item.enabled }).length + " 项"
                                                    font.pixelSize: 10; color: tuner.textSoft
                                                }
                                            }
                                            ListView {
                                                id: idleMotionList
                                                Layout.fillWidth: true
                                                Layout.fillHeight: true
                                                clip: true
                                                spacing: 4
                                                model: actionTunerBackend.selected.motionPool || []
                                                ScrollIndicator.vertical: ScrollIndicator {}
                                                delegate: Rectangle {
                                                    required property var modelData
                                                    width: idleMotionList.width
                                                    height: 42
                                                    radius: 8
                                                    color: modelData.enabled ? tuner.panelAlt : "transparent"
                                                    border.color: modelData.enabled ? tuner.cyan : tuner.stroke
                                                    RowLayout {
                                                        anchors.fill: parent
                                                        anchors.leftMargin: 8
                                                        anchors.rightMargin: 8
                                                        CheckBox {
                                                            checked: !!modelData.enabled
                                                            onToggled: actionTunerBackend.setIdlePoolEntry(
                                                                "motions", modelData.id, checked, modelData.weight)
                                                        }
                                                        TText {
                                                            text: modelData.title
                                                            Layout.preferredWidth: 120
                                                            elide: Text.ElideRight
                                                            font.pixelSize: 11
                                                        }
                                                        Slider {
                                                            Layout.fillWidth: true
                                                            from: 0.1; to: 5; stepSize: 0.1
                                                            value: Number(modelData.weight)
                                                            enabled: !!modelData.enabled
                                                            onMoved: actionTunerBackend.setIdlePoolEntry(
                                                                "motions", modelData.id, true, value)
                                                        }
                                                        TText {
                                                            text: Number(modelData.weight).toFixed(1)
                                                            color: tuner.cyan; font.pixelSize: 10
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        Item {
                            ColumnLayout {
                                anchors.fill: parent
                                spacing: 12

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 12
                                    ValueSlider {
                                        id: expressionStrength
                                        objectName: "expressionStrength"
                                        Layout.fillWidth: true
                                        label: "表情强度"
                                        from: 0; to: 2; step: 0.05
                                        value: actionTunerBackend.selected.strength === undefined
                                               ? 1 : actionTunerBackend.selected.strength
                                        onEdited: tuner.applyExpressionSettings()
                                    }
                                    ValueSlider {
                                        id: expressionMin
                                        Layout.fillWidth: true
                                        label: "数值下限"
                                        from: -5; to: 5; step: 0.05
                                        value: actionTunerBackend.selected.inputMin === undefined
                                               ? -1 : actionTunerBackend.selected.inputMin
                                        onEdited: tuner.applyExpressionSettings()
                                    }
                                    ValueSlider {
                                        id: expressionMax
                                        Layout.fillWidth: true
                                        label: "数值上限"
                                        from: -5; to: 5; step: 0.05
                                        value: actionTunerBackend.selected.inputMax === undefined
                                               ? 1 : actionTunerBackend.selected.inputMax
                                        onEdited: tuner.applyExpressionSettings()
                                    }
                                    ValueSlider {
                                        id: expressionFade
                                        objectName: "expressionFade"
                                        Layout.fillWidth: true
                                        label: "淡入淡出 / 秒"
                                        from: 0; to: 2; step: 0.05
                                        value: actionTunerBackend.selected.fade === undefined
                                               ? 0.25 : actionTunerBackend.selected.fade
                                        onEdited: tuner.applyExpressionSettings()
                                    }
                                    ValueSlider {
                                        id: expressionRepeats
                                        objectName: "expressionRepeats"
                                        Layout.fillWidth: true
                                        label: "重复次数"
                                        from: 1; to: 6; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.repeatCount || 1
                                        onEdited: tuner.applyExpressionSettings()
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 12
                                    ValueSlider {
                                        id: expressionHold
                                        Layout.fillWidth: true
                                        label: "保持 / 秒"
                                        from: 0.2; to: 15; step: 0.1
                                        value: actionTunerBackend.selected.hold || 1
                                        onEdited: tuner.applyExpressionSettings()
                                    }
                                    ValueSlider {
                                        id: expressionCooldown
                                        Layout.fillWidth: true
                                        label: "冷却 / 秒"
                                        from: 0; to: 30; step: 0.1
                                        value: actionTunerBackend.selected.cooldown || 0
                                        onEdited: tuner.applyExpressionSettings()
                                    }
                                    ValueSlider {
                                        id: expressionPriority
                                        Layout.fillWidth: true
                                        label: "优先级"
                                        from: 0; to: 100; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.priority || 0
                                        onEdited: tuner.applyExpressionSettings()
                                    }
                                    ColumnLayout {
                                        Layout.preferredWidth: 155
                                        TText { text: "曲线"; font.pixelSize: 10; color: tuner.textSoft }
                                        Rectangle {
                                            Layout.fillWidth: true
                                            Layout.preferredHeight: 36
                                            radius: 9
                                            color: tuner.field
                                            border.color: tuner.stroke
                                            TText {
                                                anchors.centerIn: parent
                                                text: "VTS 原生"
                                                font.pixelSize: 11
                                                color: tuner.textSoft
                                            }
                                        }
                                    }
                                }

                                Rectangle {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 120
                                    radius: 12
                                    color: tuner.field
                                    border.color: tuner.stroke
                                    Canvas {
                                        id: expressionEnvelope
                                        objectName: "expressionEnvelope"
                                        anchors.fill: parent
                                        anchors.margins: 14
                                        Connections {
                                            target: actionTunerBackend
                                            function onDataChanged() { expressionEnvelope.requestPaint() }
                                        }
                                        onPaint: {
                                            var ctx = getContext("2d")
                                            ctx.reset()
                                            var w = width
                                            var h = height
                                            var fade = Math.max(0, Number(actionTunerBackend.selected.fade || 0))
                                            var hold = Math.max(0.2, Number(actionTunerBackend.selected.hold || 1))
                                            var repeats = Math.max(1, Number(actionTunerBackend.selected.repeatCount || 1))
                                            var gap = repeats > 1 ? 0.18 : 0
                                            var cycle = fade + hold + fade
                                            var total = repeats * cycle + (repeats - 1) * gap
                                            ctx.strokeStyle = tuner.stroke
                                            ctx.lineWidth = 1
                                            ctx.beginPath()
                                            ctx.moveTo(0, h - 10)
                                            ctx.lineTo(w, h - 10)
                                            ctx.stroke()
                                            ctx.strokeStyle = tuner.violet
                                            ctx.lineWidth = 3
                                            ctx.beginPath()
                                            ctx.moveTo(0, h - 10)
                                            var cursor = 0
                                            for (var i = 0; i < repeats; ++i) {
                                                var x0 = cursor / total * w
                                                var x1 = (cursor + fade) / total * w
                                                var x2 = (cursor + fade + hold) / total * w
                                                var x3 = (cursor + cycle) / total * w
                                                ctx.lineTo(x0, h - 10)
                                                ctx.lineTo(x1, 12)
                                                ctx.lineTo(x2, 12)
                                                ctx.lineTo(x3, h - 10)
                                                cursor += cycle + gap
                                            }
                                            ctx.stroke()
                                        }
                                    }
                                    TText {
                                        anchors.right: parent.right
                                        anchors.bottom: parent.bottom
                                        anchors.margins: 8
                                        text: "VTS 淡入淡出示意"
                                        font.pixelSize: 9
                                        color: tuner.textSoft
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    TText {
                                        text: "参数值"
                                        font.pixelSize: 11
                                        font.weight: Font.Bold
                                        color: tuner.violet
                                    }
                                    TText {
                                        text: actionTunerBackend.selected.file || ""
                                        Layout.fillWidth: true
                                        horizontalAlignment: Text.AlignRight
                                        elide: Text.ElideMiddle
                                        font.pixelSize: 9
                                        color: tuner.textSoft
                                    }
                                }

                                ListView {
                                    id: expressionParameterList
                                    objectName: "expressionParameterList"
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    clip: true
                                    spacing: 6
                                    model: actionTunerBackend.selected.parameters || []
                                    ScrollIndicator.vertical: ScrollIndicator {}
                                    delegate: Rectangle {
                                        required property var modelData
                                        width: expressionParameterList.width
                                        height: 52
                                        radius: 9
                                        color: tuner.panelAlt
                                        border.color: tuner.stroke
                                        RowLayout {
                                            anchors.fill: parent
                                            anchors.leftMargin: 12
                                            anchors.rightMargin: 12
                                            spacing: 12
                                            TText {
                                                text: modelData.id
                                                Layout.preferredWidth: 210
                                                elide: Text.ElideRight
                                                font.pixelSize: 11
                                            }
                                            TText {
                                                text: modelData.blend
                                                Layout.preferredWidth: 50
                                                font.pixelSize: 9
                                                color: tuner.textSoft
                                            }
                                            Slider {
                                                Layout.fillWidth: true
                                                from: Math.min(expressionMin.value, expressionMax.value)
                                                to: Math.max(expressionMin.value, expressionMax.value)
                                                stepSize: 0.01
                                                value: Number(modelData.value)
                                                onMoved: actionTunerBackend.updateExpressionParameter(
                                                    modelData.id, value
                                                )
                                            }
                                            TText {
                                                text: Number(modelData.value).toFixed(2)
                                                Layout.preferredWidth: 48
                                                horizontalAlignment: Text.AlignRight
                                                font.pixelSize: 11
                                                color: tuner.cyan
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        Item {
                            ColumnLayout {
                                anchors.fill: parent
                                spacing: 16
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 18
                                    ValueSlider {
                                        id: atomHold
                                        Layout.fillWidth: true; label: "保持 / 秒"; from: 0; to: 10; step: 0.1
                                        value: actionTunerBackend.selected.hold || 0
                                        onEdited: actionTunerBackend.updateTiming(value, atomCooldown.value, atomPriority.value)
                                    }
                                    ValueSlider {
                                        id: atomCooldown
                                        Layout.fillWidth: true; label: "冷却 / 秒"; from: 0; to: 10; step: 0.1
                                        value: actionTunerBackend.selected.cooldown || 0
                                        onEdited: actionTunerBackend.updateTiming(atomHold.value, value, atomPriority.value)
                                    }
                                    ValueSlider {
                                        id: atomPriority
                                        Layout.fillWidth: true; label: "优先级"; from: 0; to: 100; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.priority || 0
                                        onEdited: actionTunerBackend.updateTiming(atomHold.value, atomCooldown.value, value)
                                    }
                                }
                                Rectangle {
                                    Layout.fillWidth: true; Layout.preferredHeight: 90
                                    radius: 12; color: tuner.field; border.color: tuner.stroke
                                    RowLayout {
                                        anchors.fill: parent; anchors.margins: 16
                                        TText { text: actionTunerBackend.selected.mode === "toggle" ? "↔" : "→"; font.pixelSize: 28; color: tuner.violet }
                                        ColumnLayout {
                                            TText { text: actionTunerBackend.selected.channel || ""; font.pixelSize: 13; font.weight: Font.Bold }
                                            TText { text: actionTunerBackend.selected.mode || ""; font.pixelSize: 10; color: tuner.textSoft }
                                        }
                                        Item { Layout.fillWidth: true }
                                    }
                                }
                                Item { Layout.fillHeight: true }
                            }
                        }

                        Item {
                            ColumnLayout {
                                anchors.fill: parent
                                spacing: 14
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 18
                                    ValueSlider {
                                        id: layerHold
                                        Layout.fillWidth: true
                                        visible: actionTunerBackend.selected.kind === "layer"
                                        label: "保持倍率"
                                        from: 0.1; to: 3; step: 0.05
                                        value: actionTunerBackend.selected.holdScale || 1
                                        onEdited: actionTunerBackend.updateTiming(value, layerCooldown.value, layerPriority.value)
                                    }
                                    ValueSlider {
                                        id: layerCooldown
                                        Layout.fillWidth: true; label: "冷却 / 秒"; from: 0; to: 10; step: 0.1
                                        value: actionTunerBackend.selected.cooldown || 0
                                        onEdited: actionTunerBackend.updateTiming(layerHold.value, value, layerPriority.value)
                                    }
                                    ValueSlider {
                                        id: layerPriority
                                        Layout.fillWidth: true; label: "优先级"; from: 0; to: 100; step: 1; decimals: 0
                                        value: actionTunerBackend.selected.priority || 0
                                        onEdited: actionTunerBackend.updateTiming(layerHold.value, layerCooldown.value, value)
                                    }
                                }
                                TText { text: "组合轨道"; font.pixelSize: 10; color: tuner.textSoft }
                                Rectangle {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 128
                                    radius: 12; color: tuner.field; border.color: tuner.stroke
                                    Flickable {
                                        anchors.fill: parent
                                        anchors.margins: 14
                                        contentWidth: Math.max(width, stepRow.implicitWidth)
                                        contentHeight: height
                                        clip: true
                                        Row {
                                            id: stepRow
                                            anchors.verticalCenter: parent.verticalCenter
                                            spacing: 8
                                            Repeater {
                                                model: actionTunerBackend.selected.steps || []
                                                delegate: Rectangle {
                                                    required property var modelData
                                                    width: 130; height: 68; radius: 10
                                                    color: tuner.panelAlt; border.color: tuner.violet
                                                    Column {
                                                        anchors.centerIn: parent; spacing: 3
                                                        TText { text: modelData.atom; font.pixelSize: 11; font.weight: Font.Bold; anchors.horizontalCenter: parent.horizontalCenter }
                                                        TText { text: "+" + Number(modelData.at).toFixed(2) + "s"; font.pixelSize: 9; color: tuner.textSoft; anchors.horizontalCenter: parent.horizontalCenter }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                                Item { Layout.fillHeight: true }
                            }
                        }

                        Item {
                            TText {
                                anchors.centerIn: parent
                                text: "从左侧选择一个动作"
                                color: tuner.textSoft
                                font.pixelSize: 13
                            }
                        }
                    }

                    Rectangle { Layout.fillWidth: true; height: 1; color: tuner.stroke }
                    RowLayout {
                        Layout.fillWidth: true
                        TText {
                            text: actionTunerBackend.dirty ? "● 有未保存调整" : "● 已与磁盘同步"
                            color: actionTunerBackend.dirty ? tuner.violet : tuner.textSoft
                            font.pixelSize: 10
                        }
                        Item { Layout.fillWidth: true }
                        FlatButton {
                            text: "恢复"
                            implicitWidth: 72
                            enabled: actionTunerBackend.dirty && !actionTunerBackend.previewBusy
                            onClicked: actionTunerBackend.revert()
                        }
                        FlatButton {
                            text: "保存"
                            primary: true
                            implicitWidth: 86
                            enabled: actionTunerBackend.dirty && !actionTunerBackend.previewBusy
                            onClicked: actionTunerBackend.save()
                        }
                    }
                }
            }
        }
    }

    Popup {
        id: unsavedClosePopup
        objectName: "unsavedClosePopup"
        anchors.centerIn: Overlay.overlay
        width: 420
        height: 190
        modal: true
        focus: true
        closePolicy: Popup.NoAutoClose
        background: Rectangle {
            radius: 16
            color: tuner.panel
            border.color: tuner.violet
            border.width: 1
        }
        contentItem: ColumnLayout {
            spacing: 12
            TText {
                text: "未保存的动作配置"
                font.pixelSize: 16
                font.weight: Font.Bold
            }
            TText {
                text: actionTunerBackend.previewBusy
                      ? "演示仍在进行，请等待结束后再保存或放弃。"
                      : "保存本次调整后关闭，还是放弃这些调整？"
                color: tuner.textSoft
                font.pixelSize: 11
                wrapMode: Text.WordWrap
                Layout.fillWidth: true
            }
            Item { Layout.fillHeight: true }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                FlatButton {
                    id: cancelCloseButton
                    objectName: "cancelCloseButton"
                    text: "取消"
                    implicitWidth: 78
                    onClicked: unsavedClosePopup.close()
                }
                FlatButton {
                    id: discardCloseButton
                    objectName: "discardCloseButton"
                    text: "放弃"
                    implicitWidth: 78
                    accent: tuner.danger
                    enabled: !actionTunerBackend.previewBusy
                    onClicked: {
                        actionTunerBackend.revert()
                        unsavedClosePopup.close()
                        tuner.closeAfterDecision()
                    }
                }
                FlatButton {
                    id: saveCloseButton
                    objectName: "saveCloseButton"
                    text: "保存并关闭"
                    primary: true
                    implicitWidth: 112
                    enabled: !actionTunerBackend.previewBusy
                    onClicked: {
                        if (actionTunerBackend.save()) {
                            unsavedClosePopup.close()
                            tuner.closeAfterDecision()
                        }
                    }
                }
            }
        }
    }
}
