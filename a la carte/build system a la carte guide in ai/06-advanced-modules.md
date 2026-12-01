# 6. 高级模块：多输出、自追踪、类型化、黑盒任务

> 一句话定位：前四章的模型默认"一个键一个值、任务描述静态、读写都是函数参数"；本章四个模块分别松动其中一个假设，每个都只改动很小的一块，但都指向同一个问题——真实的构建任务比 `Task c k v` 更"不规整"。

**前置**：第 1、2 章（`Task`/`Store` 类型与 `c` 多态），第 5 章（可组合的调度器/重建器格局）。这四个模块都不参与 `Build.System` 的 12 个系统：`Build.Multi`、`Build.SelfTracking*` 是在 `Build.Task` 之上加的一层适配，`Build.Task.Opaque` 则完全独立，连 `Build.Store` 都不 import。

## 6.1 多输出任务：`Build.Multi`

问题：`ghc A.hs` 一次产出 `A.hi` 和 `A.o`。如果给两个输出各写一个任务，要么编译器跑两次，要么两个任务对写同一批文件；如果只给一个"合并键"写任务，每个想单独使用 `A.hi` 的地方都得知道合并键的名字。`Build.Multi` 的做法是把键空间划分成组，给"键组"写一个任务，再把单个键自动投影到它所在的组。

先定义划分。`src/Build/Multi.hs:9-15`：

```haskell
-- | Defines a set partition. For a function to be a valid partition,
--   if @f k == ks@, then:
--
-- * @k \in ks@
--
-- * @forall i \in ks . f i == ks@
type Partition k = k -> [k]
```

两条不变量分别管两件事：**自反** `k ∈ f k`（任何键都在自己那一组里）保证投影时查得到自己；**组内一致** `∀ i ∈ f k. f i = f k`（同组任意成员给出同一个列表，且顺序一致）保证不同成员对"组"的理解完全相同。用 `[k]` 而不是 `Set k` 是有意的：列表顺序决定 `[v]` 里每个值对应哪个键，`select` 靠 `zip (partition k)` 做位置投影。

`multi` 把"单键任务表"补全成"任意键组合任务表"。`src/Build/Multi.hs:17-26`：

```haskell
-- | Given a task description with individual multiple-output keys, compute its
-- "closure" supporting all possible combinations of keys.
multi :: Eq k => Partition k -> Tasks Applicative [k] [v] -> Tasks Applicative [k] [v]
multi partition tasks keys
    | k:_ <- keys, partition k == keys = tasks keys
    | otherwise = Just $ \fetch ->
        sequenceA [ select k <$> fetch (partition k) | k <- keys ]
  where
    select k = fromMaybe (error msg) . lookup k . zip (partition k)
    msg = "Partition invariants violated"
```

注意它的键类型是 `[k]`、值类型是 `[v]`：任务表按"组"组织，`tasks [A.hi, A.o]` 才是真正的多输出任务。逐行看：

- 第一行守卫：`k:_ <- keys` 要求 `keys` 非空，`partition k == keys` 要求它恰好是某个完整划分类——这正是底层任务能直接处理的形状，于是直接把 `tasks keys` 交出去，一次执行产出整组值。
- `otherwise`：`keys` 是若干划分类的子集（甚至空），就为其中每个 `k` 取 `fetch (partition k)`（整组的结果），再用 `select k` 从列表里取出 `k` 对应的那个值；`sequenceA` 把这一串独立的读取组合成一个 applicative 计算。
- `select` 用 `zip (partition k)` 定位下标；只有当 `k ∉ partition k` 时 `lookup` 才会失败，`error "Partition invariants violated"` 就是在报这条不变量被破坏。

**为什么用 `Applicative`。** `fetch (partition k)` 的键在任务执行之前就由 `partition` 和 `keys` 完全决定，不依赖任何取回的值，所以整个依赖集合是静态的：`sequenceA` 只做组合，`dependencies`（`src/Build/Task/Applicative.hs:13-14`）能把所有 `partition` 键一次性抽出来交给 `topological` 排序。如果换成 `Monad`，任务可以按取回的值动态改变要读哪些组，那就无法在调度前建图，`Applicative` 恰好是这个模块需要的全部能力。

**为什么不会把同一任务执行两次。** 同一个划分类的所有成员 `k` 都满足 `partition k = ks`，所以它们 `fetch` 的是同一个键 `ks`——`Store` 里 `ks` 只有一个值，调度器（`topological` 的拓扑序、`suspending` 的 `done` 集合、`restarting2` 的队列）对同一个键也只构建一次。于是 `A.hi` 和 `A.o` 两个请求共享同一次编译器调用，`select` 只是把同一次结果投影到两个输出上；如果反过来让每个输出各自登记一个独立任务，`ghc A.hs` 就会被跑两遍（论文 §8.7 正是用这一点说明为什么需要合并键）。

**与论文 §8.7 的对应。** 论文用的是 typed 版 `data Key a where File :: FilePath -> Key String; Files :: [FilePath] -> Key [String]`，并让 `File "A.hi"` 的任务 `fetch (Files ["A.hi","A.o"])`；那要求每个单键任务自己写对组名和顺序，写错就重复执行。仓库这版把键类型固定成 `[k]`，用 `Partition` 自动完成"单键 → 组"的映射，注释里的 "closure" 就是这个意思。`multi` 不做划分合法性检查，也不关心 `tasks` 是否覆盖所有划分类，这两点都得由调用方保证。

## 6.2 自追踪：`Build.SelfTracking`

问题：构建规则本身也会变。Excel 里改的是 `B1` 的公式而不是输入；Makefile、构建脚本、编译器版本同理。如果"任务"是钉死在代码里的，改动规则就等于换了一个程序。自追踪（self-tracking）的思路很直接：**把任务描述（脚本）也当成一个键**，让值键依赖脚本键，脚本变了就重建。

`src/Build/SelfTracking.hs` 用两个普通 ADT 给键和值打标签。`src/Build/SelfTracking.hs:19-23`：

```haskell
-- | We assume that the fetch passed to a Task is consistent and returns values
-- matching the keys. It is possible to switch to typed tasks to check this
-- assumption at compile time, e.g. see "Build.Task.Typed".
data Key k     = Key k   | KeyTask k
data Value v t = Value v | ValueTask t
```

`Key k` 是"值键"（原来的键），`KeyTask k` 是"脚本键"；`Value v t` 对应两种值：`Value v` 是普通值，`ValueTask t` 是脚本（类型 `t`）。`fetchValue`（`:26-30`）和 `fetchValueTask`（`:33-37`）负责投影，并在标签不对时 `error "Inconsistent fetch"`——这是 untyped 版本的代价，6.3 会用 GADT 消掉它。

Monad 版本。`src/Build/SelfTracking.hs:39-55`，`selfTrackingM` 与 `selfTrackingA`：

```haskell
-- | A model for 'Monad', works beautifully and allows storing the key on disk.
selfTrackingM :: forall k v t. (t -> Task Monad k v) -> Tasks Monad k t -> Tasks Monad (Key k) (Value v t)
selfTrackingM _          _     (KeyTask _) = Nothing -- Task keys are inputs
selfTrackingM taskParser tasks (Key     k) = runTask <$> tasks k
  where
    -- Fetch the task description, parse it, and then run the obtained task
    runTask :: Task Monad k t -> Task Monad (Key k) (Value v t)
    runTask task fetch = do
        task <- task (fetchValueTask fetch)
        Value <$> taskParser task (fetchValue fetch)

-- | The applicative model requires every key to be able to associate with its
-- environment (e.g. a reader somewhere). Does not support cutoff if a key changes.
selfTrackingA :: (t -> Task Applicative k v) -> (k -> t) -> Tasks Applicative (Key k) (Value v t)
selfTrackingA _      _   (KeyTask _) = Nothing -- Task keys are inputs
selfTrackingA parser ask (Key k) = Just $ \fetch ->
    fetch (KeyTask k) *> (Value <$> (parser $ ask k) (fetchValue fetch))
```

`selfTrackingM` 的定义（两条顶层方程 + 一个局部辅助）逐行读：

1. `KeyTask _` 返回 `Nothing`：脚本键是**输入**，它不由构建系统生成，而是从磁盘/编辑器里来（`Nothing` 在 `Tasks` 里就代表输入，见 `src/Build/Task.hs:12-14`）。
2. 对值键 `Key k`，`tasks k :: Task Monad k t` 是"怎么构建脚本"的任务；`runTask` 把它包装成键类型为 `Key k`、值类型为 `Value v t` 的任务。
3. `runTask` 内部：先 `task (fetchValueTask fetch)` 取回脚本（把 `fetch` 投影到 `KeyTask` 上），得到 `t`；再 `taskParser task` 把脚本解析成 `Task Monad k v`，用 `fetchValue fetch`（投影到 `Key`）执行，结果包成 `Value`。注意 `task <- ...` 这里发生了变量遮蔽：右边的 `task` 是脚本构建任务，取回的任务描述叫 `task`，解析出来的是真正的任务。

因为第一步 `fetch (KeyTask k)` 被 `track` 记录成普通依赖（`src/Build/Task/Monad.hs:26-33`），脚本键就进入了验证迹/构造迹：脚本哈希变了，迹对不上，值键就会被重算。这就是自追踪，也是论文 §8.8 里 `sprsh6` 的"`B1` 依赖 `B1-formula`"；论文里脚本本身就是输入，所以 M 版只需要把脚本 fetch 进来再解析，"works beautifully"。

Applicative 版本多了个 `ask :: k -> t` 参数，并伪造一条依赖：`fetch (KeyTask k) *>` 丢掉取回的值，真正解析用的是 `parser (ask k)`。原因是 applicative 任务无法在执行中根据值动态发现依赖：`dependencies` 只收集 `fetch` 出现的位置，而"用哪个任务"取决于解析结果，这在 `Applicative` 层拿不到。于是只能让调用方从环境（reader、全局表、文件系统缓存）里把当前脚本 `t` 直接递给 `parser`，同时仍 `fetch (KeyTask k)` 一次，把脚本键写进迹里，好让脚本变化时触发重建。

注释 `:50-51` 的 "Does not support cutoff if a key changes" 很简短，我理解为：当脚本键变化时，任务不是"同一个任务重跑"，而是用 `ask k` 现场重新构造出来的新任务，它的依赖集合可能与旧迹完全不同；构建系统只能靠那条伪造依赖发现"脚本变了"，却没有关于新任务结构的旧迹可验证，因此**在脚本变化这条路径上**不能像普通依赖那样做"值没变就截断传播"的优化——它必须先跑新任务才知道结果。注释里没有展开，我也没在论文里找到对应段落，这里按代码意图解读。

## 6.3 类型化的自追踪：`Build.SelfTracking.Typed`

6.2 的 `Value v t` 是个"联合类型"：同一个值是普通值还是脚本要到运行时才判断，标签错了就 `error`。类型化版本把"这个键对应哪种值"编码进类型索引：`Key k v s a` 的最后一个参数 `a` 就是这个键值的类型。

`src/Build/SelfTracking/Typed.hs:15-19`，`Key` 是 GADT：

```haskell
-- | The type variable @s@ stands for "scripts" written in some task description
-- language.
data Key k v s a where
    Script :: k -> Key k v s s -- Keys for build scripts
    Value  :: k -> Key k v s v -- Keys for all other values
```

`Script k` 的索引是 `s`（脚本类型），`Value k` 的索引是 `v`（值类型）。配合 `Fetch k f = forall v. k v -> f v`（`:9`）和 `newtype TaskT c k v = TaskT { runT :: forall f. c f => Fetch k f -> f v }`（`:11`）、`type TasksT c k = forall v. k v -> Maybe (TaskT c k v)`（`:13`），任务表就是"键决定值的类型"的依赖类型表：拿到 `Key k v s a`，就知道对应任务是产 `a` 的。

`src/Build/SelfTracking/Typed.hs:21-33`，`selfTracking`：

```haskell
selfTracking :: forall k v s. (s -> Task Monad k v) -> Tasks Monad k s -> TasksT Monad (Key k v s)
selfTracking parse tasks key = case key of
    Script k -> getScript <$> tasks k
    Value  k -> runScript <$> tasks k
  where
    -- Get the task for building the script
    getScript :: Task Monad k s -> TaskT Monad (Key k v s) s
    getScript task = TaskT $ \fetch -> task (fetch . Script)
    -- Build the script, parse it, and then run the obtained task
    runScript :: Task Monad k s -> TaskT Monad (Key k v s) v
    runScript task = TaskT $ \fetch -> do
        script <- task (fetch . Script)
        parse script (fetch . Value)
```

对照 6.2 看差异：

- 两个分支都从 `tasks k :: Maybe (Task Monad k s)` 拿"构建脚本的任务"，因为普通键和脚本键共用同一张脚本来源表；区别在于返回值类型：`getScript` 的 `TaskT` 值是 `s`，正好与 `Script` 的索引一致；`runScript` 的值是 `v`，与 `Value` 的索引一致。
- GADT 的 case 会**细化类型**：匹配到 `Script k` 时，`key :: Key k v s a` 中的 `a` 被细化为 `s`；匹配到 `Value k` 时被细化为 `v`。所以 `getScript`/`runScript` 的返回类型能直接对上 `TaskT` 的最后参数，不需要 `Value` 包装。
- 取依赖的投影也由 GADT 保证类型：`fetch . Script :: k -> f s`（`Script k :: Key k v s s`），`fetch . Value :: k -> f v`。`fetchValue`/`fetchValueTask` 里那两个 `error "Inconsistent fetch"` 在这里不会出现，因为编译期就不存在"把脚本当值取"这种写法。
- `parse :: s -> Task Monad k v` 的输入类型 `s` 与 `Script` 分支的值类型是同一个类型变量，所以"脚本解析出的任务"和"值键的期望类型"必然匹配——这正是 6.2 开头注释里说的 `Build.Task.Typed` 要解决的问题在自追踪场景下的特化。

代价是 `TasksT` 是 rank-2 类型（`forall v. k v -> ...`），需要 `ImpredicativeTypes`，而且每个任务都要包一层 `TaskT`；读者如果只关心思路，记住"把值类型作为键的索引"即可。

## 6.4 黑盒任务：`Build.Task.Opaque`

这是仓库里唯一的"独立实验"模块：`src/Build/Task/Opaque.hs` 不 import `Build.Task` 或 `Build.Store`，自己重新定义了 `Task`、`Key`、`Store`。它研究的是一个更极端的问题：**如果任务完全是黑盒——调度器既不知道它读什么、也不知道它写什么，只能靠执行它来观察——还能不能保证构建正确？** 答案是可以，代价是"盲目执行 + 发现读错就重启"。

键有三种，值是 GADT 索引的。`src/Build/Task/Opaque.hs:22-25`：

```haskell
data Key a where
    File :: FilePath -> Key String     -- ^ File contents.
    Env  :: Variable -> Key String     -- ^ Environment variable.
    Dir  :: FilePath -> Key [FilePath] -- ^ Directory contents.
```

`File`/`Env` 的值是 `String`，`Dir` 的值是文件列表；类型索引保证 `get (File f) :: String`、`get (Dir d) :: [FilePath]`，不会把目录内容当文件内容读。`Dir` 是"魔法"键：它的值不独立存在，而是由 `File` 的写操作派生的（注释 `:20-21`），这一点后面会看到为什么关键。

读写接口是一对 rank-2 回调。`src/Build/Task/Opaque.hs:27-35`：

```haskell
-- | Read a key's value in a computation context @f@.
type Get k f = forall a. k a -> f a

-- | Write a key's value in a computation context @f@. Note: the type can be
-- changed to @forall a. k a -> f a -> f a@ to allow for static analysis of
-- applicative and selective build tasks, since we cannot have @a@ in a static
-- context @f@, e.g. in @Const@. See more details in Section 5.3 of this paper:
-- https://www.staff.ncl.ac.uk/andrey.mokhov/selective-functors.pdf.
type Put k f = forall a. k a -> a -> f ()
```

`Put` 只返回 `()` 而不是 `a`，注释解释了原因：把类型改成 `k a -> f a -> f a` 就能支持 applicative / selective 任务的静态分析——在 `Const` 这类只累积、不透出值的上下文里，裸的 `a` 无法被观察和传递，只有把值抬成 `f a` 才能让静态分析看到"写入了什么"。当前签名是黑盒实现下的简化。任务本身则是"给定读写回调的 monadic 计算"。`src/Build/Task/Opaque.hs:37-39`：

```haskell
-- | A build task is a stateful computation in a monadic context @f@ that is
-- given two callbacks: for reading and writing values to a key/value store.
type Task k a = forall f. Monad f => Get k f -> Put k f -> f a
```

和 `Build.Task` 的 `Task c k v = forall f. c f => (k -> f v) -> f v` 相比，最大的区别是任务可以**读多个键、写多个键**，值不必是单返回值，而且读写都通过回调，调度器可以在回调里插日志、更新存储，不需要任务自己配合。`NamedTask`（`:44-45`）给每个任务一个名字（比如脚本路径），`Tasks k = [NamedTask k]`（`:48`），`BlackBoxes = Tasks Key`（`:55`）。

四个示例任务说明了黑盒任务能表达什么。`src/Build/Task/Opaque.hs:57-80`：

```haskell
-- | An example collection of black boxes.
tasks :: BlackBoxes
tasks = [NamedTask "release" release, NamedTask "build" build]
-- Placing "release" after "build" avoids restarting the "release" task:
-- [NamedTask "build" build, NamedTask "release" release]

-- | A typical build script that compiles a couple of C files, possibly
-- depending on some header files, and then links the resulting objects into an
-- executable.
build :: BlackBox
build get put = do
    compile "src/a.c" "obj/a.o" get put
    compile "src/b.c" "obj/b.o" get put
    link "obj" "out/exe" get put

-- | A script for packaging the contents of the directory @out@ in an archive.
-- Note that if called prematurely, it will miss some of the release files and
-- will /succeed/, yielding an incomplete archive. The task will therefore need
-- to be rerun whenever the key @Dir "out"@ is updated.
release :: BlackBox
release get put = do
    files   <- map ("out/" ++) <$> get (Dir "out")
    archive <- concat <$> mapM (get . File) files
    put (File "release.tar") archive
```

- `build`（`:66-70`）把"编译 a.c、编译 b.c、链接"三步包成一个任务，名字叫 `"build"`；黑盒模型不要求"一个任务一个输出"，一个任务内部可以任意读、任意写。
- `compile`（`:84-92`）展示**条件依赖**：只有源码里含 `#include <lib.h>` 时才去读 `Env "LIBDIR"` 和 `lib.h`。这种依赖只有执行过才知道，applicative 任务无法表达；注释 `:82` 还指出它其实不需要 `Monad`，selective 接口就够。
- `link`（`:97-101`）展示**数据相关的依赖数量**：先读 `Dir "obj"`，再按目录内容逐个读 `.o` 文件，读几个取决于目录里有几个文件。它如果过早执行会**失败**（未定义符号），这是显式错误。
- `release`（`:76-80`）是本节的重点：它读 `Dir "out"` 和目录里每个文件，打包成 `release.tar`。如果它在 `build` 写完 `out/exe` 之前执行，它会读到旧的目录列表，于是**安静地产出一个不完整的归档并"成功"返回**（注释 `:72-75`）。没有异常可抓，黑盒系统必须自己发现"它读到的目录已经过期"，否则错误结果会被当成正确结果缓存下来。

`execute` 负责记录一次任务执行时的读写序列。`src/Build/Task/Opaque.hs:165-176`：

```haskell
execute :: forall m k. Monad m => Get k m -> Put k m -> Task k () -> m (Log k)
execute get put task = execWriterT $ task loggingGet loggingPut
  where
    loggingGet :: k a -> WriterT (Log k) m a
    loggingGet k = do
        a <- lift $ get k
        tell [GetEntry k a]
        return a
    loggingPut :: k a -> a -> WriterT (Log k) m ()
    loggingPut k a = do
        lift $ put k a
        tell [PutEntry k a]
```

`LogEntry`（`:105-107`）要么是 `GetEntry k a` 要么是 `PutEntry k a`；`Log k = [LogEntry k]`（`:110`）。`execute` 把底层 `get`/`put` 用 `WriterT` 包起来：`loggingGet` 先 `lift $ get k` 拿到值，再 `tell` 一条 `GetEntry`；`loggingPut` 先 `lift $ put k a` 落盘，再记录写入。这样得到的日志就是"这次执行读了哪些键的哪些值、写了哪些键的哪些值"，它是后面重启判断的唯一依据。

调度器 `blindBuild`（`:222-277`）的结构：状态是 `((Store, Graph), queue)`，`Graph = TaskName -> Maybe (Log Key)` 是上次执行留下的依赖日志；`build` 每次从队列取一个任务、执行、把新日志写回 `Graph`（`:230-238`）；`get` 直接读 store（`:241-245`）；关键的 `put` 做三件事，`src/Build/Task/Opaque.hs:247-271`：

```haskell
    -- Update the value, and restart any tasks which depended on it but have
    -- been executed too early.
    put :: Key a -> a -> State ((Store, Graph), BlackBoxes) ()
    put k a = do
        -- Update the store
        trace ("Put (" ++ showKey k ++ ", " ++ showValue k a ++ ")") $
            modify $ \((s, g), bs) -> ((putValue k a s, g), bs)
        -- Restart any tasks which depended on this key
        graph <- gets (snd . fst)
        queue <- gets snd
        forM_ tasks $ \task@(NamedTask id _) -> case graph id of
            Nothing  -> return ()
            Just log -> when (hasWrongGet log k a && id `notInQueue` queue) $
                trace ("Restart " ++ id) $
                    modify $ \((s, g), bs) -> ((s, g), bs ++ [task])
        -- Make sure to update the corresponding directory key if a new file has
        -- been created
        case k of
            File path -> do
                let dir  = takeDirectory path
                    file = takeFileName path
                store <- gets (fst . fst)
                let files = getValue store (Dir dir)
                when (file `notElem` files) $ put (Dir dir) (files ++ [file])
            _ -> return ()
```

1. 更新 store 里 `k` 的值；
2. 扫一遍任务表，对每个已有日志的任务用 `hasWrongGet log k a`（`:113-129`）判断它是否曾读到过 `k` 的**不同**值：日志里有 `GetEntry k b` 且 `a /= b`，就说明这个任务执行得太早、读到旧值，把它重新入队（已经在队列里就不重复加，见 `notInQueue` `:274-277`）；
3. 如果写的是文件，就顺手更新它所在目录的 `Dir` 键（新文件名不在目录列表里就追加）。这一步会递归调用 `put`，所以目录更新本身也会触发第 2 步的重启检查。

第 3 步的"魔法"是 `release` 能被救回来的唯一原因：`build` 写 `out/exe` 时，如果只更新 `File "out/exe"` 而不更新 `Dir "out"`，那么 `release` 日志里的 `GetEntry (Dir "out") ["README"]` 与任何后续写入都对不上（`hasWrongGet` 只按被写的键查日志），`release` 永远不会重启，不完整归档就被当成最终结果。更新 `Dir "out"` 之后，写入值 `["README","exe"]` 与 `release` 曾读到的 `["README"]` 不等，`hasWrongGet` 命中，`release` 重启并读到完整目录。模块注释 `:279-332` 的示例输出印证了这一点：`release` 先跑、`build` 后跑，`build` 写出 `exe` 后打印 `Restart release`，再执行一次 `release` 才得到完整归档；而 `:60-61` 的注释说把 `release` 放在 `build` 后面就能避免这次重启——正确性不依赖顺序，只影响重复执行次数。

正确性论证：任何任务如果在本该读到新值之前读了旧值，它的日志里必然有对应的 `GetEntry`，写入新值时就会被 `hasWrongGet` 找出来并重启；重启后它重新读，得到新值。这个论证有两个前提：(a) 任务的日志必须如实记录**全部**读操作——`release` 的例子说明，如果一个依赖（目录内容）没有被建模成键，读取就无法被发现；(b) 重启过程必须终止——如果任务互相写、循环触发重启，`blindBuild` 没有终止保证，这一点代码没有处理。所以"盲目执行 + 重启"能工作，但依赖信息的完整性（尤其是 `Dir` 这种派生键）是它的命门；`release` 过早执行仍"静默成功"正是提醒：**黑盒任务的错误可能是无声的，调度器不能靠任务自己报错来发现**。

`getIO`/`putIO`（`src/Build/Task/Opaque.hs:363-373`）是给 GHCi 手动实验用的 `Get`/`Put` 实现：从 stdin 逐键读值、把写入打印出来。配合 `execute getIO putIO build` 就能看到文件 `:131-159` 里那段交互式日志，不需要真的文件系统。

## 本章小结

- `Build.Multi` 用 `Partition k = k -> [k]` 把键分组成等价类，`multi` 为"键组"补全任务；`Applicative` 让依赖在调度前静态可知，共享同一个组键又保证多输出任务只执行一次（论文 §8.7，GHC 的 `.hi`/`.o`）。
- `Build.SelfTracking` 把脚本当成键：`KeyTask k` 是输入，值键依赖它，脚本变了就重建；`selfTrackingM` 直接 fetch 脚本再解析，`selfTrackingA` 因为 applicative 无法动态发现依赖，改用 `ask` 环境 + 伪造 `fetch (KeyTask k)`。
- `Build.SelfTracking.Typed` 用 GADT `Key k v s a` 把"脚本类型 `s` / 值类型 `v`"编码进键的索引，消掉 untyped 版的 `Value` 包装和运行时 `error "Inconsistent fetch"`。
- `Build.Task.Opaque` 是独立的黑盒实验：任务 `Get k f -> Put k f -> f a` 可任意读多键写多键；`blindBuild` 盲目执行，写入时用 `hasWrongGet` 检查哪些任务读过旧值并重启；`Dir` 键的派生更新是让 `release` 这类"静默成功"任务也能被纠正的关键。
- 四个模块都不出现在 `Build.System` 的 12 个系统里，但都用第 1、2 章的 `Task`/`Store` 语言写成——它们是这套抽象"能往上长"的证据。

## 自测

1. `multi` 为什么必须用 `Applicative`，而不能换成 `Monad`？`sequenceA` 在这里起什么作用？
   <details><summary>参考答案</summary>`multi` 对 `keys` 中每个 `k` 都 `fetch (partition k)`，要读哪些组完全由静态的 `Partition` 决定，不依赖任何取回的值；`Applicative` 恰好够用，而且 `dependencies` 能在执行前用 `Const` 抽出全部组键交给 `topological` 建图。`Monad` 会让依赖在任务执行中动态变化，拓扑调度器就无法预先排序（而且这个模块也不需要这种能力）。`sequenceA` 把一组独立的 `select k <$> fetch (partition k)` 合成一个 applicative 计算，产出 `[v]`。</details>
2. `Partition` 的两条不变量各保证什么？破坏第一条会怎样？
   <details><summary>参考答案</summary>自反 `k ∈ f k` 保证 `select k` 能在 `f k` 里找到 `k`；组内一致 `f i == f k` 保证同组所有成员看到同一个列表、同一顺序，从而投影结果一致、共享同一个组键。破坏第一条时 `select` 的 `lookup` 失败，触发 `error "Partition invariants violated"`；破坏第二条会导致不同成员 fetch 不同的组键，任务被重复执行或结果错位。</details>
3. untyped `selfTrackingM` 里的 `Value` 包装和 `error "Inconsistent fetch"` 在 6.3 的 typed 版本里为什么消失了？
   <details><summary>参考答案</summary>untyped 版用 `data Value v t = Value v | ValueTask t` 在同一个值类型里混装两种东西，取出来只能运行时判断标签，错了就 `error`。typed 版把"这个键是什么值类型"编码成 `Key k v s a` 的索引 `a`：`Script k` 的索引是 `s`、`Value k` 的索引是 `v`，GADT case 会细化 `a`，`fetch . Script`/`fetch . Value` 的类型由构造子直接决定，因此不需要包装也不需要运行时检查。</details>
4. `selfTrackingA` 为什么要伪造一条 `fetch (KeyTask k) *>` 依赖？注释里 "Does not support cutoff if a key changes" 大致是什么意思？
   <details><summary>参考答案</summary>applicative 任务无法在执行中动态发现依赖（"用哪个任务"取决于解析结果，而这不在 `Applicative` 层可得），所以只能由调用方通过 `ask :: k -> t` 给出当前脚本、静态构造任务；但脚本键本身仍必须进入迹，否则脚本变了构建系统不知道。`fetch (KeyTask k) *>` 就是只建立依赖、丢弃取回值的那条伪造边。注释的意思（按代码意图解读）是：脚本变化时任务是用 `ask` 现场重建的，与旧迹的依赖结构可能完全不同，因此不能像普通依赖那样做"值没变就截断传播"的优化，必须先运行新任务才知道结果。这一点论文没有展开，注释也很短，读的时候以代码为准。</details>
5. `release` 过早执行为什么比 `link` 过早执行更危险？`blindBuild` 靠什么补救？
   <details><summary>参考答案</summary>`link` 过早执行会因为符号未定义而**失败**，调度器能观察到失败并重试；`release` 读到旧的目录列表时会安静地产出不完整归档并成功返回，错误结果看起来完全合法。`blindBuild` 靠"写入时检查"补救：它记录每个任务上次执行读过的键和值（`Log`），任何写入 `k = a` 时用 `hasWrongGet` 找出日志里读过 `k` 的旧值 `b ≠ a` 的任务并重新入队；对 `release` 来说，还需要 `Dir "out"` 这个派生键在 `build` 写新文件时被更新，否则它的旧读取根本无法被发现。</details>
6. `Dir` 键的"魔法"更新如果不做，会发生什么？为什么这一步必须递归地走 `put`？
   <details><summary>参考答案</summary>不做的话，`build` 写 `out/exe` 只更新 `File "out/exe"`，`release` 日志里读的是 `Dir "out" = ["README"]`，而 `hasWrongGet` 只对**被写入的键**检查日志，所以它不会发现 `release` 读过目录，`release` 不重启，错误归档被保留。必须走 `put (Dir dir)`（而不是直接改 store），是因为这样目录更新也会经过同一套"写入 → 扫描日志 → 重启读过旧目录的任务"逻辑，`release` 才会被正确地重新入队。</details>

> 上一章：[5. 设计空间](05-design-space.md) ｜ 下一章：[7. 动手实验](07-hands-on.md)
