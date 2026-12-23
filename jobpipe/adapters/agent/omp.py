"""Run a command-line agent once for each task. The default command is ``omp -p``.

``agent.cmd`` is the whole command, so any agent with a non-interactive mode
works. ``{prompt}`` in it is replaced by the instructions; without that, they
arrive on standard input. No shell is involved. The agent answers by writing a
small JSON file, because text on standard output cannot be told from chatter.
"""
import json
import os
import shutil
import signal
import subprocess
import tempfile

from jobpipe.adapters import FAIL, PASS
from jobpipe.adapters.agent.protocol import FAILED, AgentAdapter, Result, render
from jobpipe.adapters.notify import SECRET_ENV
from jobpipe.adapters.vcs.local import AGENT_ENV

MAX_RESULT = 64 * 1024

ANSWER = """
When you stop, write one JSON object to this file, and nothing else to it:
%s
  "status": "done", "failed"%s
  "summary": one or two sentences%s
Do not run jobpipe. The pipeline reads the file and records the result.
"""
EXTRA = {
    "tailor": ("", ""),
    "review": ("", '\n  "verdict": "pass" or "changes"'),
    "submit": (' or "not_sent"', '\n  "confirmation": the confirmation number or text'),
}


class CommandAgent(AgentAdapter):
    name = "omp"

    def check(self):
        program = self.config["agent.cmd"][0]
        if shutil.which(os.path.expanduser(program)):
            return [(PASS, "agent", "command: %s" % program)]
        return [(FAIL, "agent", "agent.cmd: %s is not on PATH or not executable" % program)]

    def run(self, task):
        with tempfile.TemporaryDirectory(prefix="jobpipe-agent-") as folder:
            answer = os.path.join(folder, "result.json")
            prompt = render(task) + ANSWER % ((answer,) + EXTRA[task.step])
            problem = self._execute(prompt, task.packet)
            if problem:
                return Result(FAILED, problem)
            try:
                return self._read(answer).require(task.step)
            except (OSError, ValueError) as exc:
                return Result(FAILED, "the agent left no usable result: %s"
                              % (exc.strerror if isinstance(exc, OSError) else exc))

    def _execute(self, prompt, cwd):
        """Return None when the command ran and exited with 0, or what went wrong."""
        words = self.config["agent.cmd"]
        command = [os.path.expanduser(words[0])] + [w.replace("{prompt}", prompt)
                                                    for w in words[1:]]
        on_stdin = not any("{prompt}" in word for word in words[1:])
        env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
        env[AGENT_ENV] = "1"
        try:
            # A session of its own, so a timeout also stops what the agent started.
            proc = subprocess.Popen(
                command, cwd=cwd, env=env, text=True, start_new_session=True,
                stdin=subprocess.PIPE if on_stdin else subprocess.DEVNULL)
        except OSError as exc:
            return "cannot start %s: %s" % (words[0], exc.strerror)
        try:
            proc.communicate(prompt if on_stdin else None,
                             timeout=self.config["agent.timeout_seconds"] or None)
        except subprocess.TimeoutExpired:
            self._kill(proc)
            return "stopped after %s seconds" % self.config["agent.timeout_seconds"]
        except BaseException:
            self._kill(proc)
            raise
        return "exited with code %d" % proc.returncode if proc.returncode else None

    @staticmethod
    def _kill(proc):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()

    @staticmethod
    def _read(path):
        with open(path, encoding="utf-8") as fh:
            text = fh.read(MAX_RESULT + 1)
        if len(text) > MAX_RESULT:
            raise ValueError("it is too long")
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return Result(*(data.get(key) or "" for key in Result._fields))
