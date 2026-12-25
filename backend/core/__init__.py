"""TestPilot core service facade used by integration adapters (MCP, CLI, future clients)."""
from backend.core.errors import (
    ApprovalRequired,
    ConfirmationRequired,
    CoreError,
    CoreValidationError,
    InvalidOperation,
    ProjectNotFound,
)
from backend.core.service import (
    ProjectCreateInput,
    analyze_contract,
    analyze_requirements,
    approve_cases,
    create_project,
    create_task,
    generate_test_cases,
    get_generated_cases,
    get_project_status,
    get_test_report,
    run_api_tests,
)

__all__ = [
    "ProjectCreateInput",
    "CoreError",
    "ProjectNotFound",
    "InvalidOperation",
    "CoreValidationError",
    "ApprovalRequired",
    "ConfirmationRequired",
    "create_task",
    "create_project",
    "get_project_status",
    "analyze_contract",
    "analyze_requirements",
    "generate_test_cases",
    "get_generated_cases",
    "approve_cases",
    "run_api_tests",
    "get_test_report",
]