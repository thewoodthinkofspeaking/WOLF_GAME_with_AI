# AI 桌宠狼人杀（WOLF GAME with AI）

基于 **DeepSeek + MindSpore / CUDA + PySide6** 的多模态 AI 桌宠狼人杀系统。支持 1–3 位真人同机游玩，开局从 9 位 AI 拟人角色中随机抽取 1 名独立主持人与 AI 玩家补满 6 席，提供语音主持、动画规则讲解、记忆隔离推理与悬浮多 AI 圆桌交互。

## 核心特性

- **动画规则课堂**：鲸鱼娘桌宠通过五幕动画与语音讲解阵营、身份、夜晚行动、白天发言与投票，支持实时问答与角色声线试听。
- **独立主持人与完整对局流程**：抽签选出的主持人不占玩家席位，自动完成发身份牌、夜间唤醒、随机抽取发言顺序、逐位点名与真人弹窗引导。
- **九大 AI 角色与多声线同步**：由 DeepSeek 扮演 `DeepSeek / ChatGPT / Gemini / Claude / Qwen / GLM / Kimi / Grok / 豆包`，配备 8 态透明 Q 版立绘与角色神经语音，支持启动预热与音字同步。
- **严格记忆隔离**：区分全场共享的公共黑板与单席位私有记忆库，AI 仅能基于公开信息与自身身份/行动记录推理，并对玩家及同伴的发言与神态做出反应；终局可一键复盘。
- **多模态感知与悬浮圆桌**：支持摄像头与麦克风实时输入（含 Windows 驱动回退与 16 kHz 重采样），结合 MindSpore / CUDA 本地快轨驱动桌宠微反应与悬浮圆桌同台展示。

## 快速开始

### 1. 环境准备

使用 Python 3.12 创建虚拟环境并安装依赖（或直接运行 `install.bat`）：

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. 配置 API Key

复制 `.env.example` 为 `.env` 并填入你的 DeepSeek Key（`.env` 已加入 `.gitignore`，不会提交到仓库）：

```env
DEEPSEEK_API_KEY=your_deepseek_api_key
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-flash
WHALE_PET_COMPUTE=cuda
```

> 也可在软件内「连接与偏好」页面临时填入密钥（仅驻留内存，不写入 `config.local.json`）。

### 3. 启动运行

```powershell
# 正常启动（或双击 start.bat / 在 PyCharm 中直接运行 main.py）
.\.venv\Scripts\python.exe main.py

# 离线演示模式（不调用 DeepSeek API）
.\.venv\Scripts\python.exe main.py --demo
```

## 测试验证

```powershell
# 运行全部单元与回归测试
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 离屏渲染冒烟测试（截图输出到 runtime/screenshots/）
.\.venv\Scripts\python.exe main.py --smoke-test
```

## 目录结构

```text
├── main.py                  # 启动入口（GUI / --demo / --smoke-test）
├── whale_pet/
│   ├── config.py            # 环境变量与配置加载
│   ├── game/                # 6人狼人杀规则引擎、9大AI人设、主持人AI、规则脚本
│   ├── services/            # DeepSeek客户端、神经TTS/ASR、VAD/SmartTurn、MindSpore/CUDA快轨、设备管理
│   └── ui/                  # 主控台、圆桌舞台、身份/行动弹窗、动画课堂、GPU展台、悬浮桌宠
├── assets/                  # 桌宠状态图、9大AI+主持人8态立绘、CUDA核函数
├── scripts/                 # 模型下载、立绘处理与辅助脚本
├── tests/                   # 规则引擎、记忆隔离、语音与UI回归测试
└── docs/                    # 架构、双轨感知、语音、接口与狼人杀详细文档
```

## 延伸文档

- [系统架构](docs/ARCHITECTURE.md) · [双轨感知设计](docs/DUAL_TRACK.md) · [狼人杀规则与隔离](docs/WEREWOLF.md) · [语音系统](docs/VOICE.md) · [接口说明](docs/INTERFACES.md)
