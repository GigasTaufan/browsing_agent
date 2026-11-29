"""Model domain netral yang dipakai lintas layer (extraction, storage, run context)."""

from pydantic import BaseModel


class ExtractedPage(BaseModel):
    """Struktur data hasil ekstraksi konten dari halaman web."""

    url: str
    title: str | None = None
    canonical_url: str | None = None
    main_text: str = ""
    headings: list[str] = []
    fetched_at: str = ""
    status_code: int = 200
