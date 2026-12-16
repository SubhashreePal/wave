"""Rebuild a real, deterministic, root-only Git commit in a disposable bare repo."""
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


def pin(name):
    folder = Path(__file__).parent / "fixtures" / name
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for role in ("AUTHOR", "COMMITTER"):
        env.update({f"GIT_{role}_NAME": "WAVE", f"GIT_{role}_EMAIL": "fixture@example.invalid",
                    f"GIT_{role}_DATE": "2026-12-16T00:00:00Z"})
    with TemporaryDirectory() as temp:
        def git(*args, data=b""):
            return subprocess.check_output(["git", *args], input=data, cwd=temp, env=env).decode().strip()

        git("init", "--bare", "--object-format=sha1", "--quiet")
        files, entries = {}, []
        for path in sorted(folder.iterdir(), key=lambda p: p.name):
            if path.is_symlink() or not path.is_file() or path.suffix not in {".py", ".toml", ".md"}:
                raise ValueError("Unexpected fixture path")
            raw = path.read_bytes().replace(b"\r\n", b"\n")
            sha = git("hash-object", "-w", "--stdin", data=raw)
            files[path.name] = (sha, raw)
            entries.append(f"100644 blob {sha}\t{path.name}\n")
        tree = git("mktree", data="".join(entries).encode())
        commit = git("commit-tree", tree, "-m", "WAVE " + name)
        return commit, tree, files


if __name__ == "__main__":
    for name in ("development", "held_out"):
        print(name, *pin(name)[:2])
