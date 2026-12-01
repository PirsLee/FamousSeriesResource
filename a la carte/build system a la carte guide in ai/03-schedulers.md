# 3. 调度器：拓扑式、重启式、挂起式

> 一句话定位：调度器决定"按什么顺序、把哪些键交给重建器"，并负责在依赖尚未就绪时中止、排队或挂起当前任务。

**前置**：第 1 章（`Task`/`Store`/`Build` 三个类型）、第 2 章（`Applicative` 任务与 `Monad` 任务的差别）。重建器和迹的内部实现留给第 4 章，本章只在类型层面使用它们。

## 3.1 类型：两个信息参数与三个提升函数

`src/Build/Scheduler.hs:30`：

```haskell
type Scheduler c i j k v = Rebuilder c j k v -> Build c i k v
```

`Scheduler` 本身不是一个新的数据类型，而是"接受一个重建器、返回一个构建系统"的函数类型——论文里"任意调度器 × 任意重建器"的组合能成立，靠的就是这个形状。它有两个信息参数，必须分清：

- `i` 是调度器最终产出的 `Build` 所用 `Store` 的构建信息类型；
- `j` 是重建器需要的持久信息类型。

调度器允许比重建器多记一点东西：`i` 可以比 `j` 更宽，多出来的那部分由调度器自己维护、重建器看不见。`c` 是任务约束：调度器一旦需要静态依赖列表，就会把 `c` 固定为 `Applicative`（3.2 会看到为什么）。

把"重建器的世界"和"调度器的世界"缝起来的是两个提升函数：`liftStore` 和 `liftInfo`；第三个 `liftRun`（3.5 节）负责把任务跑在更大的状态上。

`src/Build/Scheduler.hs:33-37`，`liftStore`：

```haskell
liftStore :: State i a -> State (Store i k v) a
liftStore x = do
    (a, newInfo) <- gets (runState x . getInfo)
    modify (putInfo newInfo)
    return a
```

重建器返回的任务跑在 `State i` 里，只碰构建信息；调度器却跑在 `State (Store i k v)` 里。`liftStore` 从当前存储取出 `getInfo` 作为内层初值，跑完拿到"结果 + 新信息"，再把新信息写回存储（`:36` 的 `putInfo`）——值部分原封不动。

`src/Build/Scheduler.hs:40-45`，`liftInfo`：

```haskell
liftInfo :: State (Store i k v) a -> State (Store (i, j) k v) a
liftInfo x = do
    store <- get
    let (a, newStore) = runState x (mapInfo fst store)
    put $ mapInfo (, snd $ getInfo store) newStore
    return a
```

方向相反：内层只认识 `Store i k v`，外层存储的构建信息是 `(i, j)`。第 43 行用 `mapInfo fst` 把外层投影成内层，第 44 行把内层的新 `i` 和**原来的** `j` 重新拼成 `(i, j)`（`(, x)` 是 `\y -> (y, x)`，来自文件头的 `TupleSections`）。`j` 是调度器自己的持久信息，重建器完全看不到。

于是五个实现只差在类型参数上（签名逐字摘自对应行，均在 `src/Build/Scheduler.hs`）：

- `topological :: forall i k v. Ord k => Scheduler Applicative i i k v`（`:59`）
- `restarting :: forall ir k v. Ord k => Scheduler Monad (ir, Chain k) ir k v`（`:98`）
- `restarting2 :: forall k v. (Hashable v, Eq k) => Scheduler Monad (CT k v) (CT k v) k v`（`:148`）
- `suspending :: forall i k v. Ord k => Scheduler Monad i i k v`（`:178`）
- `independent :: forall i k v. Eq k => Scheduler Monad i i k v`（`:210`）

注意 `restarting` 是唯一 `i ≠ j` 的：`i = (ir, Chain k)`、`j = ir`，差出来的 `Chain k` 就是 Excel 跨构建保存的计算链，脏位重建器用不到它。`restarting2` 也有额外信息（工作队列），但队列只活在本次构建、不写进构建信息，所以 `i = j = CT k v`。

## 3.2 拓扑式：先建图，再按序执行

`src/Build/Scheduler.hs:59-77`，`topological`：

```haskell
topological :: forall i k v. Ord k => Scheduler Applicative i i k v
topological rebuilder tasks target = execState $ mapM_ build order
  where
    build :: k -> State (Store i k v) ()
    build key = case tasks key of
        Nothing -> return ()
        Just task -> do
            store <- get
            let value = getValue key store
                newTask :: Task (MonadState i) k v
                newTask = rebuilder key value task
                fetch :: k -> State i v
                fetch k = return (getValue k store)
            newValue <- liftStore (newTask fetch)
            modify $ updateValue key value newValue
    order = case topSort (graph deps target) of
        Nothing -> error "Cannot build tasks with cyclic dependencies"
        Just xs -> xs
    deps k = maybe [] dependencies (tasks k)
```

`order` 决定一切：`graph deps target` 从目标出发收集所有可达键，`topSort` 给出线性顺序，第 75 行遇到环直接 `error`。注意 `order` 是在 `mapM_ build order` 取第一个元素时才被求值的——此时 `topSort` 已经算完，所以任何重建都还没发生，环是在开工前报出来的。

第 77 行 `deps k = maybe [] dependencies (tasks k)` 是把 `c` 钉死成 `Applicative` 的地方：`dependencies` 只对 `Task Applicative` 有定义。它用 `Const` 技巧取依赖（`src/Build/Task/Applicative.hs:13-14`）：

```haskell
dependencies :: Task Applicative k v -> [k]
dependencies task = getConst $ task (\k -> Const [k])
```

把任务里的 `fetch` 实例化成 `\k -> Const [k]`：`Const [k]` 的 `Applicative` 实例用列表 `mappend` 合并，于是"跑一遍任务结构"就收集到所有被 `fetch` 的键。这只有在任务结构不依赖取回的值时才可能——正是 `Applicative` 的含义。`Monad` 任务可以按取回的值决定下一步 `fetch` 谁，静态列表根本不存在（`Const` 也没有 `Monad` 实例）。反过来，同一个 `Task Applicative` 在重建器里又能用 `f = State i` 执行（单子都是 `Applicative`），这是第 4 章重建器的做法。

图的方向要注意（`src/Build/Utilities.hs:16-22`）：`graph` 对每个可达键用 `star k (deps k)` 连出"键 → 依赖"的边，再整体 `transpose`；而 `topSort`（`:30-31`，包装 `algebraic-graphs` 的 `T.topSort`）要求若边 `x → y` 则 `x` 排在 `y` 前，所以翻转后拓扑序自然就是"先依赖、后使用者"。`graph` 里的 `keys` 用 `Set` 记录已访问，即使图里有环也能终止，把环交给 `topSort` 判 `Nothing`。

`build` 逐键执行：输入（`tasks key = Nothing`）直接跳过；否则取**当前存储快照**（第 66 行 `store <- get`），用旧值 `value` 和重建器构造 `newTask`，其 `fetch` 从快照读依赖值。之所以把 `store <- get` 放在 `build` 内部：`newTask` 跑在 `State i` 里，看不到存储，只能通过闭包里的快照取值；而 `mapM_` 按拓扑序串行执行，轮到某个键时它的依赖早已被前面的 `build` 写回状态，所以快照里一定是新值。第 72 行的 `liftStore` 把重建器任务从 `State i` 提升回 `State (Store i k v)`。

`updateValue`（`:52-53`）目前无条件覆盖：`updateValue key _current_value = putValue key`，当前值参数被忽略，注释说明将来可能比较哈希来省掉写入。现在这样不损失语义：重建器判断键已最新时会直接返回旧值，写回去的值不变。

以 `test/Examples.hs:39-42` 的 `fibonacci` 为例，目标 f[4]：`f[4]` 直接依赖 `[3,2]`，`f[3]` 依赖 `[2,1]`，`f[2]` 依赖 `[1,0]`，`f[0]`、`f[1]` 是输入。`graph` 得到 5 个键，拓扑序只需满足 f0、f1 在 f2 前，f2 在 f3 前，f3 在 f4 前；例如 f0, f1, f2, f3, f4（f1 同时是 f2 和 f3 的依赖，但它在 f2 之前就建好了）。论文 §4.1 的 main.o/util.o/main.exe 是同一件事：main.exe 必须最后。

## 3.3 重启式（Excel）：计算链 + 中止

重启式要处理"执行到一半才发现依赖没就绪"，需要一个中止机制。`src/Build/Scheduler.hs:85-86`：

```haskell
try :: Task (MonadState i) k v -> Task (MonadState i) k (Either e v)
try task fetch = runExceptT $ task (ExceptT . fetch)
```

`try` 把任务提升到 `Either e v`：任务要求 `MonadState i f`，取 `f = ExceptT e (State i)`；原来的 `fetch :: k -> State i v` 经 `ExceptT . fetch` 变成 `k -> ExceptT e (State i) v`。任务里任何一次 `fetch` 返回 `Left`，`ExceptT` 的 `>>=` 就短路，任务剩下的部分（包括后续的 `fetch`）不再执行，`runExceptT` 最终得到 `Left`。这就是模型里的"中止"：不需要线程或异常，只需换一个 functor。`Build.Task.Monad.liftEither`（`src/Build/Task/Monad.hs:59-60`）有一份同样实现的通用版本。

计算链就是上一次构建的顺序：`type Chain k = [k]`（`src/Build/Scheduler.hs:91`）。`src/Build/Scheduler.hs:98-121`，`restarting`：

```haskell
restarting :: forall ir k v. Ord k => Scheduler Monad (ir, Chain k) ir k v
restarting rebuilder tasks target = execState $ do
    chain    <- gets (snd . getInfo)
    newChain <- liftInfo $ go Set.empty $ chain ++ [target | target `notElem` chain]
    modify . mapInfo $ \(ir, _) -> (ir, newChain)
  where
    go :: Set k -> Chain k -> State (Store ir k v) (Chain k)
    go _    []       = return []
    go done (key:ks) = case tasks key of
        Nothing -> (key :) <$> go (Set.insert key done) ks
        Just task -> do
            store <- get
            let value = getValue key store
                newTask :: Task (MonadState ir) k (Either k v)
                newTask = try $ rebuilder key value task
                fetch :: k -> State ir (Either k v)
                fetch k | k `Set.member` done = return $ Right (getValue k store)
                        | otherwise           = return $ Left k
            result <- liftStore (newTask fetch)
            case result of
                Left dep -> go done $ dep : filter (/= dep) ks ++ [key]
                Right newValue -> do
                    modify $ updateValue key value newValue
                    (key :) <$> go (Set.insert key done) ks
```

第 100-102 行的前后处理：从构建信息取出上次的链，把目标补到链尾（`[target | target \`notElem\` chain]`，保证目标一定被处理），用 `liftInfo` 在"重建器可见的那半信息"上跑 `go`，最后把 `go` 返回的新链写回 `(ir, Chain k)` 的第二个分量。

`go` 维护 `done :: Set k` 和待处理列表。输入键直接进 `done` 并留在链里；非输入键进入"尝试执行"：`fetch`（第 114 行）只对 `done` 里的键返回 `Right`（值从存储读），否则返回 `Left k` 让任务中止。收到 `Left dep` 时，第 118 行 `go done $ dep : filter (/= dep) ks ++ [key]` 做三件事：`dep` 移到队首、从别处删掉旧的 `dep`、当前键 `key` 移到队尾。成功时把新值写回存储、把 `key` 插进 `done`，并把它放到新链前面。

为什么这样总能成功（除非真有环）：按"最长依赖链长度"归纳。键失败时指向的 `dep` 高度必然更小；由归纳假设 `dep` 最终会完成并进入 `done`，之后不会再让任何任务失败。一个键的依赖有限，所以它只失败有限次；失败只把它挪到队尾、不会丢掉，它总会被再次处理。真正的依赖环让高度不存在，键永远无法完成：`restarting` 没有环检测，遇到真环会一直转下去——这与拓扑式第 75 行的 `error` 形成对比。

它也不保证最小：一旦中止，一次尝试就要从任务开头重新执行，中止前做的工作全部作废。计算链只是**优化**，不影响正确性：把链清空（测试里 Excel 的初始信息就是 `(const True, mempty)`，`test/Main.hs:102`），第一次尝试目标发现依赖、把依赖挪到前面，照样能建成，只是中止次数更多；链的价值是把上次的构建顺序当作这次的猜测，增量构建时通常零中止。另外 `done` 的含义是"本次构建已经有可用值"，而不是"本次重建过"：干净的键会被脏位重建器直接返回旧值，同样进入 `done`。

`ExcelInfo k = (k -> Bool, Chain k)`（`src/Build/System.hs:59`）正是 `i = (ir, Chain k)`、`j = ir` 的实例化：`ir = k -> Bool` 是 `dirtyBitRebuilder` 的脏位，`Chain k` 是调度器自己加的持久信息。这是 3.1 里 `i ≠ j` 的唯一实际用例。

## 3.4 重启式（Bazel）：工作队列 + 阻塞列表

Excel 把顺序记在持久信息里；Bazel 的模型不记顺序，按需展开依赖。队列的数据结构（`src/Build/Scheduler.hs:126-140`，节选）：

```haskell
-- 节选
type Queue k = [(k, [k])]
enqueue :: Eq k => k -> [k] -> Queue k -> Queue k
enqueue key blocked [] = [(key, blocked)]
enqueue key blocked ((k, bs):q)
    | k == key  = (k, blocked ++ bs) : q
    | otherwise = (k, bs) : enqueue key blocked q
dequeue :: Queue k -> Maybe (k, [k], Queue k)
dequeue []          = Nothing
dequeue ((k, bs):q) = Just (k, bs, q)
```

队列元素是"键 + 因它而阻塞的键列表"；`enqueue` 发现键已在队列里就把新的阻塞列表拼到旧列表后面（`blocked ++ bs`），不会产生重复条目。

`src/Build/Scheduler.hs:148-170`，`restarting2`：

```haskell
restarting2 :: forall k v. (Hashable v, Eq k) => Scheduler Monad (CT k v) (CT k v) k v
restarting2 rebuilder tasks target = execState $ go (enqueue target [] mempty)
  where
    go :: Queue k -> State (Store (CT k v) k v) ()
    go queue = case dequeue queue of
        Nothing -> return ()
        Just (key, bs, q) -> case tasks key of
            Nothing -> return () -- Never happens: we have no inputs in the queue
            Just task -> do
                store <- get
                let value = getValue key store
                    upToDate k = isInput tasks k || not (isDirtyCT k store)
                    newTask :: Task (MonadState (CT k v)) k (Either k v)
                    newTask = try $ rebuilder key value task
                    fetch :: k -> State (CT k v) (Either k v)
                    fetch k | upToDate k = return (Right (getValue k store))
                            | otherwise  = return (Left k)
                result <- liftStore (newTask fetch)
                case result of
                    Left dep -> go (enqueue dep (key:bs) q)
                    Right newValue -> do
                        modify $ updateValue key value newValue
                        go (foldr (`enqueue` []) q bs)
```

构建从"队列里只有目标"开始（第 149 行）。取队首键；若 `tasks key = Nothing`（输入），分支直接 `return ()` 结束整个队列循环——注释说明这种情形本不该发生，因为只有 `fetch` 到脏依赖才会入队，而输入总被视为最新。非输入键的尝试与 Excel 完全同构：`try` + `Either` 中止。区别在于"什么算就绪"，第 159 行：

`upToDate k = isInput tasks k || not (isDirtyCT k store)`。`isDirtyCT`（`src/Build/Trace.hs:63-68`）用构造迹判断：若迹里存在一条记录，其依赖哈希与当前存储一致、结果与当前值一致，则键不脏（细节见第 4 章）。所以 `fetch` 对干净依赖直接返回 `Right`，任务继续；只有依赖脏时才返回 `Left`。`isInput` 必须单独判断：输入没有任务也没有迹，`isDirtyCT` 对它会返回 `True`。

收到 `Left dep` 时，把 `dep` 入队，并把当前键 `key` 连同它已有的阻塞列表记到 `dep` 名下（第 167 行 `enqueue dep (key:bs) q`）。成功时先把新值写回，再把所有曾阻塞在 `key` 上的键重新入队（第 170 行 `foldr (\`enqueue\` []) q bs`）——它们下次被取出时会发现依赖已经干净，通常能走完。

与 Excel 的区别可以总结成三点。第一，就绪判据不同：Excel 问"这个键本次构建处理过吗"（`done` 集合），Bazel 问"这个键据构造迹干净吗"（`isDirtyCT`），所以干净的依赖根本不会被执行。第二，顺序来源不同：Excel 用跨构建持久化的计算链，`restarting2` 的队列只活在这一次调用里，所以 `i = j = CT k v`、没有额外持久信息。第三，驱动方式不同：Excel 一遍遍扫链，Bazel 是"取队首—失败就把依赖插队—成功就唤醒被阻塞者"，按需展开依赖图。

这也对应 Bazel 的实际处境（`src/Build/System.hs:71-74` 的注释）：Bazel 不允许用户规则写动态依赖，只有内建规则能拿到动态依赖，`restarting2` 模拟的正是内部构建引擎用重启式调度器处理这些动态依赖的方式。论文 §4.2 也说了同一件事：Bazel 不保存发现顺序，只保存最近的依赖信息，因此信息过时时仍可能中止任务。

## 3.5 挂起式：递归 fetch 与 State 提升

`src/Build/Scheduler.hs:178-192`，`suspending`：

```haskell
suspending :: forall i k v. Ord k => Scheduler Monad i i k v
suspending rebuilder tasks target store = fst $ execState (fetch target) (store, Set.empty)
  where
    fetch :: k -> State (Store i k v, Set k) v
    fetch key = do
        done <- gets snd
        case tasks key of
            Just task | key `Set.notMember` done -> do
                value <- gets (getValue key . fst)
                let newTask :: Task (MonadState i) k v
                    newTask = rebuilder key value task
                newValue <- liftRun newTask fetch
                modify $ bimap (updateValue key value newValue) (Set.insert key)
                return newValue
            _ -> gets (getValue key . fst) -- fetch the existing value
```

`suspending` 的整个状态是 `(Store i k v, Set k)`：存储 + 已完成的键集合。这个集合同样不持久化（第 179 行用 `Set.empty` 初始化，最后只取回 `fst`）。`fetch` 递归：键是输入或已在 `done` 里就直接读值；否则取旧值、用重建器构造 `newTask`、**把自己作为 `fetch` 回调传给任务执行**。任务执行中调用 `fetch dep` 时，`fetch dep` 会递归地去建 `dep`，建完才返回——外层任务的剩余部分就停在这个函数调用上，这就是"挂起"在模型里的全部实现：没有线程、没有续延，只是普通递归调用，Haskell 的调用栈保存了续延。等外层任务继续时，`dep` 的新值已经在存储里了。

`newTask` 的类型是 `Task (MonadState i) k v`，而当前状态是 `State (Store i k v, Set k)`，两者不匹配。`src/Build/Scheduler.hs:196-205` 用一个小 newtype 解决：

```haskell
liftRun :: Task (MonadState i) k v
        -> (k -> State (Store i k v, extra) v) -> State (Store i k v, extra) v
liftRun t f = unwrap $ t (Wrap . f)

newtype Wrap i extra k v a = Wrap { unwrap :: State (Store i k v, extra) a }
    deriving (Functor, Applicative, Monad)

instance MonadState i (Wrap i extra k v) where
    get   = Wrap $ gets (getInfo . fst)
    put i = Wrap $ modify $ first (putInfo i)
```

`Wrap` 把状态单子包了一层，并提供自己的 `MonadState i` 实例：`get` 读 `(store, extra)` 第一分量的 `getInfo`，`put` 只改第一分量的信息（`first (putInfo i)` 作用在二元组上，`extra` 不动）。`Functor/Applicative/Monad` 由 `GeneralizedNewtypeDeriving` 从内部的 `State` 直接继承（文件头第 2 行的扩展）。`liftRun t f = unwrap $ t (Wrap . f)`：把任务实例化到 `f = Wrap i extra k v`，任务拿到的 `fetch` 是 `Wrap . f`（把递归 `fetch` 包进 `Wrap`），执行完再 `unwrap` 回大状态。

这就是为什么挂起式是最小的：`done` 集合保证每个键的任务**至多执行一次**；再配合一个只在脏时才真正执行任务的重建器（例如 Shake 的 `vtRebuilder`），就得到"只重建过时键、且至多一次"的最小系统。`memo = suspending perpetualRebuilder`（`src/Build/System.hs:42-43`）是它的退化版：`perpetualRebuilder` 让每个键都重算，但 `done` 仍保证每个键只算一次。

它需要 `Monad`，因为依赖只能在执行中发现：任务要先把某个值算出来，才知道下一个 `fetch` 谁；拓扑式那种"先跑一遍收集依赖"在这里不可能（`Const` 没有 `Monad` 实例）。论文 §4.3 讨论了真实实现里实现挂起的两种做法（阻塞线程、CPS 续延），并指出本模型的挂起只是"对每个依赖做一次函数调用"。

## 3.6 独立式：只建目标（不完整）

`src/Build/Scheduler.hs:210-219` 的 `independent` 只处理目标键：若目标是输入（`tasks target = Nothing`）就原样返回；否则取旧值、用直接读原存储的 `fetch k = return (getValue k store)` 执行重建器任务，最后交给 `putInfo newInfo $ updateValue target value newValue store`。依赖一个都不重建，所以只有当目标的依赖本来都最新时结果才正确。`dumb = independent perpetualRebuilder`（`src/Build/System.hs:25-26`）在测试里是唯一允许失败的构建系统（`test/Main.hs:81` 把 `dumb` 的失败判为 `[OK]`）。

## 3.7 五种调度器对比

| 调度器 | 需要静态依赖列表 | 能处理动态依赖 | 最小性 | 可能重复执行 | 额外持久信息 | 对应系统 |
|---|---|---|---|---|---|---|
| `topological` 拓扑式 | 需要（`Applicative` 任务） | 否 | 每键至多执行一次，配合正确的重建器可达最小 | 否 | 无（`i = j`） | `make`、`ninja`、`cloudBuild`、`buck` |
| `restarting` 重启式 | 不需要 | 是 | 非最小（中止的尝试作废） | 是 | `Chain k`，`i = (ir, Chain k)` | `excel` |
| `restarting2` 重启式 | 不需要 | 是 | 非最小 | 是 | 无（队列是临时的） | `bazel` |
| `suspending` 挂起式 | 不需要 | 是 | 每键至多执行一次，配合正确的重建器可达最小 | 否 | 无（`i = j`） | `shake`、`cloudShake`、`nix`、`memo` |
| `independent` 独立式 | 不需要 | 否（根本不建依赖） | 不适用：结果可能不正确 | 否 | 无（`i = j`） | `dumb` |

（表中各系统的组合定义见 `src/Build/System.hs:25-102`。）

"最小性"一列要分开看：调度器管的是"顺序"和"至多一次"，"只重建过时键"由重建器决定（第 4 章）。所以 `topological`/`suspending` 提供的是达到最小性的调度器条件；`restarting`/`restarting2` 可能把一个任务执行多次，破坏"至多一次"，因此即便重建器正确也不能保证最小。

还有两个常被放在一起讨论的构建系统：`busy` 与 `memo`。`busy`（`src/Build/System.hs:31-37`）是**手写的 `Build`**，自己递归 `fetch` 但没有记忆，同一个键可能被算很多次（`test/Examples.hs:44-47` 的 Fibonacci 注释说的就是这种指数级重复）。`memo`（`src/Build/System.hs:42-43`）不是手写的调度器，它直接复用 `suspending`：所谓"有 memo"就是挂起式调度器的 `done` 集合，它自己只多接了一个"永远重算"的重建器 `perpetualRebuilder`。

论文对应关系：JFP 扩展版 §4.1 拓扑式、§4.2 重启式、§4.3 挂起式（ICFP 2018 版中分别是 §4.1.1–§4.1.3）；`restarting2` 的实现论文正文省略了，仓库里有完整实现。

## 本章小结

- 调度器是 `Rebuilder c j k v -> Build c i k v`：`j` 是重建器要的信息，`i` 是构建系统的信息；`liftStore`、`liftInfo` 负责在两层 `State` 之间搬运，`restarting` 的 `i ≠ j` 是唯一需要额外持久信息的例子。
- 拓扑式先 `dependencies`/`graph`/`topSort` 建图，再按序 `build`；它要求 `Applicative` 任务，开工前就能发现环。
- 重启式用 `Either` 中止任务：Excel 按持久化的计算链扫、把依赖提前并把当前键挪到队尾；Bazel 用临时队列 + 阻塞列表按需展开，用构造迹判断依赖是否干净。两者都非最小，计算链/队列只是调度优化。
- 挂起式递归 `fetch`、用 `Set` 防重复，把"挂起"实现成一次函数调用；它需要 `Monad`，但配合正确重建器就是最小的。
- 独立式只重建目标键，只在依赖都最新时正确；`busy` 是手写的 `Build`，`memo` 则是挂起式调度器的退化组合。

## 自测

1. 为什么 `topological` 的类型里 `c = Applicative`，而 `suspending` 是 `c = Monad`？
   <details><summary>参考答案</summary>

   拓扑式必须提前拿到每个非输入键的直接依赖，`deps k = maybe [] dependencies (tasks k)` 调用的 `dependencies :: Task Applicative k v -> [k]` 只对 `Applicative` 任务有定义（用 `Const` 收集 `fetch`），因此 `tasks` 必须是 `Tasks Applicative`。挂起式则是在任务执行过程中通过 `fetch` 递归建依赖，任务可以按取回的值决定下次 `fetch` 谁，这要求 `Monad`；反过来，`Const` 没有 `Monad` 实例，静态分析对 `Monad` 任务做不了。类型上也对不上：需要 `Monad` 的任务不能当作 `Task Applicative` 交给拓扑式。

   </details>
2. `restarting` 里的 `done` 和 `Chain` 各解决什么问题？`Chain` 为空还能正确构建吗？
   <details><summary>参考答案</summary>

   `done :: Set k` 是本次构建中已经有可用值的键集合（输入、成功构建的键、被脏位重建器判定为干净而直接返回旧值的键都算），`fetch` 只对 `done` 中的键返回 `Right`，其余返回 `Left` 以中止任务。`Chain k = [k]` 是上次构建的顺序，持久化在 `(ir, Chain k)` 的第二分量，用来减少中止次数。链为空仍然正确：目标会被补到链尾，第一次尝试失败后依赖被挪到队首、目标挪到队尾，依赖图逐步展开，只是中止次数变多。

   </details>
3. `restarting2` 的 `upToDate` 为什么要先写 `isInput tasks k`？去掉会怎样？
   <details><summary>参考答案</summary>

   输入没有任务也没有构造迹，`isDirtyCT` 在迹里找不到匹配记录会返回 `True`，于是 `fetch` 对输入返回 `Left`，输入被当成脏依赖入队；而队列遇到 `tasks key = Nothing` 的分支会直接 `return ()` 结束整个构建，于是阻塞它的任务永远等不到构建、目标键也不会被更新，构建结果不完整。输入的值本来就在存储里，直接判为最新即可。

   </details>
4. 挂起式里"挂起"具体发生在哪一行？为什么它不是真的 suspend 一个线程？
   <details><summary>参考答案</summary>

   发生在第 189 行 `newValue <- liftRun newTask fetch`：任务执行中调用 `fetch dep`，而 `fetch dep` 若发现 `dep` 未完成，就会递归进入 `dep` 的构建；外层任务就停在这个递归调用里，等 `dep` 建完、`fetch` 返回后才继续。也就是说"悬停的剩余计算"由 Haskell 的调用栈（`State` 单子的绑定链）保存，模型里没有任何线程或续延机制。真实实现才需要阻塞线程或 CPS（论文 §4.3）。

   </details>
5. `busy`、`memo` 与调度器是什么关系？哪个不是调度器组合出来的？
   <details><summary>参考答案</summary>

   `busy` 不是调度器组合出来的，它是手写的 `Build`：自己递归 `fetch`、没有 `done` 集合之类的记忆，所以同一个键可能被重复计算。`memo = suspending perpetualRebuilder` 是调度器组合：复用挂起式调度器，"每个键至多一次"来自 `suspending` 的 `done` 集合，它只把重建器换成永远重算的 `perpetualRebuilder`，因此正确、非最小、但不重复执行。

   </details>

> 上一章：[2. 任务的多态性](02-task-polymorphism.md) ｜ 下一章：[4. 重建器与迹](04-rebuilders-traces.md)
