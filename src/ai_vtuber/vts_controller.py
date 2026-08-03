"""VTube Studio interface and local command logger."""

from abc import ABC, abstractmethod
from pathlib import Path
import logging
import asyncio
import re
import time

from .action_markers import PROTECTED_ACTIONS


class VTSController(ABC):
    async def prepare(self) -> None:
        """Connect, authenticate, and optionally prepare the avatar."""
        return None

    @abstractmethod
    async def trigger_action(self, action: str) -> None:
        """Trigger a named avatar action."""

    async def play_audio_with_lipsync(self, audio_path: Path, audio_player) -> None:
        """Play audio, optionally with a controller-specific lipsync path."""
        await audio_player.play(audio_path)

    async def play_audio_stream(
        self, chunks, audio_player, action_dispatcher=None, stop_event=None,
    ) -> None:
        await audio_player.play_stream(chunks, stop_event=stop_event)

    def supports_action(self, action: str) -> bool:
        return True

    def available_actions(self) -> set[str]:
        return set()

    def supports_gesture(self, curve_id: str) -> bool:
        return False

    async def trigger_gesture(self, curve_id: str, scale: float = 1.0) -> None:
        raise RuntimeError(f"VTS gesture is unavailable: {curve_id}")

    async def suspend_natural_motion(self) -> None:
        """Yield authored motion inputs to an external owner when supported."""
        return None

    async def close(self) -> None:
        """Release controller resources when the runtime stops."""
        return None


class SimulatedVTSController(VTSController):
    async def trigger_action(self, action: str) -> None:
        # A future adapter can map this name to pyvts hotkeys.
        return None

    async def trigger_gesture(self, curve_id: str, scale: float = 1.0) -> None:
        return None


class PyVTSController(VTSController):
    """Real VTube Studio controller backed by the local pyvts client."""

    def __init__(self, model_hint: str | Path, token_path: str | Path = "data/vts_token.txt",
                 hotkeys: dict[str, str] | None = None,
                 required_active_expression_prefixes: tuple[str, ...] = (),
                  toggle_actions: tuple[str, ...] = (),
                  natural_motion: dict | None = None,
                  gesture_curves: dict[str, dict] | None = None,
                  expression_profiles: dict[str, dict] | None = None,
                  plugin_name: str = "Nyx Live", developer: str = "Nyx Live contributors",
                 port: int = 8001, logger: logging.Logger | None = None):
        self.model_hint = str(model_hint).lower()
        self.token_path = str(token_path)
        self.hotkeys = {key: value for key, value in (hotkeys or {}).items() if value}
        self.required_active_expression_prefixes = tuple(
            str(value).casefold() for value in required_active_expression_prefixes if str(value).strip()
        )
        self.toggle_actions = set(toggle_actions)
        self.plugin_name, self.developer, self.port = plugin_name, developer, port
        self.logger = logger or logging.getLogger("ai_vtuber")
        self._vts = None
        self._hotkey_ids: dict[str, str] = {}
        self._active_toggle_actions: set[str] = set()
        self.gesture_curves = {
            str(curve_id): dict(curve)
            for curve_id, curve in (gesture_curves or {}).items()
            if isinstance(curve, dict)
        }
        self.expression_profiles = {
            str(action_id): dict(profile)
            for action_id, profile in (expression_profiles or {}).items()
            if isinstance(profile, dict) and str(profile.get("file", "")).endswith(".exp3.json")
        }
        self._active_gestures: dict[str, dict] = {}
        self.mouth_tracking_parameter = "AIMouthOpen"
        motion = natural_motion or {}
        self.natural_motion_enabled = bool(motion.get("enabled", True))
        self.natural_motion_rate_hz = float(motion.get("rate_hz", 15.0))
        self.natural_motion_smile_value = float(motion.get("smile_value", 0.48))
        self.natural_motion_smile_amplitude = float(motion.get("smile_amplitude", 0.10))
        self.mouth_envelope_threshold = float(motion.get("mouth_threshold", 0.004))
        self.mouth_envelope_gain = float(motion.get("mouth_gain", 22.0))
        self.natural_motion_parameters = {
            "head_x": str(motion.get("head_x_parameter", "AIHeadX")),
            "head_y": str(motion.get("head_y_parameter", "AIHeadY")),
            "head_z": str(motion.get("head_z_parameter", "AIHeadZ")),
            "body_x": str(motion.get("body_x_parameter", "AIBodyX")),
            "body_y": str(motion.get("body_y_parameter", "AIBodyY")),
            "body_z": str(motion.get("body_z_parameter", "AIBodyZ")),
            "breath": str(motion.get("breath_parameter", "AIBreath")),
            "forward": str(motion.get("forward_parameter", "AIFaceForward")),
            "eye_left": str(motion.get("eye_left_parameter", "EyeOpenLeft")),
            "eye_right": str(motion.get("eye_right_parameter", "EyeOpenRight")),
            "smile": str(motion.get("smile_parameter", "MouthSmile")),
        }
        amplitudes = motion.get("amplitudes", {})
        self.natural_motion_amplitudes = {
            "head_x": float(amplitudes.get("head_x", 0.75)),
            "head_y": float(amplitudes.get("head_y", 0.55)),
            "head_z": float(amplitudes.get("head_z", 0.90)),
            "body_x": float(amplitudes.get("body_x", 0.18)),
            "body_y": float(amplitudes.get("body_y", 0.14)),
            "body_z": float(amplitudes.get("body_z", 0.18)),
            "breath": float(amplitudes.get("breath", 0.10)),
            "forward": float(amplitudes.get("forward", 0.16)),
        }
        weights = motion.get("weights", {})
        self.natural_motion_weights = {
            "head": float(weights.get("head", 0.30)),
            "body": float(weights.get("body", 0.22)),
            "breath": float(weights.get("breath", 0.15)),
        }
        # Natural tracking is deliberately blended with a small weight, but an
        # authored gesture must retain its authored amplitude.  Otherwise a
        # +/-0.70 nod curve would be sent with the head baseline weight (0.30)
        # and arrive in VTS at only +/-0.21.  Keep this separate so changing
        # idle motion never changes the strength of explicit actions.
        self.gesture_weight = max(0.0, min(1.0, float(motion.get("gesture_weight", 1.0))))
        p = self.natural_motion_parameters
        self.natural_tracking_parameters = {
            p["head_x"]: (-1.0, 1.0, 0.0), p["head_y"]: (-1.0, 1.0, 0.0),
            p["head_z"]: (-1.0, 1.0, 0.0), p["body_x"]: (-1.0, 1.0, 0.0),
            p["body_y"]: (-1.0, 1.0, 0.0), p["body_z"]: (-1.0, 1.0, 0.0),
            p["breath"]: (0.0, 1.0, 0.5),
            p["forward"]: (-1.0, 1.0, 0.0),
        }
        self.logger.info(
            "VTS natural motion config enabled=%s rate_hz=%s parameters=%s",
            self.natural_motion_enabled, self.natural_motion_rate_hz,
            self.natural_motion_parameters,
        )
        self._natural_motion_task: asyncio.Task | None = None
        self._parameter_request_lock = asyncio.Lock()

    async def prepare(self) -> None:
        try:
            import pyvts
        except ImportError as exc:
            raise RuntimeError("pyvts 未安装，请运行 python -m pip install -e \".[vts]\"") from exc
        info = {
            "plugin_name": self.plugin_name,
            "developer": self.developer,
            "authentication_token_path": self.token_path,
        }
        self._vts = pyvts.vts(plugin_info=info, vts_api_info={
            "host": "localhost", "name": "VTubeStudioPublicAPI", "port": self.port, "version": "1.0"
        })
        last_error = None
        for _ in range(6):
            try:
                await self._vts.connect()
                break
            except ConnectionRefusedError as exc:
                last_error = exc
                await asyncio.sleep(2)
        else:
            raise RuntimeError("无法连接 VTube Studio API，请在 VTS 设置中打开 Start API/插件 API") from last_error
        try:
            await self._vts.request_authenticate_token(force=False)
        except Exception:
            # Existing token is normal; authenticate below will report the real issue if invalid.
            pass
        auth = await self._vts.request_authenticate()
        authenticated = auth if isinstance(auth, bool) else auth.get("data", {}).get("authenticated", False)
        if not authenticated:
            self.logger.warning(
                "VTS saved authentication token was rejected; requesting authorization once"
            )
            try:
                await self._vts.request_authenticate_token(force=True)
                auth = await self._vts.request_authenticate()
                authenticated = (
                    auth if isinstance(auth, bool)
                    else auth.get("data", {}).get("authenticated", False)
                )
            except Exception as exc:
                raise RuntimeError(
                    "VTube Studio API 授权失败；刷新授权令牌时出错。"
                    "请确认 VTS 已开启插件 API，并在授权弹窗中点击“允许”。"
                ) from exc
        if not authenticated:
            raise RuntimeError(
                "VTube Studio API 授权失败；已尝试刷新授权令牌。"
                "请在 VTS 的插件授权弹窗中点击“允许”，然后重新开始直播。"
            )
        self.logger.info("VTS connected and authenticated")
        await self._ensure_mouth_tracking_parameter()
        await self._ensure_natural_tracking_parameters()
        await self._load_model()
        await self._load_hotkeys()
        await self.reset_model_expressions()
        if self.natural_motion_enabled and (self._natural_motion_task is None or self._natural_motion_task.done()):
            self._natural_motion_task = asyncio.create_task(self._natural_motion_loop())
            self.logger.info("VTS natural motion started")

    async def reset_model_expressions(self) -> None:
        """Deactivate every active expression without toggling stateful hotkeys.

        VTS hotkeys are toggles, so replaying a "remove watermark" hotkey can
        accidentally turn a hidden watermark back on.  The expression API
        exposes authoritative state and provides an idempotent deactivation
        request, which is also used for between-dialogue cleanup.
        """
        if not self._vts:
            return
        async with self._parameter_request_lock:
            response = await self._vts.request({
                "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
                "requestID": "ai-vtuber-expression-state",
                "messageType": "ExpressionStateRequest",
                "data": {"details": False, "expressionFile": ""},
            })
            expressions = response.get("data", {}).get("expressions", [])
            required_files = {
                str(item.get("file", "")) for item in expressions
                if isinstance(item, dict)
                and item.get("file")
                and any(str(item["file"]).casefold().startswith(prefix)
                        for prefix in self.required_active_expression_prefixes)
            }
            active_files = [
                str(item.get("file", "")) for item in expressions
                if isinstance(item, dict)
                and item.get("active")
                and item.get("file")
                and str(item["file"]) not in required_files
            ]
            for filename in active_files:
                await self._vts.request({
                    "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
                    "requestID": "ai-vtuber-expression-reset",
                    "messageType": "ExpressionActivationRequest",
                    "data": {"expressionFile": filename, "fadeTime": 0.0, "active": False},
                })
            inactive_required_files = [
                str(item.get("file", "")) for item in expressions
                if isinstance(item, dict)
                and item.get("file")
                and not item.get("active")
                and any(str(item["file"]).casefold().startswith(prefix)
                        for prefix in self.required_active_expression_prefixes)
            ]
            for filename in inactive_required_files:
                await self._vts.request({
                    "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
                    "requestID": "ai-vtuber-required-expression",
                    "messageType": "ExpressionActivationRequest",
                    "data": {"expressionFile": filename, "fadeTime": 0.0, "active": True},
                })
        self._active_toggle_actions.clear()
        self.logger.info(
            "VTS expressions reset count=%d required_preserved=%d required_restored=%d",
            len(active_files), len(required_files), len(inactive_required_files),
        )

    def reset_gestures(self) -> None:
        """Stop all authored curves immediately; idle motion remains separate."""
        self._active_gestures.clear()

    async def _ensure_mouth_tracking_parameter(self) -> None:
        response = await self._vts.request({
            "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
            "requestID": "ai-vtuber-create-mouth-param", "messageType": "ParameterCreationRequest",
            "data": {
                "parameterName": self.mouth_tracking_parameter,
                "explanation": "AI VTuber audio-driven mouth opening",
                "min": 0.0, "max": 1.0, "defaultValue": 0.0,
            },
        })
        if response.get("messageType") == "APIError":
            self.logger.warning("VTS custom mouth parameter response=%s", response.get("data", {}))
        else:
            self.logger.info("VTS custom mouth parameter ready=%s", self.mouth_tracking_parameter)

    async def _ensure_natural_tracking_parameters(self) -> None:
        """Create plugin-owned inputs, analogous to AIMouthOpen."""
        for parameter_id, (minimum, maximum, default) in self.natural_tracking_parameters.items():
            response = await self._vts.request({
                "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
                "requestID": f"ai-vtuber-create-{parameter_id.lower()}",
                "messageType": "ParameterCreationRequest",
                "data": {
                    "parameterName": parameter_id,
                    "explanation": "AI VTuber natural head and body motion",
                    "min": minimum,
                    "max": maximum,
                    "defaultValue": default,
                },
            })
            if response.get("messageType") == "APIError":
                self.logger.warning(
                    "VTS natural parameter %s response=%s",
                    parameter_id, response.get("data", {}),
                )
            else:
                self.logger.info("VTS custom natural parameter ready=%s", parameter_id)

    async def _load_model(self) -> None:
        available = await self._vts.request({
            "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
            "requestID": "ai-vtuber-models", "messageType": "AvailableModelsRequest", "data": {}
        })
        models = available.get("data", {}).get("availableModels", [])
        normalized_hint = re.sub(r"[^a-z0-9]", "", self.model_hint)
        def matches(model: dict) -> bool:
            fields = " ".join(str(model.get(k, "")).lower() for k in ("modelName", "vtsModelName", "live2DModelName"))
            normalized_fields = re.sub(r"[^a-z0-9]", "", fields)
            return self.model_hint in fields or normalized_hint in normalized_fields or any(part and part in normalized_fields for part in re.split(r"[_\-.]", self.model_hint) if len(part) >= 5)
        match = next((m for m in models if matches(m)), None)
        if not match:
            self.logger.warning("VTS model hint=%s not found; available=%s", self.model_hint, [m.get("modelName") for m in models])
            return
        if not match.get("modelLoaded"):
            response = await self._vts.request({
                "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
                "requestID": "ai-vtuber-load-model", "messageType": "ModelLoadRequest",
                "data": {"modelID": match["modelID"]},
            })
            self.logger.info("VTS model loaded name=%s response=%s", match.get("modelName"), response.get("data", {}))
        else:
            self.logger.info("VTS model already loaded name=%s", match.get("modelName"))

    async def _load_hotkeys(self) -> None:
        response = await self._vts.request(self._vts.vts_request.requestHotKeyList())
        items = response.get("data", {}).get("availableHotkeys", [])
        # Only discover model-scoped registrations.  A stale generic action
        # list must never make another avatar's hotkey appear available.
        actions = tuple(dict.fromkeys(("clear_expressions", *self.hotkeys)))
        for action in actions:
            requested = self.hotkeys.get(action, "" if action == "clear_expressions" else action).lower()
            if action == "clear_expressions" and not requested:
                hit = next((item for item in items if any(
                    marker in str(item.get("name", "")).lower()
                    for marker in ("移除所有", "remove all", "clear all", "unset all")
                )), None)
            else:
                hit = next((
                    item for item in items
                    if requested == str(item.get("name", "")).casefold()
                    or requested == str(item.get("hotkeyID", "")).casefold()
                ), None)
            if hit:
                self._hotkey_ids[action] = hit.get("hotkeyID") or hit.get("name")
        self.logger.info(
            "VTS hotkeys available=%s configured=%s mapped=%s",
            [item.get("name") for item in items], self.hotkeys,
            self._hotkey_ids,
        )

    def supports_action(self, action: str) -> bool:
        return (
            action in self._hotkey_ids or action in self.expression_profiles
        ) and action not in PROTECTED_ACTIONS

    def available_actions(self) -> set[str]:
        return (
            set(self._hotkey_ids) | set(self.expression_profiles)
        ) - PROTECTED_ACTIONS

    def is_action_active(self, action: str) -> bool:
        return action in self._active_toggle_actions

    def supports_gesture(self, curve_id: str) -> bool:
        return curve_id in self.gesture_curves and self.natural_motion_enabled

    async def trigger_gesture(self, curve_id: str, scale: float = 1.0) -> None:
        """Start a pre-authored parameter curve on its exclusive motion channel."""
        curve = self.gesture_curves.get(curve_id)
        if not curve:
            raise RuntimeError(f"VTS gesture curve is not configured: {curve_id}")
        channel = str(curve.get("channel", "head_motion"))
        priority = int(curve.get("priority", 30))
        current = self._active_gestures.get(channel)
        if current and int(current["curve"].get("priority", 0)) > priority:
            self.logger.info(
                "VTS gesture suppressed curve=%s active=%s channel=%s",
                curve_id, current["curve"].get("id"), channel,
            )
            return
        trigger_scale = max(0.1, min(2.0, float(scale)))
        self._active_gestures[channel] = {
            "curve": curve,
            "started": time.monotonic(),
            "scale": trigger_scale,
        }
        self.logger.info(
            "VTS gesture started curve=%s channel=%s scale=%.2f",
            curve_id, channel, trigger_scale,
        )

    async def trigger_action(self, action: str) -> None:
        if action in PROTECTED_ACTIONS:
            self.logger.warning("VTS protected action blocked=%s", action)
            return
        if not self._vts:
            await self.prepare()
        expression_profile = self.expression_profiles.get(action)
        if expression_profile is not None:
            activate = action not in self._active_toggle_actions
            await self._set_expression_active(
                str(expression_profile["file"]),
                activate,
                float(expression_profile.get("fade_seconds", 0.25)),
            )
            if activate:
                self._active_toggle_actions.add(action)
            else:
                self._active_toggle_actions.discard(action)
            return
        hotkey_id = self._hotkey_ids.get(action) or self.hotkeys.get(action)
        if not hotkey_id:
            self.logger.warning("VTS action=%s has no matching hotkey; create/configure one in VTS", action)
            return
        await self._trigger_hotkey_id(action, hotkey_id)
        if action in self.toggle_actions:
            if action in self._active_toggle_actions:
                self._active_toggle_actions.remove(action)
            else:
                self._active_toggle_actions.add(action)

    async def _set_expression_active(
        self, filename: str, active: bool, fade_seconds: float,
    ) -> None:
        async with self._parameter_request_lock:
            response = await self._vts.request({
                "apiName": "VTubeStudioPublicAPI",
                "apiVersion": "1.0",
                "requestID": "ai-vtuber-expression-control",
                "messageType": "ExpressionActivationRequest",
                "data": {
                    "expressionFile": filename,
                    "fadeTime": max(0.0, min(2.0, float(fade_seconds))),
                    "active": bool(active),
                },
            })
        self.logger.info(
            "VTS expression action=%s active=%s fade=%.2f response=%s",
            filename,
            active,
            fade_seconds,
            response.get("data", {}),
        )

    async def _trigger_hotkey_id(self, action: str, hotkey_id: str) -> None:
        async with self._parameter_request_lock:
            response = await self._vts.request(self._vts.vts_request.requestTriggerHotKey(hotkey_id))
        self.logger.info("VTS hotkey action=%s id=%s response=%s", action, hotkey_id, response.get("data", {}))

    async def play_audio_with_lipsync(self, audio_path: Path, audio_player) -> None:
        """Play locally while injecting an audio envelope into ParamMouthOpenY.

        This avoids virtual audio devices entirely. VTS receives the mouth
        parameter through its API while the user hears the normal local audio.
        """
        if not self._vts:
            await self.prepare()
        lipsync_task = asyncio.create_task(self._inject_audio_envelope(audio_path))
        try:
            await audio_player.play(audio_path)
        finally:
            lipsync_task.cancel()
            try:
                await lipsync_task
            except asyncio.CancelledError:
                pass
            await self._inject_parameter(self.mouth_tracking_parameter, 0.0)

    async def play_audio_stream(
        self, chunks, audio_player, action_dispatcher=None, stop_event=None,
    ) -> None:
        # Keep VTS mouth updates off the critical audio path. A slow VTS
        # websocket round-trip must not delay writes to the sound device.
        try:
            import numpy as np
        except ImportError as exc:
            raise RuntimeError("streaming lipsync requires numpy") from exc

        mouth_queue: asyncio.Queue[float | None] = asyncio.Queue(maxsize=1)

        async def mouth_worker() -> None:
            try:
                while True:
                    value = await mouth_queue.get()
                    if value is None:
                        return
                    try:
                        await self._inject_parameter(self.mouth_tracking_parameter, value)
                    except Exception:
                        self.logger.exception("VTS mouth injection failed")
            finally:
                try:
                    await self._inject_parameter(self.mouth_tracking_parameter, 0.0)
                except Exception:
                    self.logger.exception("VTS mouth reset failed")

        mouth_task = asyncio.create_task(mouth_worker())

        def enqueue_mouth(value: float) -> None:
            if mouth_queue.full():
                try:
                    mouth_queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                mouth_queue.put_nowait(value)
            except asyncio.QueueFull:
                pass

        async def fast_lipsync_chunks():
            previous = 0.0
            try:
                async for chunk in chunks:
                    bytes_per_frame = max(2, int(chunk.sample_rate / 30) * 2)
                    for offset in range(0, len(chunk.pcm16), bytes_per_frame):
                        pcm_frame = chunk.pcm16[offset:offset + bytes_per_frame]
                        if offset == 0 and action_dispatcher is not None:
                            markers = tuple(getattr(chunk, "markers", ()))
                            if markers:
                                action_dispatcher.submit_many(markers)
                        data = np.frombuffer(pcm_frame, dtype=np.int16).astype(np.float32) / 32768.0
                        rms = float(np.sqrt(np.mean(data * data))) if len(data) else 0.0
                        target = min(1.0, max(0.0, (rms - self.mouth_envelope_threshold) * self.mouth_envelope_gain))
                        previous += (target - previous) * (0.55 if target > previous else 0.25)
                        enqueue_mouth(previous)
                        frame_markers = getattr(chunk, "markers", ()) if offset == 0 else ()
                        yield type(chunk)(pcm_frame, chunk.sample_rate, frame_markers)
            finally:
                close = getattr(chunks, "aclose", None)
                if callable(close):
                    await close()

        try:
            await audio_player.play_stream(
                fast_lipsync_chunks(),
                stop_event=stop_event,
            )
        finally:
            enqueue_mouth(0.0)
            if not mouth_task.done():
                await mouth_queue.put(None)
            await mouth_task
        return

    async def _inject_audio_envelope(self, audio_path: Path) -> None:
        try:
            import numpy as np
            import soundfile as sf
        except ImportError as exc:
            raise RuntimeError("内部嘴型同步需要 numpy 和 soundfile") from exc
        data, sample_rate = sf.read(str(audio_path), dtype="float32", always_2d=False)
        if getattr(data, "ndim", 1) > 1:
            data = data.mean(axis=1)
        frame_size = max(1, int(sample_rate / 30))
        previous = 0.0
        for start in range(0, len(data), frame_size):
            frame = data[start:start + frame_size]
            rms = float(np.sqrt(np.mean(frame * frame))) if len(frame) else 0.0
            target = min(1.0, max(0.0, (rms - self.mouth_envelope_threshold) * self.mouth_envelope_gain))
            # Smooth attack/release so the mouth does not jitter on consonants.
            previous += (target - previous) * (0.55 if target > previous else 0.25)
            await self._inject_parameter(self.mouth_tracking_parameter, previous)
            await asyncio.sleep(frame_size / sample_rate)

    async def _inject_parameter(self, parameter_id: str, value: float) -> None:
        async with self._parameter_request_lock:
            await self._vts.request({
                "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
                "requestID": "ai-vtuber-lipsync", "messageType": "InjectParameterDataRequest",
                "data": {
                    "faceFound": True, "mode": "set",
                    "parameterValues": [{"id": parameter_id, "value": float(value), "weight": 1.0}],
                },
            })

    async def _inject_motion_frame(self, values: dict[str, float]) -> None:
        """Inject one blended motion frame.

        Idle motion uses small weights to leave room for tracking/physics;
        explicit gesture parameters are passed with ``gesture_weight`` so an
        authored curve keeps its declared normalized amplitude.
        """
        if not self._vts:
            return
        async with self._parameter_request_lock:
            await self._vts.request({
                "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
                "requestID": "ai-vtuber-natural-motion",
                "messageType": "InjectParameterDataRequest",
                "data": {
                    "faceFound": True, "mode": "set",
                    "parameterValues": [
                        {"id": parameter_id, "value": float(value), "weight": weight}
                        for parameter_id, (value, weight) in values.items()
                    ],
                },
            })

    def _gesture_offsets(self, now: float) -> dict[str, float]:
        """Sample active curves and return their additive parameter offsets."""
        offsets: dict[str, float] = {}
        for channel, active in tuple(self._active_gestures.items()):
            curve = active["curve"]
            duration = max(0.01, float(curve.get("duration_seconds", 0.01)))
            elapsed = now - float(active["started"])
            if elapsed >= duration:
                self._active_gestures.pop(channel, None)
                continue
            frames = curve.get("keyframes", ())
            if not isinstance(frames, list) or len(frames) < 2:
                self._active_gestures.pop(channel, None)
                continue
            left, right = frames[0], frames[-1]
            for before, after in zip(frames, frames[1:]):
                if float(before[0]) <= elapsed <= float(after[0]):
                    left, right = before, after
                    break
            left_time, right_time = float(left[0]), float(right[0])
            ratio = 0.0 if right_time <= left_time else (elapsed - left_time) / (right_time - left_time)
            easing = str(curve.get("easing", "linear"))
            if easing == "smoothstep":
                ratio = ratio * ratio * (3.0 - 2.0 * ratio)
            elif easing == "ease_in":
                ratio = ratio * ratio
            elif easing == "ease_out":
                ratio = 1.0 - (1.0 - ratio) * (1.0 - ratio)
            authored_scale = max(0.0, min(2.0, float(curve.get("scale", 1.0))))
            trigger_scale = max(0.1, min(2.0, float(active.get("scale", 1.0))))
            scale = authored_scale * trigger_scale
            input_min = max(-1.0, min(1.0, float(curve.get("input_min", -1.0))))
            input_max = max(-1.0, min(1.0, float(curve.get("input_max", 1.0))))
            left_values, right_values = dict(left[1]), dict(right[1])
            for parameter in set(left_values) | set(right_values):
                start = float(left_values.get(parameter, 0.0))
                end = float(right_values.get(parameter, 0.0))
                value = (start + (end - start) * ratio) * scale
                value = max(input_min, min(input_max, value))
                offsets[parameter] = offsets.get(parameter, 0.0) + value
        return offsets

    @staticmethod
    def _clamp_motion_value(parameter: str, value: float) -> float:
        if parameter == "breath":
            return max(0.0, min(1.0, value))
        if parameter in {"eye_left", "eye_right", "smile"}:
            return max(0.0, min(1.0, value))
        # AI head/body/forward inputs are normalized VTS controls.
        return max(-1.0, min(1.0, value))

    async def _natural_motion_loop(self) -> None:
        """Keep subtle head/body/breath movement running continuously."""
        import math

        started = time.monotonic()
        try:
            while True:
                elapsed = time.monotonic() - started
                # Incommensurate frequencies avoid a visibly repeating loop.
                a, p, w = self.natural_motion_amplitudes, self.natural_motion_parameters, self.natural_motion_weights
                head_x = a["head_x"] * math.sin(elapsed * 1.07)
                head_y = a["head_y"] * math.sin(elapsed * 0.83 + 1.2)
                head_z = a["head_z"] * math.sin(elapsed * 0.61 + 0.4)
                body_x = a["body_x"] * math.sin(elapsed * 0.47 + 2.0)
                body_y = a["body_y"] * math.sin(elapsed * 0.39)
                body_z = a["body_z"] * math.sin(elapsed * 0.53 + 0.8)
                forward = a["forward"] * math.sin(elapsed * 0.31 + 1.7)
                # Blink both eyes together at irregular-looking intervals;
                # the model uses tracking inputs rather than expression hotkeys.
                blink_phase = elapsed % 4.7
                eye_open = 0.04 if blink_phase < 0.14 or 2.35 < blink_phase < 2.47 else 1.0
                smile = self.natural_motion_smile_value + self.natural_motion_smile_amplitude * math.sin(elapsed * 0.21 + 0.8)
                offsets = self._gesture_offsets(time.monotonic())
                gesture_parameters = set(offsets)
                motion = {
                    "head_x": head_x, "head_y": head_y, "head_z": head_z,
                    "body_x": body_x, "body_y": body_y, "body_z": body_z,
                    "breath": 0.50 + a["breath"] * math.sin(elapsed * 0.72),
                    "forward": forward, "eye_left": eye_open, "eye_right": eye_open,
                    "smile": smile,
                }
                # Keep idle motion and authored gestures as separate layers.
                # While a gesture owns a parameter, send the curve value alone;
                # adding it to the idle sinusoid was the source of values such
                # as 0.70 + 0.38 = 1.08.  Once the curve expires, the parameter
                # naturally falls back to the idle value on the next frame.
                for parameter, offset in offsets.items():
                    if parameter in motion:
                        motion[parameter] = offset
                motion = {
                    parameter: self._clamp_motion_value(parameter, value)
                    for parameter, value in motion.items()
                }
                try:
                    await self._inject_motion_frame({
                        p["head_x"]: (motion["head_x"], self.gesture_weight if "head_x" in gesture_parameters else w["head"]),
                        p["head_y"]: (motion["head_y"], self.gesture_weight if "head_y" in gesture_parameters else w["head"]),
                        p["head_z"]: (motion["head_z"], self.gesture_weight if "head_z" in gesture_parameters else w["head"]),
                        p["body_x"]: (motion["body_x"], self.gesture_weight if "body_x" in gesture_parameters else w["body"]),
                        p["body_y"]: (motion["body_y"], self.gesture_weight if "body_y" in gesture_parameters else w["body"]),
                        p["body_z"]: (motion["body_z"], self.gesture_weight if "body_z" in gesture_parameters else w["body"]),
                        p["breath"]: (motion["breath"], self.gesture_weight if "breath" in gesture_parameters else w["breath"]),
                        p["forward"]: (motion["forward"], self.gesture_weight if "forward" in gesture_parameters else w["body"]),
                        p["eye_left"]: (motion["eye_left"], 1.0),
                        p["eye_right"]: (motion["eye_right"], 1.0),
                        p["smile"]: (motion["smile"], 0.85),
                    })
                except Exception as exc:
                    # A model can omit one of the optional standard parameters.
                    # Keep audio/lipsync alive and retry on the next frame.
                    self.logger.debug("VTS natural motion frame skipped: %s", exc)
                await asyncio.sleep(1 / max(1.0, self.natural_motion_rate_hz))
        except asyncio.CancelledError:
            raise

    async def suspend_natural_motion(self) -> None:
        """Stop Nyx motion writes and release their VTS weights to Motion Deck."""
        if self._natural_motion_task:
            self._natural_motion_task.cancel()
            try:
                await self._natural_motion_task
            except asyncio.CancelledError:
                pass
            self._natural_motion_task = None
        self._active_gestures.clear()
        if not self._vts:
            return
        parameters = set(self.natural_tracking_parameters)
        parameters.update(
            self.natural_motion_parameters[key]
            for key in ("eye_left", "eye_right", "smile")
        )
        async with self._parameter_request_lock:
            await self._vts.request({
                "apiName": "VTubeStudioPublicAPI",
                "apiVersion": "1.0",
                "requestID": "nyx-yield-motion-deck",
                "messageType": "InjectParameterDataRequest",
                "data": {
                    "faceFound": True,
                    "mode": "set",
                    "parameterValues": [
                        {"id": parameter, "value": 0.0, "weight": 0.0}
                        for parameter in sorted(parameters)
                    ],
                },
            })
        self.logger.info(
            "VTS natural motion suspended; yielded parameters to Motion Deck=%s",
            sorted(parameters),
        )

    async def close(self) -> None:
        if self._natural_motion_task:
            self._natural_motion_task.cancel()
            try:
                await self._natural_motion_task
            except asyncio.CancelledError:
                pass
            self._natural_motion_task = None
        if self._vts and getattr(self._vts, "websocket", None):
            await self._vts.close()
            self._vts = None
