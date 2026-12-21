from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')

    # Gemini (Bedrock ki jagah)
    gemini_api_key: str = ''
    gemini_chat_model: str = 'gemini-3.5-flash-lite'
    gemini_embed_model: str = 'gemini-embedding-2'
    embed_dim: int = 1024  # Pinecone index ki dimension se match hona chahiye

    database_url: str = ''  # Render PostgreSQL External Database URL
    max_upload_bytes: int = 10485760

    pinecone_api_key: str = ''
    pinecone_index_name: str = 'atlas-rag-gemini'  # naya index, Titan wale vectors mix na ho
    pinecone_cloud: str = 'aws'  # Pinecone ki hosting, AWS account nahi chahiye
    pinecone_region: str = 'us-east-1'
    pinecone_ready_timeout: int = 180
    pinecone_index_host: str = ''  # Legacy; no longer needed

    min_relevance: float = 0.25
    hitl_enabled: bool = True
    memory_turns: int = 6


@lru_cache
def get_settings() -> Settings:
    return Settings()