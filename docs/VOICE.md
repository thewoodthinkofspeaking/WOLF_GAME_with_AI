# 大肥鱼声线方案与维护说明

更新日期：2026-10-16。对应 0.4.0，记录合成声方案、智能连续语音轮转、配置与公开来源。

## 1. 声音方向与默认参数

目标是甜美、可爱、活泼，带一点胡闹感。采用公开神经女声调音，先满足普通笔记本可运行、无需独立显卡、容易替换的要求。

这些是本项目的声音预设，**不是官方鲸鱼娘声线，也不是某位真人、某个视频或某个现成角色声音的克隆**。不同人对“甜美”和“胡闹”的判断不同，需结合试听继续调整。

| 预设 | `tts_voice` | `tts_rate` | `tts_pitch` | 定位 |
| --- | --- | --- | --- | --- |
| 甜美活泼，默认 | `zh-CN-XiaoyiNeural` | `+10%` | `+28Hz` | 日常聊天的起点 |
| 柔和可爱，备选 | `zh-CN-XiaoxiaoNeural` | `+4%` | `+16Hz` | 语速更舒缓，适合长一点的回应 |
| 更加胡闹，备选 | `zh-CN-XiaoyiNeural` | `+15%` | `+38Hz` | 更轻快、夸张，适合短句互动 |

`tts_volume` 默认 `+0%`，可在配置中调整；界面没有单独的音量控件。播放器音量为 0.85，系统输出音量仍由 Windows 控制。建议每次只改变一个参数：先选声音，再调语速，最后微调音高，避免语速和音高同时过高影响清晰度。

音高单位为 **Hz**，语速与音量使用带正负号的百分比字符串。这里的音高调整不改变声线来源，也不等于获得真正的情感控制或声音克隆。

## 2. 日常使用与联网边界

在“连接与偏好”中，将“配音方式”选为“大肥鱼 · 神经合成声（联网）”，再选择“神经声线”、设置“语速调整”和“音高调整”，点击“保存并试听声线”。上面的三套预设是参数组合，界面目前没有一键切换预设的下拉框；切换组合时按表填写。聊天回应和狼人杀公开发言沿用同一个 `Speaker` 入口，从本机默认扬声器播放。

- `edge`：通过 Python `edge-tts` 使用微软 Edge 在线合成服务。本次接入无需申请新的语音 API Key；DeepSeek Key 仍只用于现有模型请求。
- `system`：使用本机已安装的系统语音。`voice_name` 保留为系统声音选择和回退选项。
- Edge 合成会将**本次待朗读的文字**发送给微软服务；它不是离线合成。已有麦克风录音与 Vosk 识别流程不因此改变。
- 已有相同参数与文字的缓存时直接本地播放；没有可用缓存且遇到断网、在线服务不可达、超时或合成失败时，回退到本机系统语音。在线音频播放失败也会尝试回退。系统声音的音色与在线预设不同；若本机没有可用声音，应显示错误并保留文字回应。

Edge 在线合成的可用性取决于网络及上游服务，因此保留手动选择 `system` 的入口。不要将在线通道描述为无限期可用的本地模型。

### 连续对话如何配合朗读

底部“连续对话”必须由用户主动开启。0.4.0 默认 `smart`：Silero VAD 先判断人声，短停约 400 毫秒后产生候选，由 SmartTurn 确认完成概率达到 0.5 才提前提交；未完成时继续保留这一轮的音频与 Vosk 识别状态。后续恢复说话会使旧候选失效。连续静音默认 3 秒或单轮最长 30 秒兜底，纯静音不提交。这些判停模型和 Vosk 都使用本地内存音频，不上传麦克风录音；400 毫秒不是固定回应延迟。

识别文字自动发送时，当前输入草稿和待发送图片保持原样。模型生成、神经声音合成及播放期间均暂停收音，播放完成后等待约 650 毫秒再听下一句。当前仍是轮流对话，不提供朗读中抢话、唤醒词或回声消除；SmartTurn 是音频轮次完成判断，不保证正确理解每句中文的语义。

模型缺失、依赖不可用或推理出错会停止并提示，不会自动降级。需要时在“连续对话判停”手动改为 `basic` 基础备用，才使用原有 RMS450／固定静音1100毫秒。当前智能判停固定运行 CPU ONNX 通道，新增依赖为 NumPy 与 ONNX Runtime；无 GPU 已启用或中文准确率的承诺，实测范围见 [VALIDATION.md](D:/Study/人机交互/deepseek_pet/docs/VALIDATION.md)。

连续模式只用于聊天，进入狼人杀或离开聊天页即关闭。点击“■ 结束对话”、清空聊天、保存设置或退出会停麦和停止朗读。已发出的模型请求仍可能返回文字，但关闭后不会继续自动播报或重启监听；再次收音需要重新开启。游戏仍用原有手动录音填写可确认的发言草稿，不自动提交发言或投票。

收音期间使用 `ContinuousListener`，轮转由 `VoiceChatController` 协调，继续复用同一个 `Speaker`。切换声线或替换合成 provider 时，保留 `active` 从开始合成到播放结束的时序，连续对话才能正确恢复收音。

## 3. 配置字段

| 字段 | 约定 |
| --- | --- |
| `voice_enabled` | 总朗读开关 |
| `tts_backend` | `edge` 或 `system` |
| `tts_voice` | 在线声音 ID，默认 `zh-CN-XiaoyiNeural` |
| `tts_rate` | 在线语速，默认 `+10%` |
| `tts_pitch` | 在线音高，默认 `+28Hz` |
| `tts_volume` | 在线音量，默认 `+0%`；可由配置修改 |
| `tts_timeout` | 在线合成超时，默认 20 秒，界面／配置加载范围为 5～60 秒 |
| `voice_name` | 保留原有系统语音名称，供 `system` 及失败回退使用 |
| `voice_endpoint_mode` | 默认 `smart`，可显式选 `basic` 基础备用 |
| `voice_vad_threshold` | Silero 人声概率门槛，默认 0.5，范围 0.05～0.95 |
| `voice_turn_threshold` | SmartTurn 完成概率门槛，默认 0.5，范围 0.05～0.95 |
| `voice_min_pause_ms` | 智能模式最短候选等待，默认 400 毫秒，范围 200～1000；不是固定结束时间 |
| `voice_turn_timeout_ms` | 智能模式连续静音兜底，默认 3000 毫秒，范围 1000～10000 |
| `voice_vad_model_path / voice_turn_model_path` | 本地 Silero／SmartTurn ONNX 文件；相对路径按项目根目录计算 |
| `voice_silence_ms` | 仅基础模式的固定句后静音，默认 1100 毫秒，范围 500～3000 |
| `voice_energy_threshold` | 仅基础模式的 PCM16 音量 RMS 门槛，默认 450，范围 100～3000；不是模型概率或分贝 |
| `voice_max_utterance_s` | 连续收音单句上限，默认 30 秒，范围 5～60 秒 |

界面接入 `tts_backend / tts_voice / tts_rate / tts_pitch / tts_timeout` 和试听入口。连续收音设置位于本地语音模型之后：“连续对话判停”“智能最长停顿等待”“基础固定停顿”“基础音量门槛”“单句最长录音”。智能模式禁用两项基础参数；人声／完成概率、最短候选等待及模型路径由配置文件调整。声音设置调整不清空聊天记录或重开狼人杀，但保存设置会结束当前连续监听，下一次需手动开启。

## 4. 试听样本与复现入口

项目约定使用 `scripts/preview_voice.py` 为上面的三个预设生成试听文件，输出到 `runtime/voice_samples/`。在项目根目录、使用项目的 Python 解释器运行：

```powershell
python scripts/preview_voice.py
```

三段样本已实际联网生成：`sweet_playful.mp3`、`gentle.mp3`、`lively.mp3`，并附 `manifest.json`。使用与界面一致的合成参数；可依次试听，再决定采用哪个预设。此次生成不自动播放扬声器，最终听感由用户确认。

完整合成音频缓存在 `runtime/tts_cache/`，文件名是参数与文字的哈希，不写入用户原文元数据。缓存会持续积累；退出应用后可手动删除该目录以释放空间。已完成的同一句同参数合成可直接复用。

`runtime/` 属于运行时目录，样本和临时合成音频不应混入角色原始美术素材。排查声音问题时应区分“请求合成成功”“播放器正常完成”和“用户实际听到了声音”。

## 5. 公开资源核查

本次优先检查用户指定的形象来源及公开 GitHub 项目，没有从普通公开视频提取、克隆或挪用声音。

| 来源 | 实际核查结果 | 本次用途 |
| --- | --- | --- |
| [TreapGoGo/deepseek-whale-girl](https://github.com/TreapGoGo/deepseek-whale-girl) | 非官方社区素材库，说明不设定唯一或标准化人设；本次未找到专属声音模型或标准配音包 | 继续作为形象与社区资源入口，不声称其提供官方声音 |
| [trc667/deepseek_whalegirl_desktoppet](https://github.com/trc667/deepseek_whalegirl_desktoppet) | README 及 [main.js](https://github.com/trc667/deepseek_whalegirl_desktoppet/blob/master/main.js) 实际使用 `edge-tts` 的 `zh-CN-XiaoxiaoNeural`，并保留本地声音回退 | 参考现成鲸鱼娘桌宠的轻量语音接入路线 |
| [GlacierGlimmer/DsGalgame-ContextError](https://github.com/GlacierGlimmer/DsGalgame-ContextError) | 仓库实际含 26 个 `game/audio/voice/DS-*.wav` 片段；作者说明为 TTS 生成并人工筛选，没有公开所用模型或声音 ID，资源使用另有限制 | 证明社区已有配音尝试；不纳入本项目，不作为克隆模板 |
| [rany2/edge-tts](https://github.com/rany2/edge-tts) | 提供 Python 在线合成，可列出可用声音并调节语速、音高、音量 | 本次合成适配层的技术依据 |

另核查了公开发布包 [dsh-pet-dfeiyu-mo](https://www.jsdelivr.com/package/npm/dsh-pet-dfeiyu-mo)：`0.3.0` 中确有 80 个参考声音文件，包含“二次元少女”“傲娇少女”“卖萌主播”等；说明称部分由 MiMo 生成，同时混合了现有角色模仿素材。其发布清单的仓库字段仍指向原版 [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)，不能将此视为原仓库对增强声库的背书。本次未复制该声库或用它做克隆。

`edge-tts` 的 [自定义 SSML 说明](https://github.com/rany2/edge-tts#custom-ssml) 明确指出，自定义 SSML 已移除；本次只使用 [声音、语速、音量与音高参数](https://github.com/rany2/edge-tts#changing-rate-volume-and-pitch)。微软 Azure 文档中的 `cheerful`、`cute` 等情感样式不能直接当作此 Edge 通道已支持的能力。

## 6. 后续替换接口

本次在 `Speaker` 后加入在线合成适配层 `NeuralTTS`。后续如果改为可指令化 TTS，或接入有明确可用来源的参考音频，应集中替换 `NeuralTTS`／其 provider，不在聊天和狼人杀回调中分别直接写合成请求。

调用方继续保留 `Speaker.configure()`、`voices()`、`say()`、`stop()`、`active`，以及 `speaking(bool)`、`error(str)` 两个 Qt 信号。特别需要保持：

1. **等待合成和播放期间，`Speaker.active` 均表示忙碌**，避免狼人杀尚未播完就推进下一位。
2. 停止、开始录音或退出时，使旧合成结果失效，不能在稍后突然播放。
3. 音频播放完成或失败后释放忙碌状态，并通知调用方；在线失败的系统回退也属于同一次朗读。
4. 录音、识别和合成分别管理。原有 `Recorder` 和 `VoskRecognizer.transcribe()` 文件接口继续保留；连续语音使用独立 `ContinuousListener` 内存流接口，不需要把音频写为 WAV。

如果新 provider 需要额外 Key、上传参考音频或使用独立模型，请增加独立配置，不复用 DeepSeek 聊天 Key。形象素材的使用许可和声音素材的使用许可分别核实。

完整的视觉、听觉与狼人杀接口基线见 [INTERFACES.md](INTERFACES.md)。
