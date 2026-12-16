"""Domain error hierarchy mapped to MCP tool errors by the presentation layer."""


class CftError(Exception):
    """Base error for expected, user-actionable failures."""

    code = "CFT_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ConfigurationError(CftError):
    code = "CONFIGURATION_ERROR"


class JobNotFoundError(CftError):
    code = "JOB_NOT_FOUND"


class InvalidJobTransition(CftError):
    code = "INVALID_JOB_TRANSITION"


class JobCancelled(CftError):
    code = "JOB_CANCELLED"


class ArtifactError(CftError):
    code = "ARTIFACT_ERROR"


class TerminalUnavailableError(CftError):
    code = "TERMINAL_UNAVAILABLE"


class TerminalRequestError(CftError):
    code = "TERMINAL_REQUEST_FAILED"


class ParameterError(CftError):
    code = "INVALID_PARAMETER"


class SourceProjectError(CftError):
    code = "INVALID_SOURCE_CFT"


class DesignNotFoundError(CftError):
    code = "DESIGN_NOT_FOUND"


class DesignArtifactError(CftError):
    code = "DESIGN_ARTIFACT_INVALID"


class WindowCaptureError(CftError):
    code = "WINDOW_CAPTURE_FAILED"


class WorkflowValidationError(CftError):
    code = "WORKFLOW_VALIDATION_FAILED"


class SimericsMeshError(CftError):
    code = "SIMERICS_MESH_FAILED"


class SimericsRunError(CftError):
    code = "SIMERICS_RUN_FAILED"
