"""Terminal outcomes and process exit codes shared by experiment drivers."""

EXIT_OK = 0
EXIT_AGENT_ERROR = 2
EXIT_ENVIRONMENT_ERROR = 3
EXIT_INTERNAL_ERROR = 4
EXIT_SETUP_ERROR = 5
EXIT_MODEL_SERVICE_ERROR = 6
EXIT_INTERRUPTED = 130

_TERMINAL_EXIT_CODES = {
    "completed": EXIT_OK,
    "time_limit": EXIT_OK,
    "decision_limit": EXIT_OK,
    "model_call_limit": EXIT_OK,
    "interaction_limit": EXIT_OK,
    "human_stop": EXIT_OK,
    "stopped": EXIT_OK,
    "agent_error": EXIT_AGENT_ERROR,
    "environment_error": EXIT_ENVIRONMENT_ERROR,
    "model_service_error": EXIT_MODEL_SERVICE_ERROR,
    "internal_error": EXIT_INTERNAL_ERROR,
    "setup_error": EXIT_SETUP_ERROR,
    "config_error": EXIT_SETUP_ERROR,
    "interrupted": EXIT_INTERRUPTED,
}


def _exit_code(status: str | None) -> int:
    return _TERMINAL_EXIT_CODES.get(status or "", EXIT_INTERNAL_ERROR)
