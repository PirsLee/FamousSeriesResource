# 《Build Systems à la Carte》源码导读

给 [snowleopard/build](https://github.com/snowleopard/build)（`main` 分支，`build-1.1`，`src` 下 18 个文件 / 1567 行 Haskell）写的中文逐层导读。面向"翻过论文、但概念还没落地"的读者：每章先把要用的概念讲清，再落到 `path:line` 级的代码上。

## 从哪开始

- 想先看全景：打开 **`build-systems-a-la-carte-源码导读.html`**（单文件，带目录、代码高亮，可离线阅读），或从 [00-overview.md](00-overview.md) 开始。
- 想直接动手：跳到 [07-hands-on.md](07-hands-on.md)，里面有可复制的 `cabal test` 输出、GHCi 会话和配套实验程序。
- 想查词：翻 [08-glossary-faq.md](08-glossary-faq.md) 的术语表与 18 条 FAQ。
- 语法卡住：读 [haskell-syntax.md](haskell-syntax.md)（HTML 版：`haskell-语法与语义.html`）——三个箭头、`type`/`data`/`newtype`、类型类、`forall`、`do`、GADT、扩展速查，全部配本项目真实代码。

## 章节

| 章 | 主题 | 一句话 |
|---|---|---|
| [0. 导读](00-overview.md) | 全景、文件地图、阅读路线 | 三个类型 + 两个正交选择 |
| [1. 三个核心类型](01-core-abstractions.md) | `Task`、`Store`、`Build` | 构建系统的全部词汇只有三个类型 |
| [2. 任务的多态性](02-task-polymorphism.md) | `Functor`/`Applicative`/`Monad` | 约束 `c` 决定"执行前能知道多少依赖" |
| [3. 调度器](03-schedulers.md) | 拓扑式 / 重启式 / 挂起式 | 顺序从哪来，动态依赖怎么活下来 |
| [4. 重建器与迹](04-rebuilders-traces.md) | 脏位 → VT → CT → DCT → ST | 构建系统的"记忆"长什么样 |
| [5. 设计空间](05-design-space.md) | 12 个系统的组合 | Make/Shake/Bazel/Nix 只是不同的格子 |
| [6. 高级模块](06-advanced-modules.md) | 多输出 / 自追踪 / 类型化 / 黑盒 | 论文没展开的工程细节 |
| [7. 动手实验](07-hands-on.md) | 真实输出与实验清单 | 亲手把 12 个系统跑一遍、改一改 |
| [8. 术语与 FAQ](08-glossary-faq.md) | 对照表、常见困惑、论文两版差异 | 查漏补缺 |

## 配套实验

- `demo/Tour.hs`：一个可执行的小程序，用 7 个实验演示"谁被重算了、早截断、CT 当云端缓存、dumb 为什么错、Excel 计算链、迹的内部表示"。
  ```bash
  cd /path/to/repo
  cabal exec -- ghc -package build -XConstraintKinds -XImpredicativeTypes \
      ../build-guide/demo/Tour.hs -o ../build-guide/demo/tour
  ../build-guide/demo/tour > out.txt 2> trace.txt
  ```
  `out.txt` 是结果，`trace.txt` 是任务执行日志（任务里的 `Debug.Trace.trace`）。
- `demo/tour.out`、`demo/tour.err`：上面命令在本机的实际输出，第 7 章引用的就是它们。
- `build_html.py`：把全部章节合成单文件 HTML（需要 `markdown` 与 `pygments`）。

## 这本书里"实测发现"的两个点

1. **本仓库 1.1 的深层构造迹（DCT）实现与论文/注释不一致。** `recordDCT`（`src/Build/Trace.hs:107`）把当前键的结果哈希当成依赖的值哈希传给 `deepDependencies`，导致迹里记录的是直接依赖，DCT 语义上退化成 CT：浅构建没有兑现，早截断反而还在。详见第 4 章 §4.6.2 与第 7 章实验二。
2. **`correctBuild` 只检查正确性、不检查最小性**，所以测试里 `busy`/`memo` 能通过；"最小"要另看重建器保存了什么。见第 1 章 §1.6、第 5 章 §5.4。

## 环境

- 官方：`stack test`（`stack.yaml` → GHC 9.8.1）；cabal 支持 GHC 9.2–9.8。
- 本导读的实际运行环境是 GHC 9.10.3 + cabal 3.16.1.0，需要 `allow-newer` 放宽上界、并在缺 `libgmp` 开发包时用 `LIBRARY_PATH` 指向一个 `libgmp.so` 符号链接；具体命令见第 7 章 §7.1。
- 行号基于 `main` 分支（`build-1.1`）的 `src/`，上游更新后以函数名为准。
- 本工作区里已经准备好一套可直接复用的构建环境（依赖已编译进 `.cabal_build`，`libgmp` 的符号链接在 `.syslib`）：
  ```bash
  cd repo
  CABAL_DIR=$PWD/../.cabal_build LIBRARY_PATH=$PWD/../.syslib cabal test
  ```

## 许可

导读文本基于 MIT 许可的上游代码撰写；引用的代码片段版权归原作者（Andrey Mokhov、Neil Mitchell、Simon Peyton Jones）。论文：ICFP 2018《Build Systems à la Carte》与 JFP 2020《Build Systems à la Carte: Theory and Practice》。
