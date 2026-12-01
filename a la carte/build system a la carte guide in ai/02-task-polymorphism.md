# 2. 任务的多态性：Functor、Applicative、Monad

> 一句话定位：`Task c k v` 里的约束参数 `c` 决定构建系统在"执行任务之前"能知道多少依赖——静态依赖与动态依赖的分界线就画在这里。

**前置**：第 1 章（`Task`、`Tasks`、`Store`、`Build` 四个类型）。本章主线是 `src/Build/Task/` 下的模块和测试里的任务例子；调度器、重建器只在需要时引用一行，不展开实现。

## 2.1 一个约束参数，三种能力

第 1 章已逐字读过 `Task`（`src/Build/Task.hs:8-10`：`type Task c k v = forall f. c f => (k -> f v) -> f v`）。本章只动其中一个参数 `c`：任务不自己找依赖，只拿到一个 `fetch` 回调；`f` 由调用者（调度器、重建器或分析器）选择，是效果上下文，`c` 是任务对上下文的最低要求。换 `f` 换的是"谁来执行"，换 `c` 换的是"任务能干什么"。（论文里 `Task` 是 `newtype`，用 `run` 拆包；仓库用 type synonym + `ImpredicativeTypes`：同义词展开后 `forall` 会出现在 `Maybe` 的参数位置，需要不可谓实例化才能通过，`newtype` 则把 rank-2 类型藏在构造器里。细节见 1.7 节。）

三种约束对应三行真实的例子，内容逐字来自 `test/Examples.hs`（Monad 行原文是 `test/Examples.hs:62-63` 的两行，这里排成一行）：

| `c` | 任务体 | 执行前能看到的依赖 |
|---|---|---|
| `Functor` | `\fetch -> f <$> fetch (n - 1)`（:21） | 恰好一个 |
| `Applicative` | `\fetch -> (+) <$> fetch (n-1) <*> fetch (n-2)`（:41） | 一个静态列表 |
| `Monad` | `\fetch -> do index <- fetch (m, n - 1); fetch (m - 1, index)`（:62-63） | 没有，执行中才知道 |

阶梯要按两个方向读。**操作能力**逐级增强：`Applicative` 包含 `Functor` 的能力，`Monad` 又包含 `Applicative` 的能力（superclass 蕴含：每个 `Monad` 都是 `Applicative`，每个 `Applicative` 都是 `Functor`），约束越强，能写的组合子越多，能表达的依赖结构越复杂。**可分析性**：约束越弱，任务越好静态分析——分析器可以取一个"只记痕迹、不产生值"的 `f`（`Const`）；`Monad` 任务则需要一个真产生值、再据值决定下一次 `fetch` 的 `f`，静态阶段给不出这种值。因此类型上是单向的：`Task Applicative` 可以直接当 `Task Monad` 用（任何 `Monad` 都是 `Applicative`），反过来不行。要求"先建图、再按拓扑序执行"的 `topological` 因此只能是 `Scheduler Applicative`（`src/Build/Scheduler.hs:59`）。`c` 把"任务需要什么"和"调度器提供什么"分开，这就是任务描述不绑定调度策略的全部机制。

> 本章的独立例子大多在 `test/Examples.hs`，它被 `import Examples ()`（`test/Main.hs:17`）只为编译检查，不参与测试主流程；电子表格（`test/Spreadsheet.hs`）则真正参与测试（`test/Main.hs:94-107`）。

## 2.2 Functor：一条线性依赖链

`src/Build/Task/Functor.hs:15-17`：

```haskell
-- | Find the dependency of a functorial task.
dependency :: Task Functor k v -> k
dependency task = getConst (task Const)
```
模块注释（`:2-4`）给出典型系统：Docker 容器由层组成，每一层在上一层的基础上改一点东西，所以每层只依赖上一层；`dependency` 就是把那个依赖取出来。

能这样取依赖，靠的是 `Const` 的 `Functor` 实例。`newtype Const m a = Const { getConst :: m }`，实例为 `fmap _ (Const m) = Const m`：**函数被丢弃，只保留 `m`**。把 `f` 取成 `Const k`，`fetch :: k -> Const k v`，任何 `fetch x` 都变成 `Const x`；`<$>` 不会去碰 `v`（`Const` 里根本没有 `v`）。任务跑完剩下 `Const k v`，`getConst` 取回唯一的键——整个过程没有计算任何值，只是把 `fetch` 的实参捡了出来。

为什么"恰好一个"：Functor 只给 `<$>`，无法合并两个 `f` 值（没有 `<*>`）。任务要产出 `f v`，只能映射唯一一个 `fetch` 的结果，想在类型上依赖两个键就写不出来。论文的说法是 "limits dependencies to a linear chain"（`papers/jfp/3-abstractions.tex:347-354`）。

`test/Examples.hs:19-24`：

```haskell
collatz :: Tasks Functor Integer Integer
collatz n | n <= 0    = Nothing
          | otherwise = Just $ \fetch -> f <$> fetch (n - 1)
  where
    f k | even k    = k `div` 2
        | otherwise = 3 * k + 1
```
键 `n` 表示"Collatz 序列第 `n` 项"，`dependency (fromJust (collatz n))` 就是 `n - 1`，依赖图是 `n → n-1 → …` 的链。Docker 层和 Collatz 只差中间那个纯函数 `f`。注意 `dependency` 的成立条件：任务体确实只消费一个 `fetch`；这不是文档约定，而是 `Functor` 约束本身的表达力限制。

## 2.3 Applicative：执行前就能列出的依赖

`src/Build/Task/Applicative.hs:12-14`：

```haskell
-- | Find the dependencies of an applicative task.
dependencies :: Task Applicative k v -> [k]
dependencies task = getConst $ task (\k -> Const [k])
```
模块注释（`:3-5`）点名 Make、Ninja：这类系统的依赖在执行之前就已知。做静态分析时取 `f = Const [k]`，关键在 `Const [k]` 的 `Applicative` 实例（base 中 `Data.Functor.Const` 的定义，非仓库代码）：

```haskell
instance Monoid m => Applicative (Const m) where
    pure _              = Const mempty
    Const x <*> Const y = Const (x <> y)
```
取 `m = [k]`：`mempty = []`、`<> = (++)`。于是 `fetch x` 写成 `Const [x]`、贡献一条依赖；`<*>` 把左右列表拼接（左结合，顺序即源码顺序）；`pure` 贡献空列表；`Const` 从不产生值。整个任务表达式是一棵 `<*>` 树，用 `fetch = \k -> Const [k]` 跑一遍，`Const [k] v` 里就是所有出现过的键，而值层面的计算一次都没发生。这就是"执行前静态可知"的机制。

`test/Examples.hs:39-42`：

```haskell
fibonacci :: Tasks Applicative Integer Integer
fibonacci n
    | n >= 2 = Just $ \fetch -> (+) <$> fetch (n-1) <*> fetch (n-2)
    | otherwise = Nothing
```
`n = 4` 时：`fetch 3 = Const [3]`，`(+) <$> fetch 3 = Const [3]`，再 `<*> fetch 2` 得 `Const ([3] <> [2]) = Const [3,2]`。真实执行同理：`<*>` 先跑左边再跑右边，两个 `fetch` **都会发生**，任务没有能力"看到第一个值再决定要不要取第二个"；哪怕两次取同一个键（如 `(+) <$> fetch k <*> fetch k`），列表里 `k` 也出现两次，去重是调度器建图时的事（`src/Build/Utilities.hs:16-22`）。

电子表格把这一点放大到整张表，`test/Main.hs:38-49` 的公式表是最完整的例子（下面节选 `:39-44`）：

```haskell
-- 节选
spreadsheet cell = case name cell of
    "C1"  -> Just $ IfZero "B3" "C2" 1000   --          1000
    "C2"  -> Just $ IfZero "B3" 2000 "C1"   --          1000
```
这是用 `Formula` DSL 写的表格，还不是 `Task`。`Binary`/`Reference`/`IfZero` 由 `spreadsheetTaskA` 编译成 `<$>`/`<*>`（`test/Spreadsheet.hs:101-115`）：`test/Main.hs:41` 的 `"B2" -> Just $ "B1" + 1` 变成 `(+) <$> fetch "B1" <*> pure 1`，静态依赖 `["B1"]`。`IfZero` 在 Applicative 版里把三个子公式都当依赖（`test/Spreadsheet.hs:113-115`），因为静态分析看不到条件会走哪边，只能**过度近似**。于是 C1、C2 通过 `IfZero` 互相引用，静态图有环；这张表只能配 Monad 任务（`tasks`，`test/Main.hs:67-68`）。（表里 `C3` 还用了 `Random`，两种求值器都不支持——`spreadsheetTask` 对它直接 `error`，`spreadsheetTaskA` 也一样；它不在 `targets` 里，所以测试不会触发。）Applicative 测试改用 `acyclicSpreadsheet`（`test/Main.hs:51-62`、`:70-71`），把 C1、C2 的引用换成 `B2`，静态图才无环。

同理，`test/Examples.hs:127-130` 的 `staticIF` 可以写成 Applicative 任务：`if b` 的 `b` 是构造任务时的参数，分支在选择时就固定了；若条件来自另一个格子的值（`IfZero`），静态分析只能过度近似，或下降到 Monad。论文把"能静态过度近似条件"的中间形态单列为 `Task Selective`（`papers/jfp/3-abstractions.tex:355-360`），本仓库没有实现。

## 2.4 Monad：执行中才出现的依赖

`src/Build/Task/Monad.hs:21-33`（`-- 节选`，略去两段注释）：

```haskell
-- 节选
trackPure :: Task Monad k v -> (k -> v) -> (v, [k])
trackPure task fetch = runWriter $ task (\k -> writer (fetch k, [k]))

track :: forall m k v. Monad m => Task Monad k v -> (k -> m v) -> m (v, [(k, v)])
track task fetch = runWriterT $ task trackingFetch
  where
    trackingFetch :: k -> WriterT [(k, v)] m v
    trackingFetch k = do
        v <- lift $ fetch k
        tell [(k, v)]
        return v
```
`trackPure` 的 `Writer [k]` 机制第 1 章已拆过：每次 `fetch k` 被换成"取值 + 记下 `k`"，`runWriter` 交出 `(结果, 实际依赖列表)`。`track` 把它升级成 `WriterT [(k, v)] m`：`trackingFetch` 先 `lift` 真正的 `fetch`，再 `tell [(k, v)]` 记一条"键 + 当时的值"，`runWriterT` 在 `m` 里收集成 `(结果, [(k, v)])`——依赖是谁、取到的值是什么，重建器两样都要（第 4 章）。模块注释（`:3-5`）说动态依赖 "only discovered dynamically, i.e. during their execution"，机制就是这里的 `Writer`/`WriterT`。Monad 能做到而 Applicative 不能，是因为 `>>=` 允许后一个动作使用前一个动作的值，所以下一次 `fetch` 的键可以由数据算出来；`Writer` 必须真的产生值才能继续，这件事在 `Const` 里做不了。

`test/Examples.hs:57-63`：

```haskell
ackermann :: Tasks Monad (Integer, Integer) Integer
ackermann (m, n)
    | m < 0 || n < 0 = Nothing
    | m == 0    = Just $ const $ pure (n + 1)
    | n == 0    = Just $ \fetch -> fetch (m - 1, 1)
    | otherwise = Just $ \fetch -> do index <- fetch (m, n - 1)
                                      fetch (m - 1, index)
```
第一个 `fetch (m, n-1)` 的键可以直接从键算出；第二个 `fetch (m-1, index)` 的第二个分量来自刚取回的值。源文件注释（`:83-85`）说得明确：Ackermann 静态分析只能找到第一个依赖，第二个拿不到。

电子表格的 `IfZero` 是同一个机制（`test/Spreadsheet.hs:95-97`）：

```haskell
                IfZero fx fy fz         -> do
                    x <- go fx
                    if x == 0 then go fy else go fz
```
条件本身是依赖 `fx`，两个分支二选一。`test/Spreadsheet.hs:44-51` 的注释给出后果：`A1 = IfZero B1 A2 C1`、`A2 = IfZero B1 C2 A1` 静态互指成环，而动态执行只走一条边，所以无环；Applicative 版被迫把三个分支都记为依赖（2.3），Monad 版没有这个负担。

`test/Examples.hs:136-149` 的编辑距离更彻底（`-- 节选`，省略两个递归基例）：

```haskell
-- 节选
editDistance (C i j) = Just $ \fetch -> do
    ai <- fetch (A i)
    bj <- fetch (B j)
    if ai == bj
        then fetch (C (i - 1) (j - 1))
        else do
            insert  <- fetch (C  i      (j - 1))
            delete  <- fetch (C (i - 1)  j     )
            replace <- fetch (C (i - 1) (j - 1))
            return (1 + minimum [insert, delete, replace])
```
依赖集合由 `ai == bj` 决定：相等时 1 个，不等时 3 个。这里的关键不是"静态图可能有环"，而是"静态阶段连依赖集合都列不出来"。

任务跑完后还有三个小工具（`src/Build/Task/Monad.hs:35-45`；下面节选 `isInput` 与 `compute`，`computePure` 在 `:40-41`）：

```haskell
-- 节选
isInput :: Tasks Monad k v -> k -> Bool
isInput tasks = isNothing . tasks

compute :: Task Monad k v -> Store i k v -> v
compute task store = runIdentity $ task (\k -> Identity (getValue k store))
```
`isInput` 把 `Tasks` 的 `Nothing` 解释为输入。`compute`/`computePure`（`:40-45`，`computePure` 在 `:40-41`）取 `f = Identity`：所有依赖值都已就绪时，Monad 任务退化成纯函数调用，`correctBuild` 正是这样重算每个键来验证结果（`src/Build.hs:28-34`）。`Identity` 是最小的 Monad——同一份任务描述既能被"边执行边发现依赖"的调度器跑，也能被"直接重算"的验证器跑，这正是多态要买的东西。

## 2.5 为什么 Task 必须对 f 多态

回到 `src/Build/Task.hs:8-10`。一份任务描述要同时被很多执行上下文消费，本仓库里至少四种：`busy`/`suspending` 取 `f = State (Store i k v)`（`src/Build/System.hs:32-37`、`src/Build/Scheduler.hs:181-192`）；`trackPure`/`track` 取 `Writer [k]` / `WriterT [(k,v)] m`；`dependencies` 取 `Const [k]`；`compute`/`computePure` 取 `Identity`（`trackPure`/`track` 见 `src/Build/Task/Monad.hs:21-33`，`compute`/`computePure` 见 `:40-45`）。

如果任务把 `f` 定死成其中任何一个，其余用途就全废了；但也不能对 `f` 毫无要求——任务要用 `<$>`、`<*>` 或 `>>=`。唯一合理的类型就是"对所有满足约束 `c` 的 `f` 成立"：`c` 写进类型，`forall f` 留给调用者。论文 §3.4（`papers/jfp/3-abstractions.tex:305-372`，标题 "The Need for Polymorphism in Task"）的论证是，这个类型 "emerges naturally, almost inevitably"；而一旦它出现，`c` 就顺带成了一个分类维度，论文随后列了 `Functor`、`Applicative`、`Monad`、`Selective`、`MonadFail`、`MonadPlus`、`MonadRandom`、`MonadState i` 各族任务。本仓库实现了前三个（三个 `Build.Task.*` 模块）、`MonadPlus`（`Build.Task.MonadPlus`）以及测试里的 `MonadState i`（`cloudAckermann`，`test/Examples.hs:69-81`）、`Alternative`/`MonadFail` 类型示例；`Selective` 与 `MonadRandom` 没有实现。

最后一条关键连接：**"静态依赖"就是拿 `Const` 当 `f` 跑一遍任务**。成立的前提是任务完全不根据取回的值改变下一次 `fetch` 的键，也就是 `c` 不强于 `Applicative`。`dependencies` 的两个真实调用点都建立在这个前提上：`topological` 用它建依赖图再拓扑排序（`src/Build/Scheduler.hs:74-77`），`modTimeRebuilder` 用它查依赖的修改时间（`src/Build/Rebuilder.hs:47`）。第 3 章会看到，调度器的选择基本就是"能不能静态拿图"的选择。

## 2.6 非确定性：一个任务多个答案

`c` 还可以继续细分。`src/Build/Task/MonadPlus.hs:13-14`、`:28-31`（`-- 节选`）：

```haskell
-- 节选
random :: (Int, Int) -> Task MonadPlus k Int
random (low, high) = const $ msum $ map pure [low..high]

correctBuildValue :: Eq v => Tasks MonadPlus k v -> Store i k v -> Store i k v -> k -> Bool
correctBuildValue tasks store result k = case tasks k of
    Nothing   -> getValue k result == getValue k store
    Just task -> getValue k result `elem` computeND task store
```
`f = []` 时列表就是 `MonadPlus`：`pure i = [i]`，`msum` 把候选拼成 `[low..high]`。任务完全忽略 `fetch`，返回"区间内所有可能值"；区间为空时 `msum [] = []`，任务没有任何结果。`correctBuildValue` 把正确性检查放宽成集合成员：输入键仍要求与初始存储一致（未被破坏），非输入键只要求"结果值属于任务所有可能输出的集合"；对比 `correctBuild`（`src/Build.hs:28-34`）用 `==` 的单值判定，差别只在 `elem` 对 `==`。`computeND`/`computePureND`（`src/Build/Task/MonadPlus.hs:18-23`）就是把这个任务放进列表 Monad 跑出的 `[v]`。第 4 章的构造迹要返回 `[v]`（`constructCT :: ... -> m [v]`，`src/Build/Trace.hs:79-80`）是同一件事的另一面：非确定性下一个键可能有多个历史值/可能值，只能用列表表示。

`test/Examples.hs:111-120` 是另外两种细分的类型示例：

```haskell
sprsh3 :: Tasks Alternative String Integer
sprsh3 "B1" = Just $ \fetch -> (+) <$> fetch "A1" <*> (pure 1 <|> pure 2)
sprsh3 _    = Nothing
```
`sprsh3` 用 `<|>` 表示两个可能分支，结果是 `A1 + 1` 或 `A1 + 2`；`sprsh4`（`:115-120`）用 `MonadFail` 表示可能失败：`if a2 == 0 then fail "division by 0" else return (a1 `div` a2)`。仓库没有拿这两个描述跑任何构建系统，测试主流程也不调用它们：它们的作用是把"多个可能"和"可能失败"写进类型，说明 `c` 是开放的分类轴。

## 2.7 自由结构：Make 的 Rule 与 Shake 的 Action

`src/Build/Task/Free.hs` 用两个数据类型说明：`Applicative` 任务和 `Monad` 任务各自有一个"正规形式"，且与两类真实系统的表示一一对应。模块的 `src/Build/Task/Free.hs:12`、`:30` 两段注释分别写着 "Isomorphism with Make's Rule" 和 "Isomorphism with Shake's Action"。

Make 的规则（`src/Build/Task/Free.hs:13-28`）：

```haskell
data Rule k v r = Rule [k] ([v] -> r)
    deriving Functor

instance Applicative (Rule k v) where
    pure v = Rule [] (\[] -> v)
    Rule d1 f1 <*> Rule d2 f2 = Rule (d1++d2) $ \vs ->
        let (v1,v2) = splitAt (length d1) vs in f1 v1 $ f2 v2

getRule :: k -> Rule k v v
getRule k = Rule [k] $ \[v] -> v

toRule :: Task Applicative k v -> Rule k v v
toRule task = task getRule

fromRule :: Rule k v v -> Task Applicative k v
fromRule (Rule ds f) fetch = f <$> traverse fetch ds
```
`Rule [k] ([v] -> r)` 就是一条 Make 规则：`[k]` 是前提（静态依赖列表），`[v] -> r` 是拿到全部依赖值后算结果的纯函数。Applicative 实例里依赖列表用 `++` 拼接，`splitAt` 按左结合顺序把值列表切给两个子计算，`pure` 是零依赖。`toRule` 把 `fetch` 解释成"记一条依赖、等一个值"的符号动作（`getRule`），任务用 `<*>` 组合这些动作，最后得到一棵 `Rule`；`fromRule` 反过来用 `traverse fetch ds` 按顺序取回依赖值喂给纯函数。两个方向互为逆（在同构的意义上），所以 Applicative 任务与 Make 规则是同一结构的两种写法。（`getRule` 的 `\[v] -> v` 是单元素模式，形状不对会崩溃；`src/Build/Task/Free.hs:2` 的 `-Wno-incomplete-uni-patterns` 就是为它开的，形状由同一个 `[k]` 长度保证。）

Shake 的 Action（`src/Build/Task/Free.hs:31-42`、`:44-51`，`-- 节选`）：

```haskell
-- 节选
data Action k v a = Finished a
                  | Depends k (v -> Action k v a)
    deriving Functor

instance Monad (Action k v) where
    return = pure
    Finished x    >>= f = f x
    Depends ds op >>= f = Depends ds (op >=> f)

toAction :: Task Monad k v -> Action k v v
toAction task = task $ \k -> Depends k Finished

fromAction :: Action k v v -> Task Monad k v
fromAction x fetch = f fetch x
  where
    f _     (Finished v  ) = return v
    f fetch (Depends d op) = fetch d >>= f fetch . op
```
`Action` 是依赖请求的自由结构：`Finished a` 表示计算完成，`Depends k cont` 表示"依赖键 `k`，拿到值后把延续 `cont` 接上"。`>>=` 沿 `Depends` 把延续接到后面（`op >=> f`），这就是自由 Monad 的绑定——结构只是被记录下来，还没有执行（Applicative 实例在 `:35-37`，直接取 `pure = Finished`、`(<*>) = ap`）。`toAction` 用符号 `fetch` 跑任务，把执行计划抽成纯结构；`fromAction` 用真实 `fetch` 递归解释结构，`fetch d >>= f fetch . op` 按需触发依赖。`toAction` 的类型是 `Task Monad`：任务本身用 `>>=` 拼接结构，所以 `Action` 能表达与 Monad 任务一样多的依赖形状。两个同构说明 `Task` 抽象没有丢信息：任何 Applicative 任务都等价于一条 Make 规则，任何 Monad 任务都等价于一个 Shake Action，而解释这些结构需要的能力恰好是 `c`（`fromRule` 用 `Applicative`，`fromAction` 用 `Monad`）。第 5 章能把 12 个系统架在这一层接口上，依据就是这里。

## 2.8 类型化键：值类型随键变化

前面的 `Task c k v` 里所有键共用一个值类型 `v`。`src/Build/Task/Typed.hs` 把值类型编码进键（`src/Build/Task/Typed.hs:20-37`，`-- 节选`，略去中间注释）：

```haskell
-- 节选
type Fetch k f = forall a. k a -> f a

type Task c k = forall f a. c f => Fetch k f -> k a -> Maybe (f a)

type ShowKey k = forall a. k a -> String

dependencies :: ShowKey k -> Task Applicative k -> k a -> [String]
dependencies showKey task = maybe [] getConst . task (\k -> Const [showKey k])
```
`Fetch k f = forall a. k a -> f a` 用 `RankNTypes`：`a` 由传入的键决定，而不是由 `fetch` 函数决定；调用方每给一个键，就得到那个键对应的值类型。`Task c k = forall f a. ...` 中 `f` 由调用者选、`a` 由键选，同一个任务必须对所有 `a` 成立。返回类型里的 `Maybe` 与无类型版的 `Tasks` 一样表示"这个键是输入、没有任务"（例子末尾的 `example _ = Nothing`）。

好处在 GADT 键上（`src/Build/Task/Typed.hs:43-46`）：

```haskell
data Key a where
    File       :: FilePath -> Key String
    GccVersion :: Key Version
```
GADT 让构造子的返回类型固定索引：模式匹配 `GccVersion` 时 `a` 被细化为 `Version`，于是 `fetch GccVersion :: f Version`，和 `Version 8 0` 比较类型正确；`File path :: Key String` 则给出 `f String`。无类型模型要么让所有键共用一个 `v`，要么用 sum 打包再在运行时检查。`dependencies` 仍然靠 `Const`：`showKey :: forall a. k a -> String` 把任意索引的键映射成名字，`Const [String]` 不关心值类型，所以类型化键也能做静态分析。

`src/Build/Task/Typed.hs:51-61` 的例子说明"值类型不同、任务行为依赖环境"（`-- 节选`）：

```haskell
-- 节选
example (File "main.o") = Just $ TaskT $ \fetch -> do
    let source = "main.c"
    version <- fetch GccVersion
    if version >= Version 8 0 then compileNew source
                              else compileOld source
```
`example :: TasksT Monad Key`，没有为 `GccVersion` 给任务，所以它是输入（环境）；`File "release.txt"` 的任务则拼接两个 `String`（`:52-55`）。`File "main.o"` 的任务取回一个 `Version`，据此选择编译方式：同一个键的计算行为依赖环境值，而 `String` 与 `Version` 两种值类型在类型里分得清。`compileNew`/`compileOld` 是 `undefined`（`:63-67`），只为让例子通过类型检查。

对比无类型方案：`src/Build/SelfTracking.hs:22-23` 用 `data Key k = Key k | KeyTask k` 和 `data Value v t = Value v | ValueTask t` 把两种键、两种值都塞进同一对 sum 类型，`fetchValue`/`fetchValueTask` 只能靠约定（`:19-21` 的注释）和运行时的 `error "Inconsistent fetch"`（`:30`、`:37`）保证标签取对。类型化版本把这条约定交给编译器：`fetch GccVersion` 拿不到 `String`，`fetch (File path)` 拿不到 `Version`；`Build.SelfTracking.Typed` 用 GADT 把两条路合了起来，第 6 章再展开。顺带一个实现细节：`TaskT` 是 `newtype`（`:47`）而不是 type synonym——`TasksT c k = forall a. k a -> Maybe (TaskT c k a)` 需要在 `Maybe` 里装一个对 `f` 多态的值，用 newtype 字段 + `RankNTypes` 就够了，不必像 `src/Build/Task.hs` 那样打开 `ImpredicativeTypes`。同一件事的两种 Haskell 编码，值得对照着看。

## 本章小结

- `Task c k v` 的 `c` 是任务对执行上下文的接口要求。`Functor`（一个依赖）、`Applicative`（静态依赖列表）、`Monad`（动态依赖）构成能力阶梯：约束越强能写的任务越多，能静态分析的东西越少。
- `Const` 技巧是静态分析的引擎：`Const m` 的 `Functor` 实例丢弃函数只保留 `m`，`Const [k]` 的 `Applicative` 实例用 `Monoid` 合并列表，`pure` 贡献 `mempty`；`dependency` 与 `dependencies` 都是在 `Const` 里跑任务。
- 动态依赖的机制是 `Writer`/`WriterT`：每次 `fetch` 记一条日志，任务跑完日志就是实际依赖；Monad 的 `>>=` 允许下一个 `fetch` 的键由前一个值决定。
- 非确定性把 `c` 扩展为 `MonadPlus`/`Alternative`/`MonadFail`，正确性检查从单值相等放宽为集合成员；构造迹返回 `[v]` 是同一个"多可能值"世界观。
- `Rule` 与 `Action` 分别是 Applicative 任务与 Monad 任务的自由结构，对应 Make 规则与 Shake Action；与 `Task` 的相互转换说明抽象无损。类型化键用 GADT 把值类型编码进键，取代运行时的 `Value` 打包。

## 自测

1. 为什么 `dependency` 用 `Const k`，而 `dependencies` 用 `Const [k]`？各自依赖哪个类型类实例？
   <details><summary>参考答案</summary>`dependency` 只适用于 `Task Functor`：取 `f = Const k`，只需 `Functor (Const k)`，实例丢弃函数、保留键，任务合法地消费一个 `fetch`，所以得到单个 `k`。`dependencies` 适用于 `Task Applicative`：取 `f = Const [k]`，需要 `Applicative (Const [k])`，而 `[k]` 是 `Monoid`，实例用 `<>`（`++`）把各 `fetch` 记录的 `[k]` 拼起来，`pure _ = Const mempty` 不贡献依赖，于是得到完整列表。`Const k` 一般不是 `Applicative`（要 `Monoid k`），所以收集列表必须换成 `Const [k]`。</details>

2. `dependencies (fromJust (fibonacci 4))` 等于什么？如果任务写成 `(+) <$> fetch k <*> fetch k`，结果是什么？
   <details><summary>参考答案</summary>`fibonacci 4` 的任务体是 `(+) <$> fetch 3 <*> fetch 2`，在 `Const [k]` 里得到 `Const ([3] <> [2])`，结果是 `[3,2]`。若写成两次 `fetch k`，得到 `[k,k]`：`<*>` 不检查值、不去重，两个 `fetch` 都会进入列表，因为它们在构造 `<*>` 树时就被记录了；去重由调度器建图时做（`graph`/`topSort`）。</details>

3. `IfZero` 在 Applicative 版和 Monad 版里的处理有什么不同？为什么 `test/Main.hs` 的 `spreadsheet` 只配 Monad 任务？
   <details><summary>参考答案</summary>Applicative 版（`test/Spreadsheet.hs:113-115`）把 `IfZero fx fy fz` 编译成对 `fx`、`fy`、`fz` 三者的 `<*>`，静态上把两个分支都算作依赖，属于过度近似；Monad 版（`:95-97`）先 `go fx` 得到条件值，再执行 `go fy` 或 `go fz` 之一。`spreadsheet` 里 C1、C2 互相 `IfZero`，静态图有环，`topological` 的 `topSort` 会返回 `Nothing`，所以只能用动态依赖的 Monad 系统；Applicative 测试改用 `acyclicSpreadsheet`。</details>

4. `track` 与 `trackPure` 的返回类型差在哪？为什么 `track` 要记 `(k, v)` 而不只是 `k`？
   <details><summary>参考答案</summary>`trackPure :: Task Monad k v -> (k -> v) -> (v, [k])` 用 `Writer [k]`，只记录依赖键；`track :: Monad m => Task Monad k v -> (k -> m v) -> m (v, [(k, v)])` 用 `WriterT [(k, v)] m`，fetch 可以带效果。记值是因为重建器要判断依赖"是否变了"：手上有当时取到的值，才能和存储里的当前值比较（第 4 章），只知道键名不够。</details>

5. `toRule`/`fromRule` 与 `toAction`/`fromAction` 的同构各自说明了什么？
   <details><summary>参考答案</summary>说明任务抽象没有丢信息：`Task Applicative` 与 Make 风格的 `Rule`（依赖列表 + 纯函数）一一对应，`Task Monad` 与 Shake 风格的 `Action`（`Finished`/`Depends` 树）一一对应。实现上 `toRule task = task getRule` 用符号 `fetch` 把任务解释成结构，`fromRule` 再用真实 `fetch` 解释结构；`Action` 的 `Monad` 实例把 `>>=` 变成沿 `Depends` 接续（`op >=> f`），正是自由 Monad。所需能力恰好对应任务的 `c`：解释 `Rule` 需要 `Applicative`，解释 `Action` 需要 `Monad`。</details>

6. 类型化键的 `Key a` GADT 比 `SelfTracking` 的 `Value v t` sum 多保证了什么？类型化版的 `dependencies` 为什么还能用 `Const`？
   <details><summary>参考答案</summary>`Key` 的构造子固定索引（`GccVersion :: Key Version`），模式匹配即细化类型，取到的值类型由编译器检查；`Value v t` 把不同值类型打包成 sum，取错标签只能在运行时 `error "Inconsistent fetch"`。类型化版做静态分析时取 `f = Const [String]`：`Const` 不保存值，值类型索引 `a` 可以任意变化，而 `showKey :: forall a. k a -> String` 恰好对任意索引都能给名字，所以 `Task Applicative k` 仍能在 `Const` 里跑出依赖列表。</details>

> 上一章：[1. 三个核心类型](01-core-abstractions.md) ｜ 下一章：[3. 调度器](03-schedulers.md)
