# 卡车司机连续找货决策 Agent

这是一个基于货运平台仿真环境的司机找货 Agent 项目，来源于满帮集团 Agent 算法大赛初赛。项目目标是在一个自然月内，通过 API 持续查询司机状态、可见货源和历史决策，在“接单、休息、空驶”之间做长期收益与个性化偏好权衡。

最终初赛排名：`106 / 962`。  
最好隐藏 B 榜版本为 `v32`，隐藏测试集得分约 `10000`。这个成绩没有进入前二十，但项目完整经历了动态决策、自然语言偏好解析、验证集失真、线上反馈迭代和防数据泄漏等过程。

本仓库保留的最终代码来自：

```text
hybrid_feature_v32_offline_v4_event_anchor_k300_tail_20260606
```

## 项目结构

```text
truck-driver-agent-contest/
  README.md
  LICENSE
  .gitignore
  agent/
    model_decision_service.py
    __init__.py
    requirements.txt
  docs/
    postmortem.md
    validation_lessons.md
    preference_parsing.md
  tools/
    safe_static_check.py
  examples/
    mock_api_example.py
```

比赛提交包仅包含 `agent/` 目录；`docs/`、`tools/`、`examples/` 仅用于项目说明、复盘和本地演示。

## 任务抽象

每一轮决策中，Agent 只能通过官方 API 获取信息：

- `get_driver_status`：司机状态、当前位置、当前仿真时间、可见偏好等。
- `query_cargo`：查询当前可见货源。
- `query_decision_history`：查询历史动作。
- `model_chat_completion`：可选的大模型接口，用于偏好解析。

Agent 需要选择一种动作：

- 接单：选择一笔可见货源。
- 休息：等待指定分钟数。
- 空驶：迁移到指定位置寻找后续机会。

综合分数大致由经营净收益减去偏好罚分组成，因此不能只追求单笔高价货源，也不能简单地把所有有风险订单全部拒绝。

## 方法概览

本版本采用规则驱动为主、LLM 解析为辅的混合策略：

- 使用确定性解析器识别高置信偏好，例如禁接品类、禁接区域、每日休息、月度停驶、定时地点事件、指定货源等。
- 使用 LLM 将自然语言偏好解析为结构化约束，但不让 LLM 直接做逐步决策。
- 对有限罚金偏好采用 value-aware penalty 思路：如果一次小罚金能换来显著收益，不一定硬拒绝。
- 使用事件锚点处理“某日某时必须到某地等待/办事”的偏好。
- 使用固定 `query_cargo(k=300)` 作为召回与浏览时间成本之间的折中。
- 使用离线分析得到的货源/迁移先验和尾部风险 guard，降低隐藏偏好爆炸风险。
- 对月度空驶预算、指定熟货、家庭路线任务、车长冲突等长尾偏好做专门执行逻辑。
- 通过历史动作维护司机局部记忆，避免跨司机共享隐私状态。

## 本地验证结果

最终版在本地公开与代理压力测试中的关键结果：

| 验证项 | 净收益 | 偏好罚分 | 说明 |
|---|---:|---:|---|
| Public B D001,D002 | `48616.53` | `0.0` | 公开 B 两司机全部偏好满足 |
| Public A D009,D010 | `30101.60` | `12160.0` | 熟货与家庭路线任务明显改善，但仍有残余罚分 |
| Public A D003,D004 | `58697.74` | `2400.0` | 无失败司机 |
| proxy_v3 n=6 | mean `48745.19` | mean `50.0`, max `300.0` | 仅作为压力测试，不代表隐藏榜预测 |

线上隐藏 B 榜最好反馈约为 `10000` 分，说明本地 proxy 仍不能充分预测真实隐藏分布。

## 关键经验

1. 偏好理解不是单纯 prompt 问题，必须形成“解析-执行-验证”的闭环。
2. 本地 public/proxy 验证集很容易误导隐藏榜，尤其是在偏好类型分布不同的时候。
3. 动态决策问题中，查询货源本身也有时间成本，`k` 的选择会改变后续机会。
4. 对有限罚金偏好，硬规则和软惩罚之间需要收益权衡。
5. 数据泄漏风险会让本地分数变得毫无意义，提交代码必须只使用官方 API 暴露的信息。

详细复盘见：

- [项目复盘](docs/postmortem.md)
- [验证集与隐藏榜经验](docs/validation_lessons.md)
- [偏好解析设计](docs/preference_parsing.md)

## 本地安全检查

运行：

```bash
python tools/safe_static_check.py
```

该脚本会检查提交代码中是否出现明显不应读取的文件或硬编码特征，例如 `drivers.json`、`cargo_dataset`、`server/data`、`calc_monthly_income` 等。

## 说明

本仓库不包含官方数据集、隐藏测试集、API key、提交 zip 或评测结果日志。代码仅作为一次比赛型 Agent 项目的工程复盘与方法展示。
