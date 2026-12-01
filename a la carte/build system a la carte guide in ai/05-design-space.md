# 5. 设计空间：12 个构建系统的组合

> 一句话定位：`Scheduler` 把"按什么顺序构建"和"是否需要重算"拆成两个独立参数，`src/Build/System.hs` 用 12 个定义把这对参数拼成 12 个构建系统。

**前置**：第 2 章（`Task c k v` 的约束 `c`）、第 3 章（5 个调度器）、第 4 章（5 个重建器与四种迹）。本章只引用这些类型和结论，不重复它们的实现。

## 5.1 正交性：调度器与重建器是两个参数

整个设计空间就靠这一行签名搭起来。`src/Build/Scheduler.hs:30`，`Scheduler`：

```haskell
type Scheduler c i j k v = Rebuilder c j k v -> Build c i k v
```

再配合 `src/Build.hs:19` 的 `Build c i k v = Tasks c k v -> k -> Store i k v -> Store i k v`，组合规则非常机械：

取一个调度器 `sched :: Scheduler c i j k v`、一个重建器 `reb :: Rebuilder c j k v`，`sched reb` 就是 `Build c i k v`，可以直接拿去跑任务。

`src/Build/Rebuilder.hs:27-30` 给出另一半拼图：

```haskell
-- | Given a key-value pair and the corresponding task, a rebuilder returns a
-- new task that has access to the build information and can use it to skip
-- rebuilding a key if it is up to date.
type Rebuilder c i k v = k -> v -> Task c k v -> Task (MonadState i) k v
```

参数角色如下：

| 参数 | 含义 | 由谁决定 |
|---|---|---|
| `c` | 任务需要的约束（`Applicative` 或 `Monad`） | 调度器与重建器必须一致 |
| `j` | 重建器自己用的持久信息（如 `MakeInfo`、`VT`） | 重建器 |
| `i` | 最终 `Store` 里的信息（调度器可能把 `j` 包起来） | 调度器 |
| `k`、`v` | 键和值 | 使用者 |

`i` 与 `j` 的关系值得单独记住：`topological`/`suspending`/`independent` 直接复用重建器的信息，所以签名是 `Scheduler c i i k v`（见 `src/Build/Scheduler.hs:59`、`:178`、`:210`）；`restarting` 额外存一条计算链，签名是 `Scheduler Monad (ir, Chain k) ir k v`（`src/Build/Scheduler.hs:98`）；`restarting2` 干脆把信息固定成 `CT k v`（`src/Build/Scheduler.hs:148`），因为它的 `fetch` 直接调用 `isDirtyCT`（`src/Build/Scheduler.hs:159`），没有更一般的 `j`。

### `c` 为什么必须一致，以及一个逆变例外

第一层规则很直白：`topological` 要调用 `dependencies`（`src/Build/Task/Applicative.hs:13-14`）把任务实例化到 `Const [k]` 上静态抽取依赖，所以它要求 `Task Applicative`；`restarting`/`suspending` 要在执行中动态发现依赖（`try`、`track`、`done` 集合），所以要求 `Task Monad`。类型签名里 `Scheduler c i j k v` 与 `Rebuilder c j k v` 共用同一个 `c`，这就是"两边一致"的第一层含义。

第二层是逆变（contravariance）：`c` 在 `Rebuilder` 里出现在 `Task c k v` 的**参数位置**。`Task c k v = forall f. c f => (k -> f v) -> f v`（`src/Build/Task.hs:10`），约束越弱（`Applicative`）任务的值越通用；于是 `Task Applicative` 可以当 `Task Monad` 用，`Rebuilder Monad` 也就可以当 `Rebuilder Applicative` 用，反过来则不行。`System.hs` 里 `ninja`/`cloudBuild`/`buck` 的 `where rebuilder :: Rebuilder Applicative ...`（`src/Build/System.hs:54-56`、`:87-89`、`:95-97`）就是干这个：把一个声明为 `Rebuilder Monad` 的重建器提升到 `Applicative` 使用。论文用显式的 `adaptRebuilder :: Rebuilder Monad i k v -> Rebuilder Applicative i k v` 完成同一件事，仓库改成局部签名。

## 5.2 12 个定义逐条读

`src/Build/System.hs` 的导出列表（`:4-13`）已经按三组分类：玩具系统、`Applicative` 系统、`Monad` 系统。下面逐个看组合方式、持久信息、对应真实系统，以及为什么这样拼，先看三个玩具系统。

1. **`dumb`**（`src/Build/System.hs:23-26`）：`dumb = independent perpetualRebuilder`，持久信息是 `()`，什么都没有。`independent`（`src/Build/Scheduler.hs:210-219`）只执行目标键自己的任务，`perpetualRebuilder`（`src/Build/Rebuilder.hs:33-34`）永远执行任务，两者相乘就是"只重跑目标、依赖一个不建"。它不是任何真实系统的模型，而是故意留下的反例：只有所有依赖恰好已是最新时才正确。

`src/Build/System.hs:28-37`，`busy`：

```haskell
-- | This is a correct but non-minimal build system: given a target key it
-- recursively rebuilds its dependencies, even if they are already up to date.
-- There is no memoisation, therefore a key may be built multiple times.
busy :: forall k v. Eq k => Build Monad () k v
busy tasks key = execState (fetch key)
  where
    fetch :: k -> State (Store () k v) v
    fetch k = case tasks k of
        Nothing   -> gets (getValue k)
        Just task -> do v <- task fetch; modify (putValue k v); return v
```

2. **`busy`**（`:31`）：连 `Scheduler`/`Rebuilder` 都没用，直接手写递归 `fetch`。持久信息是 `()`。它对应论文 §3.3 的 `busy`（论文里它直接就是一个 `Build`，没有拆成调度器与重建器）：先递归构建依赖，再执行任务，把结果写回 store。它正确（每个非输入键都从任务重算），但没有 memo，同一个键可能被算很多次；也没有任何增量信息，每次调用都全量重来。

3. **`memo`**（`:42-43`）：`suspending` + `perpetualRebuilder`，持久信息 `()`。`suspending`（`src/Build/Scheduler.hs:178-192`）用 `done :: Set k` 保证同一次构建里每个键只执行一次，这就是注释说的"never builds a key twice"；但 `perpetualRebuilder` 从不查信息、永远重算，所以跨构建没有任何复用。正确、非最小。

再看 `Applicative` 组。`src/Build/System.hs:45-56`，`make` 与 `ninja`：

```haskell
-- | A model of Make: an applicative build system that uses file modification
-- times to check if a key is up to date.
make :: Ord k => Build Applicative (MakeInfo k) k v
make = topological modTimeRebuilder

-- | A model of Ninja: an applicative build system that uses verifying traces
-- to check if a key is up to date.
ninja :: forall k v. (Ord k, Hashable v) => Build Applicative (VT k v) k v
ninja = topological rebuilder
  where
    rebuilder :: Rebuilder Applicative (VT k v) k v
    rebuilder = vtRebuilder
```

4. **`make`**（`:47`）：`topological` + `modTimeRebuilder`。持久信息 `MakeInfo k = (Time, Map k Time)`（`src/Build/Rebuilder.hs:37-38`）：当前时间和每个键的修改时间。对应 Make。拼得上的原因：`modTimeRebuilder` 本身就是唯一声明成 `Rebuilder Applicative` 的重建器（`src/Build/Rebuilder.hs:42`），因为它在脏检查里用 `dependencies task`（`src/Build/Rebuilder.hs:47`）拿静态依赖；`topological` 又恰好提供了静态依赖图，两边需求完全吻合。

5. **`ninja`**（`:52-56`）：`topological` + `vtRebuilder`（声明是 `Rebuilder Monad`，`src/Build/Rebuilder.hs:95`），持久信息 `VT k v`。对应 Ninja。这里的 `where` 局部签名不是装饰：没有它，GHC 无法把 `Rebuilder Monad` 子类型化成 `Rebuilder Applicative`，见 5.1 的逆变说明。语义上，`vtRebuilder`（`src/Build/Rebuilder.hs:96-103`）只做"验证迹里的依赖哈希是否都对得上"，不要求任务本身是 `Monad`，所以可以跑在静态图上。

6. **`excel`**（`:63-64`）：`restarting` + `dirtyBitRebuilder`，持久信息 `ExcelInfo k = (k -> Bool, Chain k)`（`src/Build/System.hs:59`），即每个键一个脏位加一条上次构建的计算链。对应 Excel。注意它和 `make` 的区别：Make 的修改时间是文件系统给的、需要 rebuild 时自己往前走一格（`src/Build/Rebuilder.hs:51`），而 Excel 的脏位由外部（电子表格 UI）按传递闭包维护，重建器只读（`src/Build/Rebuilder.hs:56-59`）。`restarting` 的"重启"就发生在旧计算链与真实依赖顺序不一致时（`src/Build/Scheduler.hs:106-121`）。

7. **`shake`**（`:68-69`）：`suspending` + `vtRebuilder`，持久信息 `VT k v`。对应 Shake。必须是 `Monad`：动态依赖只有执行任务时才知道（`track` 记录在 `src/Build/Task/Monad.hs:26-33`），而 `suspending` 的递归 `fetch` 正是在执行中挂起、先建依赖再继续。

8. **`bazel`**（`:75-76`）：`restarting2` + `ctRebuilder`，持久信息 `CT k v`。对应 Bazel。构造迹（`src/Build/Trace.hs:79-86`）不只验证新旧，还能从云端缓存里"构造"出可用的旧值；`restarting2`（`src/Build/Scheduler.hs:148-170`）用队列处理动态依赖：被阻塞的键挂起，成功建好的键解锁它。

`src/Build/System.hs:75-81`，`bazel` 与 `cloudShake`（同一个重建器，两个调度器）：

```haskell
bazel :: (Ord k, Hashable v) => Build Monad (CT k v) k v
bazel = restarting2 ctRebuilder

-- | A model of Cloud Shake: a monadic build system that uses constructive
-- traces to check if a key is up to date as well as for caching build results.
cloudShake :: (Ord k, Hashable v) => Build Monad (CT k v) k v
cloudShake = suspending ctRebuilder
```

9. **`cloudShake`**（`:80-81`）：`suspending` + `ctRebuilder`，持久信息 `CT k v`。对应 Cloud Shake，不是现成商业系统而是论文自己提出的组合：挂起调度 + 构造迹同时得到动态依赖、早截断和云端缓存。论文 §6 的设计空间表（JFP 版 Table 2）里 `(构造迹, 挂起)` 这一格是 "-"，§6.5 的 Cloud Shake 才把它定义出来；仓库 1.1 直接把它收进了 `System.hs`。

10. **`cloudBuild`**（`:85-89`）：`topological` + `ctRebuilder`（同样需要 `where rebuilder :: Rebuilder Applicative ...`），持久信息 `CT k v`。对应 Microsoft CloudBuild：静态依赖图 + 构造迹缓存，`Applicative` 版本。

11. **`buck`**（`:93-97`）：`topological` + `dctRebuilder`，持久信息 `DCT k v`。对应 Buck。按论文与代码注释的意图，深层构造迹（`src/Build/Trace.hs:88-116`）把依赖递归展开到输入，缓存一条迹就够重建，不必等直接依赖都哈希完；这适合 Buck 那种"缓存键就是输入哈希集合"的模型。注意：本仓库 1.1 的 `recordDCT` 实现与这个意图不一致（记录的是直接依赖，见第 4 章），所以这里的模型在代码层面会退化成构造迹。

12. **`nix`**（`:101-102`）：`suspending` + `dctRebuilder`，持久信息 `DCT k v`。对应 Nix：`Monad` 任务、动态依赖、按输入哈希缓存。

## 5.3 4×3 矩阵与它的细化

把上面的组合摆成矩阵：行是重建器、列是调度器（与论文表格同向；把两轴对调读法完全一样）。这里有两个"自由度"版本，先说清楚关系，再解释空格。

论文 §6 设计空间表（JFP 版 Table 2）的原始形状是 **4 重建策略 × 3 调度器 = 12 格**，`Make` 和 `Excel` 同属"脏位"这一行（Make 用修改时间，Excel 用真正的脏位）。仓库把这一行拆成两行，于是本节的表是 **5 重建器 × 3 调度器 = 15 格**，其中 9 格被 `System.hs` 的定义占据：

| 重建器 \ 调度器 | 拓扑式 `topological` | 重启式 `restarting`/`restarting2` | 挂起式 `suspending` |
|---|---|---|---|
| 修改时间 `modTimeRebuilder` | `make` | ✗ 类型不匹配 | ✗ 类型不匹配 |
| 脏位 `dirtyBitRebuilder` | （无） | `excel` | （无） |
| 验证迹 `vtRebuilder` | `ninja` | （无） | `shake` |
| 构造迹 `ctRebuilder` | `cloudBuild` | `bazel` | `cloudShake` |
| 深层构造迹 `dctRebuilder` | `buck` | （无） | `nix` |

空格分两类，原因完全不同：

- **类型不匹配（2 格）**：`(修改时间, 重启式)`、`(修改时间, 挂起式)`。`modTimeRebuilder` 声明为 `Rebuilder Applicative`（`src/Build/Rebuilder.hs:42`），它必须拿到 `Task Applicative` 才能用 `dependencies`；`restarting`/`suspending` 会传入 `Task Monad`，单态化失败。注意反方向是合法的：其余 4 个重建器都声明为 `Rebuilder Monad`，可以提升到 `Applicative` 给 `topological` 用——这正是矩阵里 `ninja`/`cloudBuild`/`buck` 三格存在的原因。
- **类型合法但没人这样拼（4 格）**：`(脏位, 拓扑式)`、`(脏位, 挂起式)`、`(验证迹, 重启式)`、`(深层构造迹, 重启式)`。给这些组合补一个 `where rebuilder :: Rebuilder Applicative ...` 或直接写（挂起式/重启式本来就是 `Monad`）都能通过类型检查，只是没有真实系统落在这里，`System.hs` 也就不定义它们。论文对它表中的空格说"all result in workable build systems"；本表把脏位行拆成两行后，`(脏位, 拓扑式)` 其实对应论文里 `Make` 那一格，区别只在持久信息是修改时间还是布尔脏位。具体原因各不相同：
  - `(脏位, 拓扑式)`：拓扑调度器自己就会算出依赖图，而 `dirtyBitRebuilder` 恰恰是"我不记录依赖、只信外部递给我的脏位"（`src/Build/Rebuilder.hs:56-59`）；既然有静态图，直接用验证迹/修改时间收益更大，脏位在这里只会退化成"外部说脏就重建"的开关。
  - `(脏位, 挂起式)`：类型合法（5.6 的 `excelShake`），但没有系统会这样搭：Excel 的脏位来自 GUI 的静态传递闭包，正好需要"重启式 + 计算链"来兜住不精确的依赖顺序；换成挂起式之后动态依赖是免费拿到的，脏位信息反而变成冗余约束，效果不会超过 `memo`。
  - `(验证迹, 重启式)`：验证迹能直接读迹判断依赖是否最新，不需要"先放弃任务、把依赖挪到前面、再重启"这一套；`restarting` 的复杂度是为脏位那种不精确信息准备的。
  - `(深层构造迹, 重启式)`：DCT 的卖点是云端按输入哈希重建，配拓扑（Buck）或挂起（Nix）都能直接用；重启式调度器既拿不到额外缓存收益，还要多维护一个阻塞队列。

按论文的 4×3 口径，本仓库对应 **9 个有定义、3 个空格**（`(脏位, 挂起)`、`(验证迹, 重启)`、`(深层构造迹, 重启)`）；论文表里 `(构造迹, 挂起)` 原本也是空格，仓库已用 `cloudShake` 填上。

还剩下 3 个系统不在任何网格点上，因为它们用的"重建器"是恒久的、或者根本没用组合子（9 个网格系统 + 3 个网格外玩具系统 = `System.hs` 的 12 个定义）：

| 系统 | 实际组成 | 持久信息 | 性质 |
|---|---|---|---|
| `dumb` | `independent` + `perpetualRebuilder` | `()` | 故意错误：不建依赖 |
| `busy` | 手写递归 `fetch`，无 `Scheduler`/`Rebuilder` | `()` | 正确、非最小、可能重复执行 |
| `memo` | `suspending` + `perpetualRebuilder` | `()` | 正确、非最小、一次构建内不重复 |

## 5.4 测试怎么跑：12 个系统打同一张电子表格

测试代码在 `test/Main.hs`。构建系统一次只接受一个目标键，所以先写多目标折叠。`test/Main.hs:19-25`：

```haskell
-- | A build system that accepts a list of target keys.
type MultiBuild c i k v = Tasks c k v -> [k] -> Store i k v -> Store i k v

sequentialMultiBuild :: Build Monad i k v -> MultiBuild Monad i k v
sequentialMultiBuild build task outputs store = case outputs of
    []     -> store
    (k:ks) -> sequentialMultiBuild build task ks (build task k store)
```

`sequentialMultiBuildA`（`:27-30`）是 `Applicative` 版本，逻辑相同；对 `Applicative` 调度器（`topological`）来说，这等价于把 11 个目标串行地各跑一次图遍历，持久信息在 `store` 里累积。

输入与表格。`test/Main.hs:35-36` 的 `inputs i = initialise i $ \cell -> fromMaybe 0 $ lookup cell $ zip inputCells [1..]` 把 `A1=1`、`A2=2`、`A3=3` 设为输入、其它单元格默认 0。表格（`:38-49`）里 `B1=1`、`B2=B1+1`、`B3=A3*abs B2`、`C1/C2` 用 `IfZero` 相互引用、`F0/F1` 是常量、`'F':_` 是斐波那契递推。注意 `C1`/`C2` 在**静态**视角下成环（互相引用），所以 `Applicative` 组用的是一张把环拆掉的表 `acyclicSpreadsheet`（`:51-62`），由 `tasksA = spreadsheetTaskA acyclicSpreadsheet`（`:70-71`）使用；`Monad` 组用 `tasks = spreadsheetTask spreadsheet`（`:67-68`），动态依赖可以处理 `IfZero` 只走一个分支。

目标列表（`:64-65`）是 11 个键：`A1`、`A2`、`A3`、`B1`、`B2`、`B3`、`C1`、`C2`、`F0`、`F1`、`F4`。判定逻辑在 `test/Main.hs:73-83`：

```haskell
test :: String -> Build Monad i Cell Int -> i -> IO Bool
test name build i = do
    let store   = inputs i
        result  = sequentialMultiBuild build tasks targets store
        correct = all (correctBuild tasks store result) targets
    -- when False $ putStrLn $ "========\n" ++ show (getInfo result) ++ "\n========"
    putStr $ name ++ " is "
    case (trim name, correct) of
        ("dumb", False) -> do putStr "incorrect, which is [OK]\n"; return True
        (_     , False) -> do putStr "incorrect: [FAIL]\n"       ; return False
        (_     , True ) -> do putStr "correct: [OK]\n"           ; return True
```

`testA`（`:85-92`）是 `Applicative` 版本，没有 `dumb` 的特判。顶层用 `testSuite` 给每个系统配初值，`test/Main.hs:94-107`：

```haskell
testSuite :: IO Bool
testSuite = and <$> sequence
    [ test  "dumb      " dumb       ()
    , test  "busy      " busy       ()
    , test  "memo      " memo       ()
    , testA "make      " make       (0, Map.empty)
    , testA "ninja     " ninja      mempty
    , testA "cloudBuild" cloudBuild mempty
    , test  "excel     " excel      (const True, mempty)
    , test  "shake     " shake      mempty
    , test  "bazel     " bazel      mempty
    , test  "cloudShake" cloudShake mempty
    , testA "buck      " buck       mempty
    , test  "nix       " nix        mempty ]
```

初值的选择和持久信息类型一一对应：玩具系统和 `i = ()` 的三个给 `()`；`make` 的 `MakeInfo k` 是普通二元组不是 `Monoid` 新类型，只能显式写 `(0, Map.empty)`；`excel` 的 `ExcelInfo k = (k -> Bool, Chain k)` 是裸二元组——函数分量没有 `Monoid` 实例，`Chain` 只是列表——所以"全部脏"的初值只能手写 `(const True, mempty)`；`VT`/`CT`/`DCT` 都有自己的 `Monoid` 实例（迹列表），`ninja`/`shake`/`bazel` 等的初值用 `mempty` 即可。

`cabal test` 的输出（GHC 9.10.3，12 行，`dumb` 行是唯一非 `correct` 的行）：

```text
dumb       is incorrect, which is [OK]
busy       is correct: [OK]
memo       is correct: [OK]
make       is correct: [OK]
ninja      is correct: [OK]
cloudBuild is correct: [OK]
excel      is correct: [OK]
shake      is correct: [OK]
bazel      is correct: [OK]
cloudShake is correct: [OK]
buck       is correct: [OK]
nix        is correct: [OK]
```

**输出怎么读。** 正常情况应该是 12 行 `X is correct: [OK]`，唯一例外是 `dumb` 那行输出 `incorrect, which is [OK]`；`main`（`:109-112`）在 `testSuite` 返回 `False` 时 `die`，所以全部通过时进程正常退出、`cabal test` 报告测试套件 PASS。逐条解释：

- **`dumb` 的失败是预期的**（`:80-81` 特意用 `trim name == "dumb"` 且 `correct == False` 来判"通过"）。`independent` 只重建目标键本身（`src/Build/Scheduler.hs:211-219`），不重建依赖。这张表里 `B1→B2→B3` 的依赖在 `targets` 顺序下恰好先建被依赖者；`C1`/`C2` 因 `B3 = 6 ≠ 0`，`IfZero` 直接取常量分支、根本不读对方，所以也自洽。真正的破绽在最后一个目标 `F4`：按 `targets` 顺序（`A1 … B3, C1, C2, F0, F1, F4`）走到 `F4` 时，`F0=0`、`F1=1` 已经建好，但 `F2`、`F3` 从未被构建、值还是初始 0。`dumb` 只执行 `F4` 自己的任务，得到 `F3 + F2 = 0 + 0 = 0`，然后 `correctBuild` 从 `F4` 出发重算可达键：`F3` 应等于 `F2 + F1 = 0 + 1 = 1`，与 store 里存的 0 不符，于是判错。这个例子说明"独立式调度器"不是随机出错，而是系统性地漏建依赖。
- **其余 11 个系统正确**，按族看：`busy`/`memo` 递归地把所有依赖都建出来；`topological` 组先按静态依赖图排序、再逐键建；`restarting` 组在发现依赖没建好时把键挪到后面重启（Excel 用计算链，Bazel 用阻塞队列）；`suspending` 组用递归 `fetch` 现发现现挂起。它们都能保证"目标可达的每个非输入键，值等于用最终 store 重算任务的结果"。
- **`correctBuild` 检查什么**（`src/Build.hs:28-34`）：对目标可达的每个键，(i) 若它是输入，`result` 与初始 `store` 的值必须相等（输入没被破坏）；(ii) 若它有任务，`result` 里的值必须等于拿 `result` 重算任务得到的值。它**不检查最小性**——多算了、重复算了都算正确，所以 `busy`/`memo` 能过；它也不检查持久信息是否最小。
- **一个容易忽略的坑**：`testA` 第 89 行用的是 `correctBuild tasks store result`，即用 `Monad` 版 `spreadsheet` 去校验 `Applicative` 版 `acyclicSpreadsheet` 的构建结果——因为 `correctBuild` 的签名只接受 `Tasks Monad`。两边能对上是因为两张表在目标值上恰好一致（`B3 = 6 ≠ 0`，所以 `C1 = C2 = 1000`）；如果 `acyclicSpreadsheet` 的 `IfZero` 走到另一个分支，这个测试会给出假失败。读测试时要意识到这层耦合。

## 5.5 为什么 `busy`/`memo` 正确但非最小

最小性要求"能不重建就不重建、每个键最多建一次"。这两个系统各违反一半。

`busy` 缺的是 memo。`test/Examples.hs:39-47` 的斐波那契是标准反例：

```haskell
fibonacci :: Tasks Applicative Integer Integer
fibonacci n
    | n >= 2 = Just $ \fetch -> (+) <$> fetch (n-1) <*> fetch (n-2)
    | otherwise = Nothing

-- Fibonacci numbers are a classic example of memoization: a non-minimal build
-- system will take ages to compute f[100], doing O(f[100]) recursive calls.
-- The right approach is to build the dependency graph and execute computations
-- in the topological order.
```

`f[n]` 依赖 `f[n-1]` 和 `f[n-2]`，两条路径共享同一批子表达式；没有 memo 时 `f[n-2]` 会被算两次、`f[n-4]` 被算三次……调用次数是斐波那契级别的。电子表格里同样的模式是共享子表达式：`B1` 同时被 `B2` 和 `B3` 引用，`B3` 又被 `C1`、`C2` 引用；`busy` 在每个 `fetch` 处重算，所以同一个单元格会被算多遍。

`memo` 缺的是脏检查。`suspending` 的 `done` 集合（`src/Build/Scheduler.hs:181-192`）只保证"一次构建内不重复"，`perpetualRebuilder`（`src/Build/Rebuilder.hs:33-34`）却永远返回原任务、从不读持久信息，所以每次顶层构建（测试里是 11 次 `sequentialMultiBuild` 的每一步）都会把可达的任务全部重跑。它不比 `busy` 增量，只是去掉了重复执行。

对照面：真正的最小性来自重建器。`make` 用修改时间、`ninja`/`shake` 用验证迹、`bazel`/`cloudShake` 用构造迹，它们都在 `Task` 外面套一层"先判断，再决定跑不跑"的逻辑（`src/Build/Rebuilder.hs:42-131`）。不同重建器能提供的最小性强度不同（能否早截断、能否跨机器复用缓存），这是第 4 章的内容，这里只确认：**`busy`/`memo` 的正确性来自调度器建全了依赖，非最小性来自没有任何持久信息参与判断。**

## 5.6 如何新增一个构建系统

配方只有四步：

1. **选调度器**。从 `topological`、`restarting`、`restarting2`、`suspending`、`independent` 里挑一个，它决定 `c`（`Applicative` 还是 `Monad`）、`i` 的形状（是否带 `Chain k`、是否固定为 `CT k v`），以及额外约束（`topological`/`restarting`/`suspending` 要 `Ord k`，`restarting2` 要 `Hashable v, Eq k`，`independent` 要 `Eq k`）。
2. **选重建器**。它决定 `j` 和额外约束（`modTimeRebuilder` 要 `Ord k`，`vtRebuilder`/`ctRebuilder`/`dctRebuilder` 要 `Eq k, Hashable v`，`dirtyBitRebuilder`/`perpetualRebuilder` 无额外约束）。
3. **统一类型**。写出最终签名 `Build c i k v`：拓扑/挂起/独立取 `i = j`，`restarting` 取 `i = (j, Chain k)`，`restarting2` 取 `i = j = CT k v`。若调度器是 `topological` 而重建器声明在 `Monad`，照 `ninja` 的样子写一个局部 `where rebuilder :: Rebuilder Applicative j k v`。
4. **注册**。加到 `src/Build/System.hs` 的导出列表（`:4-13`），在合适的分组里加定义。

一个类型合法、语义也说得通的新组合（下面这段是假设新增的定义，仓库里没有）：把 Excel 的脏位重建器接到 Shake 的挂起调度器上。

```haskell
-- 把 Excel 的脏位重建器接到 Shake 的挂起调度器上
excelShake :: Ord k => Build Monad (k -> Bool) k v
excelShake = suspending dirtyBitRebuilder
```

判断过程逐条走：

1. `suspending :: forall i k v. Ord k => Scheduler Monad i i k v`（`src/Build/Scheduler.hs:178`）。展开 `Scheduler` 的定义（`:30`）：它接受 `Rebuilder Monad i k v`，返回 `Build Monad i k v`。
2. `dirtyBitRebuilder :: Rebuilder Monad (k -> Bool) k v`（`src/Build/Rebuilder.hs:56`）。两侧 `c` 都是 `Monad`，统一 `i = k -> Bool`。
3. `suspending` 自带的约束是 `Ord k`，`dirtyBitRebuilder` 没有额外约束，所以签名 `Ord k => Build Monad (k -> Bool) k v` 合法。
4. 语义：它和 `excel` 的唯一区别是调度器——脏位信息照旧由外部维护，但依赖是挂起式动态发现的。在测试的 `(const True, mempty)` 信息下它退化成"一次构建内不重复的 `memo`"。这也正好说明 5.3 矩阵里的"空格"不等于"非法"。

反过来，一个**类型不合法**的组合（同样是假设代码）：把 Make 的重建器塞给挂起调度器：

```haskell
-- 不合法：类型检查会失败
makeSuspending :: Ord k => Build Monad (MakeInfo k) k v
makeSuspending = suspending modTimeRebuilder
```

判断过程：`suspending` 要求 `Rebuilder Monad (MakeInfo k) k v`；而 `modTimeRebuilder :: Ord k => Rebuilder Applicative (MakeInfo k) k v`（`src/Build/Rebuilder.hs:42`）。要让这个赋值成立，就得把 `Rebuilder Applicative` 当 `Rebuilder Monad` 用，也就是把 `Task Monad` 当 `Task Applicative` 传给重建器：`Task Applicative` 只承诺 `Applicative f`，而 `modTimeRebuilder` 需要在 `f = Const [k]` 上跑 `dependencies`，`Const [k]` 根本不是 `Monad`，所以拿不到任务，统一失败。同理 `restarting modTimeRebuilder`、`independent modTimeRebuilder` 也不合法。

最后一个容易踩的边界：`restarting2` 的签名把信息钉死成 `CT k v`（`src/Build/Scheduler.hs:148`），这不是风格问题——它的 `fetch`（`:159`）直接调用 `isDirtyCT`，需要 `Store (CT k v) k v`。所以它只能配 `ctRebuilder`；想做一个队列式调度器配 `VT`/`DCT`，必须改调度器实现，不能只写类型签名。

## 本章小结

- 设计空间的正交性来自一行签名 `Scheduler c i j k v = Rebuilder c j k v -> Build c i k v`；`i` 是最终持久信息，`j` 是重建器的信息，调度器可以只复用（`i = j`）或扩展（如 `(j, Chain k)`）。
- `c` 的一致性是组合的第一道门槛：`topological` 要 `Applicative`（静态依赖），重启/挂起要 `Monad`（动态依赖）；但 `Rebuilder` 对 `c` 逆变，所以声明为 `Monad` 的重建器可以通过局部签名提升给 `topological` 用，反方向不行。
- `System.hs` 的 12 个定义 = 9 个网格系统（5 重建器 × 3 调度器的 15 格中 9 格）+ 3 个网格外玩具系统（`dumb`/`busy`/`memo`，持久信息都是 `()`）。
- 测试对 12 个系统跑同一张电子表格；`dumb` 的失败是预期（`:80-81`），`correctBuild` 只查输入完整性和结果自洽性，不查最小性。
- `busy` 缺 memo、`memo` 缺脏检查：正确性靠调度器建全依赖，最小性靠重建器的持久信息。

## 自测

1. `topological` 为什么必须要求 `Applicative` 任务？`suspending` 为什么能接受 `Monad` 任务？
   <details><summary>参考答案</summary>`topological` 要在执行前用 `dependencies`（`src/Build/Task/Applicative.hs:13-14`）把任务实例化到 `Const [k]` 上取出全部依赖，再 `graph`/`topSort`；`Const [k]` 只有 `Applicative` 实例没有 `Monad` 实例，所以任务必须能在 `Applicative` 层运行。`suspending` 是递归 `fetch`：执行任务时遇到依赖就递归构建，先把依赖挂起、建好了再继续（`src/Build/Scheduler.hs:178-192`），依赖是执行中才发现的，只需要 `Monad`。</details>
2. `System.hs` 里 `ninja = topological rebuilder` 的 `where rebuilder :: Rebuilder Applicative (VT k v) k v` 去掉后还能编译吗？为什么？
   <details><summary>参考答案</summary>`vtRebuilder` 声明为 `Rebuilder Monad`，而 `topological` 需要 `Rebuilder Applicative`。二者是子类型关系（`Rebuilder` 在 `c` 上逆变），但 GHC 在推断模式下不会自动做这种提升，必须靠局部类型签名在检查模式下完成子类型化。去掉后大概率报类型不匹配；论文里对应的是显式的 `adaptRebuilder`。这里的判断基于 `System.hs` 三处 `where` 写法和论文 §6.5 的 `adaptRebuilder`，我没有单独跑 GHC 验证报错文本。</details>
3. 5.3 的矩阵里哪些格子是"类型不匹配"，哪些是"类型合法但无系统"？各举一例。
   <details><summary>参考答案</summary>类型不匹配 2 格：修改时间 × 重启式、修改时间 × 挂起式（`modTimeRebuilder` 需要 `Task Applicative` 才能 `dependencies`，而这两个调度器传 `Task Monad`）。类型合法但无系统 4 格：脏位 × 拓扑式、脏位 × 挂起式、验证迹 × 重启式、深层构造迹 × 重启式；它们都能通过局部签名或直接组合通过类型检查，只是没有真实系统对应。</details>
4. `suspending dirtyBitRebuilder` 合法吗？它和 `excel` 差在哪？
   <details><summary>参考答案</summary>合法：`suspending` 要求 `Rebuilder Monad i k v`，`dirtyBitRebuilder` 正是 `Rebuilder Monad (k -> Bool) k v`，`c` 与 `i` 都统一。它和 `excel` 只差调度器（挂起 vs 重启）：脏位由外部维护这一点不变，但依赖改为执行中动态发现。在 `(const True, mempty)` 初值下等价于"一次构建内去重的 `memo`"。</details>
5. 测试里 `dumb` 为什么是预期失败？它在哪个目标上暴露？
   <details><summary>参考答案</summary>`dumb = independent perpetualRebuilder` 只重跑目标键、不建依赖。`targets` 的顺序让 `B1→B2→B3`、`C1↔C2` 恰好自洽，但 `F4` 的深层依赖 `F3`、`F2` 从未构建，值仍是初始 0；`correctBuild` 重算 `F3 = F2 + F1 = 1`，与 store 里的 0 不一致，于是 `F4` 判错。`test` 用 `(trim name, correct)` 特判 `("dumb", False)` 为通过（`test/Main.hs:80-81`）。</details>
6. 为什么 `make` 的初值是 `(0, Map.empty)` 而 `excel` 是 `(const True, mempty)`？
   <details><summary>参考答案</summary>`MakeInfo k = (Time, Map k Time)` 是裸二元组，没有 `Monoid` 实例，所以不能用 `mempty`，必须显式给 `(0, Map.empty)`（表示"当前时间 0、没有任何修改时间记录"，于是所有键都脏）。`ExcelInfo k = (k -> Bool, Chain k)` 同样是裸二元组，函数分量也没有 `Monoid` 实例；而且"全干净"的初值（若手工写成 `(const False, [])`）会让"每个键都最新"的判断成立、什么也不建，所以必须显式写 `(const True, mempty)` 让所有键一开始就是脏的。</details>
7. `correctBuild` 为什么不检查最小性？这让哪些系统"合法"？
   <details><summary>参考答案</summary>`correctBuild`（`src/Build.hs:28-34`）只做两件事：输入键在 result 与初始 store 中一致；目标可达的每个非输入键的值等于用 result 重算任务的值。它不统计重建次数，也不要求跳过已是最新的键。因此 `busy`（重复执行）和 `memo`（每次都全量重算，但一次构建内去重）都能通过；最小性是论文 §2.1 的另一个维度。</details>

> 上一章：[4. 重建器与迹](04-rebuilders-traces.md) ｜ 下一章：[6. 高级模块](06-advanced-modules.md)
