# 1. 三个核心类型：Task、Store、Build

> 一句话定位：把"构建系统"压缩成一个函数签名，再拆开签名里的每个类型，看清一次构建究竟在传什么、记什么、承诺什么。

**前置**：建议先读第 0 章导读；论文 §3 可以边读边对照。本章只用到 `data`/`type`、rank-2 类型，以及 `State`/`Writer` 两个常见单子。

## 1.1 Build：一个"什么也没规定"的签名

`src/Build.hs:17-19`，`Build`：

```haskell
-- | A build system takes a description of 'Tasks', a target key, and a store,
-- and computes a new store, where the key and its dependencies are up to date.
type Build c i k v = Tasks c k v -> k -> Store i k v -> Store i k v
```

读法：`Build` 是一个**函数**，吃三样东西——任务描述 `Tasks c k v`、目标键 `k`、旧存储 `Store i k v`——吐出一个新存储。注意参数顺序（任务、键、存储），也注意返回值不是"目标的值"，而是**整个新存储**：构建系统的产物是状态，目标的值只是状态里的一部分。

四个类型参数各有分工：`c` 是任务的能力约束（`c = Applicative` 表示依赖静态可知，`c = Monad` 表示依赖执行中才能确定，第 2 章展开）；`i` 是构建信息的类型；`k`/`v` 是键/值。`Build` 对 `i` 不做任何要求，所以同一个签名既表示"没有持久信息"的系统（`i = ()`），也表示"带迹"的系统（`i = VT k v`）。注意 `Build` 本身**一个类型类约束都没有**：`Eq k`、`Ord k`、`Hashable v` 全部出现在具体实现上（§1.5、§1.6 会看到），接口不为任何具体策略买单。

说它"什么也没规定"，是因为类型只约束了输入输出的**形状**：

- 没说哪些键要处理。注释里的承诺是"目标键及其依赖是最新的"，但"依赖"是什么，由 `Tasks` 和执行过程决定。
- 没说顺序。先算谁、后算谁，签名里没有信息。
- 没说要不要复用旧值。`Store` 里明明有旧值，`Build` 可以完全不看。
- 没说 `info` 怎么变，也没说成环/失败怎么办。
- 没说多目标。`Build` 一次只处理一个键；测试里的多目标是自己折出来的（`test/Main.hs:20-25` 的 `MultiBuild`）。

最能说明问题的是三个系统签名几乎一样、行为却不同：

- `dumb :: Eq k => Build Monad () k v`（`src/Build/System.hs:25`）：只重算目标键，故意不正确；
- `busy :: Eq k => Build Monad () k v`（`:31`）：递归重算所有依赖，正确但非最小；
- `memo :: Ord k => Build Monad () k v`（`:42`）：同样正确，但会去重。

类型相同，差别全在实现里。所以"这个构建系统对不对、小不小"不能从签名读出来，必须另有定义：正确性用后面的 `correctBuild` 编码成可执行检查（§1.6），最小性只在论文 §2.1 里讨论，代码不检查。这也是为什么实现被拆成 `Scheduler`（顺序）和 `Rebuilder`（要不要重算）两个正交零件：`type Scheduler c i j k v = Rebuilder c j k v -> Build c i k v`（`src/Build/Scheduler.hs:30`）。后面每章补一个空缺：第 2 章讲清 `c`（任务能提前知道多少依赖），第 3 章 `Scheduler` 补顺序，第 4 章 `Rebuilder` 补"要不要复用旧值"（也就是 `info` 的用途），第 5 章组合成 12 个系统。

## 1.2 Task：通过回调拿依赖的任务描述

`src/Build/Task.hs:8-14`，两个类型同义词：

```haskell
-- | A 'Task' is used to compute a value of type @v@, by finding the necessary
-- dependencies using the provided @fetch :: k -> f v@ callback.
type Task c k v = forall f. c f => (k -> f v) -> f v

-- | 'Tasks' associates a 'Task' with every non-input key. @Nothing@ indicates
-- that the key is an input.
type Tasks c k v = k -> Maybe (Task c k v)
```

先逐字读 `Task`：它的类型是一个函数，而不是某个 `v`。参数 `fetch :: k -> f v` 是"给我一个键，我在 `f` 里给你这个键的值"；返回值 `f v` 是"我在 `f` 里的结果"。`forall f. c f =>` 写在函数类型左边，是一个 rank-2 类型：一个 `Task` 值必须对**所有**满足 `c` 的 `f` 都成立，而不是在某一次使用里把 `f` 定死成某一个类型。用自然语言说："只要给我任意一个满足 `c` 的上下文 `f`，再加一个在 `f` 里取依赖的回调，我就能在 `f` 里算出 `v`。"

这带来两个直接后果。第一，任务体里只能使用 `c` 提供的操作：`c = Applicative` 时只能 `pure`/`<$>`/`<*>`，不能 `>>=`；`c = Monad` 时才能按依赖的值做 `if`/递归。第二，**用哪个 `f` 由调用方选**，于是同一段任务描述可以在不同上下文里跑：

`src/Build/Task/Monad.hs:21-22`，`trackPure` 选 `f = Writer [k]`：

```haskell
trackPure :: Task Monad k v -> (k -> v) -> (v, [k])
trackPure task fetch = runWriter $ task (\k -> writer (fetch k, [k]))
```

`Writer [k]` 是"带一个 `[k]` 日志的计算"；`writer (v, w)` 表示"值 `v`，并向日志追加 `w`"。所以这里回调每次被调用，就把键 `k` 记进日志、同时返回纯函数 `fetch` 给出的值；任务跑完，`runWriter` 拿出 `(值, 依赖列表)`。

`src/Build/Task/Monad.hs:43-45`，`compute` 选 `f = Identity`：回调直接读存储，没有日志。

```haskell
-- | Run a task in a given store.
compute :: Task Monad k v -> Store i k v -> v
compute task store = runIdentity $ task (\k -> Identity (getValue k store))
```

同文件的 `computePure`（`:40-41`）是它的纯版本：直接把 `k -> v` 函数当作 `fetch`，不经过 `Store`。

`src/Build/System.hs:37`，`busy` 选 `f = State (Store () k v)`：回调是可以读写存储的状态计算，任务里一次 `fetch` 就顺便把依赖构建出来（§1.5）。

这就是"为什么依赖要通过回调 `k -> f v` 拿，而不是直接传 `Store`"的核心答案：**任务描述要对上下文无知**。如果签名是 `Store i k v -> v`，它会固定死三件事：只能纯读、只能读当前这一个存储、没法记录它到底读了哪些键。回调把"怎么取依赖"变成调用方的选择：`trackPure` 用来记录依赖，`compute` 用来重算，`busy` 用来递归构建，后面第 2 章的 `track`/`liftMaybe`/`liftEither` 用 `WriterT`/`MaybeT`/`ExceptT` 继续换 `f`。同一段任务体，换一个 `fetch` 就换了语义——这正是论文 §3.4 "The Need for Polymorphism in Task" 的要点：给定一个任务描述，我们想拿它去喂许多不同的构建系统，所以它不能把 `f` 固定成某一个。

`c` 是"约束构造器"（`ConstraintKinds` 让约束本身能作为类型参数传递，`src/Build/Task.hs:1` 打开了它）：`c` 可以是 `Functor`、`Applicative`、`Monad`，也可以是 `MonadState Cache`（`test/Examples.hs:69` 的 `cloudAckermann`），只要任务体用到的效果都在 `c` 里。

`Tasks` 给 `Task` 加了索引：`k -> Maybe (Task c k v)`。`Nothing` 表示"这个键是输入"——不是"没有值"，而是"没有计算它的任务，值由存储提供"。仓库用 `isInput` 把这个约定写成了函数（`src/Build/Task/Monad.hs:36-37`）：

```haskell
isInput :: Tasks Monad k v -> k -> Bool
isInput tasks = isNothing . tasks
```

`Nothing` 是输入这一点会贯穿全书：`busy` 读到 `Nothing` 就查存储，`correctBuild` 读到 `Nothing` 就检查输入有没有被改坏。

### 一个具体例子：sprsh1

`test/Examples.hs:89-92`：

```haskell
sprsh1 :: Tasks Applicative String Integer
sprsh1 "B1" = Just $ \fetch -> (+)  <$> fetch "A1" <*> fetch "A2"
sprsh1 "B2" = Just $ \fetch -> (*2) <$> fetch "B1"
sprsh1 _    = Nothing
```

这个任务描述说：`B1 = A1 + A2`，`B2 = 2 * B1`，其它键（`A1`、`A2`、以及任何没列出的键）都是输入。注意 `fetch "A1" :: f Integer` 和返回值 `f Integer` 是同一个 `f`；`<$>`/`<*>` 来自 `c = Applicative`。同一段描述可以：

1. 在 `f = Const [String]` 里跑，`fetch = \k -> Const [k]`，得到 `Const ["A1","A2"]`，即静态依赖列表——`src/Build/Task/Applicative.hs:13-14` 的 `dependencies` 就是这么做的（`Const` 技巧第 2 章讲）；
2. 在 `f = Identity` 里跑，`fetch` 读存储，得到 `B1` 的实际值。

如果任务签名是 `Store -> v`，第 1 种用法根本写不出来——这正是回调的价值。

## 1.3 Store：全函数 + 一块构建信息

`src/Build/Store.hs:42-43`：

```haskell
-- | An abstract datatype for a key/value store with build information of type @i@.
data Store i k v = Store { info :: i, values :: k -> v }
```

两个字段。`info :: i` 是"构建信息"：一次构建要留给下一次构建的东西，类型完全由具体系统挑（本节末尾展开）。`values :: k -> v` 是键到值的映射——注意它**是一个函数，不是 `Map k v`**。

为什么用全函数？至少三条，都能在代码里找到依据：

1. **不要求 `Ord k`。** `Store` 的定义和 `getValue`/`putInfo`/`mapInfo`/`initialise` 都没有 `Ord` 约束；只有真正需要比较键的地方才加：`putValue` 要 `Eq k`（`src/Build/Store.hs:67`），拓扑式调度要 `Ord k`（`src/Build/Scheduler.hs:59`）。若 `values` 是 `Map`，`Ord k` 就会从"调度器的需求"变成"存储的需求"，泄漏到每一层。
2. **键空间来自外部世界，不该被枚举。** 存储只承诺"给我键就能给值"，不承诺键的集合有限或可枚举。真实构建里键是文件路径、编译器产出的中间名；模型没必要先把它们收进一张有限映射。
3. **`initialise` 可以直接收一个函数。** `src/Build/Store.hs:70-72`：

```haskell
-- | Initialise the store.
initialise :: i -> (k -> v) -> Store i k v
initialise = Store
```

构造器要什么就给什么，所以"输入存储"可以直接是一个 lambda。测试里就是这么造输入的（`test/Main.hs:32-36`）：

```haskell
inputCells :: [Cell]
inputCells = [ "A1", "A2", "A3" ]

inputs :: i -> Store i Cell Int
inputs i = initialise i $ \cell -> fromMaybe 0 $ lookup cell $ zip inputCells [1..]
```

这张表只给 `A1`/`A2`/`A3` 赋值 1/2/3，其它任何 `Cell` 都落到 `fromMaybe 0`，拿 0。若 `values` 是 `Map`，这里得物化一张有限表，"查不到键"还要另立规则；用函数则天然对全体键有定义。

写入也只有一处（`src/Build/Store.hs:66-68`）：

```haskell
-- | Update the value of a key.
putValue :: Eq k => k -> v -> Store i k v -> Store i k v
putValue k v s = s { values = \key -> if key == k then v else values s key }
```

`putValue` 用 `Eq k` 在函数上开一个"如果键是 `k` 就返回新值，否则落到旧函数"的分支，并保留 `info` 不动。所以构建过程中"改值"和"改构建信息"是两件独立的事：前者 `putValue`，后者 `putInfo`/`mapInfo`（`src/Build/Store.hs:58-64`）。读一个键是 `values` 的一次应用（`getValue = flip values`，`:49-51`）；代价是 `putValue` 用闭包链更新，越旧的键查找要沿链回退，模型不关心这个性能。

`info` 是"留给下一次构建的持久状态"，是全部增量能力的挂载点。同一份 `Store` 类型下：

| 系统 | `i` | 定义处 |
|---|---|---|
| `busy` | `()`（无持久信息） | `src/Build/System.hs:31` |
| `make` | `MakeInfo k = (Time, Map k Time)` | `src/Build/Rebuilder.hs:37-38` |
| `ninja`/`shake` | `VT k v`（验证迹） | `src/Build/Trace.hs:39` |
| `excel` | `ExcelInfo k = (k -> Bool, Chain k)` | `src/Build/System.hs:59` |
| `bazel`/`cloudShake` | `CT k v`（构造迹） | `src/Build/Trace.hs:60` |

（`Build`/`Rebuilder` 的 `i` 是重建器读写的构建信息；调度器自己还能再带一层信息，所以 `Scheduler c i j k v` 有两个信息类型，第 3、4 章再展开。）"所有重建器都靠它"在类型上就能看出来：`type Rebuilder c i k v = k -> v -> Task c k v -> Task (MonadState i) k v`（`src/Build/Rebuilder.hs:30`）——重建器返回的任务跑在 `MonadState i` 里，读写的正是 `i`。值得强调的是 `correctBuild` 的签名对 `i` 完全泛化（`src/Build.hs:28`）：它不读也不检查构建信息，正确性只关于键和值。

## 1.4 Hash 与 Hashable：把值压成摘要

`src/Build/Store.hs:11-13`：

```haskell
-- | A 'Hash' is used for efficient tracking and sharing of build results. We
-- use @newtype Hash a = Hash a@ for prototyping.
newtype Hash a = Hash a deriving (Eq, Ord,Show)
```

`Hash a` 表示"`a` 的哈希"。真实构建系统里它是 SHA256 之类的摘要；这个模型为了跑起来，用 `newtype` 包住值本身，`hash` 就是恒等——注释里"for prototyping"说的就是这件事。为什么仍是 `newtype` 而不是 `type Hash a = a`？因为它要在类型层面区分"值"和"值的哈希"：`getHash k store` 的类型是 `Hash v` 而非 `v`，调用方不能混用；而 `newtype` 没有运行时开销，还允许写实例。

哈希的接口（`src/Build/Store.hs:22-25`）：

```haskell
class Ord a => Hashable a where
    -- | Compute the hash of a given value. We typically assume cryptographic
    -- hashing, e.g. SHA256.
    hash :: a -> Hash a
```

所有实例都是同一行 `hash = Hash`（`:27-40`），例如 `Hashable Int`、`Hashable [a]`、`Hashable (a, b)`。这印证了"原型"：接口是真的，哈希函数是假的。`Ord a` 这个超类在本仓库里目前没有被真正用到（迹里只用 `Eq` 比较哈希），更像是给真实实现留的余地——哈希常要放进 `Map`/`Set` 做缓存。

`Hash` 本身有 `Functor`/`Applicative` 实例（`:15-20`），因为它是承装被哈希值的"容器"：`fmap` 作用在里面的值上，`Hash f <*> Hash a = Hash (f a)`。`test/Spreadsheet.hs:35-36` 就利用这一点按结构组合哈希：`hash (Cell row column) = Cell <$> hash row <*> hash column`。

读取哈希的默认实现（`src/Build/Store.hs:53-56`）：

```haskell
-- | Read the hash of a key's value. In some cases may be implemented more
-- efficiently than @hash . getValue k@.
getHash :: Hashable v => k -> Store i k v -> Hash v
getHash k = hash . getValue k
```

注释里的"in some cases may be implemented more efficiently"是接口设计的一部分：`getHash` 的名字和签名固定，实现者可以在 `Store` 里缓存哈希（比如写入值时顺手算好），从而避免每次都 `hash . getValue` 重新算。调用方不需要知道这件事——`src/Build/Trace.hs:68` 的 `getHash k store == h` 只管要一个哈希。第 4 章的验证迹/构造迹正是用这个接口比较"依赖的哈希有没有变"。

## 1.5 busy：五行写完的正确构建系统

`src/Build/System.hs:28-37`：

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

逐段看：

- `busy tasks key = execState (fetch key)`：`execState :: State s a -> s -> s`，从旧存储出发跑 `fetch key`，返回最终存储。因为 `Build Monad () k v = Tasks Monad k v -> k -> Store () k v -> Store () k v`，`busy tasks key` 正好就是"存储 → 存储"。
- `fetch :: k -> State (Store () k v) v`：这就是任务要的回调，`f` 被实例化为 `State (Store () k v)`。所以任务体里每次 `fetch k'`，都会递归地构建 `k'`、把它的值写进存储、再返回给任务。
- `Nothing -> gets (getValue k)`：输入直接读存储，不写。
- `Just task -> do v <- task fetch; modify (putValue k v); return v`：先跑任务（它的 `fetch` 就是上面的 `fetch`），拿到 `v` 后写回存储，再把 `v` 返回给上层。

它**为什么正确**：从一个需要构建的键出发，任务每调用一次 `fetch k'`，若是输入就读原值（输入天然正确），否则递归构建出 `k'` 的值；于是任务拿到的每个依赖值都正确，任务本身是纯函数（在 `State` 里除 `fetch` 外没有别的状态），结果也正确。归纳下来，最终存储里目标及其所有动态依赖的值都对。

两个毛病也都在代码里：

1. **不最小。** `Just task` 分支从不先看 `values` 里有没有现成的值，也不检查依赖变没变；只要碰到非输入键就重算。拿一个已构建好的存储再跑一次 `busy`，它会全部重做。
2. **不 memo。** `fetch` 没有"这个键已经构建过"的表。同一个键在依赖图里被两个父节点用到，就会执行两次、三次……`test/Examples.hs:44-47` 的注释正是说这件事：非最小、无 memo 的系统算 Fibonacci 要 "doing O(f[100]) recursive calls"——`f[n] = f[n-1] + f[n-2]` 会让同一个子问题被反复展开，调用次数与 `f[n]` 同阶，指数级。测试里 `busy` 没炸，只是因为 `targets` 只到 `F4`（`test/Main.hs:65`），而电子表格的 `F` 行（`test/Main.hs:48`）就是这个递推。

对比 `memo`（`src/Build/System.hs:42-43`）：`memo = suspending perpetualRebuilder`。`suspending` 在状态里带一个 `Set k` 记录"已经建过的键"（`src/Build/Scheduler.hs:179-185`），所以同一个键不重复执行；但它配的 `perpetualRebuilder`（`src/Build/Rebuilder.hs:33-34`）永远重算，旧值被直接丢掉。`busy` 没有这个 `Set`，它只需要 `Eq k`（`putValue` 用）；`memo` 多要一个 `Ord k`（`Set` 用）——约束的差别恰好标出了实现里多了什么。

## 1.6 correctBuild：把"正确"写成可执行的检查

`busy` 的注释说它 "correct"，这个说法由 `correctBuild` 定义。`src/Build.hs:21-34`：

```haskell
-- | Given a description of @tasks@, an initial @store@, and a @result@ produced
-- by running a build system on a target @key@, this function returns 'True' if
-- the @result@ is a correct build outcome. Specifically:
-- * @result@ and @store@ must agree on the values of all inputs. In other words,
--   no inputs were corrupted during the build.
-- * @result@ is /consistent/ with the @tasks@, i.e. for every non-input key,
--   the result of recomputing its task matches the value stored in the @result@.
correctBuild :: (Ord k, Eq v) => Tasks Monad k v -> Store i k v -> Store i k v -> k -> Bool
correctBuild tasks store result = all correct . reachable deps
  where
    deps = maybe [] (\task -> snd $ trackPure task (`getValue` result)) . tasks
    correct k = case tasks k of
        Nothing   -> getValue k result == getValue k store
        Just task -> getValue k result == compute task result
```

参数：任务描述、初始存储、构建结果、目标键。目标键只用来圈定检查范围。逐段看三点：

**第一段，`deps` 求依赖边。** `maybe []` 处理输入（没有依赖）；非输入键则跑 `trackPure task fetch`，其中 `fetch = \k -> getValue k result`——把任务在 `Writer` 里执行一遍，`fetch` 读 `result` 的值并记录每个被 fetch 的键，`snd` 取出日志就是这条键的（动态）依赖列表。注意这一步用的是 `result` 的最终值，所以动态依赖的分支选择与最终状态一致。

**第二段，`reachable deps` 求闭包。** `src/Build/Utilities.hs:24-26`：

```haskell
-- | Compute all keys reachable via dependecies from a target key.
reachable :: Ord k => (k -> [k]) -> k -> [k]
reachable deps key = vertexList (graph deps key)
```

`graph`（`src/Build/Utilities.hs:14-22`）用 `deps` 从目标键开始做遍历，`keys` 辅助函数带一个 `Set` 去重，所以重复访问被挡住、即使 `deps` 成环也不会卡死；`reachable` 再取图的顶点集，得到"目标键 + 它真实用到的全部依赖"。`all correct` 就作用在这个集合上：不在可达集里的键根本不检查。

**第三段，`correct` 是两条检查。** 输入键（`Nothing`）要求结果存储与初始存储给的值相同——**输入未被破坏**；非输入键要求结果存储里的值等于 `compute task result`——**把任务在最终存储上重算一遍，值必须能复现**（`compute` 就是 §1.2 里选 `Identity` 的那个，此时 `fetch` 从 `result` 读值）。两条合起来即：结果是"输入不变、且是任务函数不动点"的状态。

边界有两点必须说清。其一，它**只检查正确性，不检查最小性**：`busy` 和 `memo` 都通过（它们确实算出了不动点），但它们重算了多少键、同一个键算了几次，`correctBuild` 完全看不见——最小性是论文 §2.1 的主题，第 5 章会用测试/输出体现，而不是靠这个函数。其二，它只覆盖从给定目标键可达的键、假定任务是确定性的，并且只接受 `Tasks Monad`（`deps` 用 `trackPure`，后者的类型就要求 `Task Monad`）；它也不检查 `info`，所以一个系统可以在 `info` 里存垃圾而照样通过。`dumb` 则是反例：它只重算目标、依赖取旧存储里的默认值，重算结果对不上，于是测试明确期待它失败（`test/Main.hs:81`）。

## 1.7 一个表示法细节：type synonym 与 ImpredicativeTypes

`src/Build/Task.hs:1` 打开了两个扩展：

```haskell
{-# LANGUAGE ImpredicativeTypes, ConstraintKinds #-}
```

论文里 `Task` 是 `newtype Task c k v = Task { run :: forall f. c f => (k -> f v) -> f v }`（带一个 `run` 访问器）；仓库把它写成 `type Task ...`。为什么需要 `ImpredicativeTypes`？因为 `Tasks` 的定义是 `k -> Maybe (Task c k v)`，把同义词展开后是 `k -> Maybe (forall f. ...)`：`forall` 出现在 `Maybe` 的类型参数位置。GHC 默认只支持 rank-1 多态，把 `forall` 放在 `Maybe` 的参数里属于不可谓（impredicative）类型，要靠扩展支持。

若按论文写成 `newtype`，`forall` 被藏在构造器后面，`Maybe (Task c k v)` 就是普通的一阶类型，使用处**不需要** `ImpredicativeTypes`（但定义这个 `newtype` 仍需要 `RankNTypes`）；代价是每个任务要显式包装、执行时要解包——论文 §3.2 的 `sprsh1` 写 `Just $ Task $ \fetch -> ...`，§3.3 的 `busy` 里写 `run task fetch`，而本仓库对应位置直接是 `Just $ \fetch -> ...`（`test/Examples.hs:90`）和 `task fetch`（`src/Build/System.hs:37`）。两者语义完全相同：都表示"给定回调得到 `f v`"的那一个函数，`Task` 只是给它一个名字。同义词的写法更短：示例里不用包装 `Task`，读依赖也不用 `run`；读代码时把 `Task c k v` 直接当成那个 rank-2 函数类型即可。

## 本章小结

- `Build c i k v = Tasks c k v -> k -> Store i k v -> Store i k v`：只规定形状，不规定顺序、复用和最小性；`i` 由各系统自选，是增量能力的挂载点。
- `Task c k v = forall f. c f => (k -> f v) -> f v` 是可换上下文的计算：依赖通过回调拿，`f` 由调用方选——`Writer` 记录依赖（`trackPure`）、`Identity` 求值（`compute`）、`State` 递归构建（`busy`）。`Tasks` 的 `Nothing` 表示输入。
- `Store i k v` 里 `values :: k -> v` 是全函数而不是 `Map`：不要求 `Ord k`、键空间开放、`initialise` 直接收函数；`putValue` 只改值，`putInfo`/`mapInfo` 只改构建信息。
- `Hash`/`Hashable` 是"接口为真、实现为原型"的例子；`getHash` 的默认实现把优化空间留给了存储实现。
- `busy` 五行、正确、非最小、无 memo（Fibonacci 会指数爆炸）；`correctBuild` 用 `trackPure` 收集依赖、`reachable` 求闭包，检查"输入未被破坏 + 每个非输入键是任务在最终存储上的不动点"，不检查最小性（论文 §2.1，第 5 章见分晓）。

## 自测

1. `busy` 为什么正确但非最小？它在哪一行暴露了"不看旧值"？没有 memo 的后果在 Fibonacci 例子里具体是什么？
   <details><summary>参考答案</summary>`Just task -> ...` 分支无条件执行任务，从不先查 `values` 里有没有现成值，也不比较依赖（`src/Build/System.hs:37`）。正确性来自递归：每次 `fetch` 都把依赖建对再返回。没有 memo 意味着同一个键被多个父节点引用时会重复执行；`f[n] = f[n-1] + f[n-2]` 的递归展开次数与 `f[n]` 同阶（`test/Examples.hs:44-47` 注释），指数级。`memo` 用 `suspending` 的 `Set k` 消除了重复执行，但仍不消除"重算"。</details>

2. 为什么 `Task` 的依赖用回调 `k -> f v` 拿，而不是直接把 `Store` 传进去？给出两种不同的 `fetch` 说明同一段任务描述如何被复用。
   <details><summary>参考答案</summary>回调把"在什么上下文里取依赖"交给调用方，任务描述本身对上下文无知：`trackPure` 传 `\k -> writer (fetch k, [k])`（`f = Writer [k]`），把依赖记录进日志；`compute` 传 `\k -> Identity (getValue k store)`（`f = Identity`），纯读存储；`busy` 传的是递归的 `State` 动作，取依赖时顺便构建。若签名固定为 `Store -> v`，就只能纯读、只能读一个存储、无法记录依赖，`trackPure`/`dependencies` 这类"另一种用法"都写不出来。</details>

3. `Store` 的 `values` 为什么用全函数 `k -> v` 而不是 `Map k v`？`test/Main.hs:35-36` 的 `inputs` 如何利用这一点？
   <details><summary>参考答案</summary>全函数不要求 `Ord k`（`Store` 层没有 `Ord`），键空间可以开放（键来自外部世界，不必枚举），`initialise` 可以直接接受一个函数。`inputs` 用 `\cell -> fromMaybe 0 $ lookup cell $ zip inputCells [1..]` 给 `A1`/`A2`/`A3` 赋 1/2/3、其余任何 `Cell` 默认 0，把整个键空间一次定义完。改成 `Map` 需要 `Ord k`、先物化有限键集，并且查不到键时还得额外定义默认值/`Maybe`。</details>

4. `correctBuild` 的两条检查分别是什么？它为什么对 `busy`/`memo` 返回 `True`，却不能说明它们最小？它不检查什么？
   <details><summary>参考答案</summary>（a）输入键在结果存储与初始存储中值相同（输入未被破坏）；（b）每个非输入键满足 `getValue k result == compute task result`（结果值是任务在最终存储上的不动点）。`busy`/`memo` 确实算出不动点，所以通过；但"重建了多少键、算了几次"不在检查范围里，`correctBuild` 甚至不读 `info`，因此无法判断最小性（论文 §2.1，第 5 章用测试体现）。此外它只检查从目标键可达的键、假定任务确定、只接受 `Tasks Monad`。`dumb` 正是因第二条不满足而被判错：比如 `B2` 用存储里的默认 `B1 = 0` 算出 0，而正确值是 6（`test/Main.hs:81`）。</details>

5. 仓库把 `Task` 写成 `type` 而不是论文的 `newtype`，这带来什么编译期要求？两种写法在用法上差在哪？
   <details><summary>参考答案</summary>写成同义词后，`Tasks` 展开为 `k -> Maybe (forall f. ...)`，`forall` 出现在 `Maybe` 的参数位置，属于不可谓类型，所以 `src/Build/Task.hs:1` 需要 `ImpredicativeTypes`（`ConstraintKinds` 则用于让约束构造器 `c` 作为参数）。`newtype` 版把 `forall` 藏在构造器里，`Maybe (Task c k v)` 是普通一阶类型，使用处不需要不可谓实例化，但定义仍需 `RankNTypes`，且每个任务要包装、执行时要解包。两者语义相同，只是表示法不同。</details>

> 上一章：[0. 导读：这个仓库在讲什么](00-overview.md) ｜ 下一章：[2. 任务的多态性](02-task-polymorphism.md)
