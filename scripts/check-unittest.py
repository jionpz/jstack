"""Opt-in Python 3.9-compatible timings for regular unittest discovery."""
import sys
import time
import unittest


timings = []


class TimedResult(unittest.TextTestResult):
    def startTest(self, test):
        super().startTest(test)
        self.started = time.perf_counter_ns()

    def stopTest(self, test):
        timings.append((time.perf_counter_ns() - self.started, test.id()))
        super().stopTest(test)


class TimedRunner(unittest.TextTestRunner):
    resultclass = TimedResult


if __name__ == "__main__":
    timing_path = sys.argv.pop(1)
    try:
        unittest.main(module=None, testRunner=TimedRunner)
    finally:
        try:
            with open(timing_path, "w", encoding="utf-8") as output:
                output.writelines(f"jstack-check-test\t{name}\telapsed_ms={ns // 1_000_000}\n"
                                  for ns, name in sorted(timings, reverse=True)[:10])
        except OSError:
            pass
