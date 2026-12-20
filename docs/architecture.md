# 候选架构｜由 Agent 加工，按证据更新学习状态

本文件保留初始设计与后续选型依据。假设一名学习者、本机可信 MCP 客户端、已有能处理文字和图片的 Agent。若主客户端仅支持远程 MCP，先验证连接方式再定部署。这里描述长期目标。当前实现是单用户 Web 服务和本机 stdio MCP 适配器，已落地的 17 个工具及数据边界见[使用说明](learning.md)，以下数据字典和接口示例是设计参考。

## 一、技术支持与边界

```mermaid
flowchart LR
    U[学习者 / 复核者] --> A[Agent 与 MCP 客户端]
    A -->|调用工具| M[MCP Server]
    M --> G[图谱导入与检索]
    M --> R[题目 作答 诊断 练习]
    M --> S[熟练度与推荐规则]
    G --> D[(SQLite)]
    R --> D
    S --> D
    R --> F[私有附件目录]
    U -->|可信确认| M
```

| 层次 | 首版建议与原因 | 何时重新选择 |
| --- | --- | --- |
| 理解与生成 | 已有 Agent 做 OCR、教材整理、题目切分、候选匹配、错因推断、出题。只交给它当前任务需要的材料 | 若模型不能可靠读公式或图表，先加原图对照和手动纠正；不要求服务端另配大模型密钥 |
| 协议 | Python + [官方 MCP SDK](https://github.com/modelcontextprotocol/python-sdk)，Pydantic 校验工具输入输出，首选本机 stdio | 远程使用改 Streamable HTTP，增加 TLS、授权、用户隔离、限流与附件访问控制 |
| 领域服务 | 同一进程的不同模块，负责 ID、校验、事务、授权、审计、规则计算。MCP 只做适配 | 若加入网页端，复用同一层业务规则；客户端不直接改数据库 |
| 主存储 | [SQLite](https://www.sqlite.org/foreignkeys.html) 启用外键、事务、WAL；有向边用关系表和[递归查询](https://www.sqlite.org/lang_with.html)遍历。适合本机、小规模读写和一致备份 | 多设备并发写入或集中账号管理时考虑 PostgreSQL。只有实际多跳查询成为瓶颈才评估图数据库 |
| 搜索 | 先限定学科、课程和版本，按节点 ID、中文别名、章节路径及邻居找候选，交给 Agent 比对题意 | 有标注集后比较候选召回率与错误挂载率，再考虑向量检索。向量索引可以从原文重建 |
| 规则 | 先用可解释等级与有效样本数，保留每次依据 | 积累足量正负样本和时间序列后比较 BKT 等模型与简单规则的预测、校准和推荐表现 |

MCP 解决工具调用和结构化交互。能否读图、题解是否正确、学生授权是否真实，都需由调用端能力和业务校验另行保证。启动开发前应先用目标客户端验证工具发现、中文字段、长文本、附件和确认交互。

## 二、存储设计

核心问题分开回答。**题目**描述要考什么，**作答**记录实际发生什么，**诊断**表达对这次表现的解释，**熟练度**是对多次有效证据的可重算摘要。错题本是按作答查询得到的视图，原题做对后仍保留过去的错答。

```mermaid
erDiagram
    COURSE ||--o{ GRAPH_VERSION : publishes
    GRAPH_VERSION ||--o{ NODE_REV : contains
    NODE_REV ||--o{ EDGE : source
    NODE_REV ||--o{ EDGE : target
    MATERIAL o|--o{ QUESTION : groups
    QUESTION ||--o{ QUESTION_NODE : tests
    NODE_REV ||--o{ QUESTION_NODE : tested
    QUESTION ||--o{ ATTEMPT : receives
    LEARNER ||--o{ ATTEMPT : makes
    ATTEMPT ||--o{ DIAGNOSIS : revises
    DIAGNOSIS ||--o{ EVIDENCE : supports
    NODE_REV ||--o{ EVIDENCE : concerns
    QUESTION ||--o{ PRACTICE_LINK : origin
    QUESTION ||--o{ PRACTICE_LINK : exercise
    LEARNER ||--o{ MASTERY : has
    NODE_REV ||--o{ MASTERY : summarizes
```

### 数据字典与约束

所有私有记录带所属空间，跨表引用同时检查空间。ID 由服务生成，导入节点另有课程内稳定外部 ID。时间以 UTC 保存，分开记录作答时间和入库时间。常用过滤、关联字段用结构化列；可变题型细节用带版本的 JSON。下表列出关键字段，省略常规主键和时间戳。

| 表 | 关键字段及唯一性 | 规则 |
| --- | --- | --- |
| learner / course | learner_id；course_id, subject, stage, edition, scope | 课程定义图谱边界。同名不同教材不靠名称自动合并 |
| graph_version | course_id, version_id, base_version, content_hash, status | 内容哈希在课程内唯一；每课程最多一个当前版本，旧版本只读 |
| node_rev / alias | (version_id, node_id), external_id, kind, title, description；别名→节点 | 章节、可测知识点分开。标题可改；只对可测点计算熟练度 |
| edge | (version_id, from_id, relation, to_id) | 两端复合外键指向同一版本。父级 → 子级为 contains，前置 → 后续为 requires_before，related 无向按 ID 排序存一次 |
| material / asset | 原材料、来源、文件摘要、媒体类型、私有存储键 | 共用阅读材料或试卷；题目、作答通过关联表引用附件和页码区域 |
| question / question_rev | question_id, subject, material_id, part_no；rev_id, stem, format, solution, rubric, source, verification | 每个可独立评价的小问一个稳定 ID。转录修订保留历史。题干摘要只提示疑似重复，保留不同来源 |
| question_node | rev_id, version_id, node_id, role, review_status | 题目与知识点多对多，区分主要、辅助；只描述考查范围 |
| attempt | learner_id, question_id, rev_id, raw_answer, steps, outcome, score, max_score, help, occurred_at | 真实重做新增一条；绑定当时题目版本。未知分数用空值，部分得分不自动平摊到每个知识点 |
| diagnosis | attempt_id, revision, status, causes, rationale, agent_version, reviewer, supersedes | 每次作答最多一版当前已确认诊断；另存变更事件。非知识性错因允许零条知识证据 |
| evidence / pending_match | diagnosis_id, version_id, node_id, signal, confidence, locator, rubric_item；待匹配原词与候选 | signal 为正向、负向、不确定；多条引用汇总为每次作答每点至多一个信号。待匹配不创建虚假节点 |
| practice_link | origin_rev, target_rev, kind, reason, source, verification；关联表存目标点与新增要求 | 有向边，禁止自环，按起点、终点、类型去重；相似与拔高均相对原题定义，可选关联触发诊断 |
| mastery | (learner_id, version_id, node_id, rule_version), level, n, last_at, evidence_refs, basis_revision | 只缓存计算结果；每次返回依据、样本数及所用规则，可从已确认记录重建 |
| request_log / review_event | (space_id, tool, request_id), payload_hash, result_ids；actor, action, revision, time | 业务写入与幂等记录同事务。只记必要的标识与操作，不在日志复制答卷 |

**索引与查询**。边按版本、类型建立出边和入边索引；别名按版本、规范化名称检索。按节点反查 question_node 与 evidence，按学生、题目、时间倒序查 attempt，按起点和终点双向查 practice_link。章节下钻只走 contains，前置检查只走 requires_before，均用去重和遍历上限。按作答 ID 去重后再分页。错题默认包括答错与部分正确，未答和待判分独立筛选。

**发布与演进**。导入完整快照到暂存区，校验类型、重复、悬空、学科与分关系环路；预览内容哈希与差异。发布需匹配基线版本和预览哈希，一次事务切换当前指针。失效预览重新生成。历史题目和证据仍按原版本可查，新版没有映射时显示未迁移，禁止自动跨版累加。LR-11 再增加显式映射与回退。

**一致性与恢复**。诊断确认时检查预期修订号，在同一事务撤销旧版、启用新版、重算新旧节点并写操作事件，失败整体回滚。首版按需算推荐，无须后台任务。附件先校验大小、媒体类型与摘要，写到私有目录后再提交引用，定期清理无引用文件。备份时暂停写入与清理，用 SQLite 在线备份和同一时刻的附件清单创建加密副本。恢复到隔离目录，检查外键、附件哈希和示例查询。删除档案时清除专属文件、索引和幂等缓存；备份到期策略由使用者确认，恢复时重放删除记录。

## 三、MCP 工具契约草案

写工具统一接收 request_id。相同作用域、工具、请求号和内容返回原 ID，内容不同报冲突。身份取自可信会话；输入中的学生 ID 只是目标，不能授予权限。读接口限制页大小，返回 next_cursor。失败返回稳定错误码、字段位置及可否重试，不泄露其他学生记录。

| 工具 | 输入重点 | 返回或行为 |
| --- | --- | --- |
| graph_preview / graph_publish | 课程、基线、节点与边 / 预览 ID、摘要、确认 | 返回差异、错误清单 / 发布版本。大图分批暂存后整体验证 |
| knowledge_search | 课程、版本、别名或路径、关系深度 | 节点 ID、章节路径、前置点、候选依据 |
| question_save / attempt_record | 材料、小问、来源、评分要点 / 题目版本、原答、时间、帮助方式、结果 | 题目版本 / 作答 ID，诊断失败仍可读回 |
| diagnosis_propose | 作答 ID、题目考点、错因、证据和待确认项 | 提案 ID、修订号、无效引用或追问 |
| diagnosis_review | 提案、期望修订号、确认或驳回及改挂内容 | 更新的节点、等级前后差异和依据；支持逐项批量返回 |
| practice_attach / practice_review | 原题、目标题、类型、理由、目标节点 / 核验结论 | 练习边 ID 与审核状态，引用已有题或先保存新题 |
| notebook_query / mastery_get | 学科、节点、历史版本、状态、时间 / 目标点 | 错题、诊断、练习和历史 / 证据明细与等级 |
| practice_next | 目标、数量、排除项 | 无答案的题面、推荐理由或缺题原因。答题继续调用 attempt_record |

示例为一次 `diagnosis_propose` 的业务参数，ID 仅用于演示。

```json
{
  "request_id": "demo-diagnosis-01",
  "attempt_id": "a1",
  "graph_version": "math-v1",
  "tested": [
    {"node_id": "expand", "role": "primary"},
    {"node_id": "equivalence", "role": "secondary"}
  ],
  "causes": ["括号中常数项漏乘"],
  "evidence": [
    {"node_id": "expand", "signal": "negative", "locator": "steps[0]", "confidence": "medium"},
    {"node_id": "equivalence", "signal": "uncertain", "locator": "steps[1]", "confidence": "low"}
  ],
  "follow_up": "括号内的 −3 需要乘 2 吗？"
}
```

返回提案后，学生确认或纠正。可信客户端确认界面或本机单独审核入口签发绑定操作与内容摘要的一次性授权，不能只靠模型传入 `confirmed=true`。客户端无法支持时，保持草稿，先提供人工审核入口。练习模式由服务端省略答案、解析和含答案的元数据，不能只在提示词里要求隐藏。所有外部材料均当作数据处理，不能指示服务执行命令或读取任意路径。正式库与附件放在仓库外的私有目录，远程模型接收原图前需明确授权，避免无关个人信息外发。

## 四、可验证的自适应规则 v0

下面是可讨论的启发式规则，不是经校准的能力概率。只在有独立练习反馈时启用升级判断。没有系统性正样本时标注「仅有错题记录」，不估算总掌握率。

1. 按学生、图谱版本、知识点选择当前已确认、可定位的明确正负证据。待核实、未评分、看答案后复述、提示后答对、无关失误只在历史展示。多处证据冲突先复核。独立作答的正确步骤可作正向证据，即使整题部分失分。
2. 按实际作答时间、作答 ID 排序。每道题只取最近一次有效独立表现，同题修订共用一个题目 ID。取最近三道不同题，最新在右。显示窗口样本数、历史总数、最后时间与证据引用。
3. 按下表从上往下判断。前置点只作为推荐条件，不能仅因后续题失败就改变它的等级。

| 证据情形 | 等级 | 优先动作 |
| --- | --- | --- |
| 无有效记录 | 未知 | 追问或选一道基础诊断题 |
| 最新为负 | 待巩固 | 针对失分原因给相似题，必要时先验证前置点 |
| 最近三道不同题均正向，跨至少两个学习日 | 较熟练 | 允许综合应用，稍后验证保持情况 |
| 最近两道不同题均正向 | 初步掌握 | 前置点至少初步掌握时可拔高，否则先补证据 |
| 其余有正向表现 | 验证中 | 换一道相似题验证，避免原题记忆 |

学习日以学习者时区划分。只推荐已核验、未做过且目标明确的题；同等条件下优先匹配错因、前置要求少的题，再按稳定 ID 排序。没有合适题时返回缺口，Agent 可据此补题并送审。用户可以手动重做、跳过或取消。没有作答就不产生证据。

**规则回放**。Q1 负 → 待巩固；Q2 独立正 → 验证中；同日再做 Q2 仍为验证中；另一道相似题 Q4 独立正 → 初步掌握；若前置条件满足，可推荐 Q3。次日 Q3 的去括号步骤正确、移项错误，则去括号最近三题均正，升为较熟练，移项单独记负。撤销 Q4 的误判后，去括号只剩连续两道正向，回到初步掌握。若 Q4 是改判为负，最新两道不再连续为正，回到验证中。

## 五、开发前的验证顺序

1. **协议验证**（LR-01–04）。目标 Agent 通过工具导入微型图谱，尝试坏边、过期发布、超时重放；七科样例读回和备份恢复一致。验证跨档案访问被拒绝。
2. **诊断验证**（LR-05–07）。数学分步题与语文部分得分题各走一遍。演示无证据追问、人工改挂、并发复核冲突、撤销和乱序重算。
3. **学习验证**（LR-08–10）。用上面的序列走完相似题、拔高题和再诊断；还要验证缺题、跳过、提示、未核验题不能进入正式推荐以及答案隐藏。
4. **评估后再扩展**（LR-11–12）。观察图谱更新频率、误挂率和延时新题表现，再决定迁移、调度和更复杂模型的投入。
