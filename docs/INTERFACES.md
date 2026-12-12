# 鲸鱼娘桌宠当前接口文档

更新日期：2026-10-16。对应当前 `0.3.0` 代码，包含手动语音输入、连续语音轮转和神经合成声，作为后续修改的接口基线。

项目根目录：`D:\Study\人机交互\deepseek_pet`。下文“接口”指 Python 类、方法和 Qt 信号；当前应用没有对外提供 HTTP/WebSocket 服务端。模型调用通过 `LLMClient` 访问配置的外部 API。

## 1. 快速定位

| 修改目标 | 主要位置 | 核心接口 | 界面接入位置 |
| --- | --- | --- | --- |
| 图片理解、视觉模型请求 | [services/llm.py](D:/Study/人机交互/deepseek_pet/whale_pet/services/llm.py) | `image_part()`、`LLMClient.chat()` | `MainWindow.send_chat()` → `conversation.respond()` |
| 选图、拖图、摄像头拍照 | [ui/main_window.py](D:/Study/人机交互/deepseek_pet/whale_pet/ui/main_window.py)、[ui/camera_dialog.py](D:/Study/人机交互/deepseek_pet/whale_pet/ui/camera_dialog.py) | `attach_image()`、`CameraDialog.captured(str)` | 主窗口「图片」「拍一张」及拖放事件 |
| 后续表情、手势识别 | [services/perception.py](D:/Study/人机交互/deepseek_pet/whale_pet/services/perception.py) | `PerceptionPlugin.analyze()`、`PerceptionEvent` | `MainWindow.perception`，由 `respond()` 调用 |
| 麦克风录音 | [services/audio.py](D:/Study/人机交互/deepseek_pet/whale_pet/services/audio.py) | `Recorder` | `MainWindow.toggle_recording()` |
| 语音识别／听觉输入 | [services/asr.py](D:/Study/人机交互/deepseek_pet/whale_pet/services/asr.py) | `VoskRecognizer.transcribe()` | `MainWindow._transcribe()` |
| 连续语音的内存收音与识别 | [services/voice_input.py](D:/Study/人机交互/deepseek_pet/whale_pet/services/voice_input.py) | `ContinuousListener` | `MainWindow.listener`，由 `VoiceChatController` 管理 |
| 音量判定与停顿分句 | [services/vad.py](D:/Study/人机交互/deepseek_pet/whale_pet/services/vad.py) | `SpeechActivityDetector.feed()` | `ContinuousListener` 后台消费 PCM 时调用 |
| 连续对话的收听／回答轮转 | [ui/voice_chat.py](D:/Study/人机交互/deepseek_pet/whale_pet/ui/voice_chat.py) | `VoiceChatController` | `MainWindow.toggle_voice_chat()`、`_submit_chat(..., from_voice=True)` |
| 朗读／语音合成输出 | [services/audio.py](D:/Study/人机交互/deepseek_pet/whale_pet/services/audio.py) | `Speaker` | 聊天回复回调、`MainWindow._game_speech()` |
| 在线神经声音合成、MP3 缓存 | [services/neural_tts.py](D:/Study/人机交互/deepseek_pet/whale_pet/services/neural_tts.py) | `VoiceOptions`、`NeuralTTS.synthesize()` | `Speaker.say()` 在后台调用 |
| 狼人杀规则与信息隔离 | [game/engine.py](D:/Study/人机交互/deepseek_pet/whale_pet/game/engine.py) | `GameEngine` | [ui/game_panel.py](D:/Study/人机交互/deepseek_pet/whale_pet/ui/game_panel.py) |
| 狼人杀 AI 发言、选择与提示词 | [game/agents.py](D:/Study/人机交互/deepseek_pet/whale_pet/game/agents.py) | `get_next_ai_action()`、`build_messages()`、`SYSTEM_PROMPT` | `GamePanel._advance()` / `_ai_ready()` |
| 模型回复转换、聊天人设 | [services/conversation.py](D:/Study/人机交互/deepseek_pet/whale_pet/services/conversation.py)、[config.py](D:/Study/人机交互/deepseek_pet/whale_pet/config.py) | `respond()`、`Reply`、`Settings.system_prompt` | `MainWindow.send_chat()` |
| 桌宠状态图与动作显示 | [ui/pet_window.py](D:/Study/人机交互/deepseek_pet/whale_pet/ui/pet_window.py)、[character.json](D:/Study/人机交互/deepseek_pet/assets/character.json) | `PetWindow.react()`、`SpriteStore.pixmap()` | `MainWindow.react()`、`_speech_state()` |

### 总调用关系

```mermaid
flowchart TD
    A[选图或主动拍照] --> B[attach_image 附件预览]
    B --> C[用户发送]
    D[麦克风] --> E[Recorder 录音 WAV]
    E --> F[VoskRecognizer 转文字]
    F --> G[输入框草稿]
    G --> C
    W[用户主动开启连续对话] --> X[ContinuousListener 内存PCM与增量Vosk]
    X -->|停顿后完整文字| Y[VoiceChatController]
    Y -->|自动提交文字 不附图| I
    H[文本输入] --> C
    C --> I[conversation.respond]
    P[PerceptionPlugin 可选感知信号] --> I
    I -->|聊天请求| J[LLMClient 模型 API]
    J -->|聊天正文| I
    I --> K[Reply: text 与 emotion]
    K --> L[Speaker 朗读调度]
    L -->|edge| T[NeuralTTS 后台联网合成]
    T --> U[本地 MP3 播放]
    L -->|system 或在线失败| V[本机系统备用朗读]
    U -->|播放结束后冷却650ms| Y
    V -->|朗读结束后冷却650ms| Y
    Y -->|模型与朗读时停麦 完成后重启| X
    K --> M[PetWindow 状态与气泡]
    N[GameEngine 单玩家观察] --> O[agents AI 决策]
    O -->|游戏请求| J
    J -->|动作 JSON| O
    O --> Q[GameEngine 校验并提交]
    Q --> R[GamePanel 公开白天发言]
    R --> L
```

## 2. 视觉接口

### 2.1 图片来源与附件入口

主窗口类：`whale_pet.ui.main_window.MainWindow`。

| 方法／信号 | 输入与输出 | 当前作用 |
| --- | --- | --- |
| `pick_image()` | 文件选择框 → 本地路径 | 从电脑选择图片 |
| `attach_image(path)` | 路径字符串／`Path`；传 `None` 清除附件 | 验证可显示性、记录 `self.attachment`、更新预览；此时不请求模型 |
| `open_camera()` | 打开 `CameraDialog` | 主动开启拍照窗口 |
| `dropEvent(event)` | 本地文件拖放事件 | 使用第一个本地文件作为图片附件 |
| `CameraDialog.captured` | `Signal(str)`，已保存照片的绝对路径 | 连接至 `MainWindow.attach_image()` |

摄像头当前使用 `QCamera + QImageCapture`，只提供单张拍照。打开窗口时启动摄像头，拍照、取消、关闭或出错后停止。照片保存至 `runtime/camera.jpg`，下一次拍照覆盖；只有点击发送才进入模型请求。没有持续视频帧分析接口。

### 2.2 图片编码与模型请求

导入位置：

```python
from whale_pet.services.llm import image_part, LLMClient, LLMError
from whale_pet.services.conversation import respond, Reply
```

```text
image_part(path: Path) -> dict

LLMClient(config, *, transport=None)
LLMClient.chat(messages: list[dict], *, model: str | None = None,
               json_mode: bool = False) -> str

respond(settings, history: list[dict], text: str,
        image: Path | None = None, perception=None) -> Reply
```

上面的签名表示接口约定；`model`、`json_mode` 必须用关键词传参。`respond()` 和 `chat()` 都是同步方法，在界面中由后台任务调用。

`image_part()` 接受本地图片路径，校正 EXIF 方向，将宽高各缩至不超过 1536 像素，转为 JPEG，再返回：

```json
{
  "type": "image_url",
  "image_url": {"url": "data:image/jpeg;base64,<图片数据>"}
}
```

当前限制：原文件不超过 40 MiB、分辨率不超过 3000 万像素、编码后的 JPEG 不超过 5 MiB；透明部分转为白底，原图片文件不被修改。读取或编码失败抛出 `LLMError`。

含图片的消息采用 `content` 数组，图片块与文本块一起发送。未显式指定 `model=` 时，有图片使用 `Settings.vision_model`，普通文字使用 `Settings.model`。两者当前共享 `base_url` 与 `api_key`；要接不同视觉服务商，需要扩展配置及调用适配层。

正常聊天优先调用 `respond()`，它还负责人设、当前运行状态、感知插件和回复格式。返回的 `Reply` 字段为：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `text` | `str` | 给用户显示／朗读的回应 |
| `emotion` | `str` | `idle / happy / thinking / surprised / sad`；未知值回退 `idle` |
| `user_message` | `dict` | 可加入内存历史的简化用户消息，不保存图片 base64 |

### 2.3 表情与手势扩展接口

当前定义在 `whale_pet.services.perception`：

```python
@dataclass(frozen=True)
class PerceptionEvent:
    kind: str
    label: str
    confidence: float
    source: str

class PerceptionPlugin(Protocol):
    def analyze(self, image_path: Path) -> list[PerceptionEvent]: ...
```

`kind` 可用于区分 `gesture`、`expression` 等类别；`label` 是识别到的信号名称；`source` 表示识别器。`confidence` 建议使用 0–1，但当前代码不自动校验区间。

当前主窗口使用 `NoopPerceptionPlugin()`，其 `analyze()` 返回空列表，**尚未实现表情或手势识别**。仅在本轮附带图片时，`respond()` 才调用该接口，并把非空结果作为“可能有误的观察信号”加入当前请求。

后续接入步骤：

1. 新增识别器适配类，实现 `analyze(Path) -> list[PerceptionEvent]`。
2. 将 `MainWindow.__init__()` 中的 `self.perception = NoopPerceptionPlugin()` 替换为该实例。
3. 保留可观察信号及置信度，不将识别结果直接当作狼人身份或游戏真相。

目前这些信号只进入陪伴聊天，不会自动进入狼人杀 AI。若要在游戏中使用，需在玩家观察结构中明确它属于公开信息还是玩家私有信息。

## 3. 听觉接口：手动录音与连续语音

### 3.1 麦克风录音 `Recorder`

导入：`from whale_pet.services.audio import Recorder`。

| 成员 | 输入／输出 | 作用 |
| --- | --- | --- |
| `Recorder(parent=None)` | Qt 父对象可选 | 在界面主线程创建 |
| `start(path: Path)` | 目标 WAV 路径；无返回值 | 从系统默认麦克风开始录音 |
| `stop()` | 无返回值 | 停止并写入 WAV，成功后发出 `stopped` |
| `cancel()` | 无返回值 | 停止设备、丢弃当前缓存，不触发识别 |
| `active` | 只读 `bool` 属性 | 当前是否持有录音源 |
| `stopped` | `Signal(str)` | 成功保存的 WAV 路径 |
| `error` | `Signal(str)` | 可向用户显示的错误信息 |

当前录音格式固定为 **16 kHz、单声道、16 位有符号 PCM WAV**，最长约 30 秒。设备必须支持此格式；当前没有对其他采样率自动重采样。少于 6400 字节的录音会被拒绝；界面建议用户至少说半秒后再停止。

调用链：

```text
录音按钮／桌宠录音菜单
  → MainWindow.toggle_recording()
  → Recorder.start(ROOT / "runtime" / "recording.wav")
  → 再次点击或30秒到时 → Recorder.stop()
  → stopped(path) → MainWindow._transcribe(path)
```

### 3.2 语音识别 `VoskRecognizer`

导入：`from whale_pet.services.asr import VoskRecognizer, ASRError`。

```text
VoskRecognizer(model_path: Path | str)
VoskRecognizer.transcribe(wav_path: Path | str) -> str
```

输入必须是非空、16 kHz／单声道／16 位 PCM WAV。独立识别方法允许最长 120 秒；主界面录音仍限制为 30 秒。输出是识别文字，当前实现去除了 Vosk 结果中的空格；失败抛出 `ASRError`。

模型路径来自 `Settings.asr_path`，默认指向 `models/vosk-model-small-cn-0.22`。主窗口按模型路径缓存识别器实例；模型在首次识别时加载，内部用锁保护。

最小调用示例，应放在后台任务中运行：

```python
from whale_pet.config import ROOT, Settings
from whale_pet.services.asr import VoskRecognizer

settings = Settings.load()
recognizer = VoskRecognizer(settings.asr_path)
text = recognizer.transcribe(ROOT / "runtime" / "recording.wav")
```

### 3.3 识别结果如何进入聊天／游戏

`MainWindow._transcribe()` 使用后台 `Job` 识别；开始识别时记录当前标签页。成功后：

- 聊天页：填入 `MainWindow.input`，用户确认后发送。
- 狼人杀页：调用 `GamePanel.submit_speech_text(text)`，填入发言草稿，用户确认后提交。

上面的手动录音流程不会自动发送、自动投票或代替真人行动。录音、识别期间禁止重复录音入口，通过 `GamePanel.set_input_paused(True)` 暂停游戏行动并退役在途 AI 结果，避免其在录音时提交或发声。正常识别成功／失败后删除临时 WAV，解除输入暂停并恢复先前的自动推进设置。连续模式另见下文，会自动发送识别文字。

### 3.4 替换 ASR 时保留什么

在 `services/asr.py` 修改识别实现，或新增适配器并调整 `main_window.py` 的导入。保留以下约定即可减少界面改动：

- 构造函数接收模型路径；保留可读取的 `model_path: Path`，因为主窗口用它判断是否重建实例。
- `transcribe(path) -> str` 为同步调用，阻塞工作交给现有后台任务。
- 返回可编辑文字；可恢复错误使用 `ASRError`。
- 若改变录音格式，同时修改 `Recorder` 和 ASR 输入校验。

当前 ASR 在本地运行，音频不上传给 DeepSeek；手动模式下由用户确认后的文字进入模型，连续模式下则在停顿后自动提交文字。替换为云端 ASR 时，新增服务商配置和音频上传应集中在 ASR 适配器中。

### 3.5 连续收音与增量识别 `ContinuousListener`

导入：`from whale_pet.services.voice_input import ContinuousListener`。此接口与手动录音的 WAV 文件识别分开，用于一轮中的一句话；控制器在回答完成后再次调用 `start()`，形成连续对话。

| 成员 | 输入／输出 | 当前约定 |
| --- | --- | --- |
| `ContinuousListener(parent=None)` | Qt 父对象可选 | 在主线程创建；麦克风由主线程持有 |
| `start(model_path: Path, silence_ms=1100, energy_threshold=450, max_utterance_s=30.0)` | `bool` | 停止上一句，后台准备 Vosk，再开启默认麦克风；`True` 表示准备已启动，不表示已经开始采集 |
| `stop()` | 无返回值 | 同步关闭收音、清空 PCM 队列、设置取消事件并递增代数；不在 GUI 等待模型加载结束 |
| `active` | 只读 `bool` | 当前会话仍有效，包含准备模型阶段；不能据此推断麦克风已开启 |
| `ready` | `Signal()` | 当前麦克风已启动，可以提示用户说话 |
| `partial` | `Signal(str)` | 增量识别文字，仅作临时预览，不能据此提交模型请求 |
| `utterance` | `Signal(str)` | 停顿或时长上限结束后的一句完整文字；发出前已停止本轮采集；空字符串表示没有清晰文字，上层冷却重听，不发送模型请求 |
| `error` | `Signal(str)` | 模型、设备、积压或识别错误；发出前停止本轮 |

输入仍是系统默认麦克风的 16 kHz／单声道／PCM16。原始 PCM 只经过内存有界队列，不创建 WAV、不上传音频；模型本身仍从本地模型目录读取。后台维护增量 `KaldiRecognizer`，保留短前置缓冲以减少起始音节丢失，将 Vosk 已分段结果与最终结果拼接，当前最多输出 2000 字符。识别文字会去掉空格。

识别模型按模型目录在进程内缓存，并用锁保护首次加载；设备启动和 PCM 读取保持在 Qt 主线程，后台只处理模型与音频数据。后台 `_Signals` 带代数，通过 `QueuedConnection` 进入主线程代理，代理先校验当前会话再发出公开信号。停止、新一轮或退出后，旧结果不会进入当前连续对话。

队列满、麦克风断开、超过约 4 秒不再提供 PCM，或模型加载／识别执行失败时，会停止并报错。上层控制器随后关闭连续模式，需要用户检查后手动重新开启；不会在设备异常时无限重启监听。音量触发但没有清晰识别文字时发出 `utterance("")`，控制器仅冷却后重新收听，不报设备错误，也不调用对话 API。

### 3.6 音量与停顿检测 `SpeechActivityDetector`

导入：`from whale_pet.services.vad import SpeechActivityDetector`。

```text
SpeechActivityDetector(silence_ms=1100, energy_threshold=450,
                       max_utterance_s=30.0, min_speech_ms=180, frame_ms=20)
SpeechActivityDetector.feed(pcm: bytes) -> bool
```

`feed()` 接受任意大小的 16 kHz／单声道／小端 PCM16 数据块，内部按 20 毫秒帧计算 RMS；返回 `True` 表示有效的一句已结束，结束后继续调用仍为 `True`。RMS 是整数音频振幅的均方根，不是分贝、识别置信度或情绪分数。

默认 RMS ≥450 的候选帧累计达到 180 毫秒后确认开始，允许短于 300 毫秒的低能量间隙；未达门槛的短噪声不会直接提交。确认开始后，句尾连续低能量达 1100 毫秒，或这一句从候选阶段起累计达到 30 秒，即触发结束。计时依据音频样本量，不依据后台处理速度；无人说话的空闲等待不会单凭单句上限自动发送空消息。

设置层对外范围为静音 `500～3000` 毫秒、门槛 `100～3000` RMS、单句 `5～60` 秒。检测器作为独立服务允许更宽的数值范围，但帧长固定为 20 毫秒；无效参数抛 `ValueError`。当前没有语义句末检测、说话人识别或回声消除。

### 3.7 连续对话轮转 `VoiceChatController`

导入：`from whale_pet.ui.voice_chat import VoiceChatController`。

```text
VoiceChatController(listener, speaker, can_listen, parent=None)
start(model_path: Path, *, silence_ms=1100, energy_threshold=450,
      max_utterance_s=30.0)
stop()
request_started()
reply_finished()
```

`listener` 实现上一节的收音信号与方法，`speaker` 提供 `active` 和 `speaking(bool)`；`can_listen()` 是当前是否允许收听的无参判定函数。公开状态为 `enabled: bool`、`generation: int`、`state: str`，信号为 `changed(str)`、`partial(str)`、`utterance(str)`、`error(str)`。

状态按 `off → starting → listening → thinking → speaking → cooldown` 轮转。`utterance` 输出识别文字，所有者发起模型请求；`request_started()` 立即停止监听并进入等待。所有者在模型返回并调用 `Speaker.say()` 后调用 `reply_finished()`，此时若 `speaker.active=True` 就继续等，直到合成及播放／回退结束，再冷却 650 毫秒恢复收音。关闭语音输出或模型请求失败时，也会经冷却重新收听。

`stop()` 关闭监听、冷却计时并递增 generation，本身不停止 `Speaker`；主窗口的 `_stop_voice_chat()` 同时调用 `speaker.stop()`。保存／停止时保持这一封装，可防止声音继续播放。返回文字的模型回调核对控制器 generation，连续模式停止后，已发送请求仍可显示最终文字，但不能重新朗读或收听。清空聊天、切换模型连接或关闭应用还会使用聊天 epoch 丢弃旧结果。

界面入口是底部“连续对话／■ 结束对话”。只在普通聊天页允许监听；离开该页、打开狼人杀、清空对话、保存设置、手动录音或退出都会停止连续模式。`MainWindow._voice_utterance()` 调用 `_submit_chat(text, from_voice=True)`，仅提交本句文字，不覆盖草稿、不清除或附加待发送图片。“开一局狼人杀”等现有指令可打开游戏，随后关闭连续监听。

此功能是轮流收听和回答，不支持播放时抢话、唤醒词或长开麦克风的全双工对话。用户主动开启连续模式后，其完整识别文字会自动进入聊天请求，无逐句确认；游戏仍使用手动录音草稿和显式提交。

## 4. 朗读与合成声接口：`Speaker`

导入：`from whale_pet.services.audio import Speaker`。录音和朗读位于同一文件，但使用两个独立类；在线合成适配器独立位于 `services/neural_tts.py`。

| 成员 | 输入／输出 | 当前行为 |
| --- | --- | --- |
| `Speaker(settings, parent=None)` | 配置对象、Qt 父对象 | 初始化朗读调度与用于枚举本机声音的空闲 `QTextToSpeech` 实例 |
| `configure()` | 无返回值 | 停止当前任务，应用本机备用声音配置；下一次 `say()` 使用最新在线参数 |
| `voices()` | `list[tuple[str, str]]` | 返回已安装本机声音的 `(声音名称, locale)`，不是在线声音列表 |
| `say(text: str)` | `bool` | 停止旧任务，再按 `tts_backend` 请求在线合成或本机朗读 |
| `stop()` | 无返回值 | 取消在线合成、停止并释放当前播放器／系统朗读，忽略旧结果 |
| `active` | 只读 `bool` 属性 | 是否仍在合成、播放器启动、播放或本机回退过程中 |
| `speaking` | `Signal(bool)` | 朗读整体忙碌状态变化；`True` 可表示尚在等待合成 |
| `error` | `Signal(str)` | 可显示的合成／播放／本机朗读错误，也用于提示已切回备用声音 |

`say()` 返回 `True` 只表示朗读请求已被接受，**不代表扬声器已经播放成功或播放完成**；关闭语音或空文本时返回 `False`，本机模式下没有可用声音或立即启动失败也会返回 `False`。在线请求稍后仍可能失败；当前没有朗读队列，新回应会打断旧回应。

默认 `tts_backend="edge"`：从 Settings 构造 `VoiceOptions`，将同步合成放到后台 `Job`，成功后在 Qt 主线程用 `QMediaPlayer + QAudioOutput` 播放缓存 MP3。默认在线声音是 `zh-CN-XiaoyiNeural`，语速 `+10%`、音高 `+28Hz`、合成音量 `+0%`、合成超时 20 秒；播放器输出音量为 `0.85`。

`tts_backend="system"`，或在线合成／播放失败时，改用本机 `QTextToSpeech`。先匹配 `voice_name`，找不到则优先选择已安装的中文声音；本机语速为 `-0.05`，音量为 `0.85`，不使用在线语速／音高参数。没有可用本机声音时结束忙碌状态并报错。播放器与本机引擎各有约 5 秒的启动检查。

每次朗读使用独立播放器／本机引擎，避免旧对象的结束事件影响新请求。`stop()` 递增 generation 并设置取消事件；后台结果和设备回调都校验 generation，旧请求不能在稍后重新出声。语音开关仍来自 `Settings.voice_enabled`。

### 4.1 谁调用朗读

```text
陪伴聊天：send_chat() 的成功回调 → self.speaker.say(reply.text)
狼人杀：GamePanel.speech(text, seat) → MainWindow._game_speech() → Speaker.say(text)
状态图：Speaker.speaking(bool) → MainWindow._speech_state()
停止按钮／开始录音／退出：Speaker.stop()
```

在已创建的主窗口中使用：

```python
self.speaker.say("你好，我是鲸鱼娘。")
self.speaker.stop()
```

`Speaker`、`Recorder` 及 Qt 播放设备控制在主线程使用；只有网络合成在后台运行。独立使用 `Speaker` 也需要 `QApplication` 和事件循环。

### 4.2 在线合成适配器与缓存

导入：`from whale_pet.services.neural_tts import VoiceOptions, NeuralTTS, TTSUnavailable, TTSCancelled`。

```text
VoiceOptions(voice="zh-CN-XiaoyiNeural", rate="+10%", pitch="+28Hz",
             volume="+0%", timeout=20.0)
NeuralTTS(options: VoiceOptions)
NeuralTTS.synthesize(text: str, output_dir: Path,
                     cancelled: threading.Event | None = None) -> Path
```

`VoiceOptions` 为不可变 dataclass。`synthesize()` 是同步后台接口，不要直接在 Qt 主线程调用；返回完整非空 MP3 的路径。输出文件名由声音、语速、音高、音量和文本的 SHA-256 摘要决定，界面调用时缓存目录为 `runtime/tts_cache/`。相同参数与文本复用非空缓存；新请求先写唯一 `.part` 文件，成功后原子提交为 `.mp3`，失败或取消清理临时文件。缓存文件仍包含可听见的回应内容，不是加密存储；当前没有自动清理策略。

在线通道使用 `edge-tts`，无需新增 Key；会将待朗读文字发送给微软。`TTSUnavailable` 表示依赖、网络、服务或输出文件不可用；`TTSCancelled` 表示停止或被新请求取代。异常只提供清理过的通用信息，不回显原始服务错误或提交文字。缓存命中、下载中及写入前均检查取消事件；播放器仍需保留 generation 校验。

演示模式只控制对话／游戏模型请求，**不会自动关闭 Edge 在线合成**。若需要全程不联网，请同时选择本机系统声。这里没有接入参考音频克隆或可指令化情感 TTS，声音方向与公开来源见 [VOICE.md](D:/Study/人机交互/deepseek_pet/docs/VOICE.md)。

### 4.3 后续替换合成声

更换在线供应商或引入可指令化合成时，优先替换 `NeuralTTS`／provider，保留同步后台 `synthesize(...) -> Path` 与失败／取消异常约定。若调整整体播放方式，再替换 `Speaker`，保留 `configure / voices / say / stop / active` 及两个信号。

尤其要保持 `active` 与 `speaking(bool)` 的时序：狼人杀用它们判断何时继续。当前游戏在发出朗读信号后有约 0.4 秒启动宽限，再等待 `active=False`。当前实现已在等待合成和播放期间维持忙碌状态；新 provider 同样要覆盖失败回退与停止路径，避免 AI 提前开始下一回合。不要因替换合成输出而修改录音和 ASR 输入接口。

## 5. 狼人杀接口

### 5.1 三层分工与导入

| 层 | 位置 | 职责 |
| --- | --- | --- |
| 规则层 | `whale_pet/game/engine.py` | 唯一角色真相、阶段、合法目标、结算与胜负；不调用模型和音频 |
| AI 层 | `whale_pet/game/agents.py` | 从当前玩家观察构造请求，生成并验证动作；不自行提交 |
| 界面调度层 | `whale_pet/ui/game_panel.py` | 真人输入、后台 AI 调用、提交、日志、朗读等待 |

统一导入入口是 [game/__init__.py](D:/Study/人机交互/deepseek_pet/whale_pet/game/__init__.py)：

```python
from whale_pet.game import GameEngine, get_next_ai_action
```

当前规则为 6 人、1 狼人／1 预言家／4 平民。界面固定 1 号真人＋5 个 AI；底层引擎支持 1–5 个真人席位参数，但目前没有多人私有客户端。详细玩法见 [WEREWOLF.md](D:/Study/人机交互/deepseek_pet/docs/WEREWOLF.md)。

### 5.2 规则引擎 `GameEngine`

| 接口 | 返回值／作用 |
| --- | --- |
| `GameEngine(seed=None, human_seats=(1,), names=None)` | `seed` 用于随机复现；`human_seats` 为真人席位集合／序列；`names` 可提供席位到名称的映射 |
| `start(roles=None)` | 随机开局并返回公开状态；`roles` 指定身份仅用于测试 |
| `new_game(seed=None)` | 重开并返回公开状态 |
| `state` | 公开状态字典的副本 |
| `observe(seat)` | 该玩家私有观察字典的副本 |
| `current_actor` | 当前待行动席位；夜间仅可信本地调度可读 |
| `expected_action(seat=None)` | 当前允许动作；不是该席位回合时为 `None` |
| `legal_targets(seat=None)` | 当前动作允许选择的目标席位列表 |
| `validate_action(seat, action)` | 返回归一化动作；非法抛 `ValueError`，不推进状态 |
| `submit(seat, action)` | 再次校验、提交并推进阶段，返回公开状态；非法不推进 |
| `alive_seats` / `is_human(seat)` | 存活席位列表／是否真人 |
| `public_log` | 公开事件列表的副本 |

`phase` 为 `idle / night / discussion / vote / revote / ended`；`winner` 为未结束时的 `None`，或终局的 `wolf / villagers`。

### 5.3 公开与私有观察

`state` 包含：`phase`、`phase_name`、`day`、`winner`、`current_actor`、`players`、`alive_seats`、`revote_candidates`、`public_log`。`players` 的每项包含 `seat / name / alive / is_human`。夜间公开的 `current_actor` 为 `None`；终局才添加 `revealed_roles`。

`observe(seat)` 在公开状态上增加：

| 字段 | 含义 |
| --- | --- |
| `seat / role / role_name / alive` | 自己的席位、角色、角色名称与存活状态 |
| `is_my_turn / expected_action / legal_targets` | 自己是否可行动、所需动作与合法目标 |
| `inspections` | 自己的私有查验；条目含 `night / target / is_wolf`，出局后返回空列表 |

模型只能获得对应席位的 `observe(seat)`。不要把完整引擎、其他人的私有观察或夜间调度席位作为模型公共输入。

### 5.4 动作与 AI 接口

动作结构示例：

```json
{
  "action": "vote",
  "target": 2,
  "say": "我投2号。",
  "emotion": "thinking"
}
```

`action` 为 `attack / inspect / speak / vote`。有目标的动作要求 `target` 是合法整数席位，不能用布尔值代替整数，也不能选择自己或死者。`speak` 要求非空 `say`，目标归一化为 `None`；发言当前最多保留 500 字符。

```text
get_next_ai_action(engine: GameEngine, client=None) -> dict
build_messages(observation: dict) -> list[dict]
fallback_action(observation: dict, reason=...) -> dict
```

`get_next_ai_action()` 每次只生成当前 AI 的动作，通过 `observe()` 为该席位单独构造上下文；调用方随后执行 `submit()`。成功的模型动作附带 `source="model"`，演示或模型失败的合法备用动作附带 `source="local_demo"` 和 `reason`。这两个字段属于 AI 返回元信息，不会作为规则动作字段持久保存到引擎。

后台调用示例：

```python
from whale_pet.game import GameEngine, get_next_ai_action
from whale_pet.services.llm import LLMClient

game = GameEngine(human_seats=(1,))
game.start()
seat = game.current_actor
if seat is not None and not game.is_human(seat):
    action = get_next_ai_action(game, LLMClient(settings))
    game.submit(seat, action)
```

修改 AI 发言风格与策略优先修改 `agents.SYSTEM_PROMPT`、`build_messages()`、`fallback_action()`；这些与普通陪伴聊天的 `Settings.system_prompt` 分开。增加角色或技能则修改规则层的角色组成、阶段、合法动作、观察与结算，再更新 AI 提示词和界面按钮。

### 5.5 游戏界面与语音接点

| 接口 | 当前作用 |
| --- | --- |
| `GamePanel(settings, speaker, parent=None)` | 创建牌桌；共享主窗口的 `Speaker` |
| `start_game()` / `stop_game()` | 开始／停止本局 |
| `submit_speech_text(text)` | 填入真人发言草稿，不直接提交 |
| `set_input_paused(paused: bool)` | 暂停／解除游戏行动；暂停时退役未提交的 AI 任务与朗读等待，保留当前规则局面；自动推进勾选项由调用方另外保存／恢复 |
| `speech` | `Signal(str, int)`，公开的 AI 白天发言及席位 |
| `state_changed` | `Signal(str)`，提供给桌宠的状态名 |
| `connection_changed()` | 保留当前局面，作废旧连接下未提交的 AI 结果，使用新设置继续 |
| `cleanup()` | 关闭调度与声音，忽略过期结果 |

核心调用链为 `_advance()` → 后台 `get_next_ai_action()` → `_ai_ready()` → `game.submit()`。只有公开的 AI 白天发言通过 `speech` 进入朗读，夜间动作和逐人投票不单独播报。语音播放等待主要位于 `_speaker_changed()` 与 `_check_speech()`。

「开一局狼人杀」的按钮／桌宠菜单入口是 `MainWindow.open_game()`；文字或识别文字发送后，由 `conversation.is_game_command()` 判断固定指令并跳转。增加指令表达方式可从该函数入手。

## 6. 共用配置、线程与桌宠反馈

### 6.1 配置接口

配置类：`whale_pet.config.Settings`；设置界面：[settings_panel.py](D:/Study/人机交互/deepseek_pet/whale_pet/ui/settings_panel.py)。

| 字段 | 影响范围 |
| --- | --- |
| `base_url / api_key / timeout` | 视觉、普通聊天与狼人杀的共用模型客户端 |
| `model / vision_model` | 普通文本／游戏模型与附图聊天模型 |
| `demo_mode`、只读属性 `is_demo` | 演示开关；无 Key 时仍为有效演示 |
| `asr_model_path`、只读属性 `asr_path` | 手动与连续语音共用的本地模型位置；相对路径按项目根目录计算 |
| `voice_enabled / voice_name` | 朗读总开关与本机备用声音名称 |
| `tts_backend / tts_voice` | `edge / system`；在线声音 ID，默认 `zh-CN-XiaoyiNeural` |
| `tts_rate / tts_pitch / tts_volume` | 在线参数，默认 `+10% / +28Hz / +0%`；加载时范围分别为 −30～50%、−50～100 Hz、−100～100% |
| `tts_timeout` | 在线合成超时，默认 20 秒，加载／界面范围 5～60 秒 |
| `voice_silence_ms` | 连续收音句尾静音时长；`int`，默认 1100 毫秒，范围 500～3000 |
| `voice_energy_threshold` | 连续收音 PCM16 RMS 门槛；`int`，默认 450，范围 100～3000 |
| `voice_max_utterance_s` | 连续收音单句时长上限；`float`，默认 30 秒，范围 5～60 |
| `system_prompt` | 普通陪伴聊天人设 |
| `pet_size` | 角色窗口大小 |

`Settings.load()` 读取非敏感本地配置和环境变量 `DEEPSEEK_API_KEY`；设置页也可输入本次会话 Key。`save()` 不保存 Key。连接身份变化时，`MainWindow._settings_saved()` 重置聊天上下文、淘汰旧请求结果并通知游戏；单独调整声音、尺寸或超时不会清空聊天。

设置页提供“配音方式”“神经声线”“语速调整”“音高调整”“配音超时”“本机备用声音”及“保存并试听声线”。`tts_volume` 当前无界面控件，可修改本地配置；在线字符串参数需带正负号和单位。试听会先保存设置，并遵守 `voice_enabled` 开关。

连续收音三个参数位于本地语音模型之后，界面名称为“停顿多久回答”“收音门槛”“单句最长录音”。保存设置会停止当前连续监听，再手动开启后使用新参数；不会仅因修改这些参数而清空聊天或重开游戏。

模型请求统一经过 `LLMClient`，返回的是最终正文字符串；JSON 模式的空回复以及生成中断最多重试一次。异常使用 `LLMError`，不会返回内部推理或原始错误响应体。更换供应商时优先修改此层，不要在四处界面回调中直接写 HTTP。

### 6.2 后台任务约定

[workers.py](D:/Study/人机交互/deepseek_pet/whale_pet/workers.py) 提供 `Job(fn)`，信号为 `result(object)`、`error(str)`、`finished()`。`MainWindow._run()` 和 `GamePanel` 使用队列连接将结果送回 GUI 线程。

- 模型请求、文件 ASR、图片预处理、插件推理和神经声音合成放后台任务；连续 ASR 另由 `ContinuousListener` 的专用后台线程消费内存 PCM。
- 窗口、`QPixmap`、录音／播放设备及其 Qt 控制保持在 GUI 线程。
- 清空聊天、切换连接或重开局，通过 epoch 使旧回调失效；这不会物理终止已经发出的 HTTP。

### 6.3 角色显示接口

`MainWindow.react(state, text="")` 同时更新桌宠和聊天肖像；`PetWindow.react()` 更新状态及气泡；`SpriteStore.pixmap(state)` 根据 `assets/character.json` 读取图片并缓存。

现在有 `idle / listening / thinking / speaking / happy / sad` 六张实际 PNG，`surprised` 映射到倾听图。当前动作是静态状态切换与轻微浮动，没有音素口型。只换图片可修改 `character.json.states` 并重启；新增帧动画则从 `SpriteStore` 和 `PetWindow._tick()` 扩展。

## 7. 后续修改的检查入口

| 修改范围 | 对应现有测试文件 |
| --- | --- |
| 图片编码、模型 HTTP、ASR、感知数据 | [test_services.py](D:/Study/人机交互/deepseek_pet/tests/test_services.py) |
| 对话结构、指令、图片历史与感知信号 | [test_conversation.py](D:/Study/人机交互/deepseek_pet/tests/test_conversation.py) |
| 空回复、正文格式、重试及运行模式说明 | [test_llm_responses.py](D:/Study/人机交互/deepseek_pet/tests/test_llm_responses.py) |
| 录音与识别入口、朗读互斥、配置 | [test_ui_regressions.py](D:/Study/人机交互/deepseek_pet/tests/test_ui_regressions.py) |
| 在线合成参数、缓存与取消 | [test_neural_tts.py](D:/Study/人机交互/deepseek_pet/tests/test_neural_tts.py) |
| 合成等待、播放结束、备用朗读与旧回调隔离 | [test_speaker.py](D:/Study/人机交互/deepseek_pet/tests/test_speaker.py) |
| 连续语音参数默认值、保存与范围 | [test_voice_settings.py](D:/Study/人机交互/deepseek_pet/tests/test_voice_settings.py) |
| 纯静音、点击、短停、最长句长与 PCM 分块 | [test_vad.py](D:/Study/人机交互/deepseek_pet/tests/test_vad.py) |
| 增量识别、设备与队列异常、取消及旧代隔离 | [test_continuous_listener.py](D:/Study/人机交互/deepseek_pet/tests/test_continuous_listener.py) |
| 收听、模型等待、朗读及冷却的轮转 | [test_voice_chat.py](D:/Study/人机交互/deepseek_pet/tests/test_voice_chat.py) |
| 自动提交与草稿／附件保护、关闭与游戏交接 | [test_voice_chat_ui.py](D:/Study/人机交互/deepseek_pet/tests/test_voice_chat_ui.py) |
| 语音输入期间暂停游戏与在途 AI 结果隔离 | [test_game_voice_pause.py](D:/Study/人机交互/deepseek_pet/tests/test_game_voice_pause.py) |
| 模式切换、过期回调与游戏局面保留 | [test_mode_switch.py](D:/Study/人机交互/deepseek_pet/tests/test_mode_switch.py) |
| 狼人杀规则、玩家信息与备用动作 | [test_game.py](D:/Study/人机交互/deepseek_pet/tests/test_game.py) |

在项目根目录、选定的 Python 解释器中运行：

```powershell
python -m unittest discover -s tests -v
python main.py --smoke-test
```

替换真实摄像头、ASR 或合成声服务后，再从界面验证一轮「输入 → 确认 → 模型回应 → 朗读 → 下一回合」；自动测试与离屏截图不代替设备体验。
