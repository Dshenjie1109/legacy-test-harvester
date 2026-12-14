# Multi-Language Coverage Adapters & Support Matrix

## Honest Capability Matrix

| Ecosystem | Gate 1: Source Guard (`source_guard.py` / `pre_write_guard.py`) | Step 1: Line + Branch Gap Parsing (`coverage_gap.py`) | Gate 2: AST Quality Lint (`test_quality_lint.py`) | Gate 3: Mutation Probe (`mutation_probe.py`) |
| :--- | :---: | :---: | :---: | :---: |
| **Python** | Full | Full (Function AST + Complexity + Gap Windows) | Full (`TQ001`–`TQ006`) | Full (Built-in Parallel AST) |
| **Java (JaCoCo)** | Full | File-level Line + Branch (`ci/mi/cb/mb`) + Gap Snippet | External (Checkstyle / SpotBugs) | External (**PITest**) |
| **Go** | Full | File-level Line (`coverprofile`) + Gap Snippet | External (`golangci-lint`) | External (**gremlins / go-mutesting**) |
| **JS / TS (LCOV)** | Full | File-level Line + Branch (`DA/BRDA`) + Gap Snippet | External (ESLint test plugins) | External (**StrykerJS**) |

*(Replace `<SKILL_DIR>` below with the directory containing `SKILL.md`, e.g. `.agents/skills/legacy-test-harvester` or `.claude/skills/legacy-test-harvester`.)*

## 1. Python (`pytest-cov` / `coverage.py` / Zero-Dep Stdlib)
```bash
# Option A: Zero external dependencies (stdlib trace; supports --runner auto|unittest|pytest)
python <SKILL_DIR>/scripts/coverage_gap.py \
  --collect --root . --src src --test-dir tests --top 5

# Option B: pytest-cov Cobertura XML (with branch coverage & <sources> resolution)
pytest --cov=src --cov-branch --cov-report=xml:coverage.xml
python <SKILL_DIR>/scripts/coverage_gap.py \
  --report coverage.xml --format cobertura --root . --top 5

# Option C: coverage.py JSON (with branch arcs)
coverage run --branch -m pytest && coverage json -o coverage.json
python <SKILL_DIR>/scripts/coverage_gap.py \
  --report coverage.json --format coverage-json --root . --top 5
```

## 2. Java (`JaCoCo XML` + JUnit 5 + PITest)
```bash
mvn test jacoco:report
python <SKILL_DIR>/scripts/coverage_gap.py \
  --report target/site/jacoco/jacoco.xml --format jacoco --root . --top 5
```
- Guard production Java sources with:
  `python <SKILL_DIR>/scripts/source_guard.py snapshot --root . --src src/main/java --out .lth_snapshot.json`
- Pair Gate 3 with **PITest**: `mvn org.pitest:pitest-maven:mutationCoverage`.

## 3. Go (`go test -coverprofile`)
```bash
go test ./... -coverprofile=coverage.out
python <SKILL_DIR>/scripts/coverage_gap.py \
  --report coverage.out --format go --root . --top 5
```
- Prefer table-driven tests (`[]struct{ name string; ... }`) with `t.Run` and `httptest.NewServer`.

## 4. JavaScript / TypeScript (`Vitest` / `Jest` + `LCOV` + StrykerJS)
```bash
npx vitest run --coverage --coverage.reporter=lcov
python <SKILL_DIR>/scripts/coverage_gap.py \
  --report coverage/lcov.info --format lcov --root . --top 5
```
- Pair Gate 3 with **StrykerJS**: `npx stryker run`.
