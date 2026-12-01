{-# LANGUAGE ConstraintKinds, ImpredicativeTypes, ScopedTypeVariables #-}

-- | 全书配套实验：用 Build.System 里的构建系统做几个可观察的小实验。
-- 运行方式（在 repo/ 目录下）：
--
--   cabal exec -- runghc -XConstraintKinds -XImpredicativeTypes \
--       ../build-guide/demo/Tour.hs
--
-- 观察点：任务里的 @trace@ 只有在该任务真正被执行时才会打印（stderr；
-- 下面用 2>/dev/null 或 2>trace.log 分开收集）。
module Main (main) where

import Control.Exception (evaluate)
import Debug.Trace (trace)

import Build
import Build.Store
import Build.System
import Build.Task
import Build.Trace (VT, CT, DCT)

-- | 先强制求值再打印，让 task 里的 trace 出现在这一行之前。
printVal :: Show a => String -> a -> IO ()
printVal label v = v `seq` putStrLn (label ++ show v)

-- | 在 stderr 打一个分节标记，便于把 stdout 与 trace 日志对照起来。
mark :: Int -> IO ()
mark n = evaluate (trace ("\n--- demo " ++ show n ++ " ---\n") ())

-- ---------------------------------------------------------------------------
-- 1. 最小闭环：busy 是一个完整的（但不最小的）构建系统
-- ---------------------------------------------------------------------------

tasks1 :: Tasks Monad String Int
tasks1 "b" = Just $ \fetch -> (+) <$> fetch "a1" <*> fetch "a2"
tasks1 "c" = Just $ \fetch -> (* 2) <$> fetch "b"
tasks1 _   = Nothing

store1 :: Store () String Int
store1 = initialise () $ \k -> case k of
    "a1" -> 1
    "a2" -> 2
    _    -> 0

demo1 :: IO ()
demo1 = do
    mark 1
    putStrLn "== 1. busy：一个 5 行的完整构建系统 =="
    let result = busy tasks1 "c" store1
    printVal "c = " (getValue "c" result)
    putStrLn $ "correctBuild = " ++ show (correctBuild tasks1 store1 result "c")

-- ---------------------------------------------------------------------------
-- 2. shake：验证迹、跳过重算
-- ---------------------------------------------------------------------------

tasks2 :: Tasks Monad String Int
tasks2 "b" = Just $ \fetch -> trace "  [run b]" $
    (+) <$> fetch "a1" <*> fetch "a2"
tasks2 "c" = Just $ \fetch -> trace "  [run c]" $
    (* 2) <$> fetch "b"
tasks2 _   = Nothing

store2 :: Store (VT String Int) String Int
store2 = initialise mempty $ \k -> case k of
    "a1" -> 1
    "a2" -> 2
    _    -> 0

demo2 :: IO ()
demo2 = do
    mark 2
    putStrLn "\n== 2. shake：第一次构建、改一个输入、再构建 =="
    let r1 = shake tasks2 "c" store2
    printVal "第一次：c = " (getValue "c" r1)
    let store3 = putValue "a2" 20 r1
    putStrLn "改了 a2 之后："
    let r2 = shake tasks2 "c" store3
    printVal "第二次：c = " (getValue "c" r2)
    putStrLn "什么都没改，再构建一次（应当没有任何 [run]）："
    let r3 = shake tasks2 "c" r2
    printVal "第三次：c = " (getValue "c" r3)

-- ---------------------------------------------------------------------------
-- 3. 早截断：VT（shake）与 DCT（nix）的对比
--    链：key 1 是输入，key n = collatz(key n-1)
--    6 -> 3 -> 10 -> 5 -> 16 -> 8 -> 4 -> 2 -> 1
--    把输入 6 改成 40：40 -> 20 -> 10 -> 5 -> ...  从 10 开始与旧链重合
-- ---------------------------------------------------------------------------

collatz :: Tasks Monad Integer Integer
collatz n
    | n <= 1    = Nothing
    | otherwise = Just $ \fetch -> do
        k <- fetch (n - 1)
        pure $ trace ("  [run " ++ show n ++ "]") $
            if even k then k `div` 2 else 3 * k + 1

storeVT :: Store (VT Integer Integer) Integer Integer
storeVT = initialise mempty $ \k -> if k == 1 then 6 else 0

storeDCT :: Store (DCT Integer Integer) Integer Integer
storeDCT = initialise mempty $ \k -> if k == 1 then 6 else 0

demo3 :: IO ()
demo3 = do
    mark 3
    putStrLn "\n== 3a. shake（验证迹）：把输入 6 改成 40 =="
    let a1 = shake collatz 9 storeVT
    printVal "第一次构建后 key 9 = " (getValue 9 a1)
    let a2 = shake collatz 9 (putValue 1 40 a1)
    printVal "改输入后 key 9 = " (getValue 9 a2)
    putStrLn "什么都没改，再构建（应当没有 [run]）："
    evaluate (getValue 9 (shake collatz 9 a2)) >> pure ()
    putStrLn "\n== 3b. nix（深层构造迹）：同样的改动 =="
    let b1 = nix collatz 9 storeDCT
    printVal "第一次构建后 key 9 = " (getValue 9 b1)
    let b2 = nix collatz 9 (putValue 1 40 b1)
    printVal "改输入后 key 9 = " (getValue 9 b2)

-- ---------------------------------------------------------------------------
-- 4. 构造迹与"云端缓存"：把上次构建的 CT 带到一台"空机器"上
-- ---------------------------------------------------------------------------

tasks4 :: Tasks Monad String Int
tasks4 "b" = Just $ \fetch -> trace "  [run b]" $ do
    x <- fetch "a1"
    y <- fetch "a2"
    pure (x + y)
tasks4 _ = Nothing

demo4 :: IO ()
demo4 = do
    mark 4
    putStrLn "\n== 4. cloudShake：构造迹充当云端缓存 =="
    let local = initialise (mempty :: CT String Int) $ \k -> case k of
            "a1" -> 1
            "a2" -> 2
            _    -> 0
    let r1 = cloudShake tasks4 "b" local
    printVal "第一次构建：b = " (getValue "b" r1)
    let cloud = getInfo r1
    -- 换一台"机器"：只有输入值，派生值未知（用 -1 占位）
    let fresh = initialise cloud $ \k -> case k of
            "a1" -> 1
            "a2" -> 2
            _    -> -1
    let r2 = cloudShake tasks4 "b" fresh
    printVal "从缓存构造：b = " (getValue "b" r2)

-- ---------------------------------------------------------------------------
-- 5. 错误示范：dumb 只建目标键，派生值仍是旧的
-- ---------------------------------------------------------------------------

demo5 :: IO ()
demo5 = do
    mark 5
    putStrLn "\n== 5. dumb：为什么它是错的 =="
    let stale = initialise () $ \k -> case k of
            "a1" -> 1
            "a2" -> 2
            _    -> 0
    let bad = dumb tasks1 "c" stale
    printVal "dumb 之后 b = " (getValue "b" bad)
    printVal "dumb 之后 c = " (getValue "c" bad)
    putStrLn $ "correctBuild = " ++ show (correctBuild tasks1 stale bad "c")

-- ---------------------------------------------------------------------------
-- 6. Excel 的计算链
-- ---------------------------------------------------------------------------

demo6 :: IO ()
demo6 = do
    mark 6
    putStrLn "\n== 6. excel：计算链 =="
    let storeE = initialise (const True, []) $ \k -> case k of
            "a1" -> 1
            "a2" -> 2
            _    -> 0
    let r1 = excel tasks2 "c" storeE
    printVal "第一次构建后的链：" (snd (getInfo r1))
    let r2 = excel tasks2 "c" r1
    printVal "第二次构建后的链：" (snd (getInfo r2))

-- ---------------------------------------------------------------------------
-- 7. 直接看持久化信息长什么样
-- ---------------------------------------------------------------------------

demo7 :: IO ()
demo7 = do
    mark 7
    putStrLn "\n== 7. 迹的内部表示 =="
    let r = shake tasks2 "c" store2
    putStrLn "shake 的 VT（验证迹）："
    print (getInfo r)
    let r2 = cloudShake tasks4 "b" (initialise (mempty :: CT String Int) $ \k -> case k of
            "a1" -> 1
            "a2" -> 2
            _    -> 0)
    putStrLn "cloudShake 的 CT（构造迹，注意 result 字段是值而不是哈希）："
    print (getInfo r2)

main :: IO ()
main = do
    demo1
    demo2
    demo3
    demo4
    demo5
    demo6
    demo7
    putStrLn "\n完成。"
