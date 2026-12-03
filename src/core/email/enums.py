from enum import StrEnum


class EmailTemplate(StrEnum):
    INVITATION = "projects.invitation"
    OWNER_TRANSFERRED = "projects.owner_transferred"
