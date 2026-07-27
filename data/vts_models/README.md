# VTS 私有配置目录

此目录在本机保存每个 Live2D 角色的私有配置。除本说明外，Git 默认忽略此目录中的
JSON、动作注册表、表情、热键、人设正文和模型资产。

本机 `.env` 示例：

```dotenv
VTS_EXECUTABLE=path/to/VTube Studio.exe
VTS_MODEL_DIR=path/to/StreamingAssets/Live2DModels/YourModel
VTS_MODEL_HINT=YourModelInternalName
VTS_MODEL_SETTINGS_DIR=data/vts_models
```

`run_interactive_live.py` 根据 `VTS_MODEL_DIR` 的目录名加载同名 JSON。不同角色应使用
不同 JSON、动作目录和 SQLite 文件。

可先复制 [`examples/vts/`](../../examples/vts/) 下通过自动测试的合成配置。最小结构示意
如下（不要把真实名称和热键复制到公开模板）：

```json
{
  "model_name": "YourModel",
  "memory_db": "data/memory_your_model.sqlite3",
  "character_prompt": "<private character prompt>",
  "hotkeys": {
    "example_action": "<private VTS hotkey name>"
  },
  "action_registry": {
    "atoms_file": "actions/YourModel/atoms.json",
    "macros_file": "actions/YourModel/macros.json"
  }
}
```

GitHub 仓库只保存加载、解析和校验这些文件的通用代码，不保存角色资产本身。迁移到新
机器时，请通过加密备份单独复制此目录和实际 Live2D 模型。
