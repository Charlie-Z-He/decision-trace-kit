# 进度视图

[English](../progress-view.md) | 简体中文

## 解决什么问题

“每个任务做到哪了”通常靠执行方自报，或靠一张有人手填的进度表，两者都会和实际发生的事脱节。进度视图回答同一个问题，但**只看已有的记录**：派工单、回报、回报办理、验收、停工令和待用户决定的问题。对每个“任务＋阶段”，它给出一个状态、这个状态依据的记录，以及记录之间对不上的地方。

它是纯函数（`dtk/progress.py`）：不读数据库、不调 git、不调模型、不联网。调用方把自己项目的记录转成下面的通用记录交进来；同输入同字节输出。

## 最小示例

在仓库根目录，用随工具包附带的虚构“社区图书室”记录：

```powershell
python -B -m dtk.progress --records examples/library/progress/records.json --out <输出目录>
```

它在 `<输出目录>` 写出 `progress.md` 与 `progress.json`。不给 `--out` 时把 Markdown 表打到标准输出。`--rules <文件>` 可换用自己的规则表。控制台不是 UTF-8 时先设 `PYTHONUTF8=1`。

结果表节选（依据一栏有删节）：

| 任务 | 阶段 | 状态 | 主状态 | 卡在哪 | 依据 | 不一致项 |
|---|---|---|---|---|---|---|
| E01 | 筹备 | 停工 | 已派未回 | 停工 | 派工单：control:jobs:job-e01-1<br>停工：control:controls:events-desk | — |
| H01 | 初稿 | 已回待验 | 已回待验 | — | 派工单：control:jobs:job-h01-1<br>回报：control:reports:rep-h01-1 | — |
| S01 | 调研 | 等你决定 | 已派未回 | 等你决定 | 初始状态：progress-baseline.json#S01<br>待用户决定：questions.jsonl#q-s01-noise | A7［提示］初始状态未经用户确认 |
| W01 | 实现 | 验收通过 | 验收通过 | — | 派工单：control:jobs:job-w01-2<br>回报：control:reports:rep-w01-2<br>验收：reviews.json#W01-2 | — |
| W02 | 实现 | 退回返工 | 退回返工 | — | 派工单：control:jobs:job-w02-1<br>回报：control:reports:rep-w02-1<br>验收：reviews.json#W02-1 | A5［错误］派工单 job-w02-1 未落实：loan.reminder |

示例数据共 8 行。示例里没有演示的行为（A9、有限定的验收、写了回报号的验收）由单元测试覆盖，离线即可跑：

```powershell
python -B -m unittest discover -s tests -p test_progress.py
```

## 输入：通用记录

一个 JSON 对象。`ref` 是指回原记录的定位（如“文件#行”或“库:表:主键”），缺省时按记录类型和编号生成。

| 键 | 形状 |
|---|---|
| `tasks` | `[{task, stage?, stages?, line?, ref?}]`：任务登记，含当前阶段与阶段先后。不给这个键（`null`）时不做“登记里没有”的检查；给空表则一律算登记缺失 |
| `dispatches` | `[{id, task, stage?, line?, time?, obligations?, ref?}]` |
| `reports` | `[{id, dispatch?, task?, stage?, commit?, time?, obligations?, ref?}]`：有 `dispatch` 且找得到时，任务与阶段以派工单为准 |
| `processing` | `[{report, outcome, time?, ref?}]`：`outcome` 属规则表 `returned_outcomes` 的算退回 |
| `acceptances` | `[{task, stage?, commit, verdict, report?, time?, round?, limits?, ref?}]`：`verdict` 须为规则表 `verdicts.pass`／`verdicts.fail` 之一 |
| `obligations` | `[{id, dispatch, fulfilled, ref?}]`：可选；给了就优先于按回报推算义务是否落实 |
| `open_questions` | `[{id, task, stage?, time?, answered, ref?}]`：不写 `stage` 表示挂在整个任务上 |
| `stops` | `[{scope, words?, time?, released, ref?}]`：`scope` 为线名，`"*"` 表示全线 |
| `baseline` | `[{task, stage?, line?, status, refs?, surveyed_at?, confirmed, ref?, …}]`：记录体系建立之前就有的任务的初始状态；其余字段原样带到输出 |
| `commits` | `{提交号: true/false}`：调用方探测的提交是否存在；缺项表示未探测，不报 A1 |
| `link_issues` | `[{task, stage?, detail, ref?}]`：调用方核对关联时对不上、因而没有交进来的记录（如验收写的回报号不存在） |
| `as_of` | ISO 时间；只用于 A6 时限提示 |

## 输出

`progress.json` 的 schema 为 `dtk-progress-view-v1`：`{schema, rules, as_of, rows}`。每行有 `task`、`stage`（无阶段时为 `—`）、`line`、`status`、`main_status`、`source`（`records` 或 `baseline`）、`blocked`、`basis`（`[{kind, ref}]`）、`findings`（`[{id, level, text, detail, refs}]`）和 `baseline`。`progress.md` 是同样内容的表格。两份文件都不含百分比、自报进度或预计完成时间。

## 状态怎样派生

**轮次**：同一“任务＋阶段”以最新派工单开启本轮；没有派工单时以最新的无单回报为界。状态只看本轮，更早轮次的记录只出现在不一致检查里。

**主状态**，按顺序取第一个成立的（顺序写在 `dtk/progress_rules.json`）：

1. 验收通过：本轮最新回报有绑定它的通过结论；
2. 退回返工：该回报验收不通过，或其办理结果属于 `returned_outcomes`；
3. 已回待验；
4. 已派未回；
5. 本行没有派工单和回报时，取 `baseline` 的状态；
6. 未派工。

**叠加标记**：任务或阶段挂有未答复的待用户决定问题时标“等你决定”，不限主状态。承办线或全线有未解除的停工令时标“停工”，只作用于未派工、已派未回、退回返工和不确定；已回待验与验收通过不受影响。有叠加标记时 `status` 显示它，`main_status` 保留底下的状态。

**哪条验收算数**：写了 `report`（回报号）的验收只绑那一份回报，回报号与提交号都须相符，**不会**按提交号套到同提交的其它回报上。没写回报号的验收按提交号绑本轮最新回报，多条时取最新一条。带 `limits` 的验收照结论判定状态，限定范围以“验收限定”写进依据。写明回报号、验的是本行更早回报的验收只进依据，不改状态。

**不一致检查**（`findings`）：

| 编号 | 级别 | 含义 |
|---|---|---|
| A1 | 错误 | 回报写的提交号在仓库里不存在（以调用方给的 `commits` 为准） |
| A2 | 错误 | 验收绑的提交号不是最新回报的提交号（验的是旧版） |
| A3 | 错误 | 有验收记录但没有任何回报 |
| A4 | 错误 | 有回报但找不到对应派工单 |
| A5 | 错误 | 派工单带的义务在回报中没有落实 |
| A6 | 提示 | 派出后超过提示时限仍无回报；默认关闭（规则表里 `hours` 为 `null`），且须给 `as_of` |
| A7 | 提示 | 初始状态未经用户确认 |
| A8 | 错误 | 任务登记的当前阶段早于已有记录的阶段，或记录引用了登记里没有的任务／阶段 |
| A9 | 错误 | 调用方为本行交了 `link_issues`：该记录对不上，未计入状态 |

## 规则是数据

状态、叠加标记与检查项都列在 `dtk/progress_rules.json`（schema `dtk-progress-rules-v1`）。改状态名、调顺序、改 `returned_outcomes` 或结论用词、设 A6 的 `hours`，都不用动代码。`when` 字段只能写 `dtk/progress.py` 里已有的判定函数名，未知名称在读表时即被拒绝。

## 限制

- 结论只取决于交进来的记录。它不查 git、不查数据库：提交是否存在、验收是否真对得上它写的回报，都由调用方核对（`commits`、`link_issues`）。
- A9 不会自己发现关联错误，只把调用方的发现挂到对应行。
- 状态名、检查项文字与 Markdown 表头都是中文。
- 它只报告状态，不决定下一步做什么，也不授权派工或验收。
