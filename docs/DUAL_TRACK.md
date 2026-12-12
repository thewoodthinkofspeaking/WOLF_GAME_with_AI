# 双轨交互原型

## 展台与对局

- 展台的六个样例用加权距离和 MindSpore softmax 计算六类相对分数。选择角色可看同一个输入怎样驱动五位桌宠，姿态下拉框可单独检查八张立绘。[MindSpore 2.8.0](https://pypi.org/project/mindspore/2.8.0/)
- 开启现场感知后，麦克风以短窗口提取音量、音量上升和变化，摄像头通过 OpenCV 提取人脸位置变化和微笑线索。MindSpore 根据可用特征打分，本地状态机维持短暂姿态，静音后回到待机。原始音视频仅在内存处理。六类标签是启发式估计，分数未经真实用户数据校准。
- 狼人杀页可开启麦克风和摄像头快轨，后台请求 DeepSeek 时仍能接收本地反馈。发言者的立绘优先显示说话态，出局席位显示石化态。游戏朗读期间忽略麦克风输入，手动录音前关闭快轨。麦克风采样与界面刷新有各自开销，界面展示的是单次已预热推理耗时。
- 慢轨使用 `https://api.deepseek.com` 的 `deepseek-flash`。每回合只拼入该 AI 席位的观察、随机性格卡与公开记录。模型返回结构化动作，规则引擎验证后结算。未配置 Key 或单回合模型失败时，界面会标明使用本地策略。各 AI 采用角色配音预设，仍需联网的 Edge TTS 服务。[DeepSeek API 文档](https://api-docs.deepseek.com/quick_start/pricing/)

## Windows CUDA

运行任意一个展台样例后，意图分数上方显示实际计算设备。检测到支持的 NVIDIA 驱动时，快轨把特征加权距离交给 CUDA 核函数，MindSpore 在 CPU 上计算 softmax。CUDA 初始化或运行失败时，展台显示原因，距离和 softmax 都由 MindSpore CPU 计算。可用环境变量 `WHALE_PET_COMPUTE=cpu` 主动选择纯 CPU 路径。Windows 版 MindSpore 本身采用 CPU 后端。[MindSpore 平台说明](https://www.mindspore.cn/docs/en/r2.8.0/faq/installation.html)

`assets/cuda/intent_distance.cu` 是距离核函数源码，同目录的 PTX 由 CUDA 12.3 NVRTC 以 `--gpu-architecture=compute_52 --fmad=false` 生成。运行只需要 NVIDIA 驱动。修改源码后重新生成 PTX。

MindSpore 和 CUDA 运行在独立进程，桌宠界面使用缓存后的立绘。展台连续点击多个样例时只保留最后一项待处理请求。当前计算进程超时时，展台恢复交互并允许重新运行。

## 六人局规则

1. 1–3 位真人同机轮流操作，AI 补到六席。主持程序随机发放两张狼人、一张预言家、一张女巫和两张平民身份，负责流程与结算。
2. 夜间，两名存活狼人依次提议，后行动者可见队友提议，并确认当晚唯一的袭击目标。预言家查验一名其他存活玩家。
3. 女巫有各一次解药和毒药。解药可救当夜被袭击者，毒药可选择其他存活席位。两项可以跳过，也可在同夜使用，统一在天亮时结算。
4. 白天公布出局席位，存活者按顺序发言，随后秘密投票。首轮最高票平票时限定候选人重投一次，再平票则当天无人因投票出局。
5. 无狼人存活时好人胜，存活狼人达到存活好人数时狼人胜。终局公开身份。多人共享界面，私有区域靠主动遮盖和设备交接保护。

## 五位拟人桌宠

立绘通过 Codex 内置 ImageGen 绘制。每位角色八张 RGBA PNG，位于 `assets/cast/`。画面参考社区角色设计，项目使用新生成的立绘。品牌名用于标注对应的拟人角色；五位的慢轨请求均使用同一 DeepSeek Key。

| 角色 | 绘图参考与提示词要素 |
| --- | --- |
| DeepSeek 鲸鱼娘 | 深海蓝渐变长发、鲸鳍耳、鲸尾、白色蕾丝、蓝白女仆装。角色源自上善无形的鲸鱼娘与 ZipZipPipe 的女仆衍生设定。参考 [鲸鱼娘开源资产库 Q 版大肥鱼设定和 Prompt](https://treapgogo.github.io/deepseek-whale-girl/) |
| ChatGPT 白龙娘 | 银发、玉色龙角和尾巴、白色侦探大衣。参考 ZipZipPipe 白龙方向，[AI 娘档案白龙娘条目](https://wulusai.net/AI/AI%E5%A8%98%E6%A1%A3%E6%A1%88) |
| Gemini 星猫娘 | 淡紫猫耳、青琥珀异色瞳、四芒星和深色星纹外套。参考 [CrossPet 拟人设定](https://github.com/lokicorvus/crosspet/blob/main/characters/LICENSE.md) |
| Claude 橙书大小姐 | 铜橘卷发、细圆框眼镜、赭橙裙装和笔记本。参考 [AI 娘档案橙书少女条目](https://wulusai.net/AI/AI%E5%A8%98%E6%A1%A3%E6%A1%88) |
| Qwen 紫衣大小姐 | 墨紫长发、紫色立领织锦、几何银饰。参考 [AI 娘形象与二创资料库的千问档案](https://github.com/HABAI182/ai-girls-atlas/blob/main/characters/qwen/README.md) 与设计稿中的千问角色方向 |

绘图提示词组采用全身约三头身的 Q 版比例、细线描与赛璐璐色块、正面略侧、透明底、等比例角色网格。鲸鱼娘以四列两行绘制八态。其余角色先绘制待机和张口发言，再以同一角色立绘生成三列两行的侧耳听、皱眉托腮、后仰吃惊、紧张冒汗、闭眼大笑与低头石化六态。切分后统一置于 512 × 512 透明画布。

## 验证结果

- Windows x64 的项目内 Python 3.12 环境通过 179 项回归测试。运行 `start.bat --smoke-test` 可离屏复验各入口。
- 在 MindSpore 2.8.0 CPU 环境实际跑通六类样例、合成 PCM 和摄像头空帧处理。六个样例循环 20 次的已预热分类器耗时中位数为 0.44 ms，95 分位为 0.67 ms。采集、特征提取和界面刷新未计入这两个数值。
- Qt 后台任务已通过「微笑玩笑」触发分类分数和鲸鱼娘大笑立绘。三真人私有席位交接和一真人五 AI 的界面对局也已检查。真实设备采集条件和带 Key 的 DeepSeek 请求留待现场验证。
- 在 RTX 3050 Ti Laptop GPU 上，128 组 CUDA 加权距离和参考计算结果一致。Qt 离屏压测完成 200 次角色切换和 31 次快轨推理。批量切换 40 个姿态的耗时从约 447 ms 降到 39 ms。
