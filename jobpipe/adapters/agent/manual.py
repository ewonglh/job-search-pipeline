"""A person does the work. Needs no model, account or extra program."""
import sys

from jobpipe.adapters import PASS
from jobpipe.adapters.agent.protocol import (
    DONE, NOT_SENT, PENDING, VERDICTS, AgentAdapter, Result, render)


class ManualAgent(AgentAdapter):
    name = "manual"

    def __init__(self, config, ask=None, out=None):
        super().__init__(config)
        self.out = out or sys.stdout
        # Without a terminal there is nobody to ask, so the task stays open.
        self.ask = ask or (input if sys.stdin and sys.stdin.isatty() else None)

    def check(self):
        return [(PASS, "agent", "manual: you do the tailoring, review and form filling")]

    def run(self, task):
        print(render(task), file=self.out)
        if self.ask is None:
            return Result(PENDING)
        try:
            return self._answers(task.step)
        except EOFError:
            return Result(PENDING)

    def _answers(self, step):
        if step == "review":
            verdict = self.ask("Verdict (pass, changes, or Enter to finish later): ").strip().lower()
            if verdict not in VERDICTS:
                return Result(PENDING)
            summary = self.ask("What has to change? ") if verdict == "changes" else ""
            return Result(DONE, summary, verdict=verdict)
        if step == "submit":
            text = self.ask("Confirmation number or text ('not sent', or Enter to finish "
                            "later): ").strip()
            if text.lower() in ("not sent", "not_sent"):
                return Result(NOT_SENT, self.ask("Why was it not sent? "))
            return Result(DONE, confirmation=text) if text else Result(PENDING)
        answer = self.ask("Is the packet ready? [y/N] ").strip().lower()
        return Result(DONE if answer in ("y", "yes") else PENDING)
