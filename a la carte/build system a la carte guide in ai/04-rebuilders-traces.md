# 4. 重建器与迹：从脏位到深层构造迹

> 一句话定位：调度器决定"轮到哪个键"，重建器决定"这个键还要不要真的重算"；判断依据是两次构建之间留下的那点信息——迹（trace）。

**前置**：第 1–3 章（`Task`/`Store`/`Build`、`Applicative` 与 `Monad` 的差别、调度器通过 `fetch` 触发依赖构建）。本章只讲 `src/Build/Rebuilder.hs`（143 行）与 `src/Build/Trace.hs`（161 行）。

## 4.1 重建器：包住任务的函数

`src/Build/Rebuilder.hs:30`，`Rebuilder` 类型：

```haskell
type Rebuilder c i k v = k -> v -> Task c k v -> Task (MonadState i) k v
```

参数有三个：`key`；`value`（存储里该键的当前值，由调度器传入：`Scheduler.hs:67`、`:110`、`:186`）；`task`（无条件重算该键的任务）。约定只有两条：键已最新就 `return value`——返回旧值、不执行任务；否则执行 `task fetch`，并读写 `i` 里的簿记（迹、脏位、时间戳）。**为什么要 `v`？** "最新"时的返回值必须来自存储，而重建器拿不到存储——`Task` 只能通过 `fetch` 取依赖，`fetch key` 会递归构建该键。更实质的理由在 CT：要判断"当前值是否在候选值列表里"（`Rebuilder.hs:110`），这个值只能由调度器传进来。**为什么输出还是 `Task`？** 判断是否最新可能要先取依赖哈希，取依赖的唯一通道是调度器注入的 `fetch`；重建时执行 `task fetch` 也要拿到它。输出约束从 `c` 变成 `MonadState i`，是因为读写 `i` 需要状态单子：输入的 `Task` 可以是 `Applicative`，输出总是单子式。`i` 就是 `Store.info`（`Store.hs:43`），调度器用 `liftStore`/`liftInfo`/`liftRun` 提升它（`Scheduler.hs:33-45`、`:196-205`，第 3 章）。读每个重建器时固定问三个问题：存什么、凭什么判断、什么条件下可靠。

## 4.2 四个简单重建器

### 4.2.1 `perpetualRebuilder`：永远重建

`src/Build/Rebuilder.hs:33-34` 就两行：`perpetualRebuilder _key _value task = task`。存什么：什么都不存；凭什么判断：不判断；可靠条件：永远"正确但非最小"，是 `dumb`（`System.hs:26`）和 `memo`（`:43`）的基础。

### 4.2.2 `modTimeRebuilder`：修改时间（Make）

持久信息是"逻辑时钟 + 每个键上次的修改时间"：`type Time = Integer`（`Rebuilder.hs:37`）、`type MakeInfo k = (Time, Map k Time)`（`:38`）。

`src/Build/Rebuilder.hs:42-52`，`modTimeRebuilder`：

```haskell
modTimeRebuilder :: Ord k => Rebuilder Applicative (MakeInfo k) k v
modTimeRebuilder key value task fetch = do
    (now, modTimes) <- get
    let dirty = case Map.lookup key modTimes of
            Nothing -> True
            time -> any (\d -> Map.lookup d modTimes > time) (dependencies task)
    if not dirty
    then return value
    else do
        put (now + 1, Map.insert key now modTimes)
        task fetch
```

- 判脏条件：键不在 `modTimes` 里 ⇒ 脏（第 46 行）；否则存在静态依赖 `d` 使 `modTimes[d] > modTimes[key]` ⇒ 脏（第 47 行）。第 47 行的 `time` 绑定的是 `Maybe Time`（`Nothing` 已被上一个分支处理），比较是 `Maybe Time` 的 `Ord`：`Nothing < Just t`。所以**从未记录过的依赖不会把键判脏**，这是模型对真实 Make"缺少先决条件"的简化。
- 重建时 `Map.insert key now` 并把时钟推到 `now+1`（第 51 行）；拓扑序先建依赖，所以重建出的键时间戳总比依赖大。
- `dependencies task`（`Build/Task/Applicative.hs:13-14` 的 `Const` 技巧）只对 `Applicative` 任务有效，故约束是 `Applicative`。

可靠条件：时间戳单调向前（备份软件、时钟回拨会破坏）、精度足够、依赖静态可知。早截断：没有——重建后即使内容没变，时间戳也变新，下游照样重建（论文 §5.1）。

### 4.2.3 脏位：`dirtyBitRebuilder` 与 `dirtyBitRebuilderWithCleanUp`（Excel）

`src/Build/Rebuilder.hs:55-59`，`dirtyBitRebuilder`：

```haskell
-- | If the key is dirty, rebuild it. Used by Excel.
dirtyBitRebuilder :: Rebuilder Monad (k -> Bool) k v
dirtyBitRebuilder key value task fetch = do
    isDirty <- get
    if isDirty key then task fetch else return value
```

- 存 `k -> Bool`；判脏看 `isDirty key`；重建后不清位，只适合"外部置脏、构建时查询"的用法（Excel 用户改单元格）。
- `dirtyBitRebuilderWithCleanUp`（第 61-67 行）把信息换成 `Set k`，重建前先把键从集合删掉（第 66 行，"构建前清位"）。清位与值是否变化无关 ⇒ **没有早截断**（论文 §5.1：这正是 Excel 难做早截断的原因）。两者都不存值、不能复用，可靠性取决于置位协议。

### 4.2.4 `approximateRebuilder`：近似依赖（Excel 的 INDIRECT / IF）

类型：`type ApproximateDependencies k = Map k [k]`（`:73`）、`type ApproximationInfo k = (Set k, ApproximateDependencies k)`（`:76`）。

`src/Build/Rebuilder.hs:81-91`，`approximateRebuilder`（签名在第 80 行）：

```haskell
approximateRebuilder key value task fetch = do
    (dirtyKeys, deps) <- get
    let dirty = key `Set.member` dirtyKeys ||
                case Map.lookup key deps of Nothing -> True
                                            Just ks -> any (`Set.member` dirtyKeys) ks
    if not dirty
    then return value
    else do
        newValue <- task fetch
        when (value /= newValue) $ put (Set.insert key dirtyKeys, deps)
        return newValue
```

- 存什么：本次构建的脏键集合 + "键 → 它可能用到的依赖"的**过近似**表。
- 判脏三条（第 83-85 行）：键已在脏集合里；或表里**没有**这个键（注释第 70-72 行：没有合理近似就当它永远脏，典型是 `INDIRECT` 这种易变函数）；或表里任一依赖在脏集合里。
- 关键在第 90 行：重建后**只有值真的变化**才把键加入脏集合（`when (value /= newValue)`）。这正是论文 §5.1 末尾描述的"最小 + 早截断的脏位重建器"：脏位在构建过程中按"值是否变化"置位，值不变则下游可以保持干净。这需要 `Eq v`。
- 可靠条件：`deps` 必须是真实动态依赖的过近似（多标安全、漏标不安全）；脏集合是本次构建内的状态（代码只增不删，构建结束应由外部清空）。仓库没有把它接进 `Build.System`（`excel` 用 `dirtyBitRebuilder`，`System.hs:64`）。

## 4.3 迹：一个记录三元组

`src/Build/Trace.hs:27-33`，`Trace`：

```haskell
-- | A trace is parameterised by the types of keys @k@, hashes @h@, as well as the
-- result @r@. For verifying traces, @r = h@; for constructive traces, @Hash r = h@.
data Trace k v r = Trace
    { key     :: k
    , depends :: [(k, Hash v)]
    , result  :: r }
    deriving Show
```

- `key`：这条迹属于哪个键；`depends`：**那一次执行**实际读过的依赖，以及读到时它们的哈希；`result`：那一次执行的结果。
- `r = Hash v` ⇒ **验证迹**：只有哈希，能验证"存储里的值还对不对"，不能造出值；`r = v` ⇒ **构造迹**：有值本身，既能验证也能直接复用。
- `VT`/`CT`/`DCT` 都是 `[Trace ...]` 的 newtype（`Trace.hs:39`、`:60`、`:93`），`Monoid` 来自列表拼接，`mempty` 即"没有迹"；真实系统会用更省空间的结构（论文 §5.2.1）。

## 4.4 验证迹 VT

`newtype VT k v = VT [Trace k v (Hash v)]`（`Trace.hs:39`）。

`src/Build/Trace.hs:43-54`，`recordVT` 与 `verifyVT`：

```haskell
recordVT :: k -> Hash v -> [(k, Hash v)] -> VT k v -> VT k v
recordVT key valueHash deps (VT ts) = VT $ Trace key deps valueHash : ts

-- | Given a function to compute the hash of a key's current value,
-- a @key@, and a set of verifying traces, return 'True' if the @key@ is
-- up-to-date.
verifyVT :: (Monad m, Eq k, Eq v) => k -> Hash v -> (k -> m (Hash v)) -> VT k v -> m Bool
verifyVT key valueHash fetchHash (VT ts) = anyM match ts
  where
    match (Trace k deps result)
        | k /= key || result /= valueHash = return False
        | otherwise = andM [ (h==) <$> fetchHash k | (k, h) <- deps ]
```

`recordVT` 把新迹插到表头、旧迹不删，所以 VT 会积累历史。`verifyVT` 的语义是"迹库里**存在**一条能解释当前状态的迹"——`anyM` 是短路的存在量词。一条迹的匹配条件有三条：

1. `k == key`；
2. `result == valueHash`：迹记录的结果哈希等于**存储里当前值**的哈希，用来拦截"值被外部改过/换过"；
3. 对所有 `(k, h) <- deps`，`fetchHash k == h`：所有依赖的**当前**哈希都等于记录值。

第 3 步的 `fetchHash` 在 `vtRebuilder`（`Rebuilder.hs:97`）里是 `fmap hash . fetch`：它经调度器的 `fetch` 取每个依赖当前的哈希，因此**验证可能触发依赖构建**（论文 §5.2：很多实际的构建步骤发生在检查是否需要重建的过程中），`verifyVT` 的返回类型才是 `m Bool`。**为什么"依赖哈希全等 ⇒ 可跳过"？** 迹记录的是"上次用这些输入算出了这个结果"；如果现在所有输入哈希都与记录一致，重跑任务只会得到同一个值（确定性假设），存储里的值已经是最新的。条件 2 把跳过限制在"当前值恰好是这条迹的产物"：值被外部换过时，即使输入没变也不能跳过。**早截断如何自然发生。** 改 `main.c` 里一句注释：`main.o` 被重算，但算出的内容哈希不变。于是 `main.exe` 的迹里记的 `main.o` 哈希仍等于当前哈希 ⇒ 第 3 步通过 ⇒ `main.exe` 跳过。VT 不需要知道"`main.o` 被重建过"，它只比哈希：**上游重算了但结果没变，下游的迹就仍然匹配。**动态依赖方面，`depends` 来自 `track`（`Build/Task/Monad.hs:26-33`，用 `WriterT` 把每次 `fetch` 的键和值记下来），是上次执行的**真实**依赖。所以 VT 能验证 `Monad` 任务：先按旧迹取哈希；不匹配才执行任务，执行中可能发现另一组依赖，`recordVT` 记下新迹。`anyM` 遍历所有历史迹，让不同历史执行的不同依赖集合都能用来验证——这是 VT 处理动态依赖和 `IF` 这类分支的关键。

## 4.5 构造迹 CT

`newtype CT k v = CT [Trace k v v]`（`Trace.hs:60`）：`r = v`，**存值**。`recordCT :: k -> v -> [(k,Hash v)] -> CT k v -> CT k v`（第 72-73 行）与 `recordVT` 同形，只是把结果哈希换成结果值。

`src/Build/Trace.hs:79-86`，`constructCT`：

```haskell
constructCT :: (Monad m, Eq k, Eq v) => k -> (k -> m (Hash v)) -> CT k v -> m [v]
constructCT key fetchHash (CT ts) = catMaybes <$> mapM match ts
  where
    match (Trace k deps result)
        | k /= key  = return Nothing
        | otherwise = do
            sameInputs <- andM [ (h==) <$> fetchHash k | (k, h) <- deps ]
            return $ if sameInputs then Just result else Nothing
```

`constructCT` 与 `verifyVT` 的区别从类型就能看出来：它不接收"当前值的哈希"，而是**返回候选值列表**（`[v]`）。对每条键相同的迹，检查依赖哈希是否全部与当前一致；一致就把迹里的 `result`（值本身）收进列表。为什么是列表：非确定性任务对同一组输入可能有多个合法结果，构造迹把历史结果都留着（论文 §5.3）；也正因为存的是值，这张表可以跨用户/机器共享，这是云端构建的基础。

`src/Build/Rebuilder.hs:107-117`，`ctRebuilder`：

```haskell
ctRebuilder :: (Eq k, Hashable v) => Rebuilder Monad (CT k v) k v
ctRebuilder key value task fetch = do
    cachedValues <- constructCT key (fmap hash . fetch) =<< get
    if value `elem` cachedValues
    then return value -- The current value has been verified, let's keep it
    else case cachedValues of
        (cachedValue:_) -> return cachedValue -- Any cached value will do
        _ -> do -- No cached values, need to run the task
            (newValue, deps) <- track task fetch
            modify $ recordCT key newValue [ (k, hash v) | (k, v) <- deps ]
            return newValue
```

1. **当前值 ∈ 候选**（第 110 行）：当前值能被某条迹解释（输入没变，且这个值就是那条迹的结果）⇒ `return value`，保持不动。这就是"用构造迹做验证"。
2. **候选非空，但当前值不在其中**（第 113 行）：不执行任务，直接返回任意一个候选值——**云端缓存命中**：本地没有可用值（或值过时），但迹里存着"这组输入能构造出的结果"，复制一个即可。候选都对应同一组输入，按非确定性的正确性定义都合法。
3. **候选为空**（第 114-117 行）：没有迹能覆盖当前输入 ⇒ 执行 `track task fetch`，并用 `recordCT` 记下新值 + 依赖哈希。

**VT 与 CT 的本质区别**：只存哈希，就只能回答"存储里这个值还对不对"；存了值，才能回答"该给这个键什么值"——前者只能验证，后者可以构造/复用。所以云端缓存只有 CT 这一类能做（`bazel`、`cloudShake`、`cloudBuild`，`System.hs:76`、`:81`、`:89`），VT 用于 `ninja`、`shake`（`:56`、`:69`）。另外，`isDirtyCT`（`Trace.hs:63-68`）把同样的匹配逻辑做成 `Bool`，供 Bazel 的重启式调度器 `restarting2` 判断依赖是否干净（`Scheduler.hs:159`，第 3 章）。

## 4.6 深层构造迹 DCT

### 4.6.1 设计意图：只看叶子输入

CT 验证一个键，要先让它的**直接依赖**都最新、再逐个取哈希；键越靠上，验证代价越随传递依赖数增长。DCT 的设想是只记**末端输入**。表示与 CT 完全相同，但多一条不变量：

`src/Build/Trace.hs:90-93`，`DCT` 与它的不变量：

```haskell
-- | Our current model has the same representation as 'CT', but requires an
-- additional invariant: if a DCT contains a trace for a key @k@, then it must
-- also contain traces for each of its non-input dependencies.
newtype DCT k v = DCT [Trace k v v] deriving (Monoid, Semigroup, Show)
```

`src/Build/Trace.hs:96-100`，`deepDependencies`：

```haskell
deepDependencies :: (Eq k, Hashable v) => DCT k v -> Hash v -> k -> [k]
deepDependencies (DCT ts) valueHash key =
    case [ map fst deps | Trace k deps v <- ts, k == key, hash v == valueHash ] of
        []       -> [key] -- The @key@ is an input
        (deps:_) -> deps  -- We assume there is only one record for a pair (k, v)
```

`deepDependencies dct valueHash key` 的第二个参数，按签名和用法都应当是**某个键当前值的哈希**：它在迹库里找"键是 `key`、且记录的 `result` 的哈希等于 `valueHash`"的迹，返回那条迹记录的依赖键；一条都找不到 ⇒ `key` 是输入，返回 `[key]`。用当前值哈希是为了对号入座：同一个键可能有多条历史迹（值不同、依赖也可能不同）。

`src/Build/Trace.hs:104-109`，`recordDCT`：

```haskell
recordDCT :: forall k v m. (Eq k, Hashable v, Monad m)
          => k -> v -> [k] -> (k -> m (Hash v)) -> DCT k v -> m (DCT k v)
recordDCT key value deps fetchHash dct@(DCT ts) = do
    let deepDeps = concatMap (deepDependencies dct $ hash value) deps
    hs <- mapM fetchHash deepDeps
    return $ DCT $ Trace key (zip deepDeps hs) value : ts
```

设计意图：对每个直接依赖 `d`，用 `d` 当前值的哈希去查 `d` 的迹，把 `d` 换成它的输入键；再取这些输入键的当前哈希，记成一条只引用输入的新迹。配合不变量和"先依赖后本键"的记录顺序，一次完整构建后每条 DCT 迹的 `depends` 里就只剩输入键了。验证侧是 `constructDCT key fetchHash (DCT ts) = constructCT key fetchHash (CT ts)`（第 114-116 行）：表示没变，区别全在数据——迹里记的依赖键应该是输入键。

**两个设计问题的答案（按论文语义）。(a) 为什么支持浅构建？** 浅构建（shallow build）问的是：判断 `main.exe` 是否最新，能不能不去碰 `util.o`、`main.o`？若迹里记的是叶子输入，就能：验证只对 `util.c`、`util.h`、`main.c` 这几个键 `fetch`。输入键没有任务、直接读存储，`fetch` 几乎不花钱，中间层因此可以完全不被构建。云端版本更进一步：客户端本地算叶子输入的哈希，向中心服务器查一次 `(main.exe, [叶子哈希]) → value` 就能取回结果，中间产物不必存在（论文 §5.4、§8.4）。——但按 4.6.2，本仓库的 DCT 没有真正兑现这一点。

**(b) 为什么没有早截断、为什么要求确定性？**

- **没有早截断**：早截断是"上游重算但结果没变 ⇒ 下游跳过"的**传播**判断；DCT 根本不观察中间结果，就没有传播可截断。中间层的值变了而叶子输入没变时，DCT 仍认为上层最新。
- **要求确定性**：DCT 记叶子输入，缓存的却是"由某条中间路径产出的值"，默认"叶子输入唯一决定中间结果、进而唯一决定最终结果"。任务非确定时假设断裂。论文 §8.4 的 Frankenbuild 就是实例：profiling 非确定，`main.prof` 每次可能不同，而 `report.txt` 的 DCT 只记 `main.exe` 的哈希；清掉 `main.prof` 重新生成后，DCT 仍从云端取回旧 `report.txt`，结果与本地 `main.prof` 不一致，同时违反三种正确性定义。
- 换个角度：CT 是"只看一层"（n=1）、DCT 是"看到底"（n=∞）；取中间的 n 可换回部分早截断能力，代价是失去简单浅构建、仍要求确定性（论文 §5.4 末尾）。

### 4.6.2 实现与意图不符（疑似 bug）

`recordDCT` 第 107 行（`src/Build/Trace.hs:107`）传的却是 `hash value`——**本键新值的哈希**，而不是被查依赖 `d` 自己的值哈希。于是 `deepDependencies dct (hash value) d` 必须同时满足"`d` 的键匹配"和"`d` 迹的 `result` 哈希 = 本键新值哈希"，这几乎不可能命中（除非两个键的值恰好相同），函数走 `[] -> [key]` 分支，把直接依赖原样返回。结果是：**每条 DCT 迹记录的是直接依赖，而不是输入键。**

实测确认了这一点（GHC 9.10.3，9 个键的 Collatz 链用 `nix` 构建后打印 `getInfo`）：

```text
DCT [Trace {key = 9, depends = [(8,Hash 2)], result = 1},
     Trace {key = 8, depends = [(7,Hash 4)], result = 2},
     ...
     Trace {key = 2, depends = [(1,Hash 6)], result = 3}]
```

`key = 9` 依赖的是 `key = 8`，不是论文期望的输入键 1：每条迹只记一层直接依赖，DCT 在语义上退化成了 CT。后果是"中间结果不变就截断下游"的能力反而回来了——实测改输入后，`nix` 只重跑了 Collatz 链上的 key 2、3（与 `shake` 的早截断表现一致），而不是论文说的"整条链重跑、没有早截断"；浅构建也没有兑现（验证仍要中间层的哈希）。这疑似是一个 bug：`deepDependencies` 期待依赖自己的值哈希，而 `recordDCT` 手里就有 `fetchHash`（它本来就是单子的），完全有条件先取依赖的哈希再查。1.0 版本没有这组 API，无法确认是否为 1.1 引入的回归。措辞上只能说它与 `Trace.hs:90-92` 的注释、以及论文 §5.4 的描述不一致；它不影响正确性（记直接依赖一样能验证），只影响浅构建和早截断这两个"卖点"。

`dctRebuilder`（`Rebuilder.hs:120-131`）与 `ctRebuilder` 逐行同构：第 123 行用 `constructDCT`、第 130 行用 `recordDCT` 写回状态，三种情形一一对应；由于 4.6.2 的问题，行为落回了 CT。

## 4.7 步进迹 ST：Shake 的省空间技巧

VT 为每个依赖存一个 `Hash v`（现实中 32 字节），而 Shake 的键只是 4 字节的 `Int`，且值相等性可自定义，`Hash v` 不一定是好编码。ST 改为**不存依赖哈希、存时间戳**。

`src/Build/Trace.hs:124-132`，`Step`、`TraceST` 与 `ST`：

```haskell
newtype Step = Step Int deriving (Enum, Eq, Ord, Show)
instance Semigroup Step where Step a <> Step b = Step $ a + b
instance Monoid Step where mempty = Step 0; mappend = (<>)

data TraceST k r = TraceST k [k] r deriving Show

-- | A step trace, records the resulting value, the step it last build, the step
-- where it changed.
newtype ST k v = ST [TraceST k (Hash v, Step, Step)]
```

- `Step`（第 124 行）是带 `Ord`/`Monoid` 的整数，表示"第几次构建"，加法即合并；`TraceST k r = TraceST k [k] r`（第 128 行）；`ST k v = ST [TraceST k (Hash v, Step, Step)]`（第 132 行），载荷是结果哈希 + `built` + `changed`。

`built` 是这个键上次被构建的步数，`changed` 是它的结果上次**发生变化**的步数（值变了 ⇒ `changed = built`；没变 ⇒ `changed` 停在更早的步数）。`latestST`（第 135-137 行）按 `built` 取最新的迹；`recordST`（第 139-147 行）在重建后的值哈希与最新迹一致时沿用旧 `changed`，否则令 `changed = step`（第 143-145 行）。

`src/Build/Trace.hs:149-161`，`verifyST`：

```haskell
-- | Given a function to compute the hash of a key's current value,
-- a @key@, and a set of verifying traces, return 'True' if the @key@ is
-- up-to-date.
verifyST :: (Monad m, Eq k, Hashable v) => k -> v -> (k -> m ()) -> m (ST k v) -> m Bool
verifyST key value demand st = do
    me <- latestST key <$> st
    case me of
        Just (TraceST _ deps (hv, built, _)) | hash value == hv -> do
            mapM_ demand deps
            st <- st
            -- things with no traces must be inputs, which I'm going to ignore for now...
            return $ and [ built >= chng | Just (TraceST _ _ (_, _, chng)) <- map (`latestST` st) deps]
        _ -> return False
```

1. 没有最新迹 ⇒ `False`（没建过，无法验证）；
2. `hash value /= hv` ⇒ `False`（当前值被外部改过）；
3. `mapM_ demand deps` 把每个依赖"催"到最新（`stRebuilder` 里 `demand = void . fetch`，会触发依赖构建），然后重读迹库（第 158 行），因为 demand 可能刚更新了它；
4. 对每个**有迹的**依赖要求 `built >= changed`：本键上次构建不早于依赖上次变化；
5. 没有迹的依赖当作输入忽略（第 159 行注释）。

`stRebuilder`（`Rebuilder.hs:134-143`）的状态是 `(Step, ST k v)`：`verifyST` 只读 `snd`，重建后写回 `recordST step`、`Step` 不变——推进步数是调用方的责任（真实 Shake 每次构建递增时间戳）。仓库里没有代码推进它，`Build.System` 也没有接入 `stRebuilder`（`shake` 用 VT，`System.hs:69`）。**与 VT 的取舍。** 空间上每个键 O(1)（applicative 任务甚至能把依赖列表整个省掉）。语义上有可观察差异，论文图 7 的例子：初始完整构建全部 `built = changed = 1`；改 `util.c` 建 `util.o`（`built = changed = 2`）；再把 `util.c` 改回原内容、建 `main.exe`。VT 会把 `util.o` 按旧迹重建回原值，于是 `main.exe` 的依赖哈希与初始一致 ⇒ 不重建；ST 的时间戳只会前进，`util.o` 的 `changed` 已经推进，`main.exe` 的 `built = 1` 小于它 ⇒ 重建（重建后值未变，`changed` 仍记为 1）。一句话：**ST 用"时间戳单调"换空间，早截断变弱**。注意：本仓库 `verifyST` 忽略没有迹的依赖（第 159 行），而 `util.c` 是输入、没有迹，所以图 7 的例子在这个模型里**不能完整复现**（`util.c` 的改动不会通过 `verifyST` 传导到 `util.o`）；真实 Shake 把文件修改时间纳入 `changed` 的比较。

## 4.8 归纳表

| 重建器 | 持久信息 `i` | 存值 | 早截断 | 云端复用 | 要求确定性 | 对应系统 |
|---|---|---|---|---|---|---|
| `perpetualRebuilder` | 无 | 否 | 否 | 否 | 否 | `dumb`、`memo` |
| `modTimeRebuilder` | `(Time, Map k Time)` | 否（时间） | 否 | 否 | 否 | `make` |
| `dirtyBitRebuilder` | `k -> Bool` | 否 | 否 | 否 | 否 | `excel` |
| `dirtyBitRebuilderWithCleanUp` | `Set k` | 否 | 否 | 否 | 否 | （未接入） |
| `approximateRebuilder` | `(Set k, Map k [k])` | 否 | 是（值不变不标脏） | 否 | 否 | （未接入） |
| `vtRebuilder` | `VT k v`（哈希） | 否 | 是 | 否（只能验证） | 否 | `ninja`、`shake` |
| `ctRebuilder` | `CT k v`（值） | 是 | 是 | 是 | 否（候选可多值） | `bazel`、`cloudShake`、`cloudBuild` |
| `dctRebuilder` | `DCT k v`（值 + 叶子输入，设计上） | 是 | 否（设计上） | 是（设计上） | **是** | `buck`、`nix` |
| `stRebuilder` | `(Step, ST k v)`（哈希 + 时间戳） | 否 | 是（语义更弱） | 否 | 否 | （未接入；真实 Shake） |

- 表格按论文的**设计意图**填写，`dctRebuilder` 一行尤其注意：本仓库 1.1 的 `recordDCT` 疑似 bug（§4.6.2），实际记录直接依赖，跑起来早截断还在、浅构建没兑现，行为接近 `ctRebuilder`。"要求确定性"只有 DCT（设计上）为"是"：VT/CT 存的值是某次执行的真实产物，任务非确定时重跑可能给出另一个值，但那也是"可能结果"，按论文 §8.3 仍合法。对应系统照抄 `src/Build/System.hs`：`dumb`/`memo`（`:26`/`:43`）、`make`（`:48`）、`excel`（`:64`）、`ninja`（`:52-56`）、`shake`（`:68-69`）、`bazel`（`:75-76`）、`cloudShake`（`:80-81`）、`cloudBuild`（`:85-89`）、`buck`（`:93-97`）、`nix`（`:101-102`）。未接入的三个（`dirtyBitRebuilderWithCleanUp`、`approximateRebuilder`、`stRebuilder`）是论文描述的变体，仓库只提供了函数。

## 4.9 一个容易混淆的点：早截断与"看叶子"不是一回事

- **早截断**是关于**传播**的：上游被重算之后，要不要继续重算下游？VT 的答案藏在 `verifyVT` 第 3 步——重新取上游的哈希，和迹里记录的比，相同就停。所以早截断的前提是"上游真的被重算了"，VT 必须先付出重算上游的代价。
- **DCT 看叶子**是关于**跳过中间层**的（设计意图）：它不问"中间层重算后变了没有"，因为它根本不重算中间层，直接拿叶子输入的哈希判定 `main.exe`。这在确定性任务下判断更强（省掉中间计算、支持浅构建），但它**不感知中间结果**：一旦中间结果不再由叶子输入唯一决定（非确定性，或浅构建里中间产物来自别处），它就会给出错误的"最新"。
- 论文因此说 DCT"没有早截断"：不是它做得比 VT 差，而是它把"用中间结果做截断判断"这条路整个放弃了。VT 用"重算 + 比哈希"换正确性兜底；DCT 用"只看叶子 + 要求确定性"换更强的跳过能力。注意以上都是**设计意图**：本仓库 1.1 的 `recordDCT` 有 4.6.2 那个疑似 bug，实际记的是直接依赖，所以跑出来的 DCT 反而保留了早截断、也没有浅构建——要分清"论文的 DCT"和"这个仓库的 DCT"。

## 本章小结

- `Rebuilder` 把"无条件重算"的任务包成"按需重算 + 记账"的任务：键最新就 `return value`，否则执行原任务；因此需要当前值 `v`、需要 `fetch`、需要 `MonadState i` 写迹。
- 简单重建器存的是位、时间戳或脏键集合，判断便宜但能力有限；`approximateRebuilder` 是论文里"能早截断的脏位重建器"的模型。
- 迹是 `Trace { key, depends :: [(k, Hash v)], result :: r }`：`r = Hash v` 是 VT（只能验证），`r = v` 是 CT（能验证也能复用），DCT 是加了"依赖摊平成输入"不变量的 CT，ST 用时间戳替代依赖哈希。
- VT/CT 支持早截断与动态依赖；DCT 在设计上支持浅构建、失去早截断、要求任务确定性；ST 省空间但早截断语义更弱。最后：本仓库 1.1 的 `recordDCT`（`Trace.hs:107`）疑似 bug，实际记录直接依赖，DCT 退化成 CT（§4.6.2）。

## 自测

1. `Rebuilder` 的签名是 `k -> v -> Task c k v -> Task (MonadState i) k v`。`vtRebuilder` 只用到 `hash value`，为什么不能把参数 `v` 换成 `Hash v`？
   <details><summary>参考答案</summary>因为 `Rebuilder` 是统一接口，调度器只知道存储里的当前值（`getValue key store`，`Scheduler.hs:67`），不知道它的哈希；传 `Hash v` 还要额外要求 `Hashable v`，而 `perpetualRebuilder`、脏位重建器用不到哈希。另外 CT 要拿 `v` 做 `elem` 比较（`Rebuilder.hs:110`）。</details>
2. `modTimeRebuilder` 判脏时第 47 行的 `time` 是什么类型？如果依赖 `d` 从来没被记录过，会怎样？
   <details><summary>参考答案</summary>`time :: Maybe Time`（`Nothing` 已被第 46 行处理）。比较是 `Maybe Time` 的 `Ord`，`Nothing < Just t`，所以从未记录的依赖不会大于键的时间，不会把键判脏。</details>
3. 用 `verifyVT` 的匹配条件解释：为什么"上游重算了但结果没变"时下游可以跳过？
   <details><summary>参考答案</summary>下游迹的 `depends` 记录了上游当时的哈希；上游重建后值哈希不变，当前哈希仍等于记录值（第 3 步通过），加上下游自己的当前值哈希等于迹的 `result`（第 2 步），整条迹匹配 ⇒ 跳过。VT 不需要知道上游是否被重算过。</details>
4. 什么情况下 `ctRebuilder` 不执行任务、却会改变存储里的值？
   <details><summary>参考答案</summary>第二种情形（`Rebuilder.hs:112-113`）：候选非空但当前值不在其中，返回任意候选值。调度器随后把新值写进存储（`Scheduler.hs:73`、`:120`、`:190`），存储被更新但任务没有执行——云端缓存命中。</details>
5. 为什么 DCT 不能提供早截断？举一个非确定性任务下 DCT 出错的例子。
   <details><summary>参考答案</summary>DCT 的迹只含叶子输入哈希，从不观察中间结果，所以"上游重算后值是否变化"这个早截断判断所依据的信息不存在。例子（论文 §8.4 图 12）：`report.txt` 由 `main.prof` 生成，profiling 非确定；清掉 `main.prof` 后重新生成，`main.exe` 哈希不变，DCT 仍取回旧 `report.txt`，与本地 `main.prof` 不一致（Frankenbuild）。注意这是论文的 DCT；本仓库实现退化成 CT，实测反而有早截断（见第 7 题）。</details>
6. 论文图 7 里把 `util.c` 改回原内容后，VT 不重建 `main.exe`，ST 却会。原因是什么？这个仓库的 `verifyST` 能复现吗？
   <details><summary>参考答案</summary>VT 逐个依赖比哈希：`util.c` 恢复后 `util.o` 重建回原值，`main.exe` 的依赖哈希与初始迹一致 ⇒ 跳过。ST 只有单调时间戳：`util.o` 的 `changed` 已前进，`main.exe` 的 `built` 比它早 ⇒ 重建。本仓库 `verifyST` 忽略没有迹的依赖（`Trace.hs:159`），`util.c` 的修改不会传导，所以不能完整复现。</details>
7. 实测中 `nix` 构建后 DCT 里每条迹只记录直接依赖（例如 `key = 9` 依赖 `key = 8`）。原因是什么？会不会破坏正确性、会不会改变早截断表现？
   <details><summary>参考答案</summary>`recordDCT` 第 107 行用 `hash value`（本键新值的哈希）去查每个依赖的迹，而不是依赖自己的值哈希，所以 `deepDependencies` 查不到、退化为 `[key]`，直接依赖被当成输入记录。不破坏正确性（记直接依赖同样能验证），但验证 `main.exe` 时仍要问 `util.o`、`main.o` 的哈希——"中间结果不变就截断下游"的能力因此保留，实测改输入后 `nix` 只重跑 key 2、3，和 `shake` 一致；浅构建没有兑现。疑似 bug，见 §4.6.2。</details>

> 上一章：[3. 调度器](03-schedulers.md) ｜ 下一章：[5. 设计空间](05-design-space.md)
