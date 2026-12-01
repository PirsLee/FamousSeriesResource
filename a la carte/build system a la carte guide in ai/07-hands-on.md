# 7. 动手实验：把 12 个构建系统跑起来

> 一句话定位：本章不读新代码，只做实验——用真实输出验证前四章的说法：谁被重算了、早截断长什么样、构造迹凭什么能当云端缓存、Excel 的计算链是怎么长出来的。

**前置**：第 3、4 章（调度器与重建器）。本章的所有输出都来自本机实际运行（GHC 9.10.3 + cabal 3.16.1.0，仓库 1.1）。

## 7.1 把项目跑起来

官方声明测试过的编译器是 GHC 9.2.8–9.8.2。最省事的方式是用仓库自带的 `stack.yaml`（解析器 `nightly-2024-03-01`，即 GHC 9.8.1）：

```bash
cd repo
stack test
```

如果本机只有更新版本的 GHC（比如 9.10），`build.cabal` 里 `containers < 0.7` 之类的上界会挡住构建，可以用 `cabal.project` 放宽，然后跑测试：

```bash
cd repo
cat > cabal.project <<'EOF'
packages: .
allow-newer: build:containers, build:mtl, build:transformers, build:base
EOF
cabal build
cabal test
```

若链接阶段报 `cannot find -lgmp`，说明缺 GMP 开发包（装 `libgmp-dev` 即可）；不装的话可以临时把运行库放进 `LIBRARY_PATH`：

```bash
mkdir -p .syslib
ln -sf /lib/x86_64-linux-gnu/libgmp.so.10 .syslib/libgmp.so
LIBRARY_PATH=$PWD/.syslib cabal build
```

如果 `cabal update`/`cabal build` 报 `repoContextWithSecureRepo: unknown repo`，是 cabal 3.16 默认配置里 hackage 仓库地址写成 `http://` 导致的；把 `~/.cabal/config` 里 `repository hackage.haskell.org` 下的 `url:` 改成 `https://hackage.haskell.org/`，再 `cabal update` 即可。

`cabal test` 的**实际输出**（原样）：

```text
Test suite test: RUNNING...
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
Test suite test: PASS
```

这张表就是第 5 章的全部结论：12 个系统跑同一张电子表格（`test/Main.hs:94-107`），除了故意写错的 `dumb`，其余都通过 `correctBuild`；而"通过"只说明正确，不说明最小——`busy`/`memo` 的重算次数是测试看不见的。

## 7.2 配套实验程序

本章的实验都放在 `demo/Tour.hs`（跟本书放在一起，不用改仓库）。它用 `Debug.Trace.trace` 在**任务体内部**打日志：只有任务真的被执行，日志才会出现。运行方式：

```bash
cd repo
cabal exec -- ghc -package build -XConstraintKinds -XImpredicativeTypes \
    ../build-guide/demo/Tour.hs -o ../build-guide/demo/tour
../build-guide/demo/tour > out.txt 2> trace.txt
```

程序的正常输出走 stdout（`out.txt`），`[run …]` 日志走 stderr（`trace.txt`）。分开收集，才能把"结果"和"执行过程"对上。

`out.txt` 的全部内容（真实输出）：

```text
== 1. busy：一个 5 行的完整构建系统 ==
c = 6
correctBuild = True

== 2. shake：第一次构建、改一个输入、再构建 ==
第一次：c = 6
改了 a2 之后：
第二次：c = 42
什么都没改，再构建一次（应当没有任何 [run]）：
第三次：c = 42

== 3a. shake（验证迹）：把输入 6 改成 40 ==
第一次构建后 key 9 = 1
改输入后 key 9 = 1
什么都没改，再构建（应当没有 [run]）：

== 3b. nix（深层构造迹）：同样的改动 ==
第一次构建后 key 9 = 1
改输入后 key 9 = 1

== 4. cloudShake：构造迹充当云端缓存 ==
第一次构建：b = 3
从缓存构造：b = 3

== 5. dumb：为什么它是错的 ==
dumb 之后 b = 0
dumb 之后 c = 0
correctBuild = False

== 6. excel：计算链 ==
第一次构建后的链：["a1","a2","b","c"]
第二次构建后的链：["a1","a2","b","c"]

== 7. 迹的内部表示 ==
shake 的 VT（验证迹）：
VT [Trace {key = "c", depends = [("b",Hash 3)], result = Hash 6},Trace {key = "b", depends = [("a1",Hash 1),("a2",Hash 2)], result = Hash 3}]
cloudShake 的 CT（构造迹，注意 result 字段是值而不是哈希）：
CT [Trace {key = "b", depends = [("a1",Hash 1),("a2",Hash 2)], result = 3}]
```

下面逐个实验解释。

## 7.3 实验一：谁被重算了

任务图：`b = a1 + a2`，`c = 2 * b`，`a1`、`a2` 是输入。用 `shake` 构建 `c`。

`trace.txt` 中 demo 2 的部分：

```text
--- demo 2 ---
  [run c]
  [run b]
  [run b]
  [run c]
```

第一行 `[run c]` 是挂起式调度器的正常现象：`fetch c` 进入 `c` 的任务，任务立刻去 `fetch b`，于是 `b` 先被执行完（`[run b]`），才回到 `c` 完成（第二个 `[run c]`）。日志顺序不是"先 b 后 c"的调度顺序，而是**进入任务的顺序**——`c` 先进入、中途等 `b`。这正是第 3 章说的"挂起"在实现上的样子。

改 `a2` 后第二次构建只有 `[run b]`、`[run c]`：`b` 的验证迹不匹配（`a2` 的哈希变了），必须重建；`c` 的迹记录的是 `b` 的哈希，`b` 的新值与旧值不同（3 → 21），所以 `c` 也必须重建。

第三次构建没有任何 `[run]`：两个键的迹都匹配，全部跳过。这就是最小性在起作用——注意"跳过"发生在**重建器**里，调度器仍然遍历到了每个键。

## 7.4 实验二：早截断

`collatz` 链：key 1 是输入，key n 由 key n-1 算出；`6 → 3 → 10 → 5 → 16 → 8 → 4 → 2 → 1`。构建目标 key 9。

把输入从 6 改成 40，新链是 `40 → 20 → 10 → 5 → …`，从 `10` 开始与旧链重合。

demo 3a（`shake`，验证迹）的 `trace.txt`：

```text
  [run 9]
  [run 8]
  ...
  [run 2]
  [run 2]
  [run 3]
```

第一段 9→2 是首次构建（`9` 先进入、递归到底，所以打印顺序是 9 到 2）。改输入后的第二段只有 `[run 2]` 和 `[run 3]`：key 2 从 3 变成 20、key 3 从 10 变成 10（没变！），于是 key 4 的迹里记录的"key 3 的哈希"仍然匹配——**重算在 key 3 处被截断**，key 4–9 全部跳过。省下的不是 key 2、3 的计算，而是从 key 4 开始的整条下游链。

demo 3b 用 `nix`（深层构造迹）做同样的实验，`trace.txt` 里改输入后**也只有 `[run 2]`、`[run 3]`**。按论文 §5.4，深层构造迹只看叶子输入，应该发现输入变了、整条链重算、没有早截断。实测没有这样——原因见第 4 章：仓库 1.1 的 `recordDCT`（`src/Build/Trace.hs:104-109`）把当前键的结果哈希当成了依赖的值哈希传给 `deepDependencies`，导致深层依赖没有被摊平，`DCT` 实际记录的是直接依赖，行为退化成 `CT`。这里是"读代码 + 跑实验"能发现实现与论文不一致的一个现成例子。

## 7.5 实验三：构造迹就是云端缓存

`cloudShake` 用构造迹（`CT`）。第一次构建 `b = a1 + a2` 后，`getInfo` 里存着 `b` 的完整值（不只是哈希）。把这份 `CT` 带到一台"新机器"上——值是未知的（用 `-1` 占位），只有输入 `a1 = 1`、`a2 = 2`：

```haskell
let fresh = initialise cloud $ \k -> case k of
        "a1" -> 1
        "a2" -> 2
        _    -> -1
let r2 = cloudShake tasks4 "b" fresh
```

结果是 `b = 3`，且 `trace.txt` 里**没有 `[run b]`**：`constructCT` 用输入哈希匹配上了历史迹，直接返回缓存的结果值，任务根本没有执行（`src/Build/Rebuilder.hs:112-113`：候选非空且当前值不在候选里，就取一个候选值）。这就是"云端构建"的全部魔法——判定与取结果都只依赖"键 + 依赖哈希"。验证迹（`VT`）做不到这一点：它只存哈希，值丢了只能重算。

顺带一个类型上的观察：这段代码把 `shake` 换成 `cloudShake` 是编译不过的，因为存储信息的类型分别是 `VT k v` 和 `CT k v`——**"构建系统记住了什么"写在类型里**，不可能"不小心"把 `VT` 当缓存用。

## 7.6 实验四：dumb 错在哪

初始存储里 `a1 = 1`、`a2 = 2`，但派生值 `b`、`c` 都是默认的 0。`dumb` 只执行目标键的任务：

```text
dumb 之后 b = 0
dumb 之后 c = 0
correctBuild = False
```

`c` 的任务是 `2 * b`，它从存储里读到 `b = 0`，于是 `c = 0`。而 `b` 的任务本应算出 `3`——`correctBuild` 重算 `b` 时发现 `0 ≠ 3`，返回 `False`。`dumb` 的调度器 `independent`（`src/Build/Scheduler.hs:210-219`）根本不处理依赖，所以只有当"所有依赖恰好都已是最新"时它才对。

## 7.7 实验五：Excel 的计算链

`excel` 的持久信息是 `(k -> Bool, Chain k)`。第一次构建从空链开始，输出：

```text
第一次构建后的链：["a1","a2","b","c"]
第二次构建后的链：["a1","a2","b","c"]
```

链的形成过程就是 `restarting` 的中止-重排（`src/Build/Scheduler.hs:104-121`）：先试 `c`，`c` 要 `b` 而 `b` 不在"已完成"集合里，于是 `c` 被中止、`b` 被提到前面；试 `b` 时又要 `a1`、`a2`，同理被提前。最后得到的线性顺序满足所有动态依赖。

注意 demo 6 的 `trace.txt` 里 `[run c]`、`[run b]` 出现了多对——`restarting` 会反复尝试同一个任务，每次尝试都会把任务头部的 `trace` 打出来（虽然大部分尝试在拿到第一个依赖时就被中止了）。这正是论文说"重启式调度器非最小"的直观表现：它可能对同一个键做多次部分尝试。

## 7.8 实验六：直接看持久信息

```text
VT [Trace {key = "c", depends = [("b",Hash 3)], result = Hash 6},
    Trace {key = "b", depends = [("a1",Hash 1),("a2",Hash 2)], result = Hash 3}]

CT [Trace {key = "b", depends = [("a1",Hash 1),("a2",Hash 2)], result = 3}]
```

`Trace` 的三个字段（`src/Build/Trace.hs:29-33`）一目了然：`key` 是被构建的键，`depends` 是这次执行实际读过的依赖及其哈希，`result` 在 `VT` 里是**结果的哈希**（`Hash 6`），在 `CT` 里是**结果本身**（`3`）。`CT` 之所以能重建值，秘密就在 `result` 的类型参数从 `Hash v` 变成了 `v`。

## 7.9 一个最小 GHCi 会话

不想写文件的话，`cabal repl` 里几步就能复现实验一：

```text
$ cabal repl lib:build
ghci> :set -XImpredicativeTypes -XConstraintKinds
ghci> :m + Build Build.Store Build.System Build.Task Build.Trace
ghci> import Debug.Trace (trace)
ghci> :{
ghci| t :: Tasks Monad String Int
ghci| t "b" = Just $ \fetch -> trace "  [run b]" $ (+) <$> fetch "a1" <*> fetch "a2"
ghci| t _   = Nothing
ghci| :}
ghci> let s0 = initialise (mempty :: VT String Int) (\k -> case k of "a1" -> 1; "a2" -> 2; _ -> 0)
ghci> let r1 = shake t "b" s0
ghci> getValue "b" r1
  [run b]
3
ghci> getInfo r1
VT [Trace {key = "b", depends = [("a1",Hash 1),("a2",Hash 2)], result = Hash 3}]
ghci> let r2 = shake t "b" (putValue "a2" 20 r1)
ghci> getValue "b" r2
  [run b]
21
```

两个容易忘的扩展：`ImpredicativeTypes`（`Task` 是 type synonym，`Maybe` 里装着 `forall`）和 `ConstraintKinds`（`Tasks Monad` 把约束当类型参数用）。`getInfo` 能直接打印，是因为 `VT`/`CT` 都 `deriving Show`。

## 7.10 值得动手改的六个实验

1. **把 `shake` 换成 `perpetualRebuilder`**：`shake = suspending vtRebuilder`，改成 `suspending perpetualRebuilder` 后存储信息类型得从 `VT k v` 换成 `()`，于是"每次都重算"，`trace` 里每次构建都有全部 `[run]`——复现"最小性来自重建器而不是调度器"。
2. **给 `topological` 配 `dirtyBitRebuilder`**：写一下类型就会发现编译不过——`topological :: Scheduler Applicative i i k v` 要求 `Rebuilder Applicative`，而 `dirtyBitRebuilder :: Rebuilder Monad (k -> Bool) k v`。**类型系统在这里替你挡住了一个语义上错误的组合**。
3. **把 `verifyVT` 改成恒返回 `True`**：所有键都"已验证"，`shake` 会直接复用旧值，`correctBuild` 立刻变 `False`（改输入后）。这演示了"跳过"必须由迹支撑。
4. **在 `recordVT`/`verifyVT` 里加 `trace`**：观察验证顺序——`verifyVT` 会先对依赖调用 `fetchHash`，而 `fetchHash` 在挂起式调度器里会触发依赖的构建，所以"验证"和"构建"在执行中交织（论文 §5.2 末尾专门讨论过这一点）。
5. **把 `constructCT` 的哈希比较去掉**：`cloudShake` 会拿任意一条历史迹的候选值当结果，改输入后得到错误值——云端缓存正确性的前提就是"键 + 依赖哈希"完整决定结果。
6. **用 `memo` 跑 Fibonacci**：目标别超过 `f[30]`，`busy` 会指数级重复计算，`memo` 只算一次；两者都"正确"，差别全在 `trace` 的数量上。

## 本章小结

- `stack test`/`cabal test` 的输出就是第 5 章的结论：12 个系统正确性一致，`dumb` 预期失败；正确性与最小性是两回事。
- 用任务内的 `trace` 可以把"谁被重算了"变成可观察的事实：挂起式的日志顺序是进入顺序，不是调度顺序；跳过发生在重建器里。
- 早截断在 `VT` 上清晰可见（Collatz 链只重跑 key 2、3）；`nix` 的实测反而也截断了，原因是仓库 1.1 的 `DCT` 实现把直接依赖当成深层输入，退化成 `CT`。
- `CT` 存值，所以能做云端缓存（新机器上零任务执行拿到结果）；`VT` 只存哈希，做不到。这个区别写在存储信息的类型里，换系统时编译期就会报错。
- Excel 的计算链是重启式调度器的副产品；重启意味着同一任务可能被多次尝试，非最小但实现简单。

## 自测

1. demo 2 第一次构建的日志为什么是 `[run c]` 在 `[run b]` 之前？如果把 `shake` 换成 `topological`（假设任务改成 `Applicative`），日志顺序会变成什么？
   <details><summary>参考答案</summary>挂起式调度器从目标 `c` 开始，`c` 的任务执行到 `fetch b` 时递归进入 `b` 的构建，等 `b` 完成才继续 `c`，所以先打印"进入 c"再打印"进入 b"。换成拓扑式后，调度器先求依赖图并按拓扑序执行，`b` 会先于 `c` 被处理，日志顺序变成 `[run b]`、`[run c]`。</details>

2. 实验三里，为什么"新机器"用 `-1` 当派生值的占位？如果占位值恰好等于缓存值会发生什么？
   <details><summary>参考答案</summary>`ctRebuilder` 先比较当前值与候选值：`value `elem` cachedValues` 成立就直接返回当前值（验证通过）。用 `-1` 是为了让当前值不在候选列表里，从而走到"取一个候选值"的分支，证明结果是从缓存构造的。如果占位值恰好等于缓存值，程序会走"验证通过"分支——结果一样，但证明不了缓存被使用。</details>

3. 为什么把 `shake` 换成 `cloudShake` 会编译不过？这说明了这个框架的什么设计取向？
   <details><summary>参考答案</summary>`shake :: Build Monad (VT k v) k v`，`cloudShake :: Build Monad (CT k v) k v`，两者要求 `Store` 的构建信息类型不同（`VT` vs `CT`），而构建系统的类型把信息类型写死了，所以不能互换。这说明"持久化什么信息"是构建系统身份的一部分，由类型检查保证；换重建器必须同时换信息类型，不会悄悄发生。</details>

> 上一章：[6. 高级模块](06-advanced-modules.md) ｜ 下一章：[8. 术语对照与常见困惑](08-glossary-faq.md)
