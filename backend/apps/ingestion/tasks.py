from apps.ops.context import bound
from apps.ops.jobs import workspace_job

from .models import GenerationJob


@workspace_job("syntropy.generation.run", acks_late=True)
def run_generation(workspace, job_id: str) -> str:
    """One generation job (spec section 7). The workspace is revalidated by workspace_job;
    the job must belong to it, so a forged ID can't run another business's job."""
    from .services import run_job

    job = GenerationJob.objects.filter(pk=job_id, workspace=workspace).first()
    if job is None:
        return "missing"
    with bound(job_id=str(job.id)):
        return run_job(job).status
