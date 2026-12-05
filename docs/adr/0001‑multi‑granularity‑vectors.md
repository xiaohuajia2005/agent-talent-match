# ADR-0001 多粒度命名向量（Multi-Granularity Named Vectors）

- 状态：Accepted（P0 定稿，P1 落地）
- 日期：2026-12-05
- 决策人：项目 owner
- 影响范围：`candidate.schema.json`、`job.schema.json`、Qdrant collection 设计、召回链路

---

## 1. 背景

简历与 JD 都是长文本，且信息粒度差异极大：

- 一份简历里同时存在技能列表、能力描述、项目细节、任职经历、自我评价；
- 一个岗位里同时存在技能要求、能力要求、职责描述、岗位概述。

若把整份文档压成一个向量：

1. **语义稀释**：1024 维要同时装下"精通 Qdrant"和"负责过 12 人团队"，相似度被平均，细粒度要求几乎无法命中；
2. **查询错配**：用户问"谁会 bge-m3 多路向量"，与"自我评价里写了学习能力强"的段落可能更相似，造成误召回；
3. **无法定位失败原因**：召回质量差时无法判断是切分问题、粒度问题还是模型问题。

因此需要按信息类型拆分向量，并让**每一路向量都能独立检索、独立评估**。

## 2. 决策

### 2.1 候选人侧：五路 named vector

| 向量名 | 数据来源（chunk 类型） | 承载语义 | 典型查询场景 |
| --- | --- | --- | --- |
| `skill_vec` | 技能列表、技能相关句子、证书 | 具体技术栈、工具、语言、框架 | "要 Qdrant + Python" |
| `capability_vec` | 能力描述、方法论、软技能表述 | 抽象能力（架构设计、性能优化、跨团队协作） | "能独立负责服务端架构" |
| `project_vec` | 单个项目段落（一个项目一条） | 项目复杂度、角色、产出、技术组合 | "做过向量检索平台" |
| `experience_vec` | 单段任职经历（公司/职位/时间/职责） | 行业背景、职级、任职稳定性 | "3 年以上后端、SaaS 行业" |
| `summary_vec` | 自我评价 + 全局摘要（≤300 字） | 整体画像、职业定位 | 粗排、兜底召回 |

约束：

- 一个候选人的 `project_vec` 是**多值**（每个项目一个 point 或一个 vector 数组），不是把所有项目拼成一段；
- `summary_vec` 由结构化字段 + 首屏内容生成，不由原文直接截断；
- 五路向量的 chunk 切分必须共用同一份 `chunk_id` 命名空间（`cand-<id>-c<n>`），保证证据可回溯。

### 2.2 岗位侧：四路 named vector

| 向量名 | 数据来源 | 承载语义 |
| --- | --- | --- |
| `skill_vec` | 技能要求条目 | 技术栈硬要求 |
| `capability_vec` | 能力要求条目 | 抽象能力要求 |
| `responsibility_vec` | 职责描述段落 | 实际工作内容 |
| `summary_vec` | 岗位概述 + 团队/业务介绍 | 整体岗位画像 |

岗位侧不设 `project_vec` / `experience_vec`：JD 中没有"项目"这一独立粒度，任职年限是标量条件，走 payload 过滤而非语义召回。

### 2.3 Embedding 模型：固定 bge-m3 / 1024 维

- 模型：**bge-m3**（dense 向量，1024 维），`EMBEDDING_MODEL=bge-m3`、`EMBEDDING_DIM=1024`；
- 输出做 L2 归一化，Qdrant `distance = Cosine`；
- P0 只使用 dense 向量；bge-m3 的 sparse / ColBERT 能力**预留但不启用**，避免 P1 同时引入两套打分逻辑；
- 版本锁定：模型或维度变化视为破坏性变更，需新建 `*_v2` collection 并双写迁移，禁止原地改维度。

### 2.4 Qdrant 侧结构

- 单 collection 多 named vector：`candidates_v1`（五路）、`jobs_v1`（四路）；
- HNSW：`m=16`、`ef_construct=200`，检索时按路设置 `hnsw_ef`；
- payload 必备字段（与 `job.schema.json#/properties/hard_filters/pushdown_targets` 对齐）：

| payload 字段 | 类型 | 用途 |
| --- | --- | --- |
| `basic.city` | keyword（建索引） | 城市硬过滤 |
| `basic.years_experience` | float/integer（建索引） | 年限 range 过滤 |
| `education_degrees` | keyword[]（建索引） | 学历过滤 |
| `skill_names` | keyword[]（建索引） | 必备技能过滤 |
| `chunk_id` / `doc_id` | keyword | 证据回溯 |
| `vector_kind` | keyword | 标识该 point 属于哪一路 |

### 2.5 硬过滤必须下推到 Qdrant Filter 层（强制条款）

**所有硬性条件（城市、最低年限、学历、必备技能）必须在 Qdrant `Filter` 中通过 `must` / `must_not` / `range` 执行，禁止在召回之后用 Python 遍历结果做过滤。**

理由：

1. **漏召回**：后过滤时 `limit=50` 的 50 条里若有 40 条不满足城市，最终只剩 10 条，召回质量被静默腰斩，且调用方无从察觉；
2. **索引失效**：Qdrant 的 payload index 只能在检索阶段参与剪枝，后过滤等于放弃 HNSW 的过滤优化，延迟与内存全部浪费；
3. **分页与阈值不稳定**：后过滤下 `top_k`、`score_threshold` 的语义全部漂移，无法复现线上问题；
4. **业务语义**：硬性条件不满足应"直接淘汰"，而不是"排名靠后但仍可能入选"。

落地方式：`build_filter(job)` 只从 `job.hard_filters.pushdown_targets` 读取字段映射，禁止在召回层出现字段名字符串硬编码或额外过滤分支。

### 2.6 多路融合

- 每路独立检索，各自 `top_k=50`；
- 融合使用 RRF（Reciprocal Rank Fusion，`k=60`），保留每路的原始排名用于可解释性；
- 融合后进入 LLM 精排/判定阶段；P0 只冻结契约（`engine.decision_rule_version` 记录融合版本），P1 实现。

## 3. 后果

**收益**

- 细粒度需求可命中，召回率与可解释性同时提升；
- 每路向量可单独做离线评估（recall@k、命中分布），便于定位问题；
- 硬过滤下推后，召回结果规模可预期。

**代价与风险**

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| 写入放大（5 路 × chunk 数） | 存储与 embedding 成本上升 | chunk 上限 512 token；同 chunk 复用 embedding 缓存 |
| 多路融合调参成本 | 线上效果不稳定 | 先 RRF 无参融合，再考虑加权 |
| payload 与 schema 漂移 | 过滤条件失效 | `pushdown_targets` 用 `const` 锁定字段名，改契约必须改 ADR |
| bge-m3 维度固定 | 换模型需全量重建 | `*_v1` → `*_v2` 双写迁移 |

## 4. 合规性

- `candidate.schema.json#/properties/vector_ref/named_vectors` 与 `job.schema.json` 同名属性使用 `enum` + `minItems/maxItems` 固定为 5 路 / 4 路，schema 层即可拒绝"少一路"或"多一路"的脏数据；
- `scripts/validate_contracts.py` 会校验样例中的 `named_vectors` 集合与 `embedding_model=bge-m3`、`embedding_dim=1024`。

## 5. 待办（P1）

1. 编写 `build_filter()`，并补一个"后过滤 vs 下推过滤"的召回率对比实验；
2. 明确 chunk 切分器（按段落 + 长度上限 + 10% 重叠），写死版本号；
3. 对每一路向量建立离线评测集（至少 100 条人工标注 query）。
