from module.telemetry.telemetry import (
    Telemetry,
    is_ci_environment,
    is_telemetry_disabled_by_env,
)

telemetry = Telemetry()

__all__ = [
    "Telemetry",
    "is_ci_environment",
    "is_telemetry_disabled_by_env",
    "telemetry",
]
