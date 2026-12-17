"""Run the real unittest suite and write the dashboard's evidence record."""
from __future__ import annotations

import io
import json
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def iter_tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_tests(item)
        else:
            yield item


def main():
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    tests = list(iter_tests(suite))
    stream = io.StringIO()
    started = time.perf_counter()
    result = unittest.TextTestRunner(stream=stream, verbosity=1).run(suite)
    elapsed = time.perf_counter() - started
    bad = {test.id() for test, _ in result.failures + result.errors}
    cases = [
        {"name": test.id(), "label": test.shortDescription() or test.id().split(".")[-1], "status": "failed" if test.id() in bad else "passed"}
        for test in tests
    ]
    report = {
        "status": "passed" if result.wasSuccessful() else "failed",
        "passed": len(tests) - len(bad),
        "total": len(tests),
        "elapsed_seconds": round(elapsed, 3),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "runner": "python -m unittest discover -s tests -v",
        "python": sys.version.split()[0],
        "cases": cases,
        "scope_note": "断言只证明本原型已覆盖的代码分支与数据流符合预期，不证明开放域事实准确率。",
        "raw_output": stream.getvalue(),
    }
    out = ROOT / "evidence_lab" / "data" / "selfcheck.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{report['status']} {report['passed']}/{report['total']} in {elapsed:.3f}s -> {out}")
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
