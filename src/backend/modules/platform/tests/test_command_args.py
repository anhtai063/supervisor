import subprocess

import pytest

from modules.platform.command_args import split_command


def test_windows_unquoted_executable_preserves_backslashes():
    executable = r"C:\Tools\Python\python.exe"
    assert split_command(executable + " -V", windows=True) == [executable, "-V"]


def test_windows_quoted_executable_and_arguments_roundtrip():
    argv = [r"C:\Program Files\Python\python.exe", r"\\server\share\text file",
            "C:\\a b\\", 'say "hello"', "", "a&b"]
    assert split_command(subprocess.list2cmdline(argv), windows=True) == argv


def test_windows_doubled_quote_inside_quoted_argument():
    assert split_command('python.exe "say ""hello"""', windows=True) == [
        "python.exe", 'say "hello"',
    ]


@pytest.mark.parametrize("command", ['python.exe "unclosed', '"" script.py', r'"C:\Tools\test runner.CMD" arg'])
def test_windows_invalid_or_shell_backed_command_rejected(command):
    with pytest.raises(ValueError):
        split_command(command, windows=True)


def test_posix_command_retains_shlex_rules():
    command = r"""/usr/bin/python3 'has spaces' "with \"quotes\"" escaped\ space '$HOME' """
    assert split_command(command, windows=False) == [
        "/usr/bin/python3", "has spaces", 'with "quotes"', "escaped space", "$HOME",
    ]
