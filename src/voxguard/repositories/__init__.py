"""Persistence repositories."""

from voxguard.repositories.audit_job_repository import AuditJobRepository
from voxguard.repositories.call_repository import CallRepository

__all__ = ["AuditJobRepository", "CallRepository"]
