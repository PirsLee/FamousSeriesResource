# 8. 术语对照与常见困惑

> 一句话定位：这一章是速查手册——术语表、论文两版与代码的对应、以及读代码时最容易卡住的那些问题。

## 8.1 术语表

| 英文 | 中文 | 源码位置 | 一句话 |
|---|---|---|---|
| task | 任务 | `Task`（`src/Build/Task.hs:10`） | 给定 fetch 回调，算出一个值 |
| task description | 任务描述 | `Tasks`（`src/Build/Task.hs:14`） | 键到任务的映射；`Nothing` 表示输入键 |
| input key | 输入键 | `Tasks k = Nothing` | 没有任务、值来自外部世界的键 |
| store | 存储 | `Store`（`src/Build/Store.hs:43`） | 构建信息 + 键值映射 |
| build information | 构建信息 | `Store` 的 `info` 字段 | 两次构建之间持久化的记忆 |
| hash | 哈希 | `Hash`（`src/Build/Store.hs:13`） | 值的紧凑摘要，用于快速比较 |
| build system | 构建系统 | `Build`（`src/Build.hs:19`） | 任务描述 + 目标键 + 存储 → 新存储 |
| scheduler | 调度器 | `Scheduler`（`src/Build/Scheduler.hs:30`） | 决定顺序、决定处理哪些键 |
| rebuilder | 重建器 | `Rebuilder`（`src/Build/Rebuilder.hs:30`） | 决定某个键要不要重算 |
| trace | 迹 | `Trace`（`src/Build/Trace.hs:29`） | 一次构建的"欠条"：键、依赖、结果 |
| verifying trace | 验证迹 | `VT`（`src/Build/Trace.hs:39`） | 只记结果的哈希，用来验证当前值是否最新 |
| constructive trace | 构造迹 | `CT`（`src/Build/Trace.hs:60`） | 还记结果的值，可以直接复用 |
| deep constructive trace | 深层构造迹 | `DCT`（`src/Build/Trace.hs:93`） | 只看叶子输入哈希的构造迹 |
| verifying step trace | 步进迹 | `ST`（`src/Build/Trace.hs:132`） | 用"构建步"和"变化步"代替逐依赖哈希 |
| dirty bit | 脏位 | `dirtyBitRebuilder`（`src/Build/Rebuilder.hs:56`） | 每键一个布尔：要不要重算 |
| modification time | 修改时间 | `modTimeRebuilder`（`src/Build/Rebuilder.hs:42`） | 用时间戳比较代替哈希 |
| topological | 拓扑式 | `topological`（`src/Build/Scheduler.hs:59`） | 先建静态依赖图，再按拓扑序执行 |
| restarting | 重启式 | `restarting`、`restarting2`（`:98`、`:148`） | 撞到未就绪依赖就中止任务、回头再来 |
| suspending | 挂起式 | `suspending`（`:178`） | 任务执行中递归构建依赖，等效于挂起 |
| independent | 独立式 | `independent`（`:210`） | 只建目标、不管依赖（不完整） |
| minimality | 最小性 | 论文 §2.1 | 每任务至多执行一次，且只在传递依赖变化时执行 |
| correctness | 正确性 | `correctBuild`（`src/Build.hs:28`） | 结果与任务一致、输入未被破坏 |
| early cutoff | 早截断 | 论文 §2.3 | 上游重算但结果没变 ⇒ 下游不必重算 |
| shallow build | 浅构建 | 论文 §8.4 | 判断目标是否最新时只看输入，不看中间产物 |
| self-tracking | 自追踪 | `src/Build/SelfTracking.hs` | 把构建脚本本身当作输入键 |
| multi-output task | 多输出任务 | `src/Build/Multi.hs` | 一个任务产出多个键 |
| black-box task | 黑盒任务 | `src/Build/Task/Opaque.hs` | 只能靠执行发现依赖的任务 |

## 8.2 论文两版与代码的对应

仓库 README 说代码源自 **ICFP 2018** 版论文；但代码里也包含 **JFP 2020** 扩展版（《Theory and Practice》）的内容：

| 论文内容 | 版本 | 代码位置 |
|---|---|---|
| §3 抽象（Task/Store/Build） | 两版都有 | `src/Build.hs`、`src/Build/Task.hs`、`src/Build/Store.hs` |
| §4 调度器（拓扑/重启/挂起） | 两版都有 | `src/Build/Scheduler.hs` |
| §5.1–5.4 脏位、验证迹、构造迹、深层构造迹 | 两版都有 | `src/Build/Rebuilder.hs`、`src/Build/Trace.hs` |
| §5.2.2 验证步进迹（Shake 的优化） | **JFP 新增** | `ST`、`stRebuilder` |
| §6.5 云端构建（CloudBuild/CloudShake/Buck/Nix） | 两版都有（JFP 有扩充） | `src/Build/System.hs:80-102` |
| §8.7 多输出 | JFP | `src/Build/Multi.hs` |
| §8.8 自追踪 | JFP | `src/Build/SelfTracking.hs` |

两个表示上的差异，读代码时别被绊住：

1. **`Task` 是 type synonym**，不是论文里的 `newtype`。论文需要 `run` 来解包；本仓库直接调用（配合 `ImpredicativeTypes` 扩展）。
2. **`Store` 用全函数** `values :: k -> v`，而论文为了简洁常画成 `Map`。函数版省掉了 `Ord k` 约束，也让"键空间来自外部世界"变得自然。

## 8.3 常见困惑

**Q1：`Build` 的签名里为什么没有 `IO`？真实的文件读写在哪？**

模型把副作用抽象掉了：`Store` 的值域就是全部外部世界（输入文件、环境变量都是键），任务通过 `fetch` 拿到它们，调度器负责提供这个回调。真实系统里 `fetch` 会读文件、跑进程；在模型里它是一个纯函数或 `State`。异常与失败见论文 §8.1，代码里用 `liftMaybe`/`liftEither`（`src/Build/Task/Monad.hs:51-60`）预留了钩子。

**Q2：`Store` 为什么用全函数，而不是 `Map`？键不存在怎么办？**

全函数不要求 `Ord k`，而且"键空间"可以非常大甚至是无限的（文件名、单元格名）。缺失的键由调用者决定默认值：`test/Main.hs:35-36` 用 `fromMaybe 0`，`src/Build/Task/Opaque.hs:202-215` 的 `exampleStore` 给每类键一个兜底值。

**Q3：`Hash` 为什么就是 `newtype Hash a = Hash a`？**

因为这是原型：哈希的真实实现（SHA256 等）不影响抽象，只要满足"值相等 ⇒ 哈希相等、哈希比较快"即可。`Hashable` 类（`src/Build/Store.hs:22-25`）和 `getHash`（`:55-56`）都留了替换实现的口子。另外 `Hash a` 让"哈希"与"值"在类型上区分开，`Trace` 的 `result` 字段才能对验证迹写 `Hash v`、对构造迹写 `v`。

**Q4：重建器为什么返回 `Task`，而不是返回一个 `Bool`？**

因为"判断"和"执行"必须放在同一个 `State i` 计算里：判断要读 `info`，执行要写 `info`、要 `fetch` 依赖、还要把旧值原样返回。返回 `Bool` 就会把决策与执行拆成两步，调度器还得自己处理"跳过时返回什么值"。现在重建器直接说："我返回的就是这个键的最终值"——要么是旧值，要么是任务的新结果。

**Q5：`topological` 能配 `Monad` 任务吗？**

不能，而且不是"不推荐"而是类型不允许：`topological :: Scheduler Applicative i i k v`，它用 `dependencies`（`src/Build/Task/Applicative.hs:13-14`）在**执行前**抽取依赖。`Task Monad` 的后续依赖依赖运行结果（如 Ackermann 的第二个参数），静态分析要么不可判定，要么只能拿到 `undefined`。

**Q6：早截断到底由谁实现？`updateValue` 好像无条件覆盖值。**

早截断不是靠"不写存储"，而是靠**下游的迹仍然匹配**：上游重算后值没变，下游记录的上游哈希仍然一致，于是下游被跳过。`updateValue`（`src/Build/Scheduler.hs:52-53`）目前确实无条件写入，注释也说了将来可以按哈希优化。

**Q7：`VT` 和 `CT` 一句话区别？**

`VT` 存结果的哈希：能验证"当前值是不是最新"，但值丢了就得重算；`CT` 存结果的值：不仅能验证，还能在值丢了时直接"构造"出来（云端缓存命中）。代价是 `CT` 占空间，且要处理"多个可能值"（非确定性）。

**Q8：`DCT` 为什么说没有早截断？它明明能跳过更多东西。**

因为 `DCT` 根本不看中间结果：它用叶子输入哈希判定目标是否最新。这比早截断更"激进"（中间键全都不用碰），但前提是任务**确定性**——若中间结果可能因非确定性而变化、而输入没变，`DCT` 无法察觉，会错误地复用旧结果（论文 §5.4、§8.4 图 12）。"没有早截断"说的是它不利用"中间值未变"这一信息，而不是它比 `VT` 差。

**Q9：Excel 为什么用重启式，Shake 为什么用挂起式？**

Excel 的脏位只是过度近似，它事前不知道单元格的依赖；用计算链按上次顺序尝试，撞到未计算的就"中止当前、把依赖提前、回头重来"——实现简单，且大多数时候一次就过。Shake 记录上次的真实依赖图，能在任务执行中递归构建依赖并"挂起"当前任务，因此最小、不必重启。

**Q10：Bazel 为什么用 `restarting2` 而不是 `restarting`？**

`restarting2` 不依赖"计算链"，而是工作队列 + 阻塞表，并且用 `isDirtyCT`（构造迹）判断依赖是否已最新。这对应 Bazel 的工程现实：用户规则不能声明动态依赖（截至论文写作时），但内部引擎需要处理动态依赖；它也不需要维护一条全局顺序。

**Q11：`memo` 明明每次构建都重算，为什么测试通过？**

`correctBuild`（`src/Build.hs:28-34`）只检查**正确性**：输入没被破坏、每个非输入键都能被任务重算复现。最小性是另一个性质，测试不断言它。`memo` 正确但非最小；`busy` 同理（而且更糟：可能重复执行）。

**Q12：`busy` 为什么是正确但非最小的？**

`src/Build/System.hs:31-37` 里递归 `fetch` 每次都对依赖调用任务、把结果写回，所以任何键的值都按最新依赖算出——正确。但它不检查"是否已最新"，同一个键可能被算很多次——非最小。`test/Examples.hs:39-47` 的注释说得很直白：无 memo 的 Fibonacci 会做指数级重复调用。

**Q13：`dumb` 为什么是错的？**

`independent`（`src/Build/Scheduler.hs:210-219`）只执行目标键的任务，不重建依赖：如果依赖是脏的，目标就用旧值算出错误结果。测试里它被预期为 `incorrect, which is [OK]`（`test/Main.hs:81`）。

**Q14：`make` 的构建信息为什么是 `(Time, Map k Time)`？**

`modTimeRebuilder`（`src/Build/Rebuilder.hs:42-52`）模拟 Make 的修改时间：`now` 是"当前时刻"，每重建一个键就把 `now+1` 记到该键，下次比较"键的时间 vs 依赖的时间"。真实 Make 用文件系统时间戳，这里用一个单调递增的整数代替。

**Q15：`selfTrackingA` 注释里的 "does not support cutoff if a key changes" 指什么？**

Applicative 自追踪无法在执行中动态发现依赖，只能让每个任务**伪造**一个对"任务描述键"（`KeyTask k`）的依赖（`src/Build/SelfTracking.hs:52-55`）。当任务描述本身变化时，这条依赖失效，任务必须重建；系统无法借助"结果值其实没变"来截断这次重建（因为它没有运行前的值比较能力）。Monad 版本（`selfTrackingM`）没有这个问题：脚本被当作真正的输入，先构建脚本、解析、再执行。

**Q16：`Opaque` 里的 `Dir` 键为什么说"magic"？**

目录的值是文件列表，它由文件键**派生**：在目录里新建文件时，`Dir` 的值也要更新。`blindBuild` 在写文件时顺手把父目录键也更新（`src/Build/Task/Opaque.hs:262-271`），否则读目录的任务会看到过期的文件列表。真实构建系统必须处理这种"派生键"，否则增量构建会漏文件。

**Q17：这套代码能直接拿来做真实构建吗？**

不能，它是模型：没有并行、没有持久化到磁盘、没有异常处理、没有进程执行。它的价值是让你把"设计选择"和"工程实现"分开看。论文 §8 逐条讨论了把模型工程化时需要补的东西。

**Q18：为什么 `Task` 的依赖回调是 `k -> f v`，而不是直接给一个 `Store`？**

因为同一段任务描述要能跑在不同上下文里：`f = Identity` 是纯求值，`f = Writer [k]` 是记录依赖，`f = State ...` 是边构建边写存储，`f = IO` 是真实执行。如果直接给 `Store`（一个纯函数），就丢掉了"构建依赖本身可能需要效果"这一点——而构建依赖恰恰是调度器的工作。

## 8.4 延伸阅读

- 论文（ICFP 2018，PDF）：<https://dl.acm.org/citation.cfm?id=3236774>
- 扩展版（JFP 2020，开放获取）：<https://www.cambridge.org/core/journals/journal-of-functional-programming/article/build-systems-a-la-carte-theory-and-practice/>
- Hackage 文档：<https://hackage.haskell.org/package/build>
- 任务抽象的博客文章：<https://blogs.ncl.ac.uk/andreymokhov/the-task-abstraction/>
- Selective functors（代码注释里引用的 §5.3 相关论文）：<https://www.staff.ncl.ac.uk/andrey.mokhov/selective-functors.pdf>
- Shake 论文与实现：<https://ndmitchell.com/#shake_18_may_2018>

## 8.5 一页速查

```txt
Task c k v      = forall f. c f => (k -> f v) -> f v
Tasks c k v     = k -> Maybe (Task c k v)
Store i k v     = (i, k -> v)
Build c i k v   = Tasks c k v -> k -> Store i k v -> Store i k v

Scheduler c i j k v = Rebuilder c j k v -> Build c i k v
Rebuilder c j k v   = k -> v -> Task c k v -> Task (MonadState j) k v

调度器：topological（静态图）｜restarting / restarting2（撞墙重来）｜suspending（递归挂起）
重建器：perpetual｜modTime｜dirtyBit｜VT｜CT｜DCT｜ST
```

> 上一章：[7. 动手实验](07-hands-on.md) ｜ 下一章：无
