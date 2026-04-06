"""Custom exception hierarchy for the multi-agent system."""


class AgentSystemError(Exception):
    """Base class for all agent system errors."""


class TaskClaimError(AgentSystemError):
    """Raised when a task cannot be claimed (already claimed or not found)."""


class TaskNotFoundError(AgentSystemError):
    """Raised when a referenced task ID does not exist."""


class ProjectNotFoundError(AgentSystemError):
    """Raised when a referenced project ID does not exist."""


class MessageBusError(AgentSystemError):
    """Raised for message bus publish/subscribe failures."""


class BudgetExceededError(AgentSystemError):
    """Raised when a project exceeds its configured API cost budget."""


class CodeParseError(AgentSystemError):
    """Raised when CodeGen agent cannot parse Claude's code block response."""


class AdapterError(AgentSystemError):
    """Raised when a language adapter fails to run tests or lint."""


class CheckpointError(AgentSystemError):
    """Raised when a checkpoint cannot be created or resolved."""


class MaxRetriesExceededError(AgentSystemError):
    """Raised when a task exceeds its maximum retry count."""
