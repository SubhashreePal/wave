from pathlib import Path
from urllib.parse import urlsplit
from typing import Literal

from pydantic import Field, PositiveInt, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Only load settings used by the local backend."""

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[3] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",  # The shared template also contains future service settings.
        hide_input_in_errors=True,
    )

    app_env: Literal["development", "production"] = "development"
    backend_host: str = Field(default="127.0.0.1", min_length=1)
    backend_port: int = Field(default=8000, ge=1, le=65535)
    cors_allowed_origins: list[str] = Field(default_factory=list)
    live_ai_enabled: bool = False
    demo_access_code: SecretStr | None = Field(default=None, repr=False)
    workspace_daily_request_limit: PositiveInt | None = None
    workspace_daily_token_limit: PositiveInt | None = None
    proxy_secret: SecretStr | None = Field(default=None, repr=False)
    session_requests_per_ip: int = Field(default=10, ge=1, le=1000)
    ingestion_workspace_per_hour: int = Field(default=4, ge=1, le=100)
    ingestion_global_per_hour: int = Field(default=12, ge=1, le=1000)
    max_global_ai_jobs: int = Field(default=2, ge=1, le=2)
    max_chat_per_minute_per_workspace: int = Field(default=5, ge=1, le=5)
    chat_min_score: float = Field(default=0.60, ge=-1, le=1)
    worker_concurrency: int = Field(default=2, ge=1, le=4)
    worker_poll_seconds: float = Field(default=5, ge=0.5, le=60)
    worker_lease_seconds: int = Field(default=60, ge=15, le=300)
    session_requests_global: int = Field(default=60, ge=1, le=10000)

    @property
    def production(self):
        return self.app_env == "production"

    @property
    def origins(self):
        if self.production:
            return self.cors_allowed_origins
        return self.cors_allowed_origins + [
            f"http://127.0.0.1:{self.backend_port}", f"http://localhost:{self.backend_port}"
        ]

    @model_validator(mode="after")
    def api_security(self):
        if self.production:
            if not self.proxy_secret or len(self.proxy_secret.get_secret_value().strip()) < 32 or not self.origins:
                raise ValueError("Production requires a strong proxy secret and explicit HTTPS origins")
        elif self.backend_host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("Development must bind to loopback")
        for origin in self.cors_allowed_origins:
            url = urlsplit(origin)
            if (not url.hostname or url.username is not None or "*" in origin or
                    origin != f"{url.scheme}://{url.netloc}" or
                    (url.scheme != "https" and (self.production or url.scheme != "http" or
                     url.hostname not in ("localhost", "127.0.0.1", "::1")))):
                raise ValueError("Expected an exact trusted origin")
        return self


class EmbeddingSettings(BaseSettings):
    """Loaded separately so health checks never require provider credentials."""

    model_config = SettingsConfigDict(
        env_file=Settings.model_config["env_file"], env_file_encoding="utf-8",
        extra="ignore", env_ignore_empty=True, hide_input_in_errors=True,
    )

    embedding_provider: Literal["gemini", "fastembed"]
    embedding_model: Literal["gemini-embedding-001", "BAAI/bge-small-en-v1.5"]
    embedding_api_key: SecretStr | None = Field(default=None, min_length=1, repr=False)
    embedding_dimension: int = Field(default=768, ge=128, le=3072)

    @model_validator(mode="after")
    def validate_embedding(self):
        if self.embedding_provider == "fastembed":
            if self.embedding_model != "BAAI/bge-small-en-v1.5" or self.embedding_dimension != 384:
                raise ValueError("FastEmbed requires BAAI/bge-small-en-v1.5 at 384 dimensions")
        elif self.embedding_model != "gemini-embedding-001" or not self.embedding_api_key:
            raise ValueError("Gemini requires gemini-embedding-001 and an embedding key")
        return self


class ProviderSettings(EmbeddingSettings):
    llm_provider: Literal["groq"]
    llm_model: Literal["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    llm_api_key: SecretStr = Field(min_length=1, repr=False)
    provider_timeout_seconds: float = Field(default=20, gt=0, le=60)
    max_transient_retries: int = Field(default=2, ge=0, le=2)
    llm_max_context_tokens: PositiveInt | None = None
    llm_max_output_tokens: PositiveInt | None = None
    llm_daily_request_limit: PositiveInt | None = None
    llm_daily_token_limit: PositiveInt | None = None
    embedding_daily_request_limit: PositiveInt | None = None
    embedding_daily_token_limit: PositiveInt | None = None


ROOT = Path(__file__).resolve().parents[3]


class PostgresSettings(BaseSettings):
    model_config = EmbeddingSettings.model_config.copy()
    database_url: SecretStr = Field(repr=False, min_length=1)
    database_direct_url: SecretStr | None = Field(default=None, repr=False)


class VectorSettings(BaseSettings):
    model_config = EmbeddingSettings.model_config.copy()
    qdrant_mode: Literal["local", "cloud"] = "local"
    qdrant_local_path: Path = Path(".qdrant-data")
    qdrant_url: str | None = Field(default=None, repr=False)
    qdrant_api_key: SecretStr | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def validate_storage(self):
        if self.qdrant_mode == "local":
            target = (ROOT / self.qdrant_local_path).resolve()
            if self.qdrant_local_path.is_absolute() or target == ROOT or not target.is_relative_to(ROOT):
                raise ValueError("Expected a storage directory relative to the project root")
            self.qdrant_local_path = target
        else:
            url = urlsplit(self.qdrant_url or "")
            if (url.scheme != "https" or not url.hostname or url.username or url.password
                    or url.query or url.fragment or not self.qdrant_api_key):
                raise ValueError("Cloud mode requires an HTTPS URL and API key")
        return self


class GitHubSettings(BaseSettings):
    """Read-only retrieval limits, independent of AI and storage settings."""
    model_config = EmbeddingSettings.model_config.copy()
    github_token: SecretStr | None = Field(default=None, repr=False)
    github_timeout_seconds: float = Field(default=12, gt=0, le=60)
    github_deadline_seconds: float = Field(default=120, gt=0, le=600)
    github_max_requests: int = Field(default=165, ge=1, le=500)
    max_transient_retries: int = Field(default=2, ge=0, le=2)
    max_eligible_files: int = Field(default=150, ge=1, le=150)
    max_file_bytes: int = Field(default=102400, ge=1, le=102400)
    max_source_bytes: int = Field(default=2097152, ge=1, le=2097152)
    github_include_docs: bool = True
    github_include_manifests: bool = True
