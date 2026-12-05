# 来源说明

[English](../provenance.md) | 简体中文

## 来源

| 来源 | 版本 | 用途 |
|---|---|---|
| 原项目文档仓正式版（防漏体系已并入） | 2026-11-29 的正式版 | **现行来源**：代码以此版的行为为准；文档仓规程也已对照此版（维护规则、协作约定、共用通则） |
| 原项目防漏体系候选分支 | 2026-11-29 的候选版 | 第一轮的来源；是正式版的祖先，二者之间的差异见下文“第二轮同步” |
| 原项目设计与验收材料 | 2026-11-28 至 11-29 的方案稿、复跑与评分记录 | 设计理由与实测数字 |

原项目是一个由多个 AI 代理协作推进的非公开项目，这里拆出的是它的协作基础设施。为与原项目彻底分开，本仓库不公开原仓库的地址与提交号。本仓库不含其任何裁定原文、会话号、线程号、主机名、本机路径、令牌、盲测题目与答案或产品设计内容；示例数据全部新写。

## 迁入的文件

| 本仓库 | 来源（`checks/`） | 改动 |
|---|---|---|
| `dtk/intake.py` | `intake.py` | 领域、期限、交接目录改由配置；去掉远端 Git 传输（`intake_git.py`）与正式文档引用核对；亲见门禁改为独立函数 |
| `dtk/ledger.py` | `obligation_intake.py`，`obligation_gate.py` 的豁免校验与归属提醒 | 类别标记、未决措辞、片段边界改由配置；义务改读 `obligations.jsonl`；去掉探针依赖与任务卡目录推断 |
| `dtk/relations.py` | `receipt_relations.py` | 提示字样改由配置；冻结原件目录改由配置 |
| `dtk/terms.py` | `scope_terms.py` | 未改逻辑 |
| `dtk/scope.py` | `scope_lookup.py` | 交付物→领域取自配置；缓存改按内容摘要寻址；去掉开工钩子里的项目专用推断与探针级回填 |
| `dtk/score.py` | `scope_score.py`，`secretary_tiers.metrics` | 未改逻辑 |
| `dtk/catalog.py` | `secretary_trial.py`、`secretary_tiers.py`、`receipt_selection.py` | 只保留 v4 派工口径；模型名、指令、上限、分册行数、页长改由配置；新增 `parse_request` |
| `dtk/dispatch.py` | `dispatch_match.py` | 控制端依赖换成停工接缝 `Gate`；新增 `init_root`、`run_matcher` |
| `dtk/review.py` | `reading_review.py`、`match_attachment_read.py` | 新增独立的 `receive()`（原在控制端收件事务里调用）；`read_back()` 来自 `match_attachment_read.py`，策略文件改为直接传入证据目录 |
| `dtk/handling.py` | `match_channel.py` | 办理表结构与状态规则照搬；控制端策略、秘书信箱、实名调用见证换成 `gate`/`notify`/`witness` 接缝；去掉控制端序号列；见下文 |
| `dtk/orphans.py` | `obligation_orphans.py`、`source_graph.py`（Python 部分）、`obligation_links.py` | 去掉 Node/TypeScript；`markdown-it-py` 改为可选并加标准库回退；入口改由清单给出 |
| `dtk/search.py` | `ruling_search.py` | 清单与概念表路径改由配置 |
| `dtk/brief.py` | `startup_brief.py` 的 `compact()` 与 `scope_lookup` 的简报部分 | 不再按 Git 远端与分支识别工作树；固定提示行改由配置 |
| `dtk/sync.py` | 无（新增胶水） | 原项目用一次性脚本从固定副本机械提取目录 |
| `dtk/matcher.py` | 无（新增） | 原项目由秘书会话起后台子代理；这里抽成可插拔接口 |
| `dtk/prompts/dispatch-v4.txt` | `work/obligations/scope/secretary/haiku-dispatch-v4.txt` | 只改标题行的版本名（去掉模型名） |
| `examples/library/drill.py` | 参照 `dispatch_match_drill.py` 的覆盖面重写 | 不再依赖控制端、文件队列桩和假工作线日志 |
| `tests/` | 参照 `obligation_intake_test`、`intake_test`、`receipt_relations_test`、`scope_lookup_test`、`secretary_trial_test`、`reading_review_test`、`ruling_search_test` | 夹具全部新写；原测试依赖原仓库的真实范围数据，无法直接搬 |

## 略去的部分及原因

| 来源 | 原因 |
|---|---|
| `channel_*.py`（受控通道控制端及其策略、SQLite 库、唤醒、回放等） | 与原项目本机部署绑定；按要求只在文档里写清接口（见[接入指南](integration-guide.md)第 5 节） |
| `intake_git.py` | 绑定原项目的远端收件仓与密钥；传输做成接缝 |
| `obligation_probes.py`、`obligation_replay.py`、`obligation_diff.py`、`evidence_verify.py` 的出处戳、`obligation_system_test.py` | 探针针对原项目的具体发布件和文档样本，难以通用化；写探针的方法见[已知限制](known-limitations.md) |
| `obligation_split_compare.py` | 双人独立拆分的比对脚本，依赖原项目的拆分稿格式；做法写进了规程 |
| `secretary_trial.py` 的 v1、paired-v1/v2、第三轮 v3 及回算入口；`secretary/` 下的旧指令与试验记录 | 试验史；只保留最终 v4 口径，试验结论写进[设计取舍](design-notes.md) |
| `scope_replay.py` | 绑定原项目的十二包对照与 tiktoken 计量；评分功能由 `score` 与 `match score` 提供 |
| `workflow.py`、`close_audit.py`、`route_lineage.py`、`framework_registry.py`、`task_lineage.py`、`project_overview.py` 等文档仓脚本 | 与原项目的任务表、路线登记、框架注册表格式深度绑定；通用的部分（收件、简报、检索）已迁入，规程写进[文档仓规程模板](docs-repo-policy-template.md) |
| `import_edges.cjs` | JS/TS 解析，需本机 Node 与 TypeScript |

## 第二轮同步（候选版 → 正式版）

两版之间共 8 次提交、`checks/` 下 20 个文件有改动。逐项处理如下。

**已同步**

| 来源改动 | 本仓库 | 测试或演练 |
|---|---|---|
| `receipt_relations.legacy_receipt_hashes`、`intake.py` 接收端改用它：关系声明强制前已落盘的原件按固定号与原字节摘要回读，不补声明；登记冲突或摘要无效报错 | `intake.legacy_receipts/legacy_receipt_hashes`，范围目录可选文件 `pre-cutover-receipts.jsonl` | `test_handling.PreCutoverTest` |
| `secretary_trial.Catalog`、`scope_lookup.build` 把过渡原件并入目录与待核积压；`receipt_relations main` 校验沿革时把它们算作已有原件 | `catalog.Catalog`、`scope.build`（并纳入索引缓存键）、`relations.check_file`；`sync` 不重复编入 | 同上 |
| 原件带 `reviewed_new` 时不再提示“可能已被更正” | `relations.Relations` | `test_reviewed_new_suppresses_hint` |
| `reading_review.read_attachment` 拆出：附件不可读报明确错误；附件带 `dispatch_id` 时须与本单一致 | `review.read_attachment`，`capture` 改为调用它 | `test_read_back` |
| `match_attachment_read.py`：工作线复读附件并写读回回执，同内容重放无害 | `review.read_back`、`dispatch read-back` | `test_read_back`、演练 4b、`test_cli_managed_dispatch` |
| `match_channel.py`：请求登记（同号只绑定一份字节）、首办人领取、后备人写明原因接管、代次、迟到结果不采用、已采用结果不可改、停工约束领取不约束交结果、封单登记、发送前校验 | `handling.Handling` | `test_handling.HandlingTest`（6 项）、演练 4b、`test_cli_managed_dispatch` |
| `dispatch_match.py` 的受管模式：`start` 后登记请求；`finish` 须凭已采用的本代结果；附件写 `dispatch_id`；`seal` 先要求已有附件、再登记封单 | `dispatch.Match(handling=…)`；“尚无附件不放行”两种模式都生效（来源亦然） | 同上，另有 `test_seal_before_send` |
| 收件入口的必填关系声明与 `--confirm-new` | 第一轮已迁入（候选版已有）；这一轮把“过渡原件”的处理写进[文档仓规程模板](docs-repo-policy-template.md)第 7 节 | 原有 `test_declarations_at_intake` |

**略去**

| 来源改动 | 原因 |
|---|---|
| `match_channel.check_draft`（草稿与工作包逐单授权）、`config` 的证据根与旧联络会话校验 | 依赖控制端的授权策略格式；授权归项目自己的派工通道 |
| `match_channel` 的实名调用见证（随机号、命令模板、日志核对） | 从本机会话原生日志核身份，与原项目部署绑定；留 `witness` 回调 |
| `match_channel.observe` 向秘书信箱投指针 | 依赖控制端信箱；留 `notify` 回调 |
| `channel_*.py` 的改动（桌面会话号别名、唤醒审计批量结案等） | 受控通道与本机桥接，按约定不搬 |
| `workflow.py`、`startup_brief.py` 按命令加载范围检索、缺模块时其余命令照常 | 两者都没有迁入（见上表“略去的部分”）；本仓库的范围检索在包内，`brief` 在范围目录缺 `sources.jsonl` 时本就跳过检索，不存在“缺模块”的情形 |
| `scope_lookup.register` 移到 `workflow.py` | 同上，属原项目命令行的组织方式 |
| `close_audit_test.py` 的改动、两份新增的说明文档（秘书接单要点、附件实读放行申请） | 前者属未迁入的收口审计；后者是原项目本机部署的操作单，含会话标识，不搬；可通用的接单顺序已写进[接入指南](integration-guide.md)第 5 节 |
| `receipt_relations_test.test_cutover_snapshot_and_replay`、`secretary_trial_test` 的改动 | 依赖原项目真实目录（固定版本号、270 件原件、真实原件号）；行为用新写的夹具覆盖 |
| 原项目在 `pre-cutover-receipts.jsonl`、`receipt-relations.jsonl` 里登记的真实数据 | 真实原件，不搬 |

**后续补入**：写这张表时仍在变动的“老条款标签词表、查表、合读”检索办法，后来已通用化为 `dtk/clauses.py` 与 `dtk/clause_route.py`，各模块开头的说明列出了改动。同一次更新还加入了 `dtk/concepts.py` 与 `dtk/progress.py`（及 `dtk/progress_rules.json`），见[概念第 14 节](concepts.md#14-机制概念与证据复核库-api)与[进度视图](progress-view.md)。

## 依赖

运行时只用 Python 标准库。可选：`markdown-it-py`（孤儿检查的 CommonMark 解析；没有时用标准库回退）；`anthropic`（仅 `examples/matchers/anthropic_messages.py`）。
