# 六人桌宠狼人杀：规则与扩展接口

应用界面自 0.5.0 起启动包含两名狼人和一名女巫的经典板子，等价于向 `GameEngine` 传入 `classic=True`。经典局规则见 [双轨原型说明](DUAL_TRACK.md)。本文介绍 `GameEngine()` 的旧版教学规则和共享接口。

这是自定义课堂教学局，采用 **1 狼人、1 预言家、4 平民**，不声称是官方标准板子，也未进行对战平衡性实测。默认 1 号是真人，其余 5 个 AI；`human_seats` 已支持 1–5 名真人，但远程多人私有页面尚不在本版范围内。

## 可以玩的流程

1. 开局随机分配身份，真人只能看见自己的身份。
2. 夜晚：狼人选择一名其他存活者袭击，预言家选择一名其他存活者查验。两项都收到后统一结算；即使预言家被本夜袭击，也先收集其行动，死亡后不发放查验结果。
3. 白天：公布出局席位，不公开身份；存活玩家按席位依次发言。
4. 所有存活者依次投票，不能投自己和死者。全部提交后公开每票去向；最高票唯一则出局。
5. 最高票平票时，仅在平票候选人中重投一次，所有存活者仍需投票且不能自投。重投再平票则本日无人出局，直接进入下一夜。
6. 每次结算死亡后检查：没有存活狼人时好人胜；存活狼人数大于等于存活好人数时狼人胜。终局才公开全部身份。

没有弃票、遗言、白天技能、狼人自爆或连麦多人。自投限制意味着两名平票候选人必须投对方；这是本项目明确采用的简化规则。基础局最多只有一个狼人，不能用于检验 AI 狼队协作。

## Python 接入

规则引擎只依赖标准库，不依赖 Qt、语音、API 或磁盘。AI 生成是同步操作，应由界面工作线程执行。

```python
from whale_pet.game import GameEngine, get_next_ai_action

game = GameEngine(human_seats=(1,))
game.start()

# 公开大屏
public_view = game.state
# 真人自己的私有界面
my_view = game.observe(1)

# 后台调度一名 AI；不自动提交，允许界面在取消/重开后丢弃过期结果。
seat = game.current_actor
if seat is not None and not game.is_human(seat):
    action = get_next_ai_action(game, llm_client)
    game.submit(seat, action)

# 真人按钮/输入框根据此值提供行动，不允许越权。
required = game.observe(1)["expected_action"]
targets = game.legal_targets(1)
```

`phase` 为 `night / discussion / vote / revote / ended`，开局前为 `idle`。`expected_action()` 为 `attack / inspect / speak / vote`。动作为字典：

```json
{"action":"vote","target":2,"say":"我投2号。","emotion":"thinking"}
```

`submit()` 只接受当前玩家的合法动作，违规抛 `ValueError` 且不推进状态。`speak` 必须有非空 `say`；其余动作的 `target` 必须是合法整数席位。无效表情统一回退 `idle`。夜间的 `say` 不会进入公开历史，也不能经扬声器播放。其他玩家投票阶段的选择在全部投完后才公开。

`new_game(seed=None)` 随机重开；`start(roles=...)` 提供仅供测试的确定身份排列。界面不要把调试身份表提供给聊天模型。

## 身份隔离与可追踪回退

- 角色真相只存在本地 `GameEngine` 私有字段中。`state` 和 `public_log` 可以给公开大屏；只在终局添加 `revealed_roles`。
- `observe(seat)` 只返回该玩家自己的角色、仅该预言家可见的存活期查验、公开玩家状态和公开历史。不存在给全知模型“要求保密”的流程。
- `current_actor` 是**可信调度接口**；夜间席位会透露行动者身份，所以 `state` 在夜晚隐藏它。夜晚真人界面只判断自己的 `is_my_turn`，不能显示“正在等待 3 号查验”。
- 每个 AI 请求单独从对应观察重建，没有共享聊天缓存。不能把普通陪伴聊天的聊天历史拼进游戏请求。
- `get_next_ai_action()` 先调用 `client.chat(messages, json_mode=True)`，然后由本地规则验证；离线、超时、无效 JSON 或非法目标均回退到合法的本地演示策略。
- 返回值的 `source` 为 `model` 或 `local_demo`，`reason` 可用于界面显示“模型生成”或“本地演示”。本地策略只读取玩家观察，不读取其他角色。它不代表真实 AI 推理质量，模型失败时不要悄悄标为 AI 正常发挥。
- API 异常只记录异常类型，不把原始服务响应、API key、系统提示词写入公开记录。
- 这些限制防止客户端逻辑意外泄密，不防御可直接检查本机内存或修改源代码的玩家。

后续增加女巫、猎人等角色时，应扩展规则引擎的阶段与动作验证，禁止让大模型自行决定死亡、技能是否有效或胜负。多人扩展需用各自身份的会话令牌，仅传递对应 `observe`，不能把本地完整引擎序列化后下发。

## 验证

在项目根目录执行：

```text
python -m unittest discover -s tests -p test_game.py -v
```

测试覆盖身份隔离、观察快照不可反向修改、夜晚同时结算、被刀预言家的信息、非法动作拒绝、平票重投、重复平票不出局、两方胜负、模型输入隔离和离线策略完整对局。
