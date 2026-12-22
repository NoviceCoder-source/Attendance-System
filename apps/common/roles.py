"""Role constants (no Django imports, safe to use from models)."""


class Roles:
    PLATFORM_ADMIN = "PLATFORM_ADMIN"
    INSTITUTE_ADMIN = "INSTITUTE_ADMIN"
    CENTER_MANAGER = "CENTER_MANAGER"
    COORDINATOR = "COORDINATOR"
    TRAINER = "TRAINER"
    STUDENT = "STUDENT"

    CHOICES = [
        (PLATFORM_ADMIN, "Platform Super Admin"),
        (INSTITUTE_ADMIN, "Institute Admin"),
        (CENTER_MANAGER, "Center Manager"),
        (COORDINATOR, "Coordinator"),
        (TRAINER, "Trainer"),
        (STUDENT, "Student"),
    ]

    # Staff who manage institute data (students, batches, sessions, reports).
    MANAGERS = {INSTITUTE_ADMIN, CENTER_MANAGER, COORDINATOR}
    # Staff who may edit schedules and approve corrections.
    SCHEDULERS = {INSTITUTE_ADMIN, CENTER_MANAGER, COORDINATOR}
    TENANT_STAFF = {INSTITUTE_ADMIN, CENTER_MANAGER, COORDINATOR, TRAINER}
