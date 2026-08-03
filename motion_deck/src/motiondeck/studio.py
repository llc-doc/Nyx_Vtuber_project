"""PySide6/QML visual editor for no-mocap performance authoring."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Coroutine

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from .assets import save_asset
from .manual_control import LatestFrameDispatcher
from .models import MotionAsset, MotionManifest, MotionTake
from .processing import ensure_neutral_ends, simplify_take, smooth_take
from .recorder import MotionRecorder
from .sampling import overdub_take
from .service import MotionDeckService


class AsyncRuntime:
    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, name="motiondeck-runtime", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coroutine: Coroutine[Any, Any, Any]) -> Future[Any]:
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=3.0)


class StudioFacade(QObject):
    statusChanged = Signal()
    recordingChanged = Signal()
    assetsChanged = Signal()
    takesChanged = Signal()
    apiChanged = Signal()
    connectedChanged = Signal()
    padChanged = Signal()

    def __init__(self, port: int):
        super().__init__()
        self.runtime = AsyncRuntime()
        self.service = MotionDeckService(port=port)
        self.manual = LatestFrameDispatcher(
            self.runtime.loop,
            self.service.output,
            self._current_values,
            lambda exc: self._set_status(f"实时控制发送失败：{exc}"),
        )
        self.recorder = MotionRecorder()
        self._status = "正在启动本地服务…"
        self._connected = False
        self._x = 0.0
        self._y = 0.0
        self._roll = 0.0
        self._mode = "头部"
        self._takes: list[MotionTake] = []
        self._published: MotionTake | None = None
        self._undo: list[MotionTake] = []
        future = self.runtime.submit(self._startup())
        future.add_done_callback(lambda item: self._future_status(item, f"本地 API 已启动：127.0.0.1:{port}"))

    async def _startup(self) -> None:
        await self.service.start_api()
        await self.manual.start()
        if self.service.config.get("hotkeys"):
            self.service.start_hotkeys()

    @Property(str, notify=statusChanged)
    def status(self) -> str:
        return self._status

    @Property(bool, notify=recordingChanged)
    def recording(self) -> bool:
        return self.recorder.recording

    @Property(bool, notify=connectedChanged)
    def connected(self) -> bool:
        return self._connected

    @Property(str, notify=apiChanged)
    def apiToken(self) -> str:
        return self.service.server.token

    @Property(list, notify=assetsChanged)
    def assets(self) -> list[str]:
        return [f"{item.manifest.asset_id}  ·  {item.manifest.name}" for item in self.service.library.list()]

    @Property(list, notify=takesChanged)
    def takes(self) -> list[str]:
        return [f"{item.name}  ·  {item.duration:.2f}s  ·  {', '.join(item.channels)}" for item in self._takes]

    @Property(str, notify=takesChanged)
    def curveData(self) -> str:
        if not self._published:
            return "[]"
        samples = self._published.samples
        step = max(1, len(samples) // 240)
        return json.dumps([{"t": item.time, **item.values} for item in samples[::step]])

    def _set_status(self, text: str) -> None:
        self._status = text
        self.statusChanged.emit()

    def _future_status(self, future: Future[Any], success: str) -> None:
        try:
            future.result()
            self._set_status(success)
        except Exception as exc:
            self._set_status(f"操作失败：{exc}")

    @Slot()
    def connectVTS(self) -> None:
        self._set_status("等待 VTube Studio 授权…")
        future = self.runtime.submit(self.service.connect_vts())
        def done(item: Future[Any]) -> None:
            try:
                model = item.result()
                self._connected = True
                self.connectedChanged.emit()
                self._set_status(f"已连接：{model.get('modelName', '当前模型')}")
                self.manual.notify()
            except Exception as exc:
                self._set_status(f"VTS 连接失败：{exc}")
        future.add_done_callback(done)

    @Slot(float, float, str)
    def setPad(self, x: float, y: float, mode: str) -> None:
        self._x = max(-1.0, min(1.0, float(x)))
        self._y = max(-1.0, min(1.0, float(y)))
        self._mode = str(mode)
        self.padChanged.emit()
        if self._connected:
            self.manual.notify()

    @Slot(float)
    def setRoll(self, value: float) -> None:
        self._roll = max(-1.0, min(1.0, float(value)))
        if self._connected:
            self.manual.notify()

    @Slot()
    def releasePad(self) -> None:
        if self._connected:
            self.manual.notify(release=set(self._channels()[:2]))

    @Slot()
    def releaseRoll(self) -> None:
        self._roll = 0.0
        if self._connected:
            channels = self._channels()
            if len(channels) > 2:
                self.manual.notify(release={channels[2]})

    def _channels(self) -> tuple[str, ...]:
        return {
            "头部": ("head.yaw", "head.pitch", "head.roll"),
            "身体": ("body.yaw", "body.pitch", "body.roll"),
            "视线": ("gaze.x", "gaze.y"),
        }.get(self._mode, ("head.yaw", "head.pitch", "head.roll"))

    def _current_values(self) -> dict[str, float]:
        channels = self._channels()
        values = {channels[0]: self._x, channels[1]: self._y}
        if len(channels) > 2:
            values[channels[2]] = self._roll
        return values

    @Slot(str)
    def startRecording(self, mode: str) -> None:
        if self.recorder.recording:
            return
        self._mode = str(mode)
        self.recorder.start(self._channels(), self._current_values())
        self.recordingChanged.emit()
        self._set_status(f"正在录制{self._mode}轨；可以循环回放后继续覆录其他轨道")

    @Slot()
    def sampleCurrent(self) -> None:
        if self.recorder.recording:
            try:
                self.recorder.capture(self._current_values())
            except ValueError:
                pass

    @Slot()
    def stopRecording(self) -> None:
        if not self.recorder.recording:
            return
        take_id = f"take{len(self._takes) + 1:03d}"
        overlay = self.recorder.stop(take_id, name=f"{self._mode}原始轨 {len(self._takes) + 1}")
        self._takes.append(overlay)
        if self._published is None:
            self._published = overlay
        else:
            self._undo.append(self._published)
            composed = overdub_take(
                self._published, overlay, overlay.channels,
                take_id=f"mix{len(self._takes) + 1:03d}", name=f"合成版本 {len(self._takes) + 1}",
            )
            self._takes.append(composed)
            self._published = composed
        self.recordingChanged.emit()
        self.takesChanged.emit()
        self._set_status("录制完成。原始轨已保留；下一次可选择身体或视线进行覆录。")

    @Slot()
    def smooth(self) -> None:
        if not self._published:
            return
        self._undo.append(self._published)
        result = smooth_take(self._published, take_id=f"edit{len(self._takes) + 1:03d}")
        result = simplify_take(result, take_id=f"edit{len(self._takes) + 2:03d}")
        self._takes.append(result)
        self._published = result
        self.takesChanged.emit()
        self._set_status("已生成平滑精简候选；原始轨未被覆盖。")

    @Slot()
    def neutralEnds(self) -> None:
        if not self._published:
            return
        self._undo.append(self._published)
        result = ensure_neutral_ends(self._published, take_id=f"edit{len(self._takes) + 1:03d}")
        self._takes.append(result)
        self._published = result
        self.takesChanged.emit()
        self._set_status("已加入自然起步与回中段。")

    @Slot()
    def undo(self) -> None:
        if self._undo:
            self._published = self._undo.pop()
            self.takesChanged.emit()
            self._set_status("已撤销到上一个发布版本；所有原始 take 仍保留。")

    @Slot(str, str, str, str)
    def saveMotion(self, path_value: str, asset_id: str, name: str, author: str) -> None:
        if not self._published:
            self._set_status("请先录制动作。")
            return
        identifier = re.sub(r"[^a-z0-9._-]+", "-", asset_id.strip().lower()).strip("-.")
        try:
            manifest = MotionManifest.create(identifier, name, author)
            asset = MotionAsset.create(manifest, self._takes, self._published.take_id)
            url = QUrl(path_value)
            path = Path(url.toLocalFile() if url.isLocalFile() else path_value)
            target = save_asset(asset, path)
            self.service.library.install(target)
            self.assetsChanged.emit()
            self._set_status(f"动作包已保存：{target}")
        except Exception as exc:
            self._set_status(f"保存失败：{exc}")

    @Slot(str)
    def importMotion(self, path_value: str) -> None:
        try:
            url = QUrl(path_value)
            path = url.toLocalFile() if url.isLocalFile() else path_value
            target = self.service.library.install(path)
            self.assetsChanged.emit()
            self._set_status(f"已安全导入：{target.name}")
        except Exception as exc:
            self._set_status(f"导入失败：{exc}")

    @Slot(int)
    def playAsset(self, index: int) -> None:
        assets = self.service.library.list()
        if not 0 <= index < len(assets):
            return
        future = self.runtime.submit(self.service.player.play(assets[index].manifest.asset_id))
        future.add_done_callback(lambda item: self._future_status(item, f"正在播放：{assets[index].manifest.name}"))

    @Slot(int)
    def stopAsset(self, _index: int = -1) -> None:
        self.runtime.submit(self.service.player.stop(all=True))
        self._set_status("已停止全部动作并释放通道。")

    @Slot(str)
    def setProfileMode(self, mode: str) -> None:
        future = self.runtime.submit(self.service.set_profile_mode(mode))
        future.add_done_callback(lambda item: self._future_status(item, f"已切换到 {mode} 模式"))

    @Slot(str)
    def testChannel(self, channel: str) -> None:
        future = self.runtime.submit(self.service.output.test_pulse(channel))
        future.add_done_callback(lambda item: self._future_status(item, f"已测试 {channel} 正向脉冲并释放"))

    @Slot(str, int)
    def bindHotkey(self, chord: str, asset_index: int) -> None:
        assets = self.service.library.list()
        if not 0 <= asset_index < len(assets):
            self._set_status("请先选择要绑定的动作。")
            return
        try:
            self.service.bind_hotkey(chord, assets[asset_index].manifest.asset_id)
            if self.service.hotkeys:
                self.service.hotkeys.close()
            future = self.runtime.submit(self._restart_hotkeys())
            future.add_done_callback(
                lambda item: self._future_status(
                    item, f"已绑定 {chord} → {assets[asset_index].manifest.asset_id}",
                )
            )
        except Exception as exc:
            self._set_status(f"热键绑定失败：{exc}")

    async def _restart_hotkeys(self) -> None:
        self.service.start_hotkeys()

    async def _shutdown(self) -> None:
        await self.manual.close()
        await self.service.close()

    def close(self) -> None:
        try:
            self.runtime.submit(self._shutdown()).result(timeout=5.0)
        finally:
            self.runtime.close()


def run_studio(*, port: int = 17321) -> int:
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    app = QGuiApplication.instance() or QGuiApplication([])
    app.setApplicationName("Motion Deck")
    engine = QQmlApplicationEngine()
    qml_warnings: list[str] = []
    engine.warnings.connect(
        lambda entries: qml_warnings.extend(item.toString() for item in entries)
    )
    facade = StudioFacade(port)
    engine.rootContext().setContextProperty("motionDeck", facade)
    qml = Path(__file__).parent / "ui" / "MotionDeck.qml"
    engine.load(QUrl.fromLocalFile(str(qml)))
    if not engine.rootObjects():
        diagnostic = Path(os.environ.get("LOCALAPPDATA", Path.cwd())) / "MotionDeck" / "startup-error.log"
        diagnostic.parent.mkdir(parents=True, exist_ok=True)
        diagnostic.write_text(
            "Motion Deck QML failed to load.\n"
            f"QML path: {qml}\n"
            + "\n".join(qml_warnings),
            encoding="utf-8",
        )
        facade.close()
        return 1
    app.aboutToQuit.connect(facade.close)
    return app.exec()
