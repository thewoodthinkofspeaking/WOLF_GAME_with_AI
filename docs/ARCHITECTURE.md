# 架构与扩展位置

更新日期：2026-10-16。对应 0.3.0，包含连续语音对话的内存识别与轮转控制。

本项目是本地 Python 桌面应用。Qt 主线程负责界面与设备控制，阻塞的模型调用、文件语音识别和在线声音合成通过 `workers.Job` 放入 `QThreadPool`；连续语音识别使用独立后台线程消费有界 PCM 队列。规则引擎不依赖 Qt 或云端服务。

## 数据流

```mermaid
flowchart LR
  T[文本输入] --> C[conversation.respond]
  I[选图或主动拍照] --> C
  M[麦克风录音] --> A[Vosk 本地识别]
  A --> E[可编辑文字 / 用户确认]
  E --> C
  X[主动开启连续对话] --> Y[ContinuousListener 内存 PCM / RMS 判停 / 增量 Vosk]
  Y -->|停顿后识别文字| W[VoiceChatController 轮转]
  W -->|自动提交文字| C
  P[可替换感知插件] --> C
  C --> L[LLMClient / 配置的 API]
  L --> R[Reply: text + emotion]
  R --> U[气泡与状态图片]
  R --> S[Speaker 朗读调度]
  S -->|edge| N[NeuralTTS 后台联网合成]
  N --> F[缓存 MP3 / 本地扬声器播放]
  S -->|system 或在线失败| D[本机系统备用朗读]
  F -->|播放完成| W
  D -->|朗读完成| W
  W -->|模型及朗读时停麦 / 完成后冷却650ms| Y
  G[GameEngine 单玩家观察] --> B[agents AI 决策]
  B --> L
  B --> V[规则校验与 submit]
```

摄像头不常驻运行；输入图片只在用户点击发送后编码到请求中。麦克风音频留在本地 Vosk 识别，手动模式提交用户确认后的文字，主动开启的连续模式在停顿后自动提交文字。Edge 配音是另一条联网链路，会把待朗读文字发送给微软；本机模式则使用已安装的系统声音。普通陪伴聊天与游戏请求不共享对话历史。对话演示模式不会关闭在线配音，需要全程离线时同时选择本机系统声。

## 模块契约

| 路径 | 职责与接口 |
| --- | --- |
| `main.py` | 创建 QApplication、加载 Settings、打开窗口；`--demo` 强制演示；`--smoke-test` 导出界面截图后退出 |
| `whale_pet/config.py` | `Settings.load()` 读取非敏感本地配置与 `DEEPSEEK_API_KEY`；`save()` 排除 Key；`is_demo` 在演示开启或无 Key 时为真 |
| `whale_pet/workers.py` | `Job(fn)` 执行同步函数，发出 `result(object)`、`error(str)`、`finished()`；UI 通过队列连接接收 |
| `whale_pet/ui/main_window.py` | 协调聊天、附件、录音、朗读与标签页，保持内存中的最近 24 条历史；用递增 epoch 忽略已清空对话的过期结果 |
| `whale_pet/ui/pet_window.py` | `SpriteStore.pixmap(state)` 读取角色映射；`PetWindow.react(state, text)` 切换图片和气泡，独立处理拖动与桌面菜单 |
| `whale_pet/ui/camera_dialog.py` | `CameraDialog.captured(str)` 返回已保存照片路径；窗口关闭、取消或出错时停止摄像头 |
| `whale_pet/ui/settings_panel.py` | 原地修改共享 Settings，成功写入后发出 `saved()`，主窗口据此重配语音和尺寸 |
| `whale_pet/services/llm.py` | `LLMClient.chat(messages, model=None, json_mode=False) -> str`；统一 HTTP、超时、图像模型选择与可读错误；支持测试用 MockTransport |
| `whale_pet/services/conversation.py` | `respond(settings, history, text, image=None, perception=None) -> Reply`；解析文本和合法状态，产生可保存到内存的简化用户消息 |
| `whale_pet/services/audio.py` | `Recorder` 管理本地录音；`Speaker` 统一在线合成、本地播放及系统声音回退，`active / speaking(bool)` 覆盖合成至播放完成的全程 |
| `whale_pet/services/neural_tts.py` | 不可变 `VoiceOptions`；`NeuralTTS.synthesize(text, output_dir, cancelled=None) -> Path` 同步后台合成，返回缓存 MP3；失败／取消抛清理过的 `TTSUnavailable / TTSCancelled` |
| `whale_pet/services/asr.py` | `VoskRecognizer(model_path).transcribe(wav_path) -> str`；模型首次使用才加载，要求 16 kHz／单声道／16 位 PCM WAV |
| `whale_pet/services/vad.py` | `SpeechActivityDetector.feed(pcm) -> bool`；以 20 毫秒帧的 PCM16 RMS 判断有效声音与句后静音，不做语义判断 |
| `whale_pet/services/voice_input.py` | `ContinuousListener.start(model_path, ...) / stop()`；主线程控制麦克风，后台增量 Vosk 识别内存 PCM，通过 `ready / partial / utterance / error` 通知主线程 |
| `whale_pet/ui/voice_chat.py` | `VoiceChatController` 管理主动开启、识别提交、模型等待、朗读等待和冷却；用 generation 防止关闭后的旧回复重新启动声音或收音 |
| `whale_pet/services/perception.py` | `PerceptionPlugin.analyze(image_path: Path) -> list[PerceptionEvent]`；默认 Noop 返回空列表 |
| `whale_pet/game/engine.py` | 唯一游戏真相、阶段推进、玩家观察、合法动作和胜负；不执行 HTTP |
| `whale_pet/game/agents.py` | 从某席位观察构造模型消息，解码、校验或显式回退本地策略；返回动作，不直接提交 |
| `whale_pet/ui/game_panel.py` | 固定 1 号真人的六席位界面，后台生成动作后校验提交，按语音播放状态推进白天发言；重开后忽略旧任务结果 |

## 替换形象与增加动画

修改 `assets/character.json` 的 `states`，值是相对于 `assets/` 的图片路径：

```json
{
  "states": {
    "idle": "states/idle.png",
    "listening": "states/listening.png",
    "thinking": "states/thinking.png",
    "speaking": "states/speaking.png",
    "happy": "states/happy.png",
    "sad": "states/sad.png",
    "surprised": "states/listening.png"
  }
}
```

`surprised` 当前复用倾听图，没有独立的第七张素材。找不到状态图片时 `SpriteStore` 回退到 `idle.png`。素材应是完整角色、透明背景、比例一致的 PNG。生成记录在 `assets/prompts.json`，参考归档与权利说明在 `assets/reference/SOURCE.md`。

当前是单图状态切换与整体轻微浮动。增加逐帧动画时，可在 `SpriteStore` 增加帧列表／fps 缓存，并在 `PetWindow._tick()` 中切换帧；接入真实口型则还需音频时序或音素信号。`Speaker.speaking(True)` 包含合成等待，因此当前 `speaking` 图片也可能在声音尚未播放时显示，不是口型同步。

## 表情与手势插件

插件返回的每个 `PerceptionEvent` 具有 `kind / label / confidence / source`。可以在 `services/` 新增 MediaPipe 适配器，再把 `MainWindow.perception = NoopPerceptionPlugin()` 换成真实实现。`conversation.respond()` 在存在图片时调用 `analyze()`，将结果以“本地感知插件的观察信号（可能有误）”加入本轮文本。

```python
from pathlib import Path
from whale_pet.services.perception import PerceptionEvent

class ExampleGesturePlugin:
    def analyze(self, image_path: Path) -> list[PerceptionEvent]:
        # 在这里接入真实识别器；示例不虚构任何识别结果。
        return []
```

目前没有持续视频流推理、表情分类、手势识别或“测谎”能力。未来先返回“检测到举手／嘴角上扬”等可观察线索，由用户纠正，不把置信度等同于真实心理状态。插件异常会按当前后台任务错误路径显示；接入新的 SDK 时应在适配器内处理可恢复错误。

## 替换模型、ASR 和语音

模型服务集中于 `services/llm.py`。当前发送 Chat Completions 文本／`image_url` 内容，JSON 模式请求 `response_format=json_object`；只有 DeepSeek 官方域名附加关闭 thinking 的参数。图片按 EXIF 方向旋转、最长边缩至 1536 像素，转为不含原元数据的 JPEG；内存历史不保留 base64。`parse_reply()` 容忍普通文本，未知表情回退 `idle`。HTTP 错误只返回简短可读信息，不回显 Key 或服务商原始响应。

聊天推荐保留 `Reply(text, emotion, user_message)`，更换服务商时只调整适配层。默认 API 是远端服务，本项目不要求本机加载大语言模型，也不自带账户额度。

ASR 可替换 `VoskRecognizer.transcribe()`，保持返回可编辑文字与抛出 `ASRError` 的契约。录音模块仍应显式由用户开始／停止；更换合成输出不需要修改 ASR。

连续语音另用 `ContinuousListener`，不经手动录音的 WAV 文件接口。后台线程先准备并缓存本地 Vosk 模型，再由 Qt 主线程开启 16 kHz／单声道／PCM16 麦克风；数据通过有界队列交给后台，判停后将识别文字自动发送。原始 PCM 和识别中的文本只驻内存，不保存录音文件。停止时同步关闭收音、清空队列并设置取消事件，结果经带代数的 Qt 信号代理返回主线程，旧会话结果丢弃，不在 GUI 等待模型加载线程。

`SpeechActivityDetector` 每 20 毫秒计算 RMS，默认门槛 450；候选声音累计达到至少 180 毫秒后确认开始，允许短于 300 毫秒的低能量间隙，过滤部分短噪声。确认后，默认句尾静音 1100 毫秒或已触发单句达到 30 秒即结束。它不识别是谁在说话，不保证过滤外部声音，也不判断语义句末。

`VoiceChatController` 的状态为 `off / starting / listening / thinking / speaking / cooldown`。开启后先收一句话，提交前关麦；模型生成和 `Speaker.active` 为真期间保持关麦，完成后冷却 650 毫秒才重开。界面调用 `_submit_chat(text, from_voice=True)` 仅发送识别文字，保留输入草稿和图片附件。结束、离开聊天页、打开游戏、清空聊天、保存设置和退出会停止连续模式；仅结束连续模式时，已发送的模型结果仍可显示文字，但旧 generation 不再播报或开启收音。当前没有唤醒词、播放中抢话或回声消除。

在线合成集中在 `services/neural_tts.py`。默认 Edge 声音是 `zh-CN-XiaoyiNeural`，语速 `+10%`、音高 `+28Hz`、合成音量 `+0%`、超时 20 秒；无需额外语音 Key。`Speaker` 在后台 `Job` 调用同步 `synthesize()`，成功后回主线程创建 `QMediaPlayer / QAudioOutput` 播放。在线合成或播放失败则使用 `QTextToSpeech` 本机备用声音；`voice_name` 仅负责本机声音选择。

未来优先替换 `NeuralTTS`／provider，保持同步返回音频路径的边界及取消、失败异常。`Speaker` 保留 `say / stop / configure / voices / active` 和 `speaking(bool)`、`error(str)`；`voices()` 仍枚举本机声音。游戏依赖 `active` 等待，必须从开始合成到播放结束／回退结束全程保持忙碌。每次朗读有独立的播放器／本机引擎，取消事件与 generation 双重丢弃旧任务和旧设备回调；设备操作都在主线程。当前未实现参考音频克隆或可指令化情感合成，预设与来源见 [VOICE.md](D:/Study/人机交互/deepseek_pet/docs/VOICE.md)。

## 狼人杀扩展

详细规则与方法见 [WEREWOLF.md](WEREWOLF.md)。核心边界是：`observe(seat)` 只给该席位可见信息，AI 返回 `action / target / say / emotion`，`validate_action()` 与 `submit()` 决定是否接受。模型不能改写身份、技能结算、投票与胜负。

增加新角色应从 `game/engine.py` 的阶段、观察和合法目标开始，再更新 `agents.py` 的动作枚举与 `ui/game_panel.py` 的按钮。底层 `human_seats` 支持多名真人，但当前 GUI 固定 `(1,)`。未来多人需要各自的私有页面／会话，服务器端持有引擎，只把对应观察发给对应玩家，不能把完整身份表广播。

连续语音只进入普通聊天；“开一局狼人杀”等现有固定语音指令可经识别文字打开游戏，同时停止连续监听。游戏保留手动录音转发言草稿、由用户确认提交的方式。`GamePanel.set_input_paused(bool)` 暂停游戏行动，退役尚未提交的 AI 决策与朗读等待，但保留规则局面；主窗口另外保存并恢复自动推进选项。这样输入模式占用声音设备时，旧 AI 结果不会突然提交或发声。

## 配置与文件生命周期

- `config.local.json` 保存非敏感设置；Key 只来自指定环境变量或设置页的本次输入。
- 聊天历史在内存中；清空对话或退出后移除，不自动写文件。
- `runtime/recording.wav` 是本地识别临时文件，识别成功或失败后由主窗口移除；程序异常退出时可能留有临时文件。
- 上一条只用于手动录音；连续监听的 PCM、分句缓冲和增量识别状态仅驻内存，不创建 WAV。识别后的完整文字仍会进入内存聊天历史；在 API 模式下还会自动发送给配置的对话服务。
- `runtime/camera.jpg` 是最后一次主动拍照，下一张会覆盖，未自动删除；选择图片不会改动源文件。
- `tts_backend / tts_voice / tts_rate / tts_pitch / tts_volume / tts_timeout` 保存于非敏感配置；设置页可选择配音方式、声线、语速、音高、超时，并保存后试听。`tts_volume` 默认 `+0%`，目前只由配置修改。
- `voice_silence_ms / voice_energy_threshold / voice_max_utterance_s` 保存于同一配置；默认 `1100 / 450 / 30.0`，范围分别为 `500～3000` 毫秒、`100～3000` RMS、`5～60` 秒。保存设置后停止当前连续模式，再次手动开启时生效。
- `runtime/tts_cache/<SHA-256>.mp3` 缓存同一声音参数与文本的合成结果；临时 `.part` 文件完成后原子提交，失败／取消清理临时文件。文件名不含原文，音频仍可还原回应内容；目前没有自动过期清理。
- `runtime/voice_samples/` 保存 `scripts/preview_voice.py` 生成的三套预设试听样本；样本生成需联网，是否成功以输出文件与实际播放为准。
- 退出、停止本局或重开会使过期后台结果失效；已经发出的 HTTP 可能继续到响应或超时，因此取消界面操作不代表服务商一定未处理请求。

单元测试位于 `tests/`，主要覆盖规则与服务适配。修改异步流程后还应运行 `python main.py --smoke-test` 并在真实设备上确认语音／摄像头行为；离屏截图不能证明设备链路已完成实测。
