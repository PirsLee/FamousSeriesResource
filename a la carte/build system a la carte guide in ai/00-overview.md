# 0. 导读：这个仓库在讲什么

> 一句话：1567 行 Haskell，把"构建系统"拆成两个可替换的零件（调度器 + 重建器）和一个极简的任务抽象，然后用 12 种组合复刻 Make、Excel、Shake、Bazel、Buck、Nix……并说明每种组合在什么条件下正确、在什么条件下最小。

## 0.1 先回答三个问题

**这个仓库是什么？** 它不是构建工具，而是一个"构建系统实验室"——论文《Build Systems à la Carte》的可执行模型。`src/Build/System.hs` 里的 12 个"构建系统"都跑在内存里的键值存储上，不读写真实文件，也不调用编译器。这让每一个设计选择都能被单独拿出来观察：换掉调度器，看顺序怎么变；换掉重建器，看它记住什么、什么时候跳过重算。

**为什么值得读？** 因为真实构建系统被工程细节埋住了：Make 的规则、Shake 的 Action、Bazel 的 action cache、Excel 的计算链，看起来毫不相干。这个仓库把它们还原成两个正交选择：

- **调度器**（scheduler）：以什么顺序、执行哪些键的重建；
- **重建器**（rebuilder）：某个键需不需要重算，凭什么判断。

再加一个**任务抽象**（Task）：一段"通过回调拿依赖、算出结果"的描述。三者组合，就能得到表中任何一格。读完你会有一种很具体的感受：Make 和 Shake 的差别，不是"两个工具"，而是"拓扑式 + 修改时间"与"挂起式 + 验证迹"这两组选择的差别。

**怎么读？** 见 [0.5 阅读路线](#05-阅读路线)。如果不熟悉论文概念，直接从第 1 章开始即可——每章都会先把该章需要的概念重述清楚，再落到代码。

## 0.2 一图看清数据流

全书只围绕五个类型打转，它们的定义在 40 行代码之内：

```haskell
type Task c k v = forall f. c f => (k -> f v) -> f v          -- 任务：用 fetch 拿依赖
type Tasks c k v = k -> Maybe (Task c k v)                    -- 任务描述：Nothing 表示输入键
data Store i k v = Store { info :: i, values :: k -> v }      -- 存储：构建信息 + 键值映射
type Build c i k v = Tasks c k v -> k -> Store i k v -> Store i k v   -- 构建系统
type Rebuilder c i k v = k -> v -> Task c k v -> Task (MonadState i) k v  -- 重建器
type Scheduler c i j k v = Rebuilder c j k v -> Build c i k v            -- 调度器
```

（分别位于 `src/Build/Task.hs:10,14`、`src/Build/Store.hs:43`、`src/Build.hs:19`、`src/Build/Rebuilder.hs:30`、`src/Build/Scheduler.hs:30`。第 1–4 章逐个展开。）

一次构建的调用链大致是：

```txt
build tasks target store
  └─ 调度器决定"按什么顺序处理哪些键"
       └─ 对每个键 k：rebuilder k (store 中的旧值) (tasks k)
            ├─ 读 store 的 info（脏位 / 修改时间 / 迹……）
            ├─ 判断 k 是否已是最新
            │    ├─ 是 → 直接返回旧值（跳过重算）
            │    └─ 否 → 执行原任务；任务内部递归 fetch 依赖
            └─ 把新值和新 info 写回 store
  └─ 返回新 store
```

关键点：**"要不要重算"这件事被从任务里拿走了**。任务只负责"给定依赖值，算出结果"；是否执行它、什么时候执行、执行几次，由调度器和重建器决定。这就是为什么同样的 `Tasks` 可以喂给 12 个不同的构建系统。

## 0.3 文件地图

`src` 下 18 个文件、1567 行。按依赖方向从底到顶：

| 层次 | 文件（行数） | 作用 | 对应章节 |
|---|---|---|---|
| 地基 | `Build.hs` (34) | `Build` 类型、正确性检查 `correctBuild` | 第 1 章 |
| 地基 | `Build/Task.hs` (19) | `Task`/`Tasks`/`compose` | 第 1 章 |
| 地基 | `Build/Store.hs` (72) | `Store`、`Hash`、持久化信息 `info` | 第 1 章 |
| 地基 | `Build/Utilities.hs` (51) | 依赖图、可达集、拓扑排序（用 `algebraic-graphs`） | 第 1、3 章 |
| 任务变体 | `Build/Task/Functor.hs` (17) | 单静态依赖的任务 | 第 2 章 |
| 任务变体 | `Build/Task/Applicative.hs` (14) | 静态依赖列表 | 第 2 章 |
| 任务变体 | `Build/Task/Monad.hs` (60) | 动态依赖、`track`/`trackPure`/`compute` | 第 2 章 |
| 任务变体 | `Build/Task/MonadPlus.hs` (31) | 非确定性任务、多值正确性 | 第 2 章 |
| 任务变体 | `Build/Task/Free.hs` (51) | 与 Make 的 `Rule`、Shake 的 `Action` 同构 | 第 2 章 |
| 任务变体 | `Build/Task/Typed.hs` (106) | 键索引类型的任务（GADT） | 第 2 章 |
| 调度 | `Build/Scheduler.hs` (219) | 拓扑式 / 重启式 / 挂起式 / 独立式 | 第 3 章 |
| 重建 | `Build/Rebuilder.hs` (143) | 修改时间 / 脏位 / 各种迹的重建器 | 第 4 章 |
| 记忆 | `Build/Trace.hs` (161) | `VT`/`CT`/`DCT`/`ST` 四种迹 | 第 4 章 |
| 组合 | `Build/System.hs` (102) | 12 个构建系统 = 调度器 × 重建器 | 第 5 章 |
| 高级 | `Build/Multi.hs` (26) | 多输出任务（一个任务产出多个键） | 第 6 章 |
| 高级 | `Build/SelfTracking.hs` (55) | 自追踪：把构建脚本本身当作输入 | 第 6 章 |
| 高级 | `Build/SelfTracking/Typed.hs` (33) | 类型化的自追踪 | 第 6 章 |
| 高级 | `Build/Task/Opaque.hs` (373) | 黑盒任务：只能靠执行来发现依赖 | 第 6 章 |

测试在 `test/` 下：`Main.hs`（12 个系统的统一测试）、`Examples.hs`（Collatz/Fibonacci/Ackermann/编辑距离等任务）、`Spreadsheet.hs`（电子表格任务与公式语言）。

## 0.4 这本书的章节安排

| 章 | 主题 | 一句话 |
|---|---|---|
| [1. 三个核心类型](01-core-abstractions.md) | `Task`、`Store`、`Build` | 构建系统的"词汇表"只有三个类型 |
| [2. 任务的多态性](02-task-polymorphism.md) | `Functor`/`Applicative`/`Monad` | 约束 `c` 决定了你能提前知道多少依赖 |
| [3. 调度器](03-schedulers.md) | 拓扑式 / 重启式 / 挂起式 | 顺序从哪来，动态依赖怎么活下来 |
| [4. 重建器与迹](04-rebuilders-traces.md) | 脏位 → VT → CT → DCT → ST | 构建系统的"记忆"长什么样 |
| [5. 设计空间](05-design-space.md) | 12 个系统的组合 | Make/Shake/Bazel/Nix 只是不同的格子 |
| [6. 高级模块](06-advanced-modules.md) | 多输出 / 自追踪 / 类型化 / 黑盒 | 论文没展开的工程细节 |
| [7. 动手实验](07-hands-on.md) | GHCi 会话与实验清单 | 亲手把 12 个系统跑一遍、改一改 |
| [8. 术语与 FAQ](08-glossary-faq.md) | 术语对照、常见困惑、论文两版差异 | 查漏补缺 |

## 0.5 阅读路线

**路线 A（推荐，约 3–4 小时）**：0 → 1 → 2 → 3 → 4 → 5，然后跳到第 7 章跑实验。第 6 章可以在需要时再读。这条路线是"从抽象到组合"，每一章只依赖前一章。

**路线 B（先看结果，适合急性子）**：0 → 5（先看 12 个系统的表格和测试输出）→ 3 → 4 → 1、2。先知道"结论长什么样"，再回头补机制。

**路线 C（对照论文读）**：论文 §3（抽象）↔ 第 1、2 章；§4（调度器）↔ 第 3 章；§5（重建器）↔ 第 4 章；§6（具体系统）↔ 第 5 章；§8（工程问题）↔ 第 6 章。注意：仓库代码对应 ICFP 2018 版论文，扩展版 JFP 2020 增加了步进迹（§5.2.2）、经验（§7）等内容，仓库中的 `ST` 对应扩展版。

**读代码的顺序**（如果你想直接读源码，而不是先读文档）：`Task.hs` → `Store.hs` → `Build.hs` → `System.hs` 的 `busy` → `Scheduler.hs` 的 `topological` → `Rebuilder.hs` → `Trace.hs` → `System.hs` 其余部分。前四步就能跑通一个最小闭环（`busy` 是一个完整的、只有 5 行的构建系统）。

## 0.6 前置知识与约定

- **Haskell**：需要知道 ADT、typeclass、`State` 单子。`RankNTypes`/`ImpredicativeTypes`（`forall` 出现在类型同义词右侧）、`Const`/`Writer` 的用法、GADT 会在正文中就地解释，不需要提前准备。如果语法本身让你卡住（三个箭头、`forall`、`do`、GADT 等），先读配套的 [Haskell 语法与语义](haskell-syntax.md)。
- **论文**：不需要先精读。每章会先用一段话重述该章用到的论文概念，再讲代码怎么实现。
- **版本与行号**：本书基于仓库 `main` 分支（`build-1.1`），行号以 `src/` 下文件为准。上游若更新，行号可能漂移，以函数名为准。
- **一个容易踩的坑**：论文里 `Task` 是 `newtype Task = Task (forall f. c f => ...)`，本仓库写成了 `type Task c k v = forall f. c f => ...`（配合 `ImpredicativeTypes`）。两者语义相同，区别只在是否需要显式包装/解包，读代码时不要被这一点绊住。

## 检查点

读完导读，你应该能回答：

1. 为什么 `Build` 的类型签名"看起来什么也没规定"？
2. 一次构建中，"要不要重算某个键"由哪个组件决定？它读什么、写什么？
3. 同一个 `Tasks` 为什么能喂给 12 个不同的构建系统？

> 上一章：无 ｜ 下一章：[1. 三个核心类型](01-core-abstractions.md)
