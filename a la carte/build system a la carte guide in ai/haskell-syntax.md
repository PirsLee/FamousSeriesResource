# Haskell 语法与语义：读通这个项目需要的全部知识

> 这是《Build Systems à la Carte 源码导读》的**语法补充篇**。目标不是教你 Haskell，而是让你能读懂 `src/` 那 1567 行里**实际出现过的**语法：每个语法点都配项目里的真实代码和行号，并用电路、量纲、账本这类通俗类比解释语义。

## 0. 使用说明

读这份文档时，把下面这件事记在心里：

- **类型**是"规格书"：它规定一个东西**长什么样**，不规定它怎么算出来。
- **表达式**是"配方"：Haskell 程序不是一步一步执行的命令，而是一堆"给我输入就能算出输出"的配方，谁需要结果，谁才去触发计算（惰性求值）。
- **语法**只是配方的写法。真正要理解的是：**每段代码在什么语境里、允许做什么**。

全篇用到两个约定：代码块前的 `文件:行号` 指向仓库里的真实位置；标注 `-- 简化` 的代码是为讲解删减过的，不是原文。

## 1. 先分清三个箭头：`::`、`->`、`=>`

初学者读 Haskell 最大的障碍，是把三个长得像的箭头混在一起。它们的意思完全不同：

| 记号 | 读作 | 类比 | 例子 |
|---|---|---|---|
| `::` | "属于类型" | 仪器的铭牌 | `hash :: a -> Hash a` |
| `->` | "映射到" | 管道，左边进、右边出 | `k -> v` 是"键到值的映射" |
| `=>` | "在……前提下" | 实验的前提条件 | `Eq k => ...` 读作"前提：键可比较" |

三个箭头同时出现时，从右往左读：

```haskell
putValue :: Eq k => k -> v -> Store i k v -> Store i k v
-- 读作：前提是 k 可比较；给我一个键、一个值、一个存储，我返回一个新存储。
```

还有一个容易混的 `<-`，它只出现在 `do` 块里，表示"把这一步的结果取出来、起个名字"（第 7 节）：

```haskell
v <- fetch k        -- 执行 fetch k，把结果叫 v
```

**项目里的高频例子**（`src/Build/Store.hs:22-25`）：

```haskell
class Ord a => Hashable a where
    -- | Compute the hash of a given value. We typically assume cryptographic
    -- hashing, e.g. SHA256.
    hash :: a -> Hash a
```

`class Ord a => Hashable a` 读作："`Hashable` 这个能力，**以 `Ord` 能力为前提**"——想给一个类型发"可哈希"证书，先得有"可比较"证书。这是 Haskell 里"能力依赖能力"的写法。

## 2. 函数、签名与柯里化：一次装一个零件

### 2.1 函数定义就是等式

Haskell 的函数定义不是"命令"，而是一组**等式**，GHC 会按顺序尝试匹配：

```haskell
-- test/Main.hs:35-36（原文）
inputs :: i -> Store i Cell Int
inputs i = initialise i $ \cell -> fromMaybe 0 $ lookup cell $ zip inputCells [1..]
```

`\cell -> ...` 是 lambda；`initialise i` 只喂了一个参数，得到一个"吃函数、返回存储"的半成品装置，再把 lambda 喂给它。

项目里到处是这种"按形状选等式"的写法（模式匹配，第 9 节）。

### 2.2 所有函数都只吃一个参数（柯里化）

`k -> v -> Store i k v -> Store i k v` 里的 `->` 是**右结合**的，等价于：

```haskell
k -> (v -> (Store i k v -> Store i k v))
```

意思是：给一个 `k`，返回一个"吃 `v` 的函数"；再给 `v`，返回一个"吃存储的函数"。这叫**柯里化**（currying）。好处是可以只喂一部分参数，得到一个"半成品装置"。项目里的应用例子：

```haskell
-- src/Build/Store.hs:68（原文）
putValue k v s = s { values = \key -> if key == k then v else values s key }
```

这里 `putValue "a2" 20` 只喂了两个参数，就得到一个 `Store i k v -> Store i k v` 的函数，可以直接喂给别的函数（`test/Main.hs` 里就这么用）。

### 2.3 `$` 和 `.`：两个省括号的胶水

```haskell
f $ x        -- 等价于 f x，但右边可以一直写下去，不用加括号
f . g        -- 函数组合：先 g，再 f；(f . g) x == f (g x)
```

项目里几乎每页都有：

```haskell
-- src/Build/Task/Monad.hs:45（原文）
compute task store = runIdentity $ task (\k -> Identity (getValue k store))
-- 读作：先算 task (...)，再把结果交给 runIdentity。
```

```haskell
-- src/Build/Trace.hs:56（原文，节选）
isDirtyCT key store = let CT ts = getInfo store in not (any match ts)
```

再看组合的用法（`src/Build/Store.hs:53-56`）：

```haskell
getHash :: Hashable v => k -> Store i k v -> Hash v
getHash k = hash . getValue k
-- 读作：先 getValue k 取出值，再 hash。参数从左到右"流过"两个函数。
```

> 通俗版：`$` 是**降低括号优先级的空格**；`.` 是**把两根管道焊成一根**。

## 3. 定义与作用域：`=`、`where`、`let`、`guard`

### 3.1 `where` 和 `let` 都是"局部定义"

```haskell
-- src/Build.hs:28-34（原文，节选）
correctBuild tasks store result = all correct . reachable deps
  where
    deps = maybe [] (\task -> snd $ trackPure task (`getValue` result)) . tasks
    correct k = case tasks k of
        Nothing   -> getValue k result == getValue k store
        Just task -> getValue k result == compute task result
```

`where` 挂在定义后面，给主体提供局部名字；`let ... in ...` 是表达式内部的局部定义。二者语义相同，只是位置不同：

```haskell
-- 形式对比
f x = body            -- where 版：局部定义附在等式后面
  where y = ...

f x = let y = ...     -- let 版：局部定义在表达式内部
      in body
```

项目里两种都大量出现：`recordST` 用 `let`（`src/Build/Trace.hs:139-147`），`topological` 用 `where`（`src/Build/Scheduler.hs:59-77`）。

### 3.2 guard：用竖线写"如果……则……"

```haskell
-- src/Build/Trace.hs:52-54（原文，节选）
    match (Trace k deps result)
        | k /= key || result /= valueHash = return False
        | otherwise = andM [ (h==) <$> fetchHash k | (k, h) <- deps ]
```

`|` 后面的布尔表达式就是条件，`otherwise` 是恒真的兜底。等价于嵌套 `if`，但可读性好得多。

> 项目里 guard 的三种常见形态：函数等式的 guard（上面）、`case` 分支内的 guard、以及**模式 guard**（`| k:_ <- keys, ...`，见 9.5）。

## 4. 三种造类型的方式：`type`、`data`、`newtype`

这是读这个项目最需要分清的一组概念，因为同一个名字可能只是别名、可能是新物质、可能是零成本标签。

### 4.1 `type`：别名，不产生新类型

```haskell
-- src/Build/Task.hs:10（原文）
type Task c k v = forall f. c f => (k -> f v) -> f v
```

`type` 只是**起名字**：`Task c k v` 和右边那一长串完全是同一个东西，编译后没有任何区别。所以本仓库把 `Task` 写成 `type` 后，就出现了"`forall` 出现在 `Maybe` 里面"的麻烦（第 6 节）。

### 4.2 `data`：造一个**新的**类型

```haskell
-- src/Build/Store.hs:43（原文）
data Store i k v = Store { info :: i, values :: k -> v }
```

拆开读：

- `Store i k v` 是新类型的名字，`i`、`k`、`v` 是三个类型参数（像"三个空位，装什么类型由使用者决定"）。
- `Store { ... }` 是**唯一的构造子**（constructor），也是造值的唯一方式。
- `info :: i`、`values :: k -> v` 是**字段名**；`Store { info = ..., values = ... }` 是造值写法，`s { info = x }` 是**只改一个字段**的更新写法（`src/Build/Store.hs:59-64`）。

注意 `values :: k -> v` 这个字段的类型是**函数**——`Store` 在内存里就是"一块构建信息 + 一个函数"，不是一张表。这解释了为什么之后能直接 `getValue k store` 而不用查找：它就是把函数应用上去。

`data` 也能造"几个选项里选一个"的类型，`Maybe` 就是标准库里的：

```haskell
data Maybe a = Nothing | Just a
-- Nothing：没值；Just x：有值 x。项目里的 Tasks k = k -> Maybe (...) 用它表示"这个键没有任务（是输入）"。
```

项目里的另一个例子（`src/Build/Trace.hs:29-33`）：

```haskell
data Trace k v r = Trace
    { key     :: k
    , depends :: [(k, Hash v)]
    , result  :: r }
```

`[(k, Hash v)]` 是"由 `(键, 哈希)` 二元组组成的列表"，`[]` 是列表类型构造子。

### 4.3 `newtype`：零成本的"换标签"

```haskell
-- src/Build/Store.hs:13（原文）
newtype Hash a = Hash a deriving (Eq, Ord, Show)
```

`newtype` 和 `data` 语法一样，但语义特殊：**正好一个字段、没有额外开销**。它存在的唯一理由是**类型安全**：`Hash v` 和 `v` 在类型层面是两个不同的东西，不能混用；运行时 `Hash 3` 就是 `3`，不占额外内存。

项目里的 `newtype` 家族：`Hash`（`Store.hs:13`）、`VT`/`CT`/`DCT`/`ST`（包一层列表，`Trace.hs`）、`Step`（包一个 `Int`，`Trace.hs:124`）、`Wrap`（包一层 `State`，`Scheduler.hs:200`）、`TaskT`（包一个多态函数，`Task/Typed.hs:47`）。

> 通俗版：`data` 是造一种新物质；`newtype` 是给同一种物质换个单位标签——**测量结果不变，但量纲名字变了，防止你把速度当时间用**。

### 4.4 `deriving`：让编译器代写"标准能力"

```haskell
data Cell = Cell { row :: Int, column :: Int } deriving (Eq, Ord)
```

`deriving (Eq, Ord)` 的意思是"按字段逐个比较，自动生成 `==`、`compare`"。项目里常见的组合：

| deriving | 得到什么 | 例子 |
|---|---|---|
| `Show` | 可打印 | `Trace ... deriving Show` |
| `Eq`/`Ord` | 可比较、可排序 | `Hash a deriving (Eq, Ord, Show)` |
| `Monoid`/`Semigroup` | 可合并、有单位元 | `newtype VT k v = VT [Trace k v (Hash v)] deriving (Monoid, Semigroup, Show)` |
| `Functor`（需 `DeriveFunctor`） | 可 `fmap` | `data Rule k v r = Rule [k] ([v] -> r) deriving Functor` |

`deriving (Monoid, Semigroup, Show)` 写在 `newtype VT k v = VT [Trace ...]` 上，意思是"照抄里面那个列表的实例"——列表能合并、能打印，`VT` 就跟着能。

## 5. 类型类：给类型发"能力证书"

### 5.1 `class` 和 `instance`

类型类（type class）是一组**能力**的接口。`class Eq a where (==) :: a -> a -> Bool` 不是"所有类型都有 `==`"，而是"愿意认证的类型可以声明自己有"：

```haskell
-- 接口定义（简化自标准库）
class Eq a where
    (==) :: a -> a -> Bool

-- 认证：告诉编译器 Int 满足 Eq
instance Eq Int where
    x == y = ...
```

读类型签名时看到 `Eq k =>`，就是在说"**前提**：`k` 已经拿到了 `Eq` 证书"。项目里的签名几乎全是这种形状：

```haskell
-- 读作：前提是 k 可比较（Ord）、v 可判等（Eq）
correctBuild :: (Ord k, Eq v) => Tasks Monad k v -> Store i k v -> Store i k v -> k -> Bool
```

### 5.2 `Functor`、`Applicative`、`Monad`：三种"接线能力"

这三个是最抽象、也最常被误解的。用"接线"来理解：

- **`Functor`**（`fmap`/`<$>`）：只换里面的内容，不改整体结构。"给每个零件套一个转换器"。
- **`Applicative`**（`<*>`）：把几个已包装好的东西**并排接起来**，组合出一个新包装。接线方式在写代码时就固定了。
- **`Monad`**（`>>=`）：**流水线**——上一步产出的东西，决定下一步接什么。接线方式在运行时才定。

三者的能力是嵌套的：`Monad` 一定也是 `Applicative`，`Applicative` 一定也是 `Functor`（这叫"超类约束"）。这个层级正好对应任务里"依赖能不能提前知道"（详见主导读第 2 章）。

项目里手写的实例（`src/Build/Task/Free.hs:13-28`，节选）：

```haskell
data Rule k v r = Rule [k] ([v] -> r)
    deriving Functor

instance Applicative (Rule k v) where
    pure v = Rule [] (\[] -> v)
    Rule d1 f1 <*> Rule d2 f2 = Rule (d1++d2) $ \vs ->
        let (v1,v2) = splitAt (length d1) vs in f1 v1 $ f2 v2
```

读法：`Rule [k] f` 是一条"依赖列表 + 拿到全部依赖值后算结果的函数"的规则。`pure v` 是不依赖任何东西的规则；`<*>` 把两条规则的依赖列表拼起来（`d1++d2`），并把值列表按长度切开分给两边。**这段代码就是把"并行接线"具体化成了列表拼接**。

### 5.3 数字和字符串字面量也能"重载"

```haskell
-- test/Spreadsheet.hs:63-76（原文，节选）
instance Num Formula where
    fromInteger = Constant . fromInteger
    (+)    = Binary (+)

instance IsString Formula where
    fromString = Reference . fromString
```

因为有这两个实例，测试里 `"B1" + 1` 才能通过类型检查：`1` 被 `fromInteger` 变成 `Constant 1`，`"B1"` 被 `fromString` 变成 `Reference cell`，`+` 变成 `Binary (+)`。这不是宏，是纯类型类机制。`OverloadedStrings` 扩展（`test/Main.hs:1`）让 `"B1"` 这类字符串字面量可以按需要变成 `Cell` 而不是 `String`。

### 5.4 自动继承：`GeneralizedNewtypeDeriving`

```haskell
-- src/Build/Scheduler.hs:200-205（原文）
newtype Wrap i extra k v a = Wrap { unwrap :: State (Store i k v, extra) a }
    deriving (Functor, Applicative, Monad)
```

`Wrap` 只是给 `State` 包了一层，`deriving` 说"把里面的 `Functor`/`Applicative`/`Monad` 原样抄过来"。这需要在文件头开 `GeneralizedNewtypeDeriving` 扩展。后面那个手写的 `MonadState` 实例（`Scheduler.hs:203-205`）才是 `Wrap` 存在的真正目的：让重建器的 `get`/`put` 只作用于"构建信息"，看不到外层的 `Set k`。

## 6. 类型变量与 `forall`：`Task` 为什么长这样

### 6.1 小写类型变量 = "任意类型"占位

```haskell
getValue :: k -> Store i k v -> v
```

小写的 `k`、`i`、`v` 是**类型变量**，读作"任意类型"。整个签名是"对任意 `k`、`i`、`v` 都成立"的承诺。这也是 `Store` 能当"通用键值表"的原因：键和值的类型由使用者填。

### 6.2 `forall`：把"对任意"显式写出来

默认情况下签名开头的类型变量就是隐含的 `forall`。但有时候必须显式写：

```haskell
-- src/Build/Task.hs:10（原文）
type Task c k v = forall f. c f => (k -> f v) -> f v
```

读作：**对任意**满足能力 `c` 的语境 `f`，给我一个"取依赖"的回调 `k -> f v`，我就能在 `f` 里算出 `v`。

严格说，`Task` 本身是 rank-1 多态（`forall` 在最外层）；它的"高阶"性质在作为 `Tasks` 的一部分时才显现出来：`Tasks c k v` 展开成 `k -> Maybe (forall f. ...)`，`forall` 落到了 `Maybe` 的参数位置，这就是 rank-2。用"配方"类比：

> `Task` 是一份**万能配方**：它承诺"不管你给我哪种厨房（`f`），只要这个厨房具备 `c` 认证的设备，我都能做菜"。所以配方不能假设厨房是电炉还是煤气灶——它只能使用 `c` 认证允许的操作。

这解释了三件事：

1. 为什么 `Task` 不能直接读 `Store`：读存储是一种"厨房设备"，任意厨房不一定有。
2. 为什么 `Task` 能同时跑在 `Writer`（记日志）、`Identity`（纯求值）、`State`（带账本）里：因为它对所有 `f` 都成立。
3. 为什么 `c` 决定了任务的表达能力：`c = Applicative` 只能用 `<$>`/`<*>`，`c = Monad` 才能用 `>>=` 根据结果决定下一步（第 7 节）。

### 6.3 `c f =>`：把"能力"本身当参数传

`c` 不是一个普通类型，而是一个**约束构造器**（constraint constructor）。`ConstraintKinds` 扩展让约束也能当类型参数。于是可以写：

```haskell
-- src/Build/Task.hs:14（原文）
type Tasks c k v = k -> Maybe (Task c k v)
```

`Tasks Monad`、`Tasks Applicative`、`Tasks (MonadState Cache)` 都是它的实例化（`test/Examples.hs` 的 `cloudAckermann` 就是最后一种）。含义是"这批任务要求厨房具备 `Monad`（或 `Applicative`，或带缓存的状态）能力"。

### 6.4 为什么需要 `ImpredicativeTypes`

`Tasks c k v` 展开后是 `k -> Maybe (forall f. ...)`：`forall` 被塞进了 `Maybe` 的类型参数里。普通 Haskell 的类型是"一阶"的——像 `Maybe Int` 里只能放具体类型，不能放"对所有类型都成立的配方"。允许这么做需要 `ImpredicativeTypes` 扩展，这就是 `src/Build/Task.hs:1` 那行的来历。

对比论文写法：论文把 `Task` 写成 `newtype Task c k v = Task (forall f. c f => ...)`。`newtype` 的字段把 `forall` **包起来**，`Maybe (Task c k v)` 就变回普通一阶类型，使用处不需要 `ImpredicativeTypes`。两种写法语义相同，只是本仓库选了"省掉包装"的那条路。

### 6.5 局部类型注解：给类型检查器"划重点"

第 5 节会看到 `where` 里重复写类型签名：

```haskell
-- src/Build/System.hs:52-56（原文）
ninja = topological rebuilder
  where
    rebuilder :: Rebuilder Applicative (VT k v) k v
    rebuilder = vtRebuilder
```

这个注解不是装饰。`vtRebuilder` 声明的是 `Rebuilder Monad ...`，而 `topological` 需要 `Rebuilder Applicative ...`；GHC 在"推断模式"下不会自动做这种高阶子类型转换，写了签名就在"检查模式"下完成转换。换句话说：**类型注解有时是为了让编译器接受一个本来合法的程序**。

## 7. `do` 与五种"语境"

`do` 块是 `>>=` 的语法糖。一句 `do` 读作"按顺序接线"：

```haskell
do x <- m1      -- 执行 m1，把结果叫 x
   m2 x         -- 用 x 执行 m2，返回它的结果
-- 去糖后：m1 >>= \x -> m2 x
```

`<-` 是"取出结果"，`let` 是"就地起名"（不执行任何东西），最后一行的值就是整个 `do` 的值。

### 7.1 `Identity`：空壳语境

```haskell
-- src/Build/Task/Monad.hs:44-45（原文）
compute task store = runIdentity $ task (\k -> Identity (getValue k store))
```

`Identity a` 就是"一个 `a`，没有任何额外效果"。用它跑任务，等于纯求值。

### 7.2 `Maybe`：可能失败的语境

`Nothing` 一旦出现，后面的步骤全部短路。项目用它表示"缺少依赖/没有任务"：

```haskell
-- src/Build/Task/Monad.hs:51-52（原文）
liftMaybe :: Task Monad k v -> Task Monad k (Maybe v)
liftMaybe task fetch = runMaybeT $ task (MaybeT . fetch)
```

`MaybeT` 是"把 `Maybe` 叠在别的语境上"的变换器（第 8 节）。

### 7.3 `Either`/`ExceptT`：可以"中止"的语境

```haskell
-- src/Build/Scheduler.hs:85-86（原文）
try :: Task (MonadState i) k v -> Task (MonadState i) k (Either e v)
try task fetch = runExceptT $ task (ExceptT . fetch)
```

`Either e v` 是"要么是错误 `e`，要么是结果 `v`"。`ExceptT` 让任务里任何一次 `fetch` 返回 `Left`，后面的步骤全部跳过，结果整体变成 `Left`。重启式调度器正是用这个实现"中止当前任务"——不需要线程或异常，只要换一个语境。

### 7.4 `Writer`：附带实验记录本

```haskell
-- src/Build/Task/Monad.hs:21-22（原文）
trackPure :: Task Monad k v -> (k -> v) -> (v, [k])
trackPure task fetch = runWriter $ task (\k -> writer (fetch k, [k]))
```

`Writer w a` 是"一个 `a`，外加一本类型为 `w` 的流水账"。这里 `w = [k]`：每次 `fetch k` 都往账本里记一个 `k`，任务跑完，账本就是**这次执行实际用到的依赖列表**。这是整个项目里"动态依赖"的发现机制。

### 7.5 `State`：传一本账本

`State s a` 是"读/写一个类型为 `s` 的状态，最后产出 `a`"。可以理解为 `s -> (a, s)`：输入旧状态，输出（结果，新状态）。

```haskell
-- src/Build/System.hs:31-37（原文）
busy :: forall k v. Eq k => Build Monad () k v
busy tasks key = execState (fetch key)
  where
    fetch :: k -> State (Store () k v) v
    fetch k = case tasks k of
        Nothing   -> gets (getValue k)
        Just task -> do v <- task fetch; modify (putValue k v); return v
```

逐行读：

- `execState (fetch key)`：从旧存储出发，跑 `fetch key`，**丢掉最终结果值、只取最终状态**（即新存储）。`execState` 和 `runState` 的区别就是这么一点。
- `gets (getValue k)`：读状态并做一次转换（"读出 `getValue k`"）。
- `modify (putValue k v)`：用函数改写状态。
- `task fetch`：把 `fetch` 传给任务；任务内部每次 `fetch` 都会递归构建依赖并写状态。

`get`/`put`/`gets`/`modify` 四个动作就是"账本"的全部操作。项目里的 `liftStore`/`liftInfo`（`Scheduler.hs:33-45`）解决的是"两层账本之间怎么搬数据"：重建器只看到内层账本 `i`，调度器拿着外层 `Store i k v`，需要把内层结果搬回外层。

### 7.6 `Const`：只记录读数、不产出结果的"观测仪"

`Const m a` 是一个神奇的类型：它装着 `m`，但**假装**自己还能装 `a`（`a` 是幽灵，实际不存在）。

```haskell
-- src/Build/Task/Applicative.hs:13-14（原文）
dependencies :: Task Applicative k v -> [k]
dependencies task = getConst $ task (\k -> Const [k])
```

为什么这能工作？因为 `Const [k]` 的 `Applicative` 实例把"合并"定义成 `Monoid` 合并（`<>`，对列表就是 `++`）：

```haskell
-- 标准库里的实例（不是项目代码）
instance Monoid m => Applicative (Const m) where
    pure _              = Const mempty
    Const x <*> Const y = Const (x <> y)
```

于是把任务在"观测模式"下跑一遍：每个 `fetch k` 变成 `Const [k]`，`<$>`/`<*>` 把列表拼起来，最后 `getConst` 取出的就是**所有被 fetch 的键**——而值一次都没算。这就是"静态分析依赖"的全部魔法。

> 通俗版：`Const` 像一台只记读数、不输出结果的示波器。你让它跑一遍电路，它不产生信号，只告诉你"电流经过了哪些节点"。

## 8. 变换器与 `lift`：语境叠语境

`WriterT w m a`、`MaybeT m a`、`ExceptT e m a` 都是"在 `m` 外面再套一层效果"的**变换器**（monad transformer）。`lift` 把内层语境的动作抬到外层：

```haskell
-- src/Build/Task/Monad.hs:26-33（原文）
track :: forall m k v. Monad m => Task Monad k v -> (k -> m v) -> m (v, [(k, v)])
track task fetch = runWriterT $ task trackingFetch
  where
    trackingFetch :: k -> WriterT [(k, v)] m v
    trackingFetch k = do
        v <- lift $ fetch k     -- 把底层 m 的动作提升进 WriterT
        tell [(k, v)]           -- 往账本里记 (键, 值)
        return v
```

读法：`fetch` 本身带效果 `m`，但日志功能要叠在它外面，所以用 `WriterT [(k,v)] m`；`lift` 就是"穿过外面这层日志壳、直接调用底层动作"的通道。`runWriterT` 最后把 `(结果, 日志)` 一起拿出来。

项目里三种变换器各有用处：`WriterT` 记依赖（`track`）、`MaybeT` 表示"缺依赖"（`liftMaybe`）、`ExceptT` 表示"中止"（`try`）。它们的共同点是：**不修改任务本身，只换任务的运行语境**——这正是第 6 节 `Task` 对 `f` 多态带来的能力。

## 9. 模式匹配大全

模式匹配是"按形状拆值"。项目里出现的形态基本都在这一节。

### 9.1 函数多子句

```haskell
-- src/Build/Trace.hs:43-44（原文）
recordVT :: k -> Hash v -> [(k, Hash v)] -> VT k v -> VT k v
recordVT key valueHash deps (VT ts) = VT $ Trace key deps valueHash : ts
```

最后一个参数写成 `(VT ts)` 就是模式：只有参数是 `VT` 包着的列表时才匹配，并把里面的列表叫 `ts`。`:` 是列表构造子，`x : xs` 表示"头是 `x`、尾是 `xs`"。

### 9.2 `case` 与记录模式

```haskell
-- src/Build/Trace.hs:66-68（原文，节选）
    match (Trace k deps result) = k == key
                               && result == getValue key store
                               && and [ getHash k store == h | (k, h) <- deps ]
```

`Trace k deps result` 是记录构造子的位置模式：按字段顺序拆开。也可以写字段名模式 `Trace { key = k, depends = ds }`。

### 9.3 `as` 模式：既拆开、又保留整体

```haskell
-- src/Build/Trace.hs:106-109（原文）
recordDCT key value deps fetchHash dct@(DCT ts) = do
    let deepDeps = concatMap (deepDependencies dct $ hash value) deps
    hs <- mapM fetchHash deepDeps
    return $ DCT $ Trace key (zip deepDeps hs) value : ts
```

`dct@(DCT ts)` 读作："参数必须长得像 `DCT ts`；拆出 `ts` 备用，同时整个值还叫 `dct`"。

### 9.4 列表推导式（list comprehension）：模式 + 过滤 + 映射

```haskell
-- src/Build/Trace.hs:96-100（原文）
deepDependencies (DCT ts) valueHash key =
    case [ map fst deps | Trace k deps v <- ts, k == key, hash v == valueHash ] of
        []       -> [key] -- The @key@ is an input
        (deps:_) -> deps  -- We assume there is only one record for a pair (k, v)
```

`[ 表达式 | 生成器, 条件 ]` 读作："从 `ts` 里挑出长得像 `Trace k deps v` 的元素，只要满足后面两个条件，就把 `map fst deps` 收进结果列表"。等价于先 `filter` 再 `map`，但写起来更紧凑。

### 9.5 模式 guard：在条件里做匹配

```haskell
-- src/Build/Multi.hs:20-24（原文，节选）
multi partition tasks keys
    | k:_ <- keys, partition k == keys = tasks keys
    | otherwise = Just $ \fetch -> ...
```

`| k:_ <- keys` 读作："如果 `keys` 能拆成 `k : _`（非空列表），并且后面的条件也成立"。这是 guard 与模式匹配的结合，用来同时做"形状检查 + 条件检查"。

### 9.6 lambda 里的模式、`\case`、元组模式

```haskell
-- src/Build/Task/Opaque.hs:257-261（原文，节选）
        forM_ tasks $ \task@(NamedTask id _) -> case graph id of
            Nothing  -> return ()
            Just log -> when (hasWrongGet log k a && id `notInQueue` queue) $ ...
```

`\task@(NamedTask id _) ->` 是"lambda 参数直接写模式"；`_` 表示"这个位置我不关心"。

```haskell
-- src/Build/Task/Opaque.hs:203-211（原文，节选）
exampleStore = Store $ \case
    File "src/a.c"    -> "a"
    ...
    File _ -> "<empty file>"
```

`\case` 是 `LambdaCase` 扩展提供的"一句话 case"：`\case { 模式 -> 结果; ... }` 等价于 `\x -> case x of {...}`。

### 9.7 `let` 里的模式、元组拆解

```haskell
-- src/Build/Trace.hs:140-147（原文）
recordST step key value deps (ST ts) =
    let hv = hash value
        lastChange = case latestST key (ST ts) of
            Just (TraceST _ _ (hv2, _, chng)) | hv2 == hv -> chng
            _ -> step
    in ST $ TraceST key deps (hash value, step, lastChange) : ts
```

`Just (TraceST _ _ (hv2, _, chng))` 同时拆了 `Maybe`、构造子和三元组。`_` 是通配符。

## 10. GADT 与类型索引：让"值类型"跟着"键"走

普通 `data` 的所有构造子产出同一个类型；**GADT** 允许每个构造子声明自己的返回类型：

```haskell
-- src/Build/Task/Typed.hs:43-46（原文）
data Key a where
    File       :: FilePath -> Key String
    GccVersion :: Key Version
```

读法：`Key` 是"带一个类型索引 `a` 的键"。`File path` 的类型是 `Key String`，`GccVersion` 的类型是 `Key Version`。于是 `fetch GccVersion` 一定拿到 `Version`，`fetch (File p)` 一定拿到 `String`——编译期就保证，不需要运行时检查。

```haskell
-- src/Build/Task/Typed.hs:30（原文）
type Task c k = forall f a. c f => Fetch k f -> k a -> Maybe (f a)
```

`Fetch k f = forall a. k a -> f a`（`Typed.hs:20`）：回调本身对任意索引 `a` 都成立——给什么键就还什么类型的值。这就是 GADT 的用武之地：模式匹配 `GccVersion` 时，类型检查器把 `a` 细化为 `Version`，后续代码就能按 `Version` 使用它。

项目里两个"自追踪"模块正是靠 GADT 区分"脚本键"和"值键"（`src/Build/SelfTracking/Typed.hs:17-19`）：

```haskell
data Key k v s a where
    Script :: k -> Key k v s s -- Keys for build scripts
    Value  :: k -> Key k v s v -- Keys for all other values
```

> 通俗版：普通 `data` 像"所有零件同一个接口"；GADT 像"每种零件自带型号铭牌，插错槽位装不进去"。

## 11. 惰性、`⊥` 与"纯"的副作用

### 11.1 默认惰性：表达式是配方，不是结果

Haskell 默认**惰性求值**：`let x = 巨大计算 in ...` 不会立刻算，直到某个地方真的需要 `x` 的值。这解释了项目里两件事：

- 任务里的 `Debug.Trace.trace` 为什么能当"纯日志"：它只在对应表达式被求值时打印。所以第 7 章的实验能通过"有没有打印"判断任务有没有执行。
- 为什么 `undefined` 能出现在能通过编译的代码里：`src/Build/Task/Typed.hs:63-64` 的 `compileNew = undefined` 只是为了占位，只要运行时不碰它，程序不会崩。

### 11.2 `⊥`（bottom）：一碰就炸的占位符

`undefined` 和 `error "..."` 的类型可以是任意类型（它们"属于所有类型"），但一被求值就崩溃。项目里用它们表示"不该发生"：

```haskell
-- src/Build/Multi.hs:25-26（原文）
    select k = fromMaybe (error msg) . lookup k . zip (partition k)
    msg = "Partition invariants violated"
```

以及 `topological` 遇到环时 `error "Cannot build tasks with cyclic dependencies"`（`Scheduler.hs:75`）。

### 11.3 `IO` 与"纯"

`Build` 的签名里没有 `IO`，不是因为它不能做真实构建，而是因为**副作用被抽象成了回调**：任务通过 `fetch` 拿外部世界的值，调度器决定 `fetch` 是纯查表、还是去读文件。`IO` 出现在 `src/Build/Task/Opaque.hs` 的 GHCi 辅助函数里（`getIO`/`putIO`，363-373 行），那只是交互实验用的适配器。

## 12. 扩展（pragma）速查表

文件头的 `{-# LANGUAGE ... #-}` 不是"高级模式"，而是"这段代码需要哪些语法许可"。本项目实际用到的：

| 扩展 | 作用（一句话） | 项目里的位置 |
|---|---|---|
| `RankNTypes` | 允许 `forall` 出现在参数位置（rank-2 类型） | `Task/Typed.hs`、`Task/Opaque.hs` |
| `ImpredicativeTypes` | 允许把多态值塞进 `Maybe`/列表等一阶容器 | `Task.hs:1` 等几乎所有模块 |
| `ConstraintKinds` | 允许把约束（`Monad`、`MonadState i`）当类型参数 `c` 传 | `Task.hs`、`Build.hs` |
| `GADTs` | 允许构造子声明自己的返回类型 | `Task/Typed.hs`、`Task/Opaque.hs`、`SelfTracking/Typed.hs` |
| `ScopedTypeVariables` | 函数签名里的 `forall` 变量在函数体内可见，局部注解能用同一个 `i` | `Scheduler.hs`、`System.hs` |
| `FlexibleContexts` | 约束里允许更复杂的类型（如 `MonadState i`） | `Scheduler.hs`、`System.hs` |
| `FlexibleInstances` | 实例头允许具体类型变体（如 `Wrap i extra k v a`） | `Scheduler.hs`、`Task/Opaque.hs` |
| `MultiParamTypeClasses` | 类型类可以有多个类型参数（`MonadState s m`） | `Scheduler.hs:2`（给 `Wrap` 写实例） |
| `GeneralizedNewtypeDeriving` | `deriving` 照抄被包装类型的实例 | `Scheduler.hs`、`Trace.hs` |
| `DeriveFunctor` | 自动生成 `Functor` 实例 | `Task/Free.hs` |
| `TupleSections` | 允许 `(, x)` 这种"缺一个的元组" | `Scheduler.hs:44` |
| `LambdaCase` | `\case` 语法 | `Task/Opaque.hs:1` |
| `CPP` | 条件编译（`#if __GLASGOW_HASKELL__ < 800`） | `Task/Typed.hs`、`Task/Functor.hs` |
| `KindSignatures` | 允许在类型参数上标注 kind | `Rebuilder.hs` |
| `OverloadedStrings` | 字符串字面量可变成任意 `IsString` 类型 | `test/Main.hs:1` |

## 13. 逐段拆解十例

这一节是"阅读肌肉训练"：每段先自己读一遍，再看拆解。

### 例 1：`trackPure`

```haskell
-- src/Build/Task/Monad.hs:21-22（原文）
trackPure :: Task Monad k v -> (k -> v) -> (v, [k])
trackPure task fetch = runWriter $ task (\k -> writer (fetch k, [k]))
```

- `task` 是任务；`fetch` 是纯查表函数。
- `task (\k -> writer (fetch k, [k]))`：把任务放到 `Writer [k]` 语境里执行，回调每次被调用就返回 `fetch k` 的值、并往日志写 `[k]`。
- `runWriter` 把 `(值, 日志)` 取出来，日志就是实际依赖。

### 例 2：`dependencies`

```haskell
-- src/Build/Task/Applicative.hs:13-14（原文）
dependencies :: Task Applicative k v -> [k]
dependencies task = getConst $ task (\k -> Const [k])
```

- `f = Const [k]`：观测模式，`fetch k` 变成 `Const [k]`（只记录键，不产生值）。
- `<$>`/`<*>` 在 `Const` 里用 `Monoid` 合并列表。
- `getConst` 取出累积的键列表。第 7.6 节。

### 例 3：`verifyVT` 的匹配

```haskell
-- src/Build/Trace.hs:49-54（原文）
verifyVT key valueHash fetchHash (VT ts) = anyM match ts
  where
    match (Trace k deps result)
        | k /= key || result /= valueHash = return False
        | otherwise = andM [ (h==) <$> fetchHash k | (k, h) <- deps ]
```

- `anyM`：在语境 `m` 里做"存在量词"——只要有一条迹匹配就为真。
- `andM`：全部为真才为真。
- `(h==) <$> fetchHash k`：先取依赖的当前哈希，再和记录值比较。`(h==)` 是"部分应用的中缀运算符"：等价于 `\x -> h == x`。

### 例 4：`latestST`

```haskell
-- src/Build/Trace.hs:135-137（原文）
latestST :: Eq k => k -> ST k v -> Maybe (TraceST k (Hash v, Step, Step))
latestST k (ST ts) = fmap snd $ listToMaybe $ sortOn (Down . fst)
    [(step, t) | t@(TraceST k2 _ (_, step, _)) <- ts, k == k2]
```

- 列表推导式先生成 `(step, 迹)` 对，再按 `step` 降序（`Down` 反转 `Ord`）排序，`listToMaybe` 取第一个，`fmap snd` 丢掉排序键。
- `Down . fst` 读作"先取第一个分量，再包进 `Down`（反转序）"。

### 例 5：`liftInfo`（`TupleSections` 出场）

```haskell
-- src/Build/Scheduler.hs:40-45（原文）
liftInfo :: State (Store i k v) a -> State (Store (i, j) k v) a
liftInfo x = do
    store <- get
    let (a, newStore) = runState x (mapInfo fst store)
    put $ mapInfo (, snd $ getInfo store) newStore
    return a
```

- `mapInfo fst`：把外层 `(i, j)` 投影成内层 `i`。
- `(, snd $ getInfo store)`：`TupleSections` 语法，等价于 `\i -> (i, snd $ getInfo store)`——"保留新的 `i`，`j` 原样"。
- 一句话：把内层算出的新 `i` 和外层原来的 `j` 重新拼成 `(i, j)`。

### 例 6：`suspending` 的启动

```haskell
-- src/Build/Scheduler.hs:178-179（原文，节选）
suspending :: forall i k v. Ord k => Scheduler Monad i i k v
suspending rebuilder tasks target store = fst $ execState (fetch target) (store, Set.empty)
```

- 初始状态是 `(store, 空集合)`：存储 + 已完成键集合。
- 跑 `fetch target`，最后 `fst` 只取存储（集合是临时状态，不持久化）。

### 例 7：`bimap`

```haskell
-- src/Build/Scheduler.hs:190（原文）
                modify $ bimap (updateValue key value newValue) (Set.insert key)
```

`bimap` 是"对二元组的两个分量各套一个函数"：第一个分量（存储）更新值，第二个分量（集合）插入键。等价于 `\(s, d) -> (updateValue ... s, Set.insert key d)`。

### 例 8：`foldr (`enqueue` [])`

```haskell
-- src/Build/Scheduler.hs:170（原文）
                        go (foldr (`enqueue` []) q bs)
```

把 `enqueue` 这个前缀函数变成中缀、并固定第二个参数为 `[]`：`\k q -> enqueue k [] q`。于是 `foldr` 把被阻塞的键逐个插回队列。反引号 `` `f` `` 是"把前缀函数当中缀用"。

### 例 9：`selfTrackingM` 里的同名变量

```haskell
-- src/Build/SelfTracking.hs:44-48（原文，节选）
    runTask task fetch = do
        task <- task (fetchValueTask fetch)
        Value <$> taskParser task (fetchValue fetch)
```

第二行的 `task <- task ...` 是**变量遮蔽**：等号右边的 `task` 是外层参数（"构建脚本的任务"），`<-` 左边起的新 `task` 是取回的脚本，同名的旧变量被遮住。这是合法但容易误读的写法，读的时候以 `<-` 为界分开看。

### 例 10：`Cell` 的哈希实例

```haskell
-- test/Spreadsheet.hs:35-36（原文）
instance Hashable Cell where
    hash (Cell row column) = Cell <$> hash row <*> hash column
```

- 模式匹配拆开行列；
- `hash row :: Hash Int`，`hash column :: Hash Int`；
- `Cell <$> ... <*> ...`：在 `Hash` 这个语境里重新组装 `Cell`——因为 `Hash` 有 `Functor`/`Applicative` 实例（`Store.hs:15-20`），所以"逐分量哈希再拼起来"可以写得像普通函数应用。

## 14. 符号速查与练习

### 14.1 符号表

| 符号 | 读法 | 项目例子 |
|---|---|---|
| `::` | 属于类型 | `hash :: a -> Hash a` |
| `->` | 映射 | `k -> v` |
| `=>` | 前提/约束 | `Eq k => ...` |
| `<-` | 在 `do` 里取值 | `v <- fetch k` |
| `$` | 右结合应用（省括号） | `runIdentity $ task ...` |
| `.` | 函数组合 | `hash . getValue k` |
| `<$>` | 逐点映射（`fmap`） | `Value <$> ...` |
| `<*>` | 并排接线 | `Cell <$> hash row <*> hash column` |
| `>>=` | 流水线接线 | `fetch d >>= f` |
| `>>` / `*>` | 顺序执行、丢掉前一步的值 | `fetch (KeyTask k) *> ...`（`*>` 丢弃左边、保留右边；`>>` 是它的 Monad 版） |
| `<>` | 可合并（Monoid） | `d1 ++ d2` 的抽象版 |
| `mempty` | 单位元 | `initialise mempty ...` |
| `\|` | guard 条件 | `\| k /= key = ...` |
| `@` | as 模式 | `dct@(DCT ts)` |
| `\` | lambda | `\k -> Const [k]` |
| `_` | 通配 | `Nothing -> ...`、`(_, step, _)` |
| `` `f` `` | 反引号中缀 | `` `enqueue` ``、`` `getValue` `` |

### 14.2 五个练习（答案在折叠块里）

1. `type Scheduler c i j k v = Rebuilder c j k v -> Build c i k v` —— 这里的 `c`、`i`、`j` 各是什么角色？
   <details><summary>参考答案</summary>`c` 是任务约束（`Applicative` 或 `Monad`）；`j` 是重建器需要的持久信息类型；`i` 是最终 `Store` 的信息类型。`Scheduler` 接受一个重建器、返回一个构建系统，所以它是"高阶函数"。</details>

2. `newtype VT k v = VT [Trace k v (Hash v)] deriving (Monoid, Semigroup, Show)` 为什么不写成 `data`？
   <details><summary>参考答案</summary>`newtype` 只有一个字段且零运行时开销：`VT` 和里面的列表是同一个值，只是类型上区分开，防止误用。`deriving` 照抄列表的 `Monoid`/`Show` 实例。`data` 会多一层构造子，语义上没区别但不符合"零成本包装"的意图。</details>

3. `Task c k v = forall f. c f => (k -> f v) -> f v` 中，为什么 `f` 必须写在 `forall` 里、而不能固定成 `State`？
   <details><summary>参考答案</summary>任务描述要对运行语境无知：同一份任务要能被 `Writer`（记录依赖）、`Identity`（纯求值）、`State`（递归构建）、`Const`（静态分析）分别执行。若固定成 `State`，其他四种用法都无法使用；`forall f` 把"用哪个语境"的决定权交给调用方。</details>

4. `dependencies task = getConst $ task (\k -> Const [k])` 里，`Const [k]` 的 `Applicative` 实例为什么能把依赖收集起来？
   <details><summary>参考答案</summary>`Const m` 的 `Applicative` 用 `Monoid` 合并：`Const x <*> Const y = Const (x <> y)`，`pure _ = Const mempty`。取 `m = [k]`，`<>` 就是列表拼接。任务里的每个 `fetch k` 贡献 `[k]`，`<$>`/`<*>` 把这些列表拼起来，所以 `getConst` 得到全部键，而值从未被计算。</details>

5. `try task fetch = runExceptT $ task (ExceptT . fetch)` 是怎么实现"中止"的？
   <details><summary>参考答案</summary>任务被放到 `ExceptT e (State i)` 语境里执行。`fetch` 返回 `Left dep` 表示依赖未就绪，`ExceptT` 的 `>>=` 遇到 `Left` 就短路，任务后续步骤（包括后续 `fetch`）都不执行，`runExceptT` 直接返回 `Left dep`。调度器收到 `Left` 就知道任务被中止了，可以重排后重试。</details>

## 15. 接着读什么

- 语法了解之后，回到主导读 [README.md](README.md)，从 [第 1 章 三个核心类型](01-core-abstractions.md) 开始。
- 想边读边验证类型：`cabal repl lib:build`，然后 `:t Task`、`:info Store`、`:i Monad`。`:t` 看类型，`:i` 看定义和实例，是读 Haskell 项目最好的两个命令。
- 第 7 章 [动手实验](07-hands-on.md) 里的 GHCi 会话就是本节语法的综合应用。
