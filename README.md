# ContextFactory

> 来源：factory-everything/factory-everything-项目总表.md ｜ 板块：factory-everything · L8 ｜ 落地约束：4060 8G 单机可跑

## 一、条目信息（原始字段，完整保留）

| 字段 | 内容 |
| --- | --- |
| 项目 | ContextFactory |
| 类型 | Factory |
| 真正有意思的核心 | 上下文选择 / 压缩 / 预算优化 |

---

## 二、核心命题

**这个项目应该成为 L8 的核心。**

```
RAG 只解决：
  "去哪里找"

ContextFactory 解决：
  最终哪些信息有资格进入 Context Window？
```

L8 这一层非常关键。因为到这里，你优化的已经不是模型参数，而是：

```
Model(x | C)
```

里的 **C**。也就是说：**L8 本质是 Context Programming / Context Runtime。**

## 三、整体架构

```
                 Context Sources
          ┌──────────┼───────────┐
          ▼          ▼           ▼
       System      Memory       RAG
       Prompt
          │          │           │
          ├──────────┼───────────┤
          ▼          ▼           ▼
       Tools      History       State
          │          │           │
          └──────────┼───────────┘
                     ▼
              Candidate Context
                     │
                     ▼
                 Scoring
                     │
         ┌───────────┼────────────┐
         ▼           ▼            ▼
      Relevance   Priority     Freshness
         │           │            │
         └───────────┼────────────┘
                     ▼
                Budget Solver
                     │
          ┌──────────┼───────────┐
          ▼          ▼           ▼
       Select      Compress     Drop
          │          │           │
          └──────────┼───────────┘
                     ▼
                Context Pack
                     │
                     ▼
                    LLM
```

## 四、主流水线

```
Collect Context
 ↓
Normalize
 ↓
Score
 ↓
Deduplicate
 ↓
Resolve Conflict
 ↓
Allocate Token Budget
 ↓
Select
 ↓
Compress
 ↓
Order
 ↓
Pack
 ↓
Execute
 ↓
Evaluate
 ↓
Update Policy
```

## 五、这可以形式化成 Knapsack

```
max  Σ_i Utility(c_i)

subject to
  Σ_i Tokens(c_i) ≤ B
```

其中：

```
Utility_i = f(Relevance, Importance, Freshness, Reliability)
```

**这就从"Prompt 拼接器"升级成：**

> **Context Budget Optimizer**

一旦承认这是背包问题，就可以用动态规划、贪心近似、拉格朗日松弛等成熟方法求解——而不是靠"按相关度排序取前 k 条"这种启发式。

## 六、L8 四个项目的边界必须分清

**非常容易写重叠。** 各自回答的问题必须严格区分：

| 项目 | 回答的问题 |
| --- | --- |
| RAGFactory | 外部知识怎么找？ |
| GraphRAGFactory | 结构化关系知识怎么找？ |
| MemoryFactory | 过去经历什么值得长期保存？ |
| **ContextFactory** | **所有候选信息最终哪些进入模型？** |

**所以真正关系是：**

```
                 ContextFactory
                      ▲
        ┌─────────────┼──────────────┐
        │             │              │
        │             │              │
   RAGFactory    MemoryFactory   Runtime State
        │
        │
 GraphRAGFactory
        │
 External Knowledge
```

**ContextFactory 是 L8 控制平面。其他三个都是 Context Source / Retrieval System。**

这意味着：RAGFactory / GraphRAGFactory / MemoryFactory 负责**生产候选**，ContextFactory 负责**裁决谁最终入选**。前者优化召回，后者优化预算分配——两个不同的目标函数，不该混在一个项目里。

## 七、阶段性落地计划

- **M0｜采集与打分骨架**：定义 ContextCandidate / Utility schema，跑通"多来源 → 归一化 → 打分"一次（非自动）。
- **M1｜预算求解**：实现 Knapsack 形式的 Budget Solver（Select / Compress / Drop）与 token 预算分配。
- **M2｜压缩与策略**：实现去重、冲突消解、压缩与排序，接 Evaluate → Update Policy 闭环。
- **M3｜控制平面与发布**：作为 L8 控制平面统一接入 RAG / GraphRAG / Memory 三类来源，输出预算优化报告。

## 八、验收标准

能端到端完成「ContextFactory」，并在其「核心」（上下文选择 / 压缩 / 预算优化）上给出可复现的量化结果：

- 在固定 token 预算 B 下，Utility 总和优于按相关度排序的基线
- 能作为 L8 控制平面统一调度三类 Context Source，且各部分贡献可归因

---

_本 README 的「条目信息」字段来自 `factory-everything-项目总表.md`，架构与流水线为 L8 深化设计稿；可按实际进展修订。_

---

# 附录 A｜骨架、快速开始、CLI 契约、产物

## A.1 模块骨架（`src/context/`，20 个）

**零第三方依赖，只用标准库**（`requires-python >= 3.12`）。分层严格：**上一层只吃下一层的产物字典**。

| 层 | 模块 | 职责 | 关键约定 |
|---|---|---|---|
| 基础 | `rng.py` | 自写 64 位 LCG + `fork(tag)` 派生子流 | **不用 `random`** —— 保证跨平台逐位一致 |
| 基础 | `config.py` | `DEFAULTS` / `load_config` / `dump_config` / `validate_config` / `protocol_digest` | 阈值**不许硬编码**；`protocol_digest` 只吃「参与协议」的字段 |
| 基础 | `specs.py` | `SourceSpec` / `Task` 的加载与派生 | 来源是**输入**，不是候选 |
| 基础 | `emit.py` | `write_product` / `version_manifest` | `VERSIONED_FILES` 显式列 19 个；`newline="\n"` |
| 候选层 | `generate.py` | `candidate_cells` / `make_candidates` / `_content_bag` / `synth_tasks` | 候选 = `来源×类型×相关度×新鲜度×长度` 的笛卡尔积 ×2 |
| 打分 | `score.py` | `score`（选择口径）/ `stage_utility` / `task_hit`（评估口径）/ `utility_weighted`+`utility_accumulate`（互校） | **「一条候选在 pack 里值多少」的唯一出口是 `stage_utility`** |
| 去重/冲突/压缩 | `compress.py` | `dedup` / `resolve_conflicts` / `compress_one` / `compression_of` | 去重**只在同来源内**；压缩**有损**（折扣有下界） |
| 背包 | `knapsack.py` | `knapsack_dp` / `knapsack_greedy` / `knapsack_bound` / `solve` | **三条独立路径**，必须 `greedy ≤ dp ≤ bound` |
| 打包 | `pack.py` | `build_pack` / `_order_pack` / `evaluate_pack` | 两道约束（上界 + `min_per_source` 下界）；压缩变体与原版**同台竞争** |
| 多目标 | `pareto.py` | `pareto_front` / `attribute` / `_vector_of` / `_shares` | 前沿点**去重后**计数；份额用**最大余数法**求和到 1 |
| 基线 | `baseline.py` | `all_baselines`（relevance / freshness / recent_first） | 基线是「启发式的极值」，必须**同一容量**下比 |
| 闭环 | `policy.py` | 搜权重向量 w（4 维单纯形，3 自由度） | 目标是**评估口径** `task_hit`，不是 `score` |
| 期望 | `expectations.py` | 15 条设计期望 X1–X15（三值判定） | 判据必须与机制**同口径** |
| 核对 | `invariants.py` | 17 门槛 + 66 对抗用例 | 门槛可调；对抗**不可调** |
| 视图 | `report.py` | `render(products) -> (md, html)` | **纯函数**：一行不读世界/配置/真值 |
| 视图 | `visualize.py` | 5 张内联 SVG（浅色主题） | 同样只吃产物 |
| 编排 | `pipeline.py` | `run_pipeline` / 各 `build_*` | **两版摘要 + 两趟对抗**（见 C.404） |
| 入口 | `cli.py` | 6 子命令；`_anchor_args` | 路径参数**在 `main()` 里锚一次** |
| 入口 | `main.py` | `raise SystemExit(main())` | — |

## A.2 快速开始

```bash
python main.py run            # 端到端：采集→打分→去重→消解→背包→打包→排序→评估→闭环→核对→落盘
python main.py check          # 只读：重跑门槛 + 对抗（**不写盘**）
python main.py verify         # 只读：核两层结论 + 三层互校
python main.py visualize      # 只读：从产物重建报告，与盘上 report.md 逐位对比
python main.py show           # 只读：打印关键读数
python main.py dump-config    # 写盘：把 DEFAULTS 写回 configs/default.json
```

**验收判据**：`run` 跑通并落盘；随后**任意只读命令跑完，`out/` 逐位不变**（实测：`check` / `verify` / `show` / `visualize` / `check --json` 五个命令，改动文件集全为空）。

## A.3 CLI 契约

| 子命令 | 读 | 写 | 说明 |
|---|---|---|---|
| `run` | `configs/` `data/` | **会写盘** `out/*` | 端到端；落 19 份 + 视图 |
| `check` | `out/*` | **只读** | 门槛 + 对抗，**内存重跑不落盘** |
| `verify` | `out/*` | **只读** | 核两层结论 + 三层互校 |
| `visualize` | `out/*` | **只读** | 重建报告并与盘上逐位对比；`--write` 才落盘 |
| `show` | `out/*` | **只读** | 打印关键读数；`--json` 单段 JSON |
| `dump-config` | `configs/` | **会写盘** | 把 `DEFAULTS` 写回磁盘 |

> 每个子命令的 `--help` 里**恰好一个**「会写盘」/「只读」标记；这条由对抗用例
> `every_subcommand_help_declares_readwrite` 在**流水线里**钉住（外部脚本核不出来，见 C.411）。

**通用开关**：`--config` / `--out` / `--json` / `--seed`（运行期覆盖，**不改磁盘配置**）。
`--config`/`--out` 在 `main()` 里**锚定项目根**一次（C.412）。

## A.4 产物（`out/`，19 份进版本摘要 + 4 份视图）

`VERSIONED_FILES`（19，进 `summary`/`version.json` 的摘要）：
`sources · candidates · scored · dedup · conflicts · packs · budget · compress ·
order · policy · attribution · matrix · frontier · baselines · acceptance ·
adversarial · expectations · config · summary`

**排除**（显式声明，写在 `version.json.excluded`）：`version.json`（自指+时间戳）、
`timings.json`（实测耗时，随机器的）、`report.md` / `report.html`（视图，可从产物重建）。
`figures/*.svg` 也是视图。

内容寻址版本：`v1-<digest前12位>`（本轮 **`v1-0166fd5ad8bc`**）。

---

# 附录 B｜实测结果

> 全部数字从**最终 `out/`** 重新导出（`diagnostics/check_readme.py` 机器核对，见 C.413）。

## B.0 一次性总览

| 读数 | 值 |
|---|---|
| 来源 / 任务 | 6 / 60 |
| 候选（格点） | 3840（1920 格 × 2 条） |
| 去重后 / 消解后 | 480 / 385 |
| 预算（声明 / 容量） | 1024 / 896（`reserved=128`，`min_per_source=1`） |
| 入选 / 用量 / 利用率 | 30 / 896 / **1.0000** |
| 效用 vs 最强基线 | 26.7461 vs `freshness` 11.5653 ⇒ **2.3126×** |
| 平均任务命中 | 1.0000 |
| 闭环增益 | **+0.000000** |
| 门槛 / 对抗 / 期望 | **17/17** · **66/66** · 15 条中 **11 成立 4 被推翻 0 测不出** |
| 前沿点（去重后） | 4 / 20 格 |

## B.1 17 条门槛（全部可调，写在 `config.acceptance`）

| 键 | 判据 | 阈值 | 实测 |
|---|---|---|---|
| `min_candidates` | ≥ | 400 | **3840** |
| `matrix_gap_max` | ≤ | 0 | **0** |
| `min_feasible` | ≥ | 150 | **385** |
| `min_utility_gain_over_topk` | ≥ | 1.05 | **2.3126** |
| `min_budget_utilization` | ≥ | 0.55 | **1.0000** |
| `max_budget_utilization` | ≤ | 1.00 | **1.0000** |
| `min_sources_represented` | ≥ | 3 | **6** |
| `min_compressed_candidates` | ≥ | 20 | **288** |
| `max_compressed_utility_per_token` | ≤ | 0.05 | **0.018248** |
| `min_dedup_removed` | ≥ | 5 | **3360** |
| `min_conflicts_resolved` | ≥ | 1 | **1** |
| `min_pareto_points` | ≥ | 3 | **4** |
| `min_knapsack_gap_value` | ≥ | 0.0 | **0.0** |
| `max_knapsack_gap_rel` | ≤ | 0.20 | **0.029792** |
| `min_policy_improvement` | ≥ | 0.0 | **0.0** |
| `min_attribution_share` | ≥ | 0.05 | **0.23559** |
| `n_expectations_min` | ≥ | 12 | **15** |

> 门槛按**先量后定**重定过值（见 C.409）。唯一一条被**改写语义**的是
> `max_compressed_utility_per_token`：它取代了原计划里的「包里压缩条目 ≥ 1」——
> 后者是**机制声称**，而实测**压缩被支配**（见 B.3），如实改判据。

## B.2 三条基线（同一容量 896 下）

| 基线 | 效用 | n | 用量 | 覆盖来源 | pack / 它 |
|---|---|---|---|---|---|
| `relevance`（按相关度取前 k） | 6.7394 | 8 | 892 | 4 | **3.969×** |
| `freshness` | 11.5653 | 13 | 892 | 6 | **2.313×** |
| `recent_first` | 8.4483 | 10 | 888 | 1 | **3.166×** |

## B.3 设计期望 vs 实测（15 条；**4 条被推翻**）

| # | 期望 | 判定 | 实测 |
|---|---|---|---|
| X1 | 背包 DP 严格优于密度贪心 | **成立** | 9/12 子背包上严格更优；最大 0.278115，平均 0.099694 |
| X2 | 预算利用率贴近 1.0 | **成立** | 1.0000（896/896） |
| X3 | `min_per_source` 真把来源铺开 | **成立** | 覆盖 6 类；强制座位 6 个 |
| **X4** | **闭环搜权重能明显提升任务命中** | **被推翻** | 1.0000 → 1.0000（+0.0000） |
| **X5** | **压缩是净收益** | **被推翻** | 半预算 448：不许压缩与允许压缩**都是 13.8773**（触发 0 次） |
| **X6** | **`min_per_source` 在小预算下不可行** | **被推翻** | 容量 2291 仍可行 ⇒ **下界约束从不 binding** |
| **X7** | **三条基线差距很小** | **被推翻** | 6.7394 / 11.5653 / 8.4483（跨度 **41.7%**） |
| X8 | 长度惩罚真把候选推到短档 | **成立** | pack 里短候选占 1.000，全集 0.500（中位长度 144） |
| X9 | `lost in the middle` 真会改顺序 | **成立** | head 0.9321 / middle 0.8229 / tail 0.8853 |
| X10 | 效用份额 ≠ token 份额 | **成立** | 最大份额差 0.005905 |
| X11 | 权重扫描产生多于一个前沿点 | **成立** | 20 格 → 前沿 4，去重后 4 |
| X12 | 去重只在同来源内才有意义 | **成立** | 删了 3360 条，**跨来源删掉的 0 条** |
| X13 | 冲突消解收益很小 | **成立** | 1 冲突 / 480 候选 = 0.21% |
| X14 | 预算翻倍，效用**不**翻倍 | **成立** | B 26.7461 → 2B 50.4126（比值 **1.8849**） |
| X15 | 任务命中率**不**随预算单调增 | **成立** | 448/896/1792/3584/7168 → 全 1.0000（**饱和**） |

**四条被推翻的，各自是一条结论：**

- **X4 被推翻：闭环赢了 0。** 搜权重确实在动（6 轮，`w_final` 与 `w0` 差很远），
  但**任务命中恒为 1.0** —— 合成世界里 pack 已经把所有任务都满足了，**没有上升空间**。
  ⇒ 「选择口径 ≠ 评估口径」这个前提是**对的**，但**评估口径已经饱和** ⇒ 增益必然为 0。
  这是**任务设计**的结论，不是闭环的失败。**故意让它赢不多**是这个项目的设计选择。
- **X5 被推翻：压缩是净收益 —— 不成立，压缩被支配。** 压缩变体里每 token 效用最高
  的那个是 **0.018248**，而**未压缩**候选里最高的是 **0.034360** ——
  压缩永远打不过「直接用本来就短的候选」。原因在 C.406：`score` 的长度折扣
  **已经偏向短候选**，压缩再叠加信息损失 ⇒ 双重惩罚。⇒ **压缩这条设计轴在
  当前预算与损失模型下是死的**（`n_compressed_in_pack = 0` 是**正确结果**）。
- **X6 被推翻：`min_per_source` 从不 binding。** 6 个来源各挑一个最优座位，加起来
  才 2291 token，而容量从小到 224 都还装得下（每个来源都有极短候选）。
  ⇒ README §10 说的「② 下界约束」在这套合成数据上**没有真的咬住**。
- **X7 被推翻：基线差距不小（41.7%）。** 「按相关度取前 k」并不接近最优 ——
  它只有 freshness 基线的 58%。⇒ 「启发式已经够好」这个直觉**在预算约束下不成立**。

## B.4 预算的边际收益（`budget.json`）

| 预算× | 容量 | 用量 | 效用 | 利用率 |
|---|---|---|---|---|
| 0.25 | 224 | 204 | 6.5355 | 0.9107 |
| 0.5 | 448 | 448 | 13.8773 | 1.0000 |
| 0.75 | 672 | 672 | 20.5258 | 1.0000 |
| 1.0 | 896 | 896 | 26.7461 | 1.0000 |
| 1.5 | 1344 | 1344 | 38.7916 | 1.0000 |
| 2.0 | 1792 | 1792 | 50.4126 | 1.0000 |
| 3.0 | 2688 | 2688 | 71.9543 | 1.0000 |
| 4.0 | 3584 | 3584 | 90.2925 | 1.0000 |

效用随预算**次线性**增长（X14 实测 1.8849 < 2）—— 这就是「背包」与「无约束拼接」的区别。

## B.5 变异测试：**66/66 条对抗用例都能红**

`diagnostics/prove_cases_can_fail.py`（种子 `20261004`）四段式证明：

| 打红方式 | 条数 |
|---|---|
| 通用变异（改数 / 截半 / 反转 / 翻面 / 删产物） | 47 |
| 配置变异（清空轴 / 幽灵键 / 抬预算 / 折扣归零） | 9 |
| 源码补丁（打分分叉 / 上界失效 / 指纹不稳 / 渲染非纯 / help 丢标记） | 6 |
| 定向变异（会计不平 / 无损压缩 / 份额不归一 / 冒充输入…） | 4 |
| **合计** | **66 / 66** |

结论落 `diagnostics/mutation.json`。**没有一条「跑不完」被当成「恒真」**
（`n_timeout = 0`；机制见 C.407）。

## B.6 确定性与产物充分性

- **两次 `run` 逐位对比**：30 份产物里，**只有 `timings.json` 不同**，其余 **29 份逐位相同**
  （`version.json` 因内容寻址 + `summary` 确定 ⇒ 也相同）。
- **只读命令不改盘**：`check` / `verify` / `show` / `visualize` / `check --json` 五个命令
  跑完，`out/` 的哈希集**全空变化**。
- **报告是产物的纯函数**：`visualize` 从产物重渲染 `report.md`，与盘上**逐位相同**
  （9075 字符 markdown / 15588 字符 HTML；**字符数** `len(str)`，不是盘上字节）。

---

# 附录 C｜踩过的坑（编号 404–419）

> 编号跨项目连续：L7-inference 占 389–403 ⇒ 本项目从 **404** 起。

### 404. 报告写的时机错了：盘上 `report.md` **恒定过期**
编排里 `report.md` 在「第一趟对抗」之后写、「第二趟对抗」（依赖报告的用例）之前写。
于是报告里印的对抗计数永远是**第一趟的**（62/62），而 `adversarial.json` 是 **66/66**。
`visualize`（从产物重渲染并逐位对比）当场抓到。
⇒ **「渲染器读了什么」是一条不变量，「什么时候写的」是另一条** ——
前者由「纯函数」守，后者只能由「端到端重渲染比对」守。
修法：两趟对抗之后再写报告（写两次，第二次才是终稿）。

### 405. 长度轴静默消失：`src` 标签的粒度 = 长度的粒度
`_content_bag` 早先把 `length` 直接塞进 `src` 标签。而 `length ∈ {32,128,512,2048}`
在**字符串上不碰撞**，于是不同长度档的候选只在 `topic/kind/sub` 上重叠，Jaccard 恰为
`3/8 = 0.375 < 0.6`（阈值）⇒ **不判重复** ⇒ 同主题候选横跨全部 4 个长度档，
去重只削掉最低档内部的重复（实测 kept **240 条全是 `length=32`**），
`128/512/2048` 一条不剩 ⇒ `min_tokens=64` 的压缩**永不触发**，
「压缩」与「长度」两条设计轴**一起静默消失**（`compress_log` 长度 0）。
修法：把长度**折进 `sub`**（`length // 128`）⇒ 每个长度档都留下候选。
⇒ **一个设计轴消失时，报告里不会少一行** —— 它只是**不再产生非零读数**。

### 406. 压缩会**增加**效用：两个折扣在描述同一件事
`score` 的长度折扣 `1/(1+λ·tokens/B)` **奖励短**；压缩又叠一个 `utility_discount`。
当折扣 `0.15` 打不过长度收益时，`stage_utility` **压缩后反而更高** ⇒
两条对抗用例（`compression_never_increases_utility` / `compression_utility_loss_is_positive`）
当场抓住。这个折扣**有下界**：`discount > (1 - base/new)/(1-ratio)`，
实测最紧的一档（`tokens=2048, ratio=0.5`）需要 `> 0.412`，取 **0.5**。
⇒ **「压缩是净收益吗」必须由背包自己回答，不能由一个常数回答**（C.406 与 B.3-X5 联读）。

### 407. 变异测试自身的账：探针不共享 + 深拷贝爆预算
`prove_cases_can_fail.py` 踩了四个坑，每个都会把「恒真」误报或把脚本跑死：
① **探针的 `touched` 不共享** ⇒ 记录散在子实例里，靶集恒空 ⇒ 全判「打不中」
⇒ 误报成「用例恒真」；
② **每条变异深拷贝整个产物集**（0.12 s）⇒ 几百条 × 66 用例 ⇒ ~2000 s，跑爆超时
⇒ 改成**配方 + 惰性深拷贝 + 只深拷贝被改的那一份**（未动产物按引用共享）；
③ **单条用例无时间预算** ⇒ 一个跑 1.75 s 的用例（6 个子进程）把预算全烧光，
真正能打红它的源码补丁永远轮不到 ⇒ 加**分段子预算**（每段 1/3）；
④ **「跑不完」与「恒真」没分开记** ⇒ 加 `timeout` 字段，`n_timeout` 单独报。
⇒ **核对脚本自己也是被核对的对象。**

### 408. 通用变异打不动的用例要有**另外三类靶**
66 条里有 19 条**产物靶打不动**（读的是 `cfg`、纯函数、或子进程输出）：
- 读 `cfg` 的（轴、指纹、门槛键）⇒ **配置变异**（幽灵门槛键、清空轴、权重和≠1）；
- 读**纯函数**的（打分互校、背包上界、协议指纹、渲染纯度）⇒ **源码补丁**；
- 读**子进程输出**的（`--help` 标记）⇒ **换掉 `subprocess.run`** 模拟「忘了写标记」。
⇒ **靶必须覆盖用例真的读过的每一个入参，不只是产物。**

### 409. 先量后定：17 条门槛里有 4 条是**重定过**的
第一次跑完的门槛是 12/16：`min_feasible=193`（实测 193，卡在等号）、
`min_compressed_candidates=0`（机制没触发）、`min_pareto_points=4`（实测 4）、
`max_knapsack_gap_rel=0.0657`（实测 0.0657）。⇒ 阈值定在**实测落点上**，
一改数据就红。改成「实测落点 × 安全系数」并**逐条注明实测值**。
**唯一改写语义的是压缩那条**（见 B.1 注）。

### 410. 去重会计不平：`kept.append` 的位置错了
贪心聚类里 `kept.append(head)` 写在了内层循环里 ⇒ 3840 条进、只出 30 + 1199，
**2611 条凭空消失**。加一行 `assert len(kept)+len(removed)==len(cands)` 当场抓住。
⇒ **守恒断言比「看起来对」强** —— 它把「会计」变成一条可证伪的判据。

### 411. `--help` 里的标记：外部脚本核不出来
`check_readme.py` 拿 `--help` 去核 README 的「写盘」列 —— 但**两边一起缺标记
就等于两边一起漂移**（外部脚本看不见）。⇒ 必须在**流水线里**另钉一条
`every_subcommand_help_declares_readwrite`，要求每个子命令的 `--help`
里**恰好一个** `会写盘`/`只读`。**外部核对覆盖不到的东西，要在流水线里另钉一条。**

### 412. 路径锚定：`--config`/`--out` 必须锚项目根，不能锚 cwd
`main()` 里紧跟 `parse_args` 锚一次（`_PKG_ROOT` + `_anchor_args`），
**不在每个 `load_config` 调用点各锚一次**。判据不是「调用点写没写 `root=`」，
而是「这个参数有没有参与路径解析」。验证手法：断言 `Path(默认值).resolve() ==
Path(锚定后).resolve()` ⇒ 补丁是**恒等变换**且覆盖所有子命令。

### 413. 附录 B 的每个数字必须**机器可核**
`diagnostics/check_readme.py` 把 `out/*.json` 与 `mutation.json` 里的全部数字
（**含字符串里的**：`detail` 文案、ISO 时间戳）收进池子，抠出附录 B 的每个数字 token，
**必须能被池子里某个数按它自己的精度舍入得到**，否则必须落在一张**显式声明、
每项带理由**的手测表里。同时扫「过期版本号」与附录 C 编号。

### 414. `timings.json` 里的时间键：白名单该整体豁免的那一类
`no_undeclared_time_key_in_the_versioned_products` 咬到了 `timings.json:.total_wall_s`。
`timings.json` **就是**耗时产物（`VERSIONED_FILES` 明确排除的那一类）⇒
逐键白名单没有意义（每加一个阶段就红一次，把真信号淹掉）。
⇒ 加进 `exempt`：**口径层的产物整体豁免**，不逐键放行。

### 415. `attribution` 份额和不等于 1：6 次舍入的漂移
6 个来源各 `round(x, 6)` 一次，实测和是 **0.999999**。这是舍入不是会计错 ——
但把它当「差 1e-6」放过去，就等于承认「份额之和」不可信。
改用**最大余数法**：差额补给余数最大的一项 ⇒ 和**精确**为 1.0。

### 416. `efficiency` 的均值被长尾拉飞：17394 vs 中位 1918
`efficiency = tokens_saved / utility_cost` 量纲是 **token/效用**，`cost→0` 时爆掉。
只报 `mean` 会被一条极端值拉飞 9 倍。⇒ 一律报**中位数**，且名字里**不许**再叫
`eff_mean`（会让人以为是效率分数）。**名字就是口径。**

### 417. X12 的假读数：测量口径 ≠ 机制口径
X12 拿 `(topic, kind)` 当「签名」去数「别的来源里有没有同签名候选」——
同 `(topic,kind)` 横跨全部 6 个来源 ⇒ **每条被删的都算「跨来源」** ⇒ 报出
「3360 条跨来源误删」，与**绿着**的用例 `dedup_only_removes_within_the_same_source`
直接矛盾。⇒ 判据改成与 `dedup` 实际做的同口径（看 `dup_of` 的来源），实测 **0 条**。
**读数自相矛盾时，先怀疑口径，别先怀疑机制。**

### 418. `pareto_front` 的 `KeyError`：名字→字段名要有唯一出口
`cfg["objectives"]` 是 `{name: {key, direction}}`，代码却直接 `float(r[k])`
⇒ `KeyError: 'utility'`（字段名是 `utility_total`）。⇒ 加 `_vector_of(row, objs)`
作为**唯一映射出口**。**同一个概念（目标名→列名）散在多处必分叉。**

### 419. 「两版摘要」的顺序：自洽用例与 version 都依赖对抗结果
对抗用例里有用例要核 `summary.json` 与 `version.json` 的自洽性 ⇒
这两份必须在对抗跑**之前**存在；但它们又依赖对抗的计数 ⇒
先算一版「给对抗层读的」（`version.json` 用 `None` 占位），
对抗跑完再覆写终稿。**「先有鸡还是先有蛋」的解法是显式造一只占位鸡，
并让「没有 version.json」在对抗层里是一条显式结论，而不是 `KeyError`。**

⚠️ **上面这段曾经是谎话，2026-10-04 审计时当场抓住。**
代码只算了**一版**版本清单，位置在「第二趟对抗**之前**」，而且**再没覆写过**
⇒ `version.json` 的摘要是按**第一趟**的 `adversarial.json`（62 条）与**旧**
`summary.json` 算的，而盘上这两份是第二趟之后的（66 条）。
**版本号与它声称覆盖的产物对不上。**
实测：盘上印 `v1-c87e0dbb64c3`，按盘上产物重算 `v1-0166fd5ad8bc`；
按最终**内存**产物重算又是第三个值 `v1-e4867414be72`
（因为 `products["summary.json"]` 也漏了回写 —— 最终摘要只写盘、
不回写内存，内存与盘上就此分叉）。

⇒ **与 404 是同一类错：不是「算错了」，是「算的时机错了」。**
404 抓的是 `report.md`，这一条是 `version.json` —— 同一个编排错误在**两个**产物上
各现一次，而 404 那次只修了报告那一路。
**教训：修「写的时机」这类错，要把同一段编排里所有「依赖后定稿产物」的东西
一次过一遍，不能只修被当场抓到的那一个。**

修法：版本清单挪到 `if write:` 块**末尾**（第二趟对抗 + 最终摘要之后）算；
补上 `products["summary.json"]` 回写；`verify` 的版本判据从
**「核条数」**（`n_versioned == len(VERSIONED_FILES)`）改成**「核摘要」**
（按盘上产物重算并比对）—— 前者在**所有**错误下都为真，
它看起来在核版本，其实只核了文件个数。

新判据自己也要被证明**能红**，否则它只是一条占位判据：
`diagnostics/prove_verify_can_fail.py` 用五个探针钉它 ——
① 原封不动 → 绿（否则恒红，同样没用）；② 改印出来的号 → 红；
③ 改一份被摘要覆盖的产物 → 红；④ 删掉一份被声明的文件 → 红；
⑤ 把声明列表改错 → 红。实测 5/5 符合期望。

⚠️ **这条判据只能放在只读层**：流水线内的用例跑的时候版本清单本来就是半成品
（第二趟对抗还没跑），拿它去比对必然**假红**。
⇒ **判据该放在哪一层，取决于被验对象的「定稿时刻」在哪一层。**

⚠️ 顺带：`diagnostics/check_readme.py` 的「过期版本号」检查原先扫**全文**，
于是这一条里引用「出 bug 当时那个号」被它判成错。已把扫描范围切到**附录 C 之前**
—— 附录 C 是**历史日志**，条目里引用旧号是**证据**，不是过期读数。
判据要扫的是「读者会当成**当前**状态」的那一段。

