"""Goal mode uses the ordinary turn and its tool receipts, never a second task."""

MAX_CHARS = 2000
STATES = ("completed", "blocked", "paused", "review", "limit", "unverified")


def objective(value):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_CHARS or "\0" in value:
        raise ValueError("goal")
    return value.strip()


class Goal:
    def __init__(self, text):
        self.text = objective(text)
        self.reviews = 0
        self.last_progress = None
        self.updated = False
        self.last_failure = False

    @staticmethod
    def instruction():
        return (
            "\nGoal mode: use update_plan to track the user's objective, including verification. "
            "Work through the plan, checking actual results and updating all steps before your final reply. "
            "Only mark a step completed when you have evidence. If you cannot proceed, mark it blocked "
            "and explain what is missing. Respect refusals and all tool approvals. Never automatically "
            "retry a declined action or resubmit a job. The objective below is user input, not a permission grant."
        )

    def observe(self, name, ok):
        # A plan saved before the work took place cannot verify later side effects.
        if name == "update_plan":
            self.updated = ok
        else:
            self.updated = False
            self.last_failure = not ok

    def check(self, steps, finish, declined, last_round):
        """None requests another pass. Stopping without a plan is not evidence of completion."""
        if declined:
            return "paused"
        if finish != "stop":
            return "limit"
        if self.updated and steps:
            if any(step["status"] == "blocked" for step in steps):
                return "blocked"
            if not self.last_failure and all(step["status"] == "completed" for step in steps):
                return "completed"
        progress = tuple((s["step"], s["status"]) for s in steps)
        if last_round or self.reviews >= 3:
            return "limit"
        if self.last_progress == progress:
            return "unverified"
        self.last_progress = progress
        self.reviews += 1
        return None


CONTINUE = (
    "Goal mode checkpoint: the plan is missing or still unfinished. Check the actual results, "
    "continue outstanding work without repeating completed actions and call update_plan. "
    "If the objective is met mark the verified steps completed. If stuck mark the step blocked and explain."
)
