# AI 桌宠狼人杀 · MindSpore / CUDA 双轨多模态交互系统

六人狼人杀圆桌支持 1–3 位真人同机游玩。开局从九位 AI 角色中抽出独立主持人，再抽出补满六席的 AI 玩家。DeepSeek API 负责玩家发言与决策，本地规则引擎负责主持指令与结算，MindSpore 和 CUDA 驱动桌宠反应。

---

## 核心亮点与展示路径

| 模块 | 功能与人机交互亮点 |
| --- | --- |
| **桌宠讲规则** | 五幕动画与语音依次讲解阵营、身份、夜晚行动、白天发言和投票。支持问玩法和试听角色声线。 |
| **主持与私有行动** | 抽签选出的主持人不占玩家席位。开局发身份牌，夜间按职业唤醒，天亮公布抽出的发言顺序并逐位点名，真人行动随引导弹窗。 |
| **3. 绝对记忆隔离与双向表情反应** | 严格区分 **公共黑板（全场共享）** 与 **私有记忆库（单席位隔离）**：每名 AI 仅读取公共黑板 + 自身身份/查验/药水/私有内心独白笔记，绝不串台；同时能实时捕捉并回应**人类玩家与其他 AI 玩家**的话语、表情与语气线索。右侧内置「🔒 记忆隔离透视」，终局一键解密复盘。 |
| **4. 九大热门 AI 拟人角色** | 全部由同一个 DeepSeek API 扮演，融合中文互联网热门人设与 8 态透明 Q 版立绘：`DeepSeek 鲸鱼娘`、`ChatGPT 白龙娘`、`Gemini 星猫娘`、`Claude 橙书大小姐`、`Qwen 紫衣大小姐`、`GLM 青狐学姐`、`Kimi 月下司书`、`Grok 赛博酷妹`、`豆包 元气少女`，各自拥有专属性格卡、主题色与 Edge-TTS 角色音色。 |
| **5. MindSpore 与 CUDA 快轨** | 摄像头和麦克风特征用于六类意图识别。NVIDIA CUDA 计算距离，MindSpore 计算分类分数。 |
| **6. 隐私与安全设计** | API Key 存储在本地 `.env`（以及 PyCharm 本地运行配置 `.idea/workspace.xml`），均已加入 `.gitignore` 防止泄密；`config.local.json` 永不保存密钥。 |

---

## PyCharm 项目配置与快速启动

### 方式一：PyCharm 直接打开运行（推荐）
1. 在 PyCharm 中选择 **Open**，打开 `d:\Study\人机交互\deepseek_pet` 目录。
2. 解释器选择项目内置的 Python 3.12 虚拟环境：`.venv\Scripts\python.exe`（已预装 MindSpore / CUDA、PySide6、Vosk、Edge-TTS、OpenCV 等全部依赖）。
3. 顶部运行配置已预置 **`AI 桌宠狼人杀 (MindSpore / CUDA)`**（已绑定 `.env` 及环境变量），直接点击绿色 **Run ▶** 按钮即可启动！

### 方式二：双击或命令行启动
双击 [start.bat](start.bat)，或在 `deepseek_pet` 目录下运行：

```powershell
.\.venv\Scripts\python.exe main.py
```

如需纯离线演示（不请求 DeepSeek 对话 API）：

```powershell
.\.venv\Scripts\python.exe main.py --demo
```

---

## 安全配置 DeepSeek API Key

- 本地密钥保存在 `deepseek_pet/.env`（已被 `.gitignore` 忽略，切勿提交到公开仓库）：
  ```env
  DEEPSEEK_API_KEY=你的_deepseek_key
  DEEPSEEK_BASE_URL=https://api.deepseek.com
  DEEPSEEK_MODEL=deepseek-flash
  WHALE_PET_COMPUTE=cuda
  ```
- 也可复制 `.env.example` 为 `.env` 后修改，或在「⚙️ 连接与偏好」页面临时输入（仅驻留内存，不写入 `config.local.json`）。

### 设备和配音

「GPU 互动展台」可刷新设备并选用麦克风与摄像头。摄像头未成功打开时会在后台尝试 Windows 备用驱动，麦克风可以继续工作。麦克风支持设备原生 PCM 格式，识别入口会转成 16 kHz 单声道。

启动时预热九位角色试听、五幕讲解和待开局主持人的常用短句。动态发言先准备语音，字幕跟着播放器进入播放状态发布。在线配音准备超时会使用本机朗读。鲸鱼娘采用晓伊神经音色和轻量音高、语速调校，方向是派蒙式元气。[音色资料](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support)

---

## 验证与自动化测试

```powershell
# 运行全部单元与回归测试（含规则引擎、记忆隔离、9大AI抽签、主持人AI、规则导师、MindSpore / CUDA 与 UI 测试）
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 离屏渲染全部主要界面截图到 runtime/screenshots/
.\.venv\Scripts\python.exe main.py --smoke-test
```

---

## 目录结构

```text
deepseek_pet/
  main.py                            # 启动入口（PyCharm / CLI / --demo / --smoke-test）
  .env                               # 本地 API Key 配置（已 gitignore）
  .env.example                       # 环境变量模板
  .idea/                             # PyCharm 项目配置与运行方案
  whale_pet/
    config.py                        # 配置加载（自动读取环境变量 / .env，密钥不落盘 JSON）
    game/
      cast.py                        # 九大 AI 家族人设、声音、主题色、随机抽签 & 主持人 AI
      engine.py                      # 六人狼人杀规则引擎、随机发言序、公共黑板与私有记忆隔离
      host.py                        # DeepSeek 主持人 AI 控场播报（仅接收公开信息）
      agents.py                      # 独立玩家观察 Prompt 构建、角色扮演与合法性校验
      rule_guide.py                  # AI 桌宠规则讲解 5 站脚本与 DeepSeek 实时规则问答
    services/
      fast_track.py                  # MindSpore / CUDA 本地多模态感知与性格微反应矩阵
      intent_process.py              # 独立进程 MindSpore / CUDA 推理服务
      llm.py                         # DeepSeek OpenAI-Compatible 客户端
      audio.py / asr.py / voice_input.py / neural_tts.py / neural_turn.py
    ui/
      main_window.py                 # 升级版星夜深海主题主控台与 GPU/API 状态栏
      game_panel.py                  # 狼人杀圆桌舞台、9AI抽签池、主持人横幅、发言顺序条、记忆隔离透视
      rule_guide_dialog.py           # 鲸鱼娘交互式规则课堂与问答面板
      reaction_stage.py              # MindSpore / CUDA 互动展台与六宠同台微反应矩阵
      pet_window.py                  # 透明悬浮桌宠（支持 9 位 AI + 主持人立绘与右键菜单）
      settings_panel.py              # 连接设置与本地 GPU 状态面板
  assets/cast/                       # 九大 AI + 主持人各 8 态透明 RGBA Q 版立绘
  tests/                             # 完整单元与 UI 回归测试集
```
