# 接入指南

[English](../integration-guide.md) | 简体中文

## 1. 准备什么

- Python 3.11 或更高（标准库 `sqlite3` 须带 FTS5；CPython 官方发行版自带）。
- Git（孤儿检查与收尾回填要读固定提交）。
- 一个**在任何 Git 工作树之外**的交接目录，存放收件原件和收件库（`receipts.sqlite3`）。脚本默认拒绝把交接目录放进工作树，防止办理文件混进代码或文档仓。
- 一份项目配置 `dtk.json`，以及义务目录与范围目录（可从 `examples/library/` 复制改写）。

工具包不需要安装：在仓库根目录用 `python -m dtk`，或把 `dtk/` 复制进你的项目、加入 `PYTHONPATH`。

## 2. 配置逐项说明

配置是 JSON，相对路径以配置文件所在目录为基准。未写的项取 `dtk/config.py` 里的默认值。

| 键 | 说明 | 默认 |
|---|---|---|
| `schema` | 固定 `dtk-config-v1` | 必填 |
| `project` | 项目名，只作显示 | |
| `domains` | 领域键列表。收件 `domains` 只能取这些值。须为小写英文、数字、下划线或连字符（它们会用作目录册号） | 必填 |
| `deliverables` | 交付物 → 相关领域列表，第一个为主领域。范围索引按交付物过滤片段，待核计数按其领域计 | `{}` |
| `task_deliverables` | 任务号 → 默认交付物，开工简报没有工作包时回退用 | `{}` |
| `default_deliverable` | 再回退的交付物 | 第一个交付物 |
| `task_pattern` | 任务号正则 | `[A-Za-z][A-Za-z0-9-]*` |
| `paths.handoff` | 交接目录。环境变量 `DTK_HANDOFF_DIR` 或命令行 `--handoff-dir` 优先 | 无 |
| `paths.obligations` | 义务目录 | `obligations` |
| `paths.scope` | 范围与目录 | `obligations/scope` |
| `paths.claims` | 裁决清单 JSONL（可选）：`rule_ids` 校验与 `search` 用 | 无 |
| `paths.search_concepts` | `search` 的问法概念表（可选） | 无 |
| `paths.cache` | 范围索引缓存目录 | 系统临时目录 `dtk-scope/` |
| `intake.forbid_handoff_in_worktree` | 交接目录不得在 Git 工作树内 | `true` |
| `intake.max_bytes` | 单件上限 | 1 MiB |
| `intake.due_minutes` | 首次处置期限（分钟）`{"urgent":15,"normal":120}` | 同左 |
| `intake.open_default_review_hours` | 未决件缺回看点时的默认回看间隔 | 24 |
| `ledger.major_marker` / `minor_marker` / `open_marker` | 标题里的类别标记 | 【主要】【次要】【未决】 |
| `ledger.open_phrase` | 整句匹配即记为未决的正则 | 以后再说、暂缓、之后再定、等…再定 |
| `ledger.fragment_boundary` | 自动片段边界正则 | 中英文句读与换行 |
| `relations.hint` | 提示可能有沿革的字样；声明 new 时出现须 `--confirm-new` | 更正、纠正、取代、替代、改为、改成、修正、不再、补充 |
| `relations.previous` | “更正上一条”类句式 | |
| `matching.prompt` | 匹配指令文件 | `dtk/prompts/dispatch-v4.txt` |
| `matching.prompt_version` | 指令版本名，进附件元数据与统计表 | `dispatch-v4` |
| `matching.model` | 模型名，只记入元数据；真正调用哪个模型由匹配器决定 | `unspecified` |
| `matching.limits` | 两档上限 | `{"must":12,"maybe":12}` |
| `matching.full_catalog_chars` | 目录总字符不超过此值就一次给全目录 | 80,000 |
| `matching.book_rows` | 超阈值分册时每册行数 | 32 |
| `matching.page` | 首屏与附件分页条数 | 6 |
| `matching.timeout_seconds` | `dispatch tick` 的默认等候上限 | 300 |
| `matching.answer_clip` 等 | 目录行里答复、问题的截断长度；短答（少于 16 字）随问题展示到 200 字 | 70 / 70 / 200 |
| `handling.secretary` | 办理登记的首办人（唯一能首次领取匹配请求的承办人）；留空则派工走文件领取的简易模式 | `null` |
| `handling.fallbacks` | 后备人列表（写明原因可接管），不得含首办人 | `[]` |
| `handling.db` | 办理库文件名，相对派工根 | `handling.sqlite3` |
| `clauses.dir` | 正式条款数据目录（见[正式条款数据](#正式条款数据)）。设了即启用正式条款一路；留空则派工只走近期裁定一路 | `null` |
| `clauses.prompt` / `prompt_version` / `prompt_sha256` | 条款读取指令文件、版本名，以及可选的指令摘要（设了就核对，不符不出请求） | `dtk/prompts/clause-reading-v2.txt` / `clause-reading-v2` / 不核对 |
| `clauses.model` | 这一路的模型名，只记入元数据 | `unspecified` |
| `clauses.top` | 清单取查表排名前多少条（常驻条款另加） | 150 |
| `clauses.limits` | 这一路两档上限，与 `matching.limits` 分开 | `{"must":12,"maybe":12}` |
| `clauses.label` | 这一路在提示与报错里的称呼 | 正式条款 |
| `clauses.manifest_schema` / `manifest_limits` | 每份请求清单的 schema 名；是否把上限写进清单（关掉时校验按 12/12） | `clause-request-v1` / `true` |
| `brief.max_chars` | 首屏与开工简报的总字符上限 | 1,400 |
| `brief.blocks` | 开工简报里固定出现的提示行（项目自定） | `[]` |

## 3. 目录约定

```
<项目>/dtk.json
<项目>/obligations/
    obligations.jsonl          义务：{"id","ruling":["r-xxxxxxxx"],"text"}
    non-obligations.jsonl      豁免：{"ruling","category","reason","successor"?}
    fragment-claims.jsonl      片段认领：{"receipt","source_sha256","fragment","kind","ref"|"reason"}
    fragment-breaks.jsonl      追加片段边界：{"receipt","source_sha256","offsets":[…]}
    question-events.jsonl      触发事件：{"id","at","evidence"}
    intake-policy.json         {"enforce_domains":[]}
    inventory.jsonl            孤儿检查入口：{"deliverable","root","modules":{"entries","directories"},"documents":{…}}
    module-dispositions.jsonl  孤儿处置：{"deliverable","commit","path","status","reason"}
    edge-resolutions.jsonl     补边：{"deliverable","commit","columns","entries","file","hole","targets","blobs","reason"}
<项目>/obligations/scope/
    sources.jsonl              人读过并拆了片段的原件
    pending.jsonl              未整理原件（sync 生成，勿手改）
    pre-cutover-receipts.jsonl 可选：关系声明强制前已落盘的过渡原件，字段同 pending（见下）
    fragments.jsonl            片段：{"id","anchor","quote","summary","topics","kinds","state"}
    relations.jsonl            片段级关系：{"old","new","mode","topics"}
    receipt-relations.jsonl    原件级沿革回填：{"old","new","kind","basis","scope"?}
    concepts.json              {"terms":{话题:[同义词]},"parents":{话题:[上位]},"paths":{路径前缀:[话题]},"path_aliases":{},"exclusions":[]}
<交接目录（工作树外）>/
    requests/<收件号>.json     原件
    receipts.sqlite3           收件库（回执、待拆台账）
```

**过渡原件**：项目在开始强制“新裁定须声明与旧件的关系”之前已经收下、尚未编进目录的原件，可以按“原件号＋原字节 SHA-256”登记在 `pre-cutover-receipts.jsonl`。接收端重放这些原字节时不再要求补声明（只保留待核身份，不赋予关系或裁定效力）；同号改了字节的不享受过渡处理；与 `sources.jsonl`/`pending.jsonl` 重号或摘要格式不对时整体报错。它们与 `pending.jsonl` 一样进目录和待核积压，`sync` 不会重复编入。原件若含“更正”等字样但经人核对确属新事项，可在目录行加 `"reviewed_new": true`，不再提示“可能已被更正”。

`fragments.jsonl` 的 `quote` 须在对应原件答复里**唯一**出现；`state` 用 C（用户确认）/ B（执行基线）才算现行，P/Q/S 只作提示。

### 正式条款数据

只在设了 `clauses.dir` 时需要（见[概念第 13 节](concepts.md#13-正式条款一路可选的第二路)）。示例项目在 `examples/library/clauses/` 有一套完整数据。

```
<clauses.dir>/
    clauses.jsonl      条款：{"anchor":"<路径>#<编号>","domain","title","scope","state","points":[{"state","text"}],"successors":[]}
                       state 为 S 的条款不进清单，编号按 successors 转向
    redirects.jsonl    可选：{"old","to":[锚],"kind","note"}，例如合并重复登记的旧锚
    vocabulary.json    {"version","tags":[{"id","class","name","includes","excludes","synonyms","related"?,"paths"?}]}
                       id 前缀 d. 交付物（须对应配置里的交付物）、m. 模块或目录（paths 为 glob）、c. 概念
    labels.jsonl       {"anchor","tags","basis","insufficient"?,"text_sha"?}；basis 须逐字出现在条款里
    supplement.jsonl   可选：{"anchor","tags","basis","source","by","date"}，只加不减
    grades.jsonl       可选：{"anchor","grade":"主要|次要","basis","by"}；未登记的为“未分级”
    questions.jsonl    可选：{"anchor","source","question","quotes"?}，条款当时所答的问题与原话
    relations.jsonl    可选：收件→条款更正关系 {"old":条款锚,"new":收件号,"kind":"replace|narrow|supplement","scope","basis","by","date"}
```

`python -m dtk --config dtk.json clauses check` 校验以上全部数据并打印摘要（条款数、转向数、词表规模、同义词冲突、已定主次数、按领域的标签不可用条款、更正关系）；更正关系有问题时退出码为 1，包括关系里的收件尚未进目录的情形。`clauses preview --package 工作包.json` 不调模型，显示工作包解析出的标签，以及查表会放进 must、maybe 和常驻的条款。

## 4. 命令

所有命令形如 `python -m dtk --config dtk.json <命令>`（或设环境变量 `DTK_CONFIG`）。出错时退出码 1，错误信息写到标准错误。

### 收件

| 命令 | 用途 |
|---|---|
| `submit --type ruling --line L --domain D --subject … --witness … --session … --question … --answer … --receipt-relation new` | 按字段生成并交件。局部改用加 `--receipt-relation narrow --related-receipt <旧号> --relation-scope "…"`；有更正字样但确为新事项加 `--confirm-new`；未决加 `--ruling-kind open --review-at …` 或 `--trigger …`；解除未决加 `--resolves <号>` |
| `submit --request file.json` | 导入已写好的原件（字节原样保存） |
| `receive --all-local` / `receive --id <号>` | 维护方接件入账（校验、登记回执、补写待拆行） |
| `pending [--domain D] [--line L] [--all] [--json]` | 待并入、退回、紧急与过期收件 |
| `resolve --id <号> --status answered --result "…"` | 回填处置；`published` 须给 `--doc-ref --doc-path`；终态不可改口 |
| `witness-check --witnessed yes --request-id <号>` | 收尾时的亲见门禁：说亲见了用户答复，就必须已交对应 ruling |

### 对账与门禁

| 命令 | 用途 |
|---|---|
| `ledger check [--as-of 时刻] [--out 文件]` | 只读对账，输出 ledger、coverage、issues、preview |
| `ledger rebuild` | 只补缺行，冲突与多余行留着报出 |
| `gate [--domain D …]` | 门禁报告（模式、软提醒、对账）；给 `--domain` 时按开关实际检查，被挡则退出码 1 |
| `relations --check 回填.jsonl [--emit 合成清单]` | 校验原件沿革回填（连同已有登记和原件声明） |

### 范围、目录与匹配

| 命令 | 用途 |
|---|---|
| `sync` | 把已接件的 ruling 机械编入 `pending.jsonl` |
| `scope --deliverable X --path P --topic T [--page N] [--json]` | 按工作对象查现行片段；`--fragment ID` 看逐字原话；`--history` 看被取代的；`--pending` 列待核；`--since 上次.json` 只看增删 |
| `scope --observe <原件号> --task T --repo R --base SHA --head SHA` | 收尾回填：把本次差分的路径记为该原件“曾参考”，供日后路径查询给出线索 |
| `score --inputs 工作包.jsonl --answers 答案.jsonl --out 评分.json` | 给范围索引这一路评分 |
| `match prepare/replay/score --trial 新目录 --packages 工作包.jsonl [--answers …]` | 离线批量匹配试验：prepare 写请求；匹配器写结果后 replay 生成附件；score 逐级定位漏件 |
| `clauses check` | 校验正式条款数据与“收件→条款”更正关系（见[正式条款数据](#正式条款数据)） |
| `clauses preview --package 工作包.json` | 不调模型，显示工作包的标签与条款查表结果 |

### 派工

| 命令 | 用途 |
|---|---|
| `dispatch init --root R` | 建派工根（含标记文件） |
| `dispatch start --root R --order O` | 草稿定稿后调用：生成请求并发布领取信号；重复调用安全 |
| `dispatch claim --root R --order O --attempt N` | 匹配宿主领取；`launch=false` 表示已领取或已终结，不要重复启动 |
| `dispatch finish --root R --order O --attempt N` | 宿主确认匹配进程结束后调用；首轮未完成自动建第二次尝试 |
| `dispatch tick --root R --order O --attempt N [--timeout 秒]` | 目录事件或失联补查：有结果就结束，到期按超时结束，否则返回等待 |
| `dispatch run-matcher --root R --order O [--matcher fake\|command:…]` | 便捷入口：领取 → 调匹配器 → finish |
| `dispatch seal --root R --order O` | 生成最终派工单 `jobs/O/dispatch.json`；匹配待办或尚无附件不放行 |
| `dispatch read-back --root R --dispatch jobs/O/dispatch.json --evidence-root R --out 回执.json` | 工作线复读附件：核路径在登记目录内、摘要相符、属于本单、匹配完成，写读回回执（只证明可读，不算“已读”） |

配置了 `handling.secretary` 时进入**办理登记模式**（下列命令只在此模式可用，`claim`/`finish` 的行为也随之改变）：

| 命令 | 用途 |
|---|---|
| `dispatch status --root R [--order O]` | 列未领取的请求，或某单各次尝试的状态 |
| `dispatch claim --root R --order O [--actor 首办人]` | 首办人领取，返回代次；已有承办人或已办结则拒绝 |
| `dispatch takeover --root R --order O --actor 后备人 --reason "…"` | 后备人写明原因接管，代次加一，原领取记“撤销” |
| `dispatch submit --root R --order O --actor A --generation G --result 结果.json` | 交本代结果；不是当前承办人或代次不符记“迟到结果”、不采用；采用后立即生成附件 |
| `dispatch submit … [--result 结果.json] --clause-result 条款结果.json` | 启用正式条款一路时：两路的本代结果同一次提交（`--result` 与 `--clause-result` 至少给一个） |
| `dispatch finish --root R --order O` | 凭办理库里已采用的结果重放附件投影（崩溃恢复用） |
| `dispatch verify --root R --order O [--dispatch …] [--evidence-root …]` | 发送前校验：正文须与封单登记一致，附件可读、属于本单、匹配完成 |

`jobs/O/draft.json` 形如 `{"sequence":1,"envelope":{"id":O,"task":T,"line":L,"instruction":"…"}}`；`jobs/O/package.json` 形如 `{"id":O,"task":T,"deliverable":X,"domain"?:D,"paths":[…],"topics":[…],"goal":"…"}`。`envelope` 里其它字段原样保留。

启用正式条款一路时，`package.json` 还可带 `"tags":[…]`（词表编号）；派工目录另有 `run-N/clauses/`（条款请求、清单与结果）、`clauses-N.json`（第 N 次正式条款一路结论）、`adopted-N/`（办理登记模式下已采用结果的原字节，`finish` 只从这里读）以及需要时的 `ungraded-clauses.json`。

### 回报与统计

| 命令 | 用途 |
|---|---|
| `review receive --db 统计库 --dispatch jobs/O/dispatch.json --report 回报.json --evidence-root R` | 校验并入账最终回报的相关性判定 |
| `review table --db 统计库 --out 表.md` | 只读汇总成统计表 |

回报形如 `{"id":"…","dispatch_id":O,"final":true,"relevance":{"must":[["原件号","用上了"],…],"missing":[],"maybe_used":[]}}`。

### 其它

| 命令 | 用途 |
|---|---|
| `orphans --deliverable X --commit <完整 SHA> [--stdlib-markdown]` | 孤儿模块与文档清单 |
| `search "问法" [--domain D] [--include-history]` | 裁决清单检索（取代链自动跳到现行条款） |
| `brief --task T [--line L] [--package 工作包.json]` | 有上限的开工简报；默认先对交付物领域跑拦截开关，`--no-gate` 跳过 |

进度视图有独立入口，不读 `dtk.json`：`python -m dtk.progress --records 记录.json [--rules 规则表.json] [--out 目录]`。详见[进度视图](progress-view.md)。

## 5. 接进自己的派工流程

推荐的接缝位置：**派工草稿定稿之后、现有发送检查之前**。

1. 派发方写好 `draft.json` 与 `package.json`，调用 `dispatch start`。
2. 匹配宿主（原项目是常驻的“秘书”会话）收到信号文件 `signals/O-1.json` 后 `claim`，`launch=true` 才启动匹配器；匹配器写 `result` 路径。
3. 宿主确认进程结束后 `finish`；失联或期限到用 `tick` 兜底。首轮未完成自动补跑一次，两次请求字节相同。
4. `seal` 得到最终派工单；把它交给你自己的发送器。**发送器若对正文做授权摘要核对，须按附加了附件引用后的最终正文登记**，原草稿的摘要不能批准附加内容后的正文。
5. 执行方开工前按正文里的路径读附件并核 SHA-256；收尾时在最终回报里填 `relevance`；你的收件端调用 `review receive`（可以放在你自己的回报事务里，`dtk.review.capture` 是纯函数）。

**停工接缝**：`Match(cfg, root, order, gate=…)` 接受任何有 `check(line)` 方法的对象，停工时抛异常即可。默认 `FileStopGate` 读派工根下的 `stops.json`（`{"stopped":["*"]}` 全局停工，或列线别）。`start`、`claim`、`seal` 都先查停工：停工期间不新领取、不补跑、不封单；已在途的结果可以收。原项目把这一步接在自己的受控通道控制端上，本仓库没有搬那部分。

**办理登记模式**（`dtk.handling.Handling`，传给 `Match(..., handling=h)`）：适合匹配由常驻会话或多人轮值承办的部署。请求在 `start` 时登记，同一（单号, 尝试号）只能绑定一份请求字节；只有首办人能首次领取，后备人写明原因可接管，每次领取或接管代次加一；交结果须是当前承办人且代次相符，否则记“迟到结果”不采用；已采用的结果只能原样重交。领取与接管受停工约束，交结果不受（在途结果可以落库，但停工期间不能封单）。`seal` 在办理库登记（单号 → 最终正文摘要、附件摘要），同单不可改；**你的发送器发送前调用 `Handling.verify_dispatch(envelope, evidence_roots)`**，正文被改过、附件不在登记目录、附件属于别单或匹配待办都会被拒。

`Handling` 留了两个回调：`notify(order, attempt, digest)` 在新请求待领取且所在线未停工时调用一次（原项目是给秘书信箱投指针）；`witness(actor, action, key)` 在每次领取、接管、交结果前调用，抛异常即拒绝。原项目用它从承办会话自己的原生日志里核出带随机号的那条命令（“实名调用见证”），以防冒名领取；这与本机会话日志格式绑定，未迁入，默认不核。没有接 `witness` 时，`--actor` 只是自报身份，**不要把它当作身份认证**。

**机制概念**（`dtk.concepts`，可选）：项目若登记了机制及其验收判据，可对工作包调 `select()`，在自己的流程生成附件字典时用 `attach()` 把结果附进去，收尾时对工作线的差异文件和探针读数调 `review()`。`dispatch` 不调用这些函数，接在哪里由你决定；注意 `finish` 会按摘要发布附件，之后再改的内容不属于封单的附件。详见[概念第 14 节](concepts.md#14-机制概念与证据复核库-api)。

**授权**：匹配完成只表示阅读材料已备齐，不产生派工权。谁能派、能否发送、何时停工，仍由你的流程决定。

## 6. 接真实的小模型

匹配器接口只有一个约定：读纯文本请求，在请求里写明的“结果路径”写一个 JSON 对象 `{"must":[…],"maybe":[…]}`。两种接法：

- **命令行**：`--matcher "command:<命令模板>"`，模板里的 `{request}`、`{result}` 换成绝对路径。命令以非零退出或没写结果文件，都按“未完成”处理并补跑一次。示例：

  ```powershell
  pip install anthropic
  python -m dtk --config dtk.json dispatch run-matcher --root R --order O --matcher "command:python examples/matchers/anthropic_messages.py {request} {result}"
  ```

  `examples/matchers/anthropic_messages.py` 用 Anthropic 官方 Python SDK 调 `claude-haiku-5-5`（原项目最终选定的后台小模型是 Haiku 5.5），凭据由 SDK 从环境读取；拒答、截断或回复不是 JSON 时不写结果文件。
- **Python**：继承 `dtk.matcher.Matcher` 实现 `match(request_text) -> dict`，或覆盖 `run(request_path, result_path)`，再调用 `Match.run_matcher(n, matcher)`。

几条原项目验证过的做法：

- **一次给全**：请求是单个纯文本文件，指令、工作包、全目录都在里面，模型不必分段重读、逐件打开（原项目从多文件改为单文件后，每包工具调用从 7–9 次降到 4–6 次）。
- **不让模型判取代**：指令里明说“不要临场判定哪条已被取代”；取代交给登记。
- **两档、只让 must 进首屏**：小模型倾向多选；把拿不准的放 maybe，首屏只给 must。
- 在 `matching.model` 与 `matching.prompt_version` 里写清模型与指令版本，统计表按版本分组，换模型或改指令后能对比“不相关”占比。
- 换模型、改指令或目录结构后，用留出题重跑（`match score`），再决定是否启用。

## 7. 已有项目怎样起步

1. 先把历史裁定逐件补成收件（`submit --request`），`receive --all-local` 入账，`sync` 机械编目录。不必先逐件人工拆分——目录本身就能让匹配器看到每一件。
2. `ledger check` 看积压：未覆盖片段、到期未决、缺归属的主要裁定。按即将开工的工作包分批整理，每批只读相关原件，一次填片段、范围、取代关系和义务。
3. 已知的更正、局部改用、补充关系，写进 `receipt-relations.jsonl` 并用 `relations --check` 校验。
4. 写一批工作包和标准答案，留一部分给出题人私存，作为留出题。
5. 某领域积压清零、留出题达标后，再考虑对该领域开启拦截。
