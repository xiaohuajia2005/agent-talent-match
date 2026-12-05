# 参考资料（References）

> 本文件只记录**本项目的决策依据**，不做泛泛的链接堆砌。每条注明"用来支撑哪个决策"。
> 链接有效期为 2026-12-05 检查，P1 开工前需复核一次（官方文档站结构常变）。

## 1. 契约与校验

| 资料 | 用途 | 链接 |
| --- | --- | --- |
| JSON Schema 2020-12 规范 | 四份 schema 的语法与 `if/then`、`contains`、`$defs` 用法 | https://json-schema.org/draft/2020-12/ |
| JSON Schema 理解文档 | `contains` / `minItems` 的判定语义（用于"MET 必须有证据"） | https://json-schema.org/understanding-json-schema/ |
| `jsonschema` (Python) | 校验器；`referencing.Registry` 处理跨文件 `$id` 引用 | https://python-jsonschema.readthedocs.io/ |
| `referencing` | `$ref` 注册表，支持 `evidence.schema.json` 被其余三份引用 | https://referencing.readthedocs.io/ |
| Pydantic v2 | 证据字段级一致性校验（offset 与 quote 长度） | https://docs.pydantic.dev/latest/ |
| `python-dotenv` | 读取 `.env` 中的 `CONTRACTS_DIR` / `EXAMPLES_DIR` | https://pypi.org/project/python-dotenv/ |

## 2. 向量与检索（对应 ADR-0001）

| 资料 | 用途 | 链接 |
| --- | --- | --- |
| BGE M3-Embedding 论文（arXiv:2402.03216） | 选定 bge-m3 / 1024 维 dense 向量的依据 | https://arxiv.org/abs/2402.03216 |
| BGE-M3 模型卡 | 多语言、8192 上下文长度、dense/sparse/colbert 三种输出 | https://huggingface.co/BAAI/bge-m3 |
| Qdrant 向量概念（Named Vectors） | 单 collection 多命名向量的配置方式 | https://qdrant.tech/documentation/concepts/vectors/ |
| Qdrant 过滤（Filtering） | `must` / `must_not` / `range` 与 payload 索引的结合 | https://qdrant.tech/documentation/concepts/filtering/ |
| Qdrant 索引与 HNSW 参数 | `m` / `ef_construct` / `hnsw_ef` 取值依据 | https://qdrant.tech/documentation/guides/configuration/ |
| RRF（Reciprocal Rank Fusion）原始论文 | 多路召回融合的无参基线（k=60） | https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf |
| Qdrant Hybrid Queries（Query API） | P1 多路 prefetch + 融合的落点 | https://qdrant.tech/documentation/concepts/hybrid-queries/ |

## 3. Agent 编排与人工介入（对应 P2/P3）

| 资料 | 用途 | 链接 |
| --- | --- | --- |
| LangGraph 官方文档 | 状态图、条件边、checkpointer 概念 | https://langchain-ai.github.io/langgraph/ |
| LangGraph Human-in-the-loop | `interrupt_before` / `interrupt_after` 与审批恢复 | https://langchain-ai.github.io/langgraph/concepts/human_in_the_loop/ |
| LangGraph Persistence | `MemorySaver` / `SqliteSaver` 与 `thread_id` 语义 | https://langchain-ai.github.io/langgraph/concepts/persistence/ |
| LangChain 结构化输出 | `with_structured_output`，约束 LLM 输出为契约 JSON | https://python.langchain.com/docs/how_to/structured_output/ |
| OpenAI 兼容接口（DeepSeek） | `langchain_openai.ChatOpenAI` 改 `base_url` 复用 | https://api-docs.deepseek.com/ |

## 4. 工程与安全

| 资料 | 用途 | 链接 |
| --- | --- | --- |
| GitHub `.gitignore` 模板（Python） | 编译缓存、虚拟环境忽略规则 | https://github.com/github/gitignore/blob/main/Python.gitignore |
| OWASP Top 10 | P3 服务化前的安全检查清单（注入、越权、密钥泄露） | https://owasp.org/www-project-top-ten/ |
| 12-Factor App | 配置外置（`.env` 与代码分离）的依据 | https://12factor.net/config |

## 5. 待补充（P1 开始前）

- [ ] 内部招聘场景的字段口径说明（学历、职级、年限的判定标准）
- [ ] 业务方提供的 20 份真实 JD 与 50 份脱敏简历（用于切分与召回评测）
- [ ] 向量库部署环境说明（本地 vs 远端，显存/内存规格）
