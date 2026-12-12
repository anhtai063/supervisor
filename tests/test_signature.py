from supervisor_backend.verification.application.verifier import error_signature, normalize_line


def test_same_signature_across_paths_timestamps_lines_and_durations():
    a = (
        "2026-12-04 10:00:01 start\n"
        '  File "/tmp/supervisor-wt-abc123/wt/src/app.py", line 12, in f\n'
        "src/app.py:12: AssertionError: expected 1\n"
        "1 failed, 3 passed in 0.12s\n"
    )
    b = (
        "2026-12-05T23:59:59.123Z start\n"
        '  File "/var/tmp/supervisor-wt-zzz999/wt/src/app.py", line 99, in f\n'
        "src/app.py:99: AssertionError: expected 1\n"
        "1 failed, 3 passed in 7.5s\n"
    )
    assert error_signature(a) == error_signature(b)


def test_different_errors_have_different_signature():
    assert error_signature("AssertionError: expected 1") != error_signature("AssertionError: expected 2")


def test_only_last_15_lines_count():
    tail = "\n".join(f"line-{i} stable" for i in range(15))
    assert error_signature("noise A\nnoise B\n" + tail) == error_signature("totally different\n" + tail)
    assert error_signature(tail) != error_signature(tail.replace("line-14", "line-X"))


def test_blank_lines_and_ansi_ignored():
    assert error_signature("\x1b[31mFAILED\x1b[0m test_x\n\n\n") == error_signature("FAILED test_x")


def test_normalize_line_keeps_urls_and_relative_paths():
    assert normalize_line("see https://example.com/a/b and src/a.py") == "see https://example.com/a/b and src/a.py"
    assert normalize_line("open /home/u/x.txt") == "open <path>"
    assert normalize_line(r"open C:\Users\u\x.txt") == "open <path>"
    assert normalize_line("x.py:12:5 oops") == "x.py:<n>:<n> oops"
