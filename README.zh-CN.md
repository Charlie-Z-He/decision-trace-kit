# decision-trace-kit

[English](README.md) | 简体中文

把“用户说过的决定和讨论过的事”入账、对账，并在派工前把**真正相关的那几条**连同原话交给执行方的一套脚本和规程。

它要解决三件事（来自原项目用户的原话）：

1. **避免遗漏**过往决策或者讨论过的东西；
2. **避免记录太多而参考不到真正相关的那个**；
3. 与此同时，**避免 token 浪费**。

对应的做法：每条裁定一进门就入账，按原话片段算覆盖，不靠人记得补登（防漏）；派工前由一个小模型读一页机械目录挑原件号，脚本再按登记的取代关系出原文，首屏有上限，只有“必须看”进首屏（防淹没）；索引、去重、校验、排序都在本地脚本里做，模型只读目录和实际展示的内容（省 token）。

只依赖 **Python 3.11+ 标准库**（SQLite 需带 FTS5，CPython 官方发行版自带）。`markdown-it-py` 可选，仅让孤儿检查的 Markdown 解析与 CommonMark 完全一致。

## 整体流程

```
用户裁定 ──submit──▶ 交接目录 requests/<收件号>.json ──receive──▶ 收件库
   │                    （同一事务写待拆台账行）                       │
   │                                                                  ▼
   │            ledger check：按原话片段对账 ── 未覆盖 / 未决到期 / 账源不符
   │            （拦截开关按领域开启；默认只报告）
   ▼
sync：机械编目录（标题、所答问题、答复、领域）      人读过的原件 → 片段、适用范围、取代关系
   │                                                                  │
   ▼                                                                  ▼
派工草稿 + 工作包 ──dispatch start──▶ 纯文本请求（指令 + 工作包 + 全目录）
                                         │  匹配器（小模型；示例里是确定性假匹配器）
                                         ▼  只回 {"must":[编号], "maybe":[编号]}
              dispatch finish：剔除坏编号 → 并入脚本按范围取到的片段 → 按登记沿革转向现行件
                                         ▼
              随单附件（逐字原话、出处、沿革说明）+ 首屏“必读共 N 条，本页 K 条”（≤1,400 字）
                                         ▼
                         dispatch seal ──▶ 派工单（附件路径与 SHA-256 附在正文末尾）
                                         ▼
       [可选的办理登记：实名领取、接管代次、迟到结果不采用、发送前核对封单正文]
                                         ▼
       工作线最终回报：对每件必读判“用上了／相关但没改变做法／不相关”，另报缺件
                                         ▼
              review receive（缺判、多判退回；重复只记一次）──▶ review table：统计表
```

## 五分钟上手

```powershell
git clone <本仓库> decision-trace-kit
cd decision-trace-kit
python examples/library/drill.py
```

演练在一个新的临时目录里跑完整条链：提交 5 条虚构裁定和 1 个未决问题 → 对账（指出一段三项要求的原话只登记了两项）→ 演示拦截开关 → 机械编目录 → 两张派工单的匹配、随单附件和首屏（一张演示局部改用与补充，一张演示完全取代）→ 两份回报（先交一份缺判的被退回）→ 统计表 → 按示例答案评分 → 办理登记（领取、接管代次 1→2、旧代次结果不采用、封单前送发被拒、封单后校验通过、工作线读回附件）→ 停工接缝。

演练还包含正式条款一路：首屏里条款与收件并列、办理登记模式下两路结果一次交回、条款一路两次失败仍照发并标明待办、没有可用标签的工作包在写出任何文件前被拒。

控制台不是 UTF-8 时（例如中文 Windows 上的 Git Bash）中文输出可能乱码，设 `PYTHONUTF8=1` 或用 `python -X utf8` 运行。环境要求（Python 版本、硬链接、交接目录不得在 Git 工作树内等）见英文 README 的 Requirements 一节。不需要模型或网络。

控制台只显示文件名。想指定文件放在哪里，用 `--out` 给一个不在 Git 工作树内的新目录：`python examples/library/drill.py --out <新目录>`。

跑测试：

```powershell
python -B -m unittest discover -s tests
```

共 124 项。系统代码页不是 UTF-8 时（例如中文 Windows），先设 `PYTHONUTF8=1`：有一项全文检索测试按 UTF-8 读子进程的提示，否则会失败。

用虚构图书室的记录生成进度视图（写出 `progress.md` 与 `progress.json`）：

```powershell
python -B -m dtk.progress --records examples/library/progress/records.json --out <输出目录>
```

在你的项目里用：复制 `examples/library/dtk.json` 改成自己的领域、交付物和任务映射，建好 `obligations/` 与 `obligations/scope/` 目录，然后

```powershell
python -m dtk --config dtk.json submit --type ruling --line desk --domain lending --subject "…" --witness "…" --session "…" --question "…" --answer "…" --receipt-relation new
python -m dtk --config dtk.json ledger check
```

### 检索一个文档目录

全文检索可以单独用，不需要裁定，也不需要交接目录。在一个新目录里放两个小文件：

```markdown
<!-- corpus/guide/lending.md -->
# 借阅守则

## 借期
图书借期 21 天，儿童绘本借期 14 天。见 [提醒](reminders.md)。
```

```markdown
<!-- corpus/guide/reminders.md -->
# 提醒

## 逾期提醒
逾期提醒只发邮件，到期一周后发出。
```

在 `corpus/` 旁边放一份配置，存为 `fulltext.json`：

```json
{
  "schema": "dtk-config-v1",
  "domains": ["lending"],
  "fulltext": { "root": "corpus", "index": "cache/fulltext.pkl" }
}
```

把仓库根目录加进 `PYTHONPATH`，然后：

```powershell
python -B -m dtk --config fulltext.json fulltext build
python -B -m dtk --config fulltext.json fulltext query "逾期提醒发邮件吗"
python -B -m dtk --config fulltext.json fulltext build --incremental   # 改过文件之后
```

查询输出 `1. guide/reminders.md ｜文档 ｜小节「逾期提醒」`：依次是路径、权威分级（默认叫“文档”）和最相关的小节。加 `--json` 可看分数和命中的词。

## 可选部分

以下三部分可以单独用，也可以接进上面的流程，都不需要模型。

- **正式条款一路**：收件记录的是裁定当时的原样；已经整理进条款文档的更早裁定不在收件目录里。设了 `clauses.dir`，每张派工单在同一次领取里多一份请求：脚本按标签查表（标签词表加邻接概念）给出候选条款，匹配器在独立的 must／maybe 名额内选，两路合成一份附件、一个首屏。两路分别重跑；条款一路仍失败时照发并标“正式条款匹配待办”，收件一路失败则同以前一样不放行。演练里都有。限制：召回取决于标签质量，工具包不带条款标注工具。见[概念第 13 节](docs/zh-CN/concepts.md#13-正式条款一路可选的第二路)。
- **机制概念与证据复核**（`dtk.concepts`，库 API）：从项目自己的机制表里挑出本任务必须交的验收判据，作为必读附入；收尾时把每条判据判为已验证、已说明（不适用且写明理由）、已改动或待证。探针读数只有文件摘要相符、且开关两侧都有数值才算证明。没有命令行入口，机制表与证据由调用方提供。见[概念第 14 节](docs/zh-CN/concepts.md#14-机制概念与证据复核库-api)。
- **进度视图**（`python -B -m dtk.progress`）：从派工单、回报、验收、停工和待决问题派生每个“任务＋阶段”的状态，不采信自报，并列出记录之间的不一致（A1–A9）。不读数据库、不调 git，记录由调用方交进来。见 [docs/zh-CN/progress-view.md](docs/zh-CN/progress-view.md)。

### 检索与核对工具

下面四样同样不参与派工。它们只读你的文件并给出报告，不替你选用、改动或删除项目里的任何东西。除可选的 `fulltext expand` 外都不需要模型。

- **全文检索**（`python -m dtk fulltext`）：把文档目录里的每个 Markdown 文件按标题切成小节，按问题排序，给出来源路径、小节标题和命中的词；已取代的裁决降权并指明后继。索引可以增量重建，也可以由本机服务常驻内存。见[集成指南第 8 节](docs/zh-CN/integration-guide.md#8-全文检索)。
- **登记表查询**（`dtk.assets` 的 `validate`、`find`、`impact`、`conflicts`）：由你声明代码里每项工作现行用哪个实现、它需要什么、提供什么；函数负责校验声明、查现行实现、列出一处改动会影响到哪些下游，并把声明的版本与你实际观察到的版本对照。见[集成指南第 9 节](docs/zh-CN/integration-guide.md#9-登记表查询与复核提示库-api)。
- **复核提示与取证**（`dtk.assets` 的 `candidate_notes`、`structure_hint`、`corpus_export`、`coverage`）：对一次改动给提示（入口消失或疑似更名、登记滞后、文件变得过大、带编号的文件复制），从固定提交按行取原文，对照“定义了什么、实际跑到什么、登记了什么”。只提示，不拦截。
- **检出盘点**（`dtk.worktrees.inventory`）：列出一个仓库的全部 Git 工作树，逐个说明为什么还需要人看一眼。没有清理操作。见[已知限制](docs/zh-CN/known-limitations.md#检索登记表与检出盘点)。

## 文档

| 文档 | 内容 |
|---|---|
| [docs/zh-CN/concepts.md](docs/zh-CN/concepts.md) | 收件与原话片段、义务与豁免、覆盖、次要与未决、取代关系、适用范围、两档匹配、随单附件与首屏、事后相关性、留出题盲测、孤儿检查、拦截开关 |
| [docs/zh-CN/progress-view.md](docs/zh-CN/progress-view.md) | 进度视图：记录格式、状态怎样派生、A1–A9 检查、规则表 |
| [docs/zh-CN/integration-guide.md](docs/zh-CN/integration-guide.md) | 配置逐项说明、目录约定、每个命令、怎样接进自己的派工流程、怎样接真实小模型 |
| [docs/zh-CN/design-notes.md](docs/zh-CN/design-notes.md) | 为什么这样设计，原项目实测数字，走不通的路 |
| [docs/zh-CN/known-limitations.md](docs/zh-CN/known-limitations.md) | 没做的事、来源里仍有分歧的地方 |
| [docs/zh-CN/provenance.md](docs/zh-CN/provenance.md) | 来自原项目的哪部分，哪些迁入、改动或略去 |
| [docs/zh-CN/docs-repo-policy-template.md](docs/zh-CN/docs-repo-policy-template.md) | 与脚本配套的文档仓维护规程（状态两轴、单一来源、体积、收件先于验收…） |

## 仓库结构

```
dtk/                 工具包（命令行入口 python -m dtk）
  intake.py          收件、回执、待办队列、亲见门禁
  ledger.py          待拆台账、片段覆盖、未决到期、拦截开关、门禁报告
  relations.py       原件级取代关系（完全取代／局部改用／补充）
  scope.py terms.py  按交付物、路径、话题反查已核片段（脚本这一路）
  catalog.py         机械目录、匹配请求、两档结果校验、合并、附件与首屏、逐级定位漏件
  clauses.py         正式条款数据：条款目录、词表、标签、主次、查表、更正关系
  clause_route.py    正式条款一路：请求、结果校验、并入随单附件
  concepts.py        机制概念：确定性选取、附入附件、证据复核
  progress.py        进度视图（python -m dtk.progress）；规则表 progress_rules.json
  matcher.py         可插拔匹配器：FakeMatcher（确定性）、CommandMatcher（外部命令）
  dispatch.py        派工前匹配流程（start/claim/tick/finish/seal），停工接缝
  handling.py        可选的办理登记：实名领取、接管代次、封单登记与发送前校验
  review.py          事后相关性入账、附件读回与统计表
  score.py           固定答案评分（严格／放宽，一对一）
  orphans.py         固定提交上的孤儿模块与文档
  search.py          裁决清单检索
  fulltext.py        全文小节检索：建索引、查询、本机服务、可选的模型扩词
  assets.py          登记表查询、复核提示、固定提交取原文（库 API）
  worktrees.py       Git 工作树的只读盘点（库 API）
  brief.py           有上限的开工简报
  sync.py            把已收裁定机械编入目录
  prompts/dispatch-v4.txt  匹配指令
  prompts/clause-reading-v2.txt  正式条款读取指令
examples/library/    虚构示例项目与演练脚本
examples/matchers/   接 Claude Haiku 5.5 的匹配器示例：anthropic_messages.py（唯一需要第三方包的文件）、
                     claude_cli.py（经 Claude Code 命令行）
tests/               单元与端到端测试（只用标准库）
docs/                英文文档；docs/zh-CN/ 为中文原文
```

## 来源

整理自一个由多个 AI 代理协作推进的非公开项目的协作工具；代码由 AI 模型按作者提出的需求、规则设计与验收标准编写。代码以其正式发布版为准，文档仓规程取自其治理文档。不含该项目的任何裁定原文、会话、主机或产品内容；示例数据全部新写。详见 [docs/zh-CN/provenance.md](docs/zh-CN/provenance.md)。

## 许可证

以 [MIT 许可证](LICENSE) 发布。Copyright (c) 2026 Charlie Z He。
