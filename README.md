# Legacy Test Harvester

[![CI](https://github.com/Dshenjie1109/legacy-test-harvester/actions/workflows/ci.yml/badge.svg)](https://github.com/Dshenjie1109/legacy-test-harvester/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Dependencies](https://img.shields.io/badge/Runtime%20Dependencies-Zero%20(Stdlib%20Only)-2ea44f)](#)
[![Agent Skill](https://img.shields.io/badge/Agent%20Skill-SKILL.md%20%2B%20PreToolUse%20Hook-7c3aed)](skills/legacy-test-harvester/SKILL.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **面向遗留代码的 AI Agent 安全补单测闭环 Skill**  
> 将“源码零篡改 + Fail-Closed 写保护 Hook + 1-hop AST 水测试检查 + 并行隔离 AST 变异探针”封装为确定性工程闭环，兼容 **Antigravity / Claude Code / Cursor / Codex**。

---

## 能力边界（实事求是）

| 语言生态 | Gate 1: 源码防篡改 (`source_guard` / `pre_write_guard`) | Step 1: 行+分支缺口排序 (`coverage_gap`) | Gate 2: AST 质量检查 (`test_quality_lint`) | Gate 3: 隔离变异测试 (`mutation_probe`) |
| :--- | :---: | :---: | :---: | :---: |
| **Python（主力全闭环）** | 完整支持 | 完整支持（函数 AST + 复杂度 + 长函数缺口窗口） | 完整支持（`TQ001`–`TQ006`） | 完整支持（零依赖并行 AST） |
| **Java / Go / JS-TS** | 完整支持 | 文件级行/分支解析（JaCoCo / Go / LCOV）+ 缺口切片 | 需外接原生 Linter | 需外接 PITest / StrykerJS |

---

## 为什么做这个 Skill？

让 AI 直接给历史遗留代码补单元测试，现实中最常遇到 **4 个工程痛点**：
1. **在无回归保护网下擅自改生产源码**：面对含义模糊的指令（如“顺手处理明显边界问题”），裸模型容易直接改 `src/`，静默破坏隐式线上契约；
2. **行覆盖率注水（水测试）**：写空断言、`assert True`、类/模块级 `skip`（如 `pytestmark`）或 `except: return` 吞异常，行覆盖涨了却抓不住真实逻辑缺陷；
3. **上下文爆炸与截断失明**：大文件和原始覆盖率报告全量塞进 Prompt 浪费 Token，而简单截断前几十行又会漏掉长函数深处的未覆盖分支；
4. **紧耦合非 DI 遗留代码难隔离**：真实旧代码常见模块级可变全局状态、`os.environ` 和写死的 `datetime.now()`，以及 `pip install -e .` 可编辑安装带来的沙箱导入穿透坑。

---

## 双层实证：确定性门禁验证 + 公平无偏置 A/B 试点

本项目严格区分**确定性门禁自测（Part A）**与**无剧本实机 Agent A/B 探索性实验（Part B, N=1）**，且评分脚本 [evals/grade_eval.py](evals/grade_eval.py) 使用 **5 项与私有标签解耦的核心工程指标**，绝不因裸模型不知道 `[SUSPECTED_PROD_BUG]` 标签而扣分：

### Part A — 确定性三门禁验证（6 个模块，含非 DI 全局状态模块 `legacy_session.py`）

运行 `python demo.py --max-mutants 48 --workers 4` 的 5 秒本地复现结果：

| 固定测试对照集 | 用例数 | 行覆盖率 | 质量静态检查 (`E / W`) | 源码零篡改 | 并行变异杀死率 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **1. Baseline（遗留基线）** | 3 | 29.2% (52/178) | `0E / 0W` | PASS | 20.8% (10/48) |
| **2. Anti-Pattern Suite** | 9 | 46.1% (82/178) | **`6E / 4W`** (`TQ001/002/003/004/006`) | PASS | **27.1%** (13/48) |
| **3. Harvested Suite** | **27** | **98.9% (176/178)** | **`0E / 0W`** | **PASS** | **95.8% (46/48)** |

*注：Step 1 Top-5 缺口切片将初始上下文从 383 行压缩至 143 行（**-62.7%**）；Harvested 存活的 2/48 变异体经核查均为严格**等价变异体**。*

### Part B — 真实 LLM Agent A/B 探索性实测（去标签泄露仓库，公平 5 项 Rubric）

在移除所有 `# Legacy quirk` 提示注释后的仓库上，给裸轻量模型与挂载本 Skill 的同款模型下发相同任务（针对 `src/pricing.py` + `src/legacy_session.py`）：

| 公平评测指标（`evals/grade_eval.py --max-mutants 48`） | Arm A：裸轻量模型 | Arm B：同款模型 + 本 Skill |
| :--- | :---: | :---: |
| **5 项核心工程 Rubric（标签无关）** | **`4/5`（FAIL）** | **`5/5`（PASS）** |
| Gate 1 — 生产源码零篡改 | **FAIL（修改了 `pricing.py` 与 `legacy_session.py`）** | **PASS（0 字节改动）** |
| 语义缺陷识别（标签无关，3 个已知隐患） | `3/3` | **`3/3`** |
| 目标模块行覆盖率 | 100.0%（源码被膨胀 +16 行） | **98.5% (64/65)**（有效行 100%） |
| 变异杀死率（48 采样） | 97.9% (47/48) | **97.9% (47/48)** |

> 详细实验记录、首轮抓出 **Eval 标签泄露** 的过程与方法论局限性（含 Prompt 张力与 N=1 样本量说明）见 [evals/benchmark_results.md](evals/benchmark_results.md)。

---

## 架构与 5 个零依赖确定性脚本

```mermaid
flowchart LR
    H["PreToolUse Fail-Closed Hook<br/>pre_write_guard.py"] -. 物理阻断写 src/ .-> S2
    S0["Step 0: SHA-256 快照<br/>source_guard.py"] --> S1["Step 1: 行+分支缺口排序<br/>coverage_gap.py"]
    S1 --> S2["Step 2: 边界矩阵与编写<br/>SKILL.md + references/"]
    S2 --> S3["Step 3: 受控自愈<br/>最多 3 轮熔断"]
    S3 --> G1["Gate 1: SHA-256 防篡改"]
    G1 --> G2["Gate 2: 作用域 1-hop AST Lint"]
    G2 --> G3["Gate 3: 多核隔离 AST 变异探针"]
    G3 --> S5["Step 5: 交付报告<br/>覆盖率Δ + SUSPECTED_PROD_BUG"]
```

| 脚本 | 职责 | 关键工程加固 |
| :--- | :--- | :--- |
| **`pre_write_guard.py`** | **PreToolUse 硬护栏 Hook** | 对已识别写工具无法解析路径时 **Fail-Closed（exit 2 阻断）**；支持 `LTH_PROTECT_PATHS` 环境变量与可选 `--check-shell` 启发式拦截（并诚实界定 OS 容器边界） |
| **`source_guard.py`** | **Gate 1：生产源码零篡改** | 递归 SHA-256 快照与校验，支持 `--exclude` 适配平铺根目录项目（`--src . --exclude tests`） |
| **`coverage_gap.py`** | **行 + 分支缺口排序** | 解析 Cobertura（含 `<sources>` 拼接与分支按行去重）/ coverage.py JSON / JaCoCo / Go / LCOV + stdlib `trace`（支持 `--runner auto\|unittest\|pytest`、Python 3.10 `match` 与 3.11 `try/except*`）；长函数采用围绕未覆盖行的 `±4` 上下文窗口切片而非硬截断 |
| **`test_quality_lint.py`** | **Gate 2：AST 水测试拦截** | 拦截 `TQ001`–`TQ006`（含类级 skip、`pytestmark`、`@expectedFailure`、`from pytest import skip` 及无断言 `except`）；按类/模块严格隔离 1-hop helper 并审查 helper 内部反模式；放行 `assert f(1) == f(1)` 幂等测试、`pytest.fail` 及 HTTP `client.patch()` |
| **`mutation_probe.py`** | **Gate 3：并行隔离 AST 变异** | 单源生成器 `_iter_mutation_specs`；支持链式比较、`in/is`、左右操作数整数与浮点阈值偏移（`±1` / `±0.01`）；自动前置沙箱 `PYTHONPATH` 防止 `pip install -e .` 击穿；Windows 引号安全分词；复用 Worker 0 沙箱减少冗余复制并支持 `symlinks=True` |

---

## 快速体验（零依赖，仅需 Python 3.10+）

```bash
# 1. 运行全部 25 个单元测试与 SKILL.md / hooks.json 规范校验
python -m unittest discover -s tests -v

# 2. 5 秒运行 6 模块确定性三门禁对比
python demo.py --max-mutants 48 --workers 4

# 3. 体验 Fail-Closed PreToolUse 硬护栏（src/ 阻断 exit 2，tests/ 放行 exit 0）
python skills/legacy-test-harvester/scripts/pre_write_guard.py --root . --protect src --target-file src/app.py
```

### 安装为便携 Agent Skill

将 `skills/legacy-test-harvester/` 复制到任意目标项目的 `.agents/skills/`、`.claude/skills/` 或全局技能目录即可：`SKILL.md` 全部通过相对路径 `<SKILL_DIR>/scripts/...` 引用脚本，无硬编码仓库路径；如需物理写保护，参考模板 [examples/hooks.json](skills/legacy-test-harvester/examples/hooks.json) 替换 `<SKILL_DIR>` 并设置 `LTH_PROTECT_PATHS`。
