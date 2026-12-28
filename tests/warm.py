"""Runs a skill script in a fork of this process, where the scripts' modules are already loaded. gitfix.cli starts it
once per test process and sends one JSON line per call. This process runs no script itself, so each fork starts clean."""
import gc
import json
import os
import sys

SCRIPTS = sys.argv[1]
sys.path[0] = SCRIPTS  # as for `python3 <script>`
for name in sorted(os.listdir(SCRIPTS)):
    if name.endswith(".py"):
        __import__(name[:-3])

gc.freeze()  # a fork leaves the loaded modules alone, so their memory stays shared
code = {}
with os.fdopen(os.dup(0), "rb") as calls:  # sys.stdin and sys.stdout stay unread and unwritten for the fork
    while True:
        line = calls.readline()
        if not line:
            sys.exit()
        call = json.loads(line)
        path = call["argv"][0]
        if path not in code:
            with open(path, "rb") as fh:
                code[path] = compile(fh.read(), path, "exec")
        pid = os.fork()
        if not pid:
            break
        os.write(1, b"%d\n" % os.waitpid(pid, 0)[1])

for fd, name in enumerate(call["stdio"]):
    new = os.open(name, os.O_RDWR)
    os.dup2(new, fd)
    os.close(new)
os.chdir(call["cwd"])
os.environ.clear()
os.environ.update(call["env"])
sys.argv = call["argv"]
main = type(sys)("__main__")
main.__file__ = path
sys.modules["__main__"] = main
exec(code[path], main.__dict__)
