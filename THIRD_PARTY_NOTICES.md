# 第三方组件、参考项目与角色来源

整理日期：2026-10-15。本项目是课堂实现的非官方鲸鱼娘桌宠，不代表 DeepSeek 官方或以下上游项目。软件库、提示词、角色参考图和新生成状态图分别记录，不把代码许可证扩展到全部素材。

0.5.0 的五位角色立绘及对应社区资料见 [双轨原型说明](docs/DUAL_TRACK.md)。新增快轨使用 [MindSpore 2.8.0](https://pypi.org/project/mindspore/2.8.0/) CPU 张量运算和 [OpenCV](https://github.com/opencv/opencv) 人脸、微笑级联模型，依赖与模型随各自的 pip 发行包安装。

## 实际依赖

版本为当前工作区已安装版本；新环境按 `requirements.txt` 的版本范围安装时可能变化，应以对应发行包内的许可文件为准。

| 组件 | 当前版本／用途 | 许可与直接来源 |
| --- | --- | --- |
| PySide6／Qt for Python | 6.12.0；GUI、摄像头、录音、系统 TTS | 当前包元数据为 `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`；本项目按 LGPLv3 的开源分发路径使用动态库。Qt 也提供商业许可；个别模块或随包第三方组件有独立许可。见 [Qt for Python 许可说明](https://doc.qt.io/qtforpython-6/licenses.html)、[Qt 开源许可](https://www.qt.io/licensing/open-source-lgpl-obligations)及安装包内许可文件 |
| HTTPX | 0.28.1；HTTP API 请求 | BSD-3-Clause，Encode OSS Ltd.；[仓库](https://github.com/encode/httpx)、[许可证](https://github.com/encode/httpx/blob/master/LICENSE.md) |
| Vosk API | 0.3.45；离线语音识别 | Apache-2.0，Alpha Cephei／Vosk 贡献者；[仓库](https://github.com/alphacep/vosk-api)、[COPYING](https://github.com/alphacep/vosk-api/blob/master/COPYING) |
| Vosk 中文小模型 | `vosk-model-small-cn-0.22`；本地中文识别 | Apache-2.0；[官方模型列表及该模型许可](https://alphacephei.com/vosk/models)、[官方压缩包](https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip) |
| Pillow | 12.3.0；输入图片方向、尺寸及格式处理 | 当前发行元数据与上游 LICENSE 为 **MIT-CMU**，延续 PIL 许可（历史上常归类为 HPND）；[仓库](https://github.com/python-pillow/Pillow)、[许可证](https://github.com/python-pillow/Pillow/blob/main/LICENSE)。版权包括 Secret Labs AB、Fredrik Lundh、Jeffrey 'Alex' Clark 与贡献者 |
| edge-tts | 7.3.1；微软 Edge 在线神经配音 | 主体 LGPL-3.0，`srt_composer.py` 单独为 MIT；[仓库](https://github.com/rany2/edge-tts)、[许可证](https://github.com/rany2/edge-tts/blob/master/LICENSE)。服务声音由微软在线服务提供，本项目没有分发其声学模型 |

依赖由 pip 安装，原版权与完整许可文本随对应发行包保存。若后续制作包含依赖的安装包，请同时保留各包的许可文件；此表是索引，不替代 Qt、Pillow、Vosk 等二进制包中其他第三方组件的完整说明。

Windows 备用朗读使用用户系统已安装的声音，本项目没有分发微软语音包。默认联网配音使用公开神经声线及本项目的音高／语速参数，不是鲸鱼娘官方声库或特定声音的克隆；来源核查与参数见 [VOICE.md](docs/VOICE.md)。DeepSeek 通过用户自己配置的 API 访问，不在本项目中分发模型权重或授予服务额度；接口依据 [官方 Chat Completions 文档](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion/)及[图像理解文档](https://api-docs.deepseek.com/zh-cn/guides/vision/)实现。

## 仅作架构参考的项目

| 项目 | 上游许可 | 本项目使用范围 |
| --- | --- | --- |
| [ChaozhongLiu/DyberPet](https://github.com/ChaozhongLiu/DyberPet) | [GPL-3.0](https://github.com/ChaozhongLiu/DyberPet/blob/main/LICENSE) | 调研 JSON 角色配置、动画状态与界面信号分离的组织方式；没有复制代码，也未引入其角色、养成系统或二进制文件 |
| [Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber) | [代码 MIT](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber/blob/main/LICENSE)，Live2D 示例模型另行许可 | 参考角色助手的模型、语音、界面组件划分；没有复制其代码、Live2D 模型或声音素材 |

## 鲸鱼娘 Q 版“大肥鱼”

用户指定形象来源：[鲸鱼娘开源资产库](https://treapgogo.github.io/deepseek-whale-girl/)，维护仓库为 [TreapGoGo/deepseek-whale-girl](https://github.com/TreapGoGo/deepseek-whale-girl)。该站表示角色属于社区不断发展的非官方二创，没有统一官方人设。

原图位置为 `characters/dafeiyu/reference-sheets/dafeiyu-chibi-character-sheet.png`，本项目本地参考归档位于 `assets/reference/`。访问时上游 main 提交为 `99fdf6e419a4097cc9b2d6a8a808f7b96a412e38`，图片 blob 为 `e1ab1b96f460c34e126bb12fc42121b391aae8ad`。完整原图 URL、初始提示词与来源记录见 [SOURCE.md](assets/reference/SOURCE.md)。

根据[上游 README 的许可说明](https://github.com/TreapGoGo/deepseek-whale-girl#代码内容与素材许可)：

- 网站源代码按 MIT 授权，Copyright (c) 2026 TreapGoGo。
- 网站原创说明文字和生成提示词按 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/)共享；本项目保留来源，其衍生提示词同样按该许可分享。
- 角色设定图、社区投稿和外部项目素材不包括在上述代码许可中，遵循各作者或来源说明。该 Q 版参考图在所查看页面中没有单列明确再分发许可，不能据仓库 MIT 标识认定原图也是 MIT。

`assets/states/` 的六张图片是为本课堂项目基于初始提示词与该参考图生成的 AI 衍生状态图，不是直接裁切原图。生成提示词记录在 `assets/prompts.json`。这些图仍应保留“参考 TreapGoGo/deepseek-whale-girl 社区 Q 版大肥鱼，AI 生成，非 DeepSeek 官方”的说明；本项目没有据此宣称角色独占权，也没有把角色图、参考图或生成图统一标成软件代码许可。

本地参考归档用于本项目设计溯源。若后续单独公开分发原始参考图、开展商用或改用社区投稿素材，应先核实对应图片的具体授权。软件依赖许可不会自动解决角色素材的独立权利。
