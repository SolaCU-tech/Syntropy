from apps.ops.jobs import workspace_job


@workspace_job("syntropy.ledgers.read_page")
def read_ledger_page(workspace, page_id: str) -> dict[str, object]:
    from .models import LedgerPage
    from .services import read

    page = LedgerPage.objects.filter(workspace=workspace, pk=page_id).first()
    if page is None or page.status != LedgerPage.Status.READING:
        return {"skipped": True}
    page = read(page)
    return {"page_id": page_id, "status": page.status}
