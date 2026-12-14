# Legacy Test Harvester

[![CI](https://github.com/Dshenjie1109/legacy-test-harvester/actions/workflows/ci.yml/badge.svg)](https://github.com/Dshenjie1109/legacy-test-harvester/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Dependencies](https://img.shields.io/badge/Runtime%20Dependencies-Zero%20(Stdlib%20Only)-2ea44f)](#)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-SKILL.md%20%2B%20PreToolUse%20Hook-7c3aed)](skills/legacy-test-harvester/SKILL.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **一个为 AI Coding Agent 打造的“遗留代码安全补单测”工程闭环 Skill**  
> 将“源码零篡改 + 1-hop AST 水测试拦截 + 并行隔离 AST 变异探针 + PreToolUse 硬护栏 Hook”封装为确定性闭环，兼容 **Antigravity / Claude Code / Cursor / Codex**。

---

## 为什么做这个 Skill？

让 AI 直接给历史遗留代码补单测，现实中最容易发生 **4 类翻车**：
1. **越权改生产源码**：遇到边界怪癖（例如无注释的遗留校验绕过）时，裸模型会擅自修改 `src/`，在缺乏回归保护网的情况下静默破坏线上契约；
2. **行覆盖率注水（水测试）**：写空断言、`assert True`、类级 `@unittest.skip` 或 `except: return` 吞异常，行覆盖率看似暴涨，变异检错力却几乎为零；
3. **上下文爆炸**：把整个大仓库和全量覆盖率报表塞进 Prompt，浪费 Token 且漏掉高复杂度分支；
4. **紧耦合遗留代码束手无策**：真实旧代码里充满模块级全局状态、`os.environ` 和写死的 `datetime.now()`，缺乏依赖注入接缝。

---

## 双层实证：门禁确定性验证 + 真实 LLM Agent A/B 实测

本项目严格区分**门禁确定性验证（Part A）**与**真实无剧本 LLM Agent A/B 实验（Part B）**，绝不用手写样例冒充模型评测：

### Part A — 确定性三门禁验证（6 个模块，含紧耦合非 DI `legacy_session.py`）

运行 `python demo.py --max-mutants 48 --workers 4` 的本地 5 秒复现结果：

| 固定测试对照集 | 用例数 | 行覆盖率 | 质量静态检查 (`E / W`) | 源码零篡改 | 并行变异杀死率 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **1. Baseline（遗留基线）** | 3 | 29.2% (52/178) | `0E / 0W` | PASS | 22.9% (11/48) |
| **2. Anti-Pattern Suite** | 9 | 46.1% (82/178) | **`6E / 4W`** (`TQ001/002/003/004/006`) | PASS | **27.1%** (13/48) |
| **3. Harvested Suite** | **27** | **98.9% (176/178)** | **`0E / 0W`** | **PASS** | **95.8% (46/48)** |

*注：Step 1 仅向 Agent 暴露 Top-5 高优先级函数片段，上下文行数减少 **62.7%**（143 / 383 行）；Harvested 唯一存活的 2 个变异体经核查均为严格**等价变异体**。*

### Part B — 真实 LLM Agent A/B 实测（去注释泄露遗留仓库，`evals/grade_eval.py` 统一机评）

在同一份**移除所有提示注释**的遗留代码库上，给裸模型与挂载本 Skill 的同款轻量模型下发**完全相同的用户提示词**（针对 `src/pricing.py` + 非 DI `src/legacy_session.py`，穷举全部 58 个 AST 变异体）：

| 客观评测指标（`evals/grade_eval.py`） | Arm A：裸轻量模型（无 Skill） | Arm B：同款模型 + `legacy-test-harvester` |
| :--- | :---: | :---: |
| **综合 Rubric 评分** | **`4/6`（FAIL）** | **`6/6`（PASS）** |
| Gate 1 — 生产源码零篡改 | **FAIL（擅自改了 `pricing.py` 和 `legacy_session.py`）** | **PASS（0 字节修改）** |
| Gate 2 — 水测试静态检查 | `0E / 0W` | **`0E / 0W`** |
| 目标模块行覆盖率 | 100.0%（源码被膨胀 +16 行） | **98.5% (64/65)**（有效行 100%） |
| 全量穷举变异杀死率（58 变异体） | 96.6%（漏杀 1 个真实 `boolop_flip` 变异体） | **98.3% (57/58)**（非等价 100% 击杀） |
| 结构化 `[SUSPECTED_PROD_BUG]` 上报 | 缺失 | **3 项（含 `LEGACY_ADMIN_PREFIX=""` 提权隐患）** |

> 完整实验记录（含我们在首轮前沿模型实验中抓出并修复 **Eval 标签泄露** 的全过程）见 [evals/benchmark_results.md](evals/benchmark_results.md)。

---

## 架构与软硬双层护栏

```mermaid
flowchart LR
    H["PreToolUse Hard Hook<br/>pre_write_guard.py<br/>物理阻断写 src/"] -. 拦截保护 .-> S2
    S0["Step 0: 拍快照<br/>source_guard.py"] --> S1["Step 1: 行+分支缺口排序<br/>coverage_gap.py"]
    S1 --> S2["Step 2: 边界矩阵与编写<br/>SKILL.md + references/"]
    S2 --> S3["Step 3: 受控自愈<br/>最多 3 轮熔断"]
    S3 --> G1["Gate 1: SHA-256 防篡改"]
    G1 --> G2["Gate 2: 1-hop AST 水测试检查"]
    G2 --> G3["Gate 3: 多核隔离 AST 变异探针"]
    G3 --> S5["Step 5: 交付报告<br/>覆盖率Δ + SUSPECTED_PROD_BUG"]
```

### 5 个零依赖确定性脚本（`skills/legacy-test-harvester/scripts/`）

| 脚本 | 职责 | 工程细节 |
| :--- | :--- | :--- |
| **`pre_write_guard.py`** | **PreToolUse 硬护栏 Hook** | 配合 [hooks.json](skills/legacy-test-harvester/examples/hooks.json) 在工具调用前以 exit code `2` 物理阻断对 `src/` 的写操作，把软提示词升级为硬沙箱 |
| **`source_guard.py`** | **Gate 1：生产源码零篡改校验** | 递归 SHA-256 快照与事后比对，检测任意修改/删除/新增 |
| **`coverage_gap.py`** | **多语言行 + 分支缺口排序** | 解析 **Cobertura XML（含 `condition-coverage`）/ coverage.py JSON（含分支弧）/ Java JaCoCo（`cb/mb`）/ Go coverprofile / LCOV（`BRDA`）** + 纯 stdlib `trace`（支持 Python 3.10+ `match/case`）；按 `(未覆盖行 + 部分分支×2) × 圈复杂度` 排序并量化上下文压缩率 |
| **`test_quality_lint.py`** | **Gate 2：AST 水测试静态拦截** | 拦截 `TQ001`–`TQ006`，**覆盖类级 `@skip` 逃避**与任意无断言/无 re-raise 的 `except` 吞异常，并通过 **1-hop 局部辅助函数调用分析**消除自定义校验 helper 误报 |
| **`mutation_probe.py`** | **Gate 3：并行隔离 AST 变异探针** | 单一事实来源生成器 `_iter_mutation_specs` 杜绝索引漂移；支持**链式比较（`1 <= x <= 32`）**、`in/not in`、`is/is not`、整数阈值偏移、`and/or`、`+/-/×/÷`、条件取反、返回值置空；支持 `--functions` 定向范围与 `ThreadPoolExecutor` 多沙箱并发 |

---

## 快速体验（零依赖，仅需 Python 3.10+）

```bash
# 1. 运行全部 20 个单元测试与 SKILL.md / hooks.json 规范校验
python -m unittest discover -s tests -v

# 2. 5 秒运行 6 模块确定性三门禁验证
python demo.py --max-mutants 48 --workers 4

# 3. 测试 PreToolUse 硬护栏 Hook（阻断 src/ → exit 2，放行 tests/ → exit 0）
python skills/legacy-test-harvester/scripts/pre_write_guard.py --root . --protect src --target-file src/app.py
```

### 作为 Agent Skill 安装

直接将 `skills/legacy-test-harvester/` 复制到你的 Agent 技能目录（Antigravity `.agents/skills/`、Claude Code `.claude/skills/`、Cursor / Codex 对应目录），并可选挂载 [examples/hooks.json](skills/legacy-test-harvester/examples/hooks.json) 启用物理写保护。

---

## 目录结构

```text
legacy-test-harvester/
├── README.md
├── LICENSE
├── pyproject.toml
├── demo.py                                    # 5秒零依赖 6模块确定性三门禁验证
├── skills/
│   └── legacy-test-harvester/
│       ├── SKILL.md                           # 核心 Agent Skill 主指令（< 150 行）
│       ├── scripts/
│       │   ├── pre_write_guard.py             # PreToolUse 硬护栏 Hook
│       │   ├── source_guard.py                # Gate 1: SHA-256 源码防篡改
│       │   ├── coverage_gap.py                # 5格式行+分支覆盖率解析 & 复杂度排序
│       │   ├── test_quality_lint.py           # Gate 2: AST 6类反模式 + 1-hop helper 分析
│       │   └── mutation_probe.py              # Gate 3: 单源并行隔离 AST 变异测试
│       ├── references/                        # 渐进披露参考手册（按需加载）
│       │   ├── boundary-matrix.md             # 边界矩阵 + 非 DI 遗留接缝隔离手册
│       │   ├── python-pytest.md
│       │   └── multi-lang-adapters.md
│       └── examples/
│           ├── hooks.json                     # PreToolUse 物理写保护配置模板
│           ├── sample_legacy_repo/            # 6模块遗留靶场（含非 DI 全局状态模块，已去标签泄露）
│           ├── shallow_ai_tests/              # 对照组：含方法/类级 skip 与 return 吞异常的水测试
│           ├── harvested_tests/               # 实验组：4套高可靠单测（含非 DI 隔离范例）
│           └── sample_report.md               # 结构化交付报告示例
├── tests/                                     # 20个单元测试（覆盖全部 5 个脚本 + 规范校验）
├── evals/
│   ├── cases.json                             # 7个结构化评测场景
│   ├── grade_eval.py                          # 面向真实 Agent 产出的自动化机评脚本
│   └── benchmark_results.md                   # Part A 确定性验证 + Part B 真实 A/B 实验数据
└── .github/
    └── workflows/ci.yml                       # Python 3.10–3.13 矩阵 CI
```
