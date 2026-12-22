"""Política de reintento para ``UnPipeline`` (no existía nada similar en el
repo -- ver ``ungraph/application/un_pipeline.py`` para dónde se consume).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RetryPolicy:
    """Reintento con backoff exponencial sobre documentos en estado ``error``.

    ``backoff_seconds * backoff_multiplier ** attempt`` segundos de espera
    antes de cada reintento (``attempt`` arranca en 0).
    """

    max_attempts: int = 3
    backoff_seconds: float = 2.0
    backoff_multiplier: float = 2.0

    @classmethod
    def default(cls) -> "RetryPolicy":
        return cls()
