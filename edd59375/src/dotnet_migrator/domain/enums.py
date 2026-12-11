from enum import StrEnum


class ProjectSourceKind(StrEnum):
    LOCAL = "local"
    GIT = "git"
    UPLOAD = "upload"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_REVIEW = "awaiting_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    BLOCKED = "blocked"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"
    SKIPPED = "skipped"


class GateStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    BLOCKED = "blocked"
    SKIPPED = "skipped"
    WARNING = "warning"


class InspectionStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class AppModel(StrEnum):
    CLASS_LIBRARY = "class_library"
    CONSOLE = "console"
    ASPNET_MVC = "aspnet_mvc"
    ASPNET_WEB_API = "aspnet_web_api"
    ASPNET_WEB_FORMS = "aspnet_web_forms"
    ASPNET_CORE = "aspnet_core"
    RAZOR_PAGES = "razor_pages"
    BLAZOR = "blazor"
    WINDOWS_SERVICE = "windows_service"
    XAMARIN = "xamarin"
    WCF = "wcf"
    WPF = "wpf"
    WINFORMS = "winforms"
    UNKNOWN = "unknown"


class AutomationLevel(StrEnum):
    AUTOMATED = "automated"
    ASSESSMENT_ONLY = "assessment_only"
    SPECIALIST = "specialist"
    UNSUPPORTED = "unsupported"
