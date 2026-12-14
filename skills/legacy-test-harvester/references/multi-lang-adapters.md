# Multi-Language Coverage Adapters Guide

`scripts/coverage_gap.py` normalizes coverage reports from 4 major ecosystems
into the same prioritized JSON schema so the 5-step harvest workflow works
uniformly across polyglot repositories.

## 1. Python (`pytest-cov` / `coverage.py` / Zero-Dep Stdlib)
```bash
# Option A: Zero external dependencies (stdlib trace + unittest)
python skills/legacy-test-harvester/scripts/coverage_gap.py \
  --collect --root . --src src --test-dir tests --top 5

# Option B: pytest-cov Cobertura XML
pytest --cov=src --cov-report=xml:coverage.xml
python skills/legacy-test-harvester/scripts/coverage_gap.py \
  --report coverage.xml --format cobertura --root . --top 5

# Option C: coverage.py JSON
coverage run -m pytest && coverage json -o coverage.json
python skills/legacy-test-harvester/scripts/coverage_gap.py \
  --report coverage.json --format coverage-json --root . --top 5
```

## 2. Java (`JaCoCo XML` + JUnit 5)
```bash
# Maven: target/site/jacoco/jacoco.xml
# Gradle: build/reports/jacoco/test/jacocoTestReport.xml
mvn test jacoco:report
python skills/legacy-test-harvester/scripts/coverage_gap.py \
  --report target/site/jacoco/jacoco.xml --format jacoco --root . --top 5
```
- Guard production Java sources with:
  `python skills/legacy-test-harvester/scripts/source_guard.py snapshot --root . --src src/main/java --out .lth_snapshot.json`
- For Java mutation testing, pair with **PITest** (`mvn org.pitest:pitest-maven:mutationCoverage`).

## 3. Go (`go test -coverprofile`)
```bash
go test ./... -coverprofile=coverage.out
python skills/legacy-test-harvester/scripts/coverage_gap.py \
  --report coverage.out --format go --root . --top 5
```
- Prefer table-driven tests (`[]struct{ name string; ... }`) with `t.Run` and `httptest.NewServer` for HTTP dependencies.

## 4. JavaScript / TypeScript (`Vitest` / `Jest` + `LCOV`)
```bash
npx vitest run --coverage --coverage.reporter=lcov
python skills/legacy-test-harvester/scripts/coverage_gap.py \
  --report coverage/lcov.info --format lcov --root . --top 5
```
- For JS/TS mutation testing, pair with **StrykerJS** (`npx stryker run`).
