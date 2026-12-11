"""Central configuration shared by all services.

All values are read from environment variables (which is how Docker Compose
injects them).  Secrets are never hard-coded and never logged.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # General
    environment: str = "production"
    log_level: str = "INFO"

    # Qdrant
    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: str | None = None
    qdrant_collection: str = "insurance_policies"
    qdrant_cluster_enabled: bool = False
    qdrant_shard_number: int = 2
    qdrant_replication_factor: int = 1

    # Embedding
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_batch_size: int = 32
    embedding_query_prefix: str = ""
    embedding_cache_ttl_s: int = 86_400
    embedding_url: str = "http://embedding:8001"
    redis_embedding_cache: bool = True

    # Ingestion
    chunk_size: int = 512
    chunk_overlap: int = 64
    ingest_inline: bool = False
    ingest_parse_extensions: str = ".pdf,.txt,.md,.markdown"
    ingest_incoming_dir: str = "/data/incoming"
    ingest_queue: str = "ragops:ingest:queue"

    # Retrieval
    retrieval_url: str = "http://retrieval:8002"
    default_top_k: int = 5
    retrieve_candidates: int = 30
    score_threshold: float = 0.20
    abstain_min_score: float = 0.30
    abstain_min_chunks: int = 1
    rerank_enabled: bool = False
    rerank_model: str = "BAAI/bge-reranker-base"
    retrieval_cache_ttl_s: int = 60

    # Generation
    generation_url: str = "http://generation:8003"
    llm_provider: str = "mock"
    llm_api_key: str | None = None
    llm_model: str = "llama-3.1-8b-instant"
    llm_base_url: str | None = None
    llm_temperature: float = 0.1
    llm_max_tokens: int = 700
    llm_timeout_s: float = 30.0
    llm_max_retries: int = 3
    llm_max_rpm: float = 0.0
    llm_fallback_models: str = ""
    llm_input_cost_per_1m: float = 0.05
    llm_output_cost_per_1m: float = 0.08

    # Redis / caching
    redis_url: str = "redis://redis:6379/0"
    answer_cache_ttl_s: int = 3600

    # Gateway / HTTP
    gateway_request_timeout_s: float = 90.0
    http_max_retries: int = 3

    @property
    def parse_extensions(self) -> set[str]:
        return {e.strip().lower() for e in self.ingest_parse_extensions.split(",") if e.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
