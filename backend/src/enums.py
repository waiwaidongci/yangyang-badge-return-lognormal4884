from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class AppointmentState(StrEnum):
    SCHEDULED = "scheduled"
    KEPT = "kept"
    REASSIGNED = "reassigned"
    MISSED = "missed"


class TaskState(StrEnum):
    PENDING = "pending"
    WATCHING = "watching"
    COMPLETED = "completed"
